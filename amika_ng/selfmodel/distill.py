"""教师蒸馏（0.13.0）：把更强的教师模型输出 / 用户合法导出的对话，蒸馏进 Amika 自研小模型。

  * 数据来源（三选一或组合）：
      1) 本地导出文件：OpenAI messages JSON、JSONL、ShareGPT、{"instruction","output"}、
         {"user","assistant"}、CSV、纯文本「用户：… / 助手：…」对话记录；
      2) 目录批量导入（递归扫描 .jsonl/.json/.csv/.txt/.md）；
      3) 通过 ProviderRouter 调用的教师模型（OpenAI 兼容接口 / 本地大模型 / 自研互补大脑）：
         围绕给定主题自动合成教师问答对（synthesize_pairs）。
  * 清洗：去空、去过短/过长、去拒答样本、规范化空白、去重（含与已有对话库去重）。
  * 训练：把新样本写入 conversations.jsonl（source=distill:*），复用自研模型续训；
    续训前备份权重，验证损失变差则自动回滚（与 evolve 同一套转正/回滚策略），结果写入 evolve_history.jsonl。

合规提示：本模块不登录、不抓取任何第三方网页版（网页版通常禁止自动化采集）；
请使用你自己账号合法导出的对话文件，或你自己配置好 API Key 的 OpenAI 兼容接口作为教师。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import shutil
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

from . import corpus as corpus_mod
from . import evolve as evolve_mod
from . import train as train_mod

TEACHER_SUFFIXES = (".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".txt", ".md", ".markdown", ".log")

_ROLE_USER = {"user", "human", "prompt", "question", "q", "query", "用户", "提问", "问"}
_ROLE_ASSIST = {"assistant", "gpt", "bot", "ai", "model", "answer", "response", "a", "completion", "output", "助手", "回答", "答"}

_MARKER_RE = re.compile(
    r"^\s*(?:[#>*\-]+\s*)?(?:\*\*)?(?P<role>用户|提问|问|User|Human|Q|Question|Prompt|"
    r"助手|回答|答|AI|Assistant|Bot|GPT|ChatGPT|Model|A|Answer)\s*(?:\*\*)?\s*[:：]\s*(?P<body>.*)$",
    re.IGNORECASE,
)

_REFUSAL_PREFIXES = (
    "抱歉，我无法", "抱歉,我无法", "对不起，我无法", "对不起,我无法", "很抱歉，我无法", "很抱歉,我无法",
    "作为一个ai", "作为人工智能", "作为ai", "我无法提供", "我无法协助", "我无法帮助",
    "i'm sorry", "i am sorry", "i can't", "i cannot", "i apologize", "as an ai", "sorry, i",
)

# 教师主题合成的提问模板（默认 3 种风格轮换）
DEFAULT_STYLES: list[tuple[str, str]] = [
    ("知识讲解", "请围绕「{topic}」讲清楚核心知识：先给结论，再分 3-5 条要点说明，必要时举一个例子。"),
    ("步骤实操", "请给出完成「{topic}」的具体步骤与关键注意事项，用编号列出，每步一句话。"),
    ("问答演练", "请针对「{topic}」提出一个最常见的问题，并给出准确、完整、可直接使用的回答。"),
]

DEFAULT_DISTILL_STEPS = 60


class DistillError(ValueError):
    """蒸馏参数或数据错误。"""


# ---------------------------------------------------------------------------- 文本与消息工具
def normalize_text(text) -> str:
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _content_text(content) -> str:
    """把 OpenAI content（字符串或 parts 列表）转成纯文本。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict):
                parts.append(str(p.get("text") or p.get("content") or ""))
            else:
                parts.append(str(p))
        return "\n".join(x for x in parts if x)
    if isinstance(content, dict):
        return str(content.get("text") or content.get("content") or "")
    return str(content)


def _role_of(role) -> Optional[str]:
    r = str(role or "").strip().lower()
    if r in _ROLE_USER:
        return "user"
    if r in _ROLE_ASSIST:
        return "assistant"
    return None


def pairs_from_messages(messages) -> list[tuple[str, str]]:
    """从 OpenAI / ShareGPT 风格的消息列表抽取连续 (user, assistant) 对。"""
    out: list[tuple[str, str]] = []
    pending: Optional[str] = None
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = msg.get("role", msg.get("from", ""))
        r = _role_of(role)
        if r is None:
            continue
        body = msg.get("content", msg.get("value", ""))
        text = normalize_text(_content_text(body))
        if r == "user":
            pending = text
        elif r == "assistant":
            if pending:
                out.append((pending, text))
                pending = None
    return out


_PAIR_KEY_SETS: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("user", "human", "prompt", "question", "q", "query", "instruction"), ("assistant", "answer", "response", "output", "completion", "a", "gpt")),
]


def pairs_from_record(rec) -> list[tuple[str, str]]:
    """从一条记录（dict / list）中抽取 (user, assistant) 对，兼容多种主流格式。"""
    if isinstance(rec, list):
        out: list[tuple[str, str]] = []
        for r in rec:
            out.extend(pairs_from_record(r))
        return out
    if not isinstance(rec, dict):
        return []
    for key in ("messages", "conversation", "conversations", "turns", "history"):
        val = rec.get(key)
        if isinstance(val, list) and val and isinstance(val[0], dict) and (
            "role" in val[0] or "from" in val[0]
        ):
            # ShareGPT 的 from 字段：human/gpt
            if "from" in val[0]:
                mapped = []
                for m in val:
                    f = str(m.get("from") or "").lower()
                    role = "user" if f in ("human", "user", "prompt") else ("assistant" if f in ("gpt", "assistant", "bot") else f)
                    mapped.append({"role": role, "content": m.get("value", m.get("content", ""))})
                return pairs_from_messages(mapped)
            return pairs_from_messages(val)
    for key in ("data", "samples", "pairs", "items", "records", "examples"):
        val = rec.get(key)
        if isinstance(val, list):
            out = []
            for r in val:
                out.extend(pairs_from_record(r))
            if out:
                return out
    for q_keys, a_keys in _PAIR_KEY_SETS:
        qk = next((k for k in q_keys if isinstance(rec.get(k), str) and rec.get(k).strip()), None)
        ak = next((k for k in a_keys if isinstance(rec.get(k), str) and rec.get(k).strip()), None)
        if qk and ak:
            u = rec[qk]
            # Alpaca 风格：instruction + input
            if qk == "instruction" and isinstance(rec.get("input"), str) and rec["input"].strip():
                u = f"{u}\n{rec['input']}"
            return [(normalize_text(u), normalize_text(rec[ak]))]
    return []


def parse_transcript(text: str) -> list[tuple[str, str]]:
    """解析纯文本对话记录：每轮以「用户：」「助手：」「User:」「Q:」「A:」等标记开头。"""
    pairs: list[tuple[str, str]] = []
    role: Optional[str] = None
    q_buf: list[str] = []
    a_buf: list[str] = []

    def flush() -> None:
        nonlocal q_buf, a_buf
        q = normalize_text("\n".join(q_buf))
        a = normalize_text("\n".join(a_buf))
        if q and a:
            pairs.append((q, a))
        q_buf, a_buf = [], []

    for line in str(text or "").replace("\r\n", "\n").split("\n"):
        m = _MARKER_RE.match(line)
        if m:
            new_role = _role_of(m.group("role"))
            if new_role == "user":
                if role == "assistant" and q_buf and a_buf:
                    flush()
                elif role == "user" and q_buf:
                    # 连续多个用户标记：保留为同一问题的换行分段
                    pass
                role = "user"
                q_buf.append(m.group("body"))
            elif new_role == "assistant":
                role = "assistant"
                a_buf.append(m.group("body"))
            else:
                if role == "user":
                    q_buf.append(line)
                elif role == "assistant":
                    a_buf.append(line)
        else:
            if role == "user":
                q_buf.append(line)
            elif role == "assistant":
                a_buf.append(line)
    flush()
    return pairs


def load_teacher_file(path) -> list[tuple[str, str]]:
    """读取单个教师数据文件，返回 (user, assistant) 列表。"""
    p = Path(path)
    if not p.is_file():
        raise DistillError(f"教师数据文件不存在: {p}")
    suffix = p.suffix.lower()
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("gb18030", errors="replace")
        except Exception:
            text = raw.decode("utf-8", errors="replace")
    if not text.strip():
        return []
    if suffix in (".jsonl", ".ndjson"):
        out: list[tuple[str, str]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            out.extend(pairs_from_record(rec))
        return out
    if suffix == ".json":
        try:
            data = json.loads(text)
        except Exception:
            return parse_transcript(text)
        return pairs_from_record(data)
    if suffix in (".csv", ".tsv"):
        delim = "\t" if suffix == ".tsv" else ","
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        rows = [r for r in reader if any(str(c).strip() for c in r)]
        if not rows:
            return []
        header = [str(c).strip().lower() for c in rows[0]]
        q_idx = next((i for i, h in enumerate(header) if h in _ROLE_USER), None)
        a_idx = next((i for i, h in enumerate(header) if h in _ROLE_ASSIST), None)
        if q_idx is not None and a_idx is not None:
            body_rows = rows[1:]
        else:
            q_idx, a_idx, body_rows = 0, 1, rows
        out = []
        for r in body_rows:
            if q_idx < len(r) and a_idx < len(r):
                u, a = normalize_text(r[q_idx]), normalize_text(r[a_idx])
                if u and a:
                    out.append((u, a))
        return out
    # .txt / .md / .log：优先按对话标记解析；若看起来是 JSON 则尝试 JSON
    stripped = text.lstrip()
    if suffix not in (".txt", ".md", ".markdown", ".log") and stripped[:1] in ("{", "["):
        try:
            return pairs_from_record(json.loads(text))
        except Exception:
            pass
    return parse_transcript(text)


def load_teacher_sources(sources) -> tuple[list[tuple[str, str]], dict]:
    """批量读取文件/目录。返回 (pairs, report)。"""
    if sources is None:
        return [], {"files": 0, "ok": 0, "errors": [], "per_file": []}
    if isinstance(sources, (str, Path)):
        sources = [sources]
    files: list[Path] = []
    for s in sources:
        p = Path(s).expanduser()
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and f.suffix.lower() in TEACHER_SUFFIXES and "__pycache__" not in f.parts:
                    files.append(f)
        elif p.is_file():
            files.append(p)
        else:
            # 不存在的路径记录到 errors，由调用方决定是否报错
            files.append(p)
    pairs: list[tuple[str, str]] = []
    report = {"files": len(files), "ok": 0, "errors": [], "per_file": []}
    for f in files:
        try:
            got = load_teacher_file(f)
            pairs.extend(got)
            report["ok"] += 1
            report["per_file"].append({"path": str(f), "pairs": len(got)})
        except Exception as exc:
            report["errors"].append({"path": str(f), "error": f"{type(exc).__name__}: {exc}"})
    return pairs, report


# ---------------------------------------------------------------------------- 清洗与切分
def _pair_key(user: str, assistant: str) -> str:
    s = re.sub(r"\s+", " ", f"{user}\u0001{assistant}").strip().lower()
    return hashlib.sha1(s.encode("utf-8", "ignore")).hexdigest()


def is_refusal(answer: str) -> bool:
    low = str(answer or "").strip().lower()
    return any(low.startswith(p) for p in _REFUSAL_PREFIXES)


def clean_pairs(pairs: Iterable, *, min_q: int = 2, min_a: int = 4, max_q: int = 600, max_a: int = 3000,
                dedupe: bool = True, drop_refusals: bool = True) -> tuple[list[tuple[str, str]], dict]:
    stats = {"total": 0, "kept": 0, "dropped_empty": 0, "dropped_short": 0, "dropped_long": 0,
             "dropped_duplicate": 0, "dropped_refusal": 0}
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in pairs or []:
        stats["total"] += 1
        try:
            u_raw, a_raw = item[0], item[1]
        except Exception:
            stats["dropped_empty"] += 1
            continue
        u = normalize_text(u_raw)[: int(max_q)]
        a = normalize_text(a_raw)[: int(max_a)]
        if not u or not a:
            stats["dropped_empty"] += 1
            continue
        if len(u) < int(min_q) or len(a) < int(min_a):
            stats["dropped_short"] += 1
            continue
        if len(normalize_text(u_raw)) > int(max_q) * 4 or len(normalize_text(a_raw)) > int(max_a) * 4:
            # 极端超长样本（如整本书粘贴）直接丢弃
            stats["dropped_long"] += 1
            continue
        if drop_refusals and is_refusal(a):
            stats["dropped_refusal"] += 1
            continue
        key = _pair_key(u, a)
        if dedupe and key in seen:
            stats["dropped_duplicate"] += 1
            continue
        seen.add(key)
        out.append((u, a))
    stats["kept"] = len(out)
    return out, stats


def split_pairs(pairs: Iterable, val_ratio: float = 0.08, seed: int = 20261220) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """确定性划分训练 / 验证对（按 user 文本哈希），便于复现。"""
    train: list[tuple[str, str]] = []
    val: list[tuple[str, str]] = []
    ratio = max(0.0, min(0.5, float(val_ratio)))
    for u, a in pairs or []:
        h = int(hashlib.md5(f"{seed}:{u}".encode("utf-8", "ignore")).hexdigest()[:8], 16)
        if (h % 1000) < int(ratio * 1000):
            val.append((u, a))
        else:
            train.append((u, a))
    return train, val


# ---------------------------------------------------------------------------- 教师模型合成
def _extract_content(res) -> str:
    if res is None:
        return ""
    if isinstance(res, str):
        return res.strip()
    if isinstance(res, dict):
        if res.get("choices"):
            try:
                ch = res["choices"][0]
                msg = ch.get("message") if isinstance(ch, dict) else None
                if isinstance(msg, dict):
                    return str(msg.get("content") or "").strip()
                if isinstance(ch, dict) and "text" in ch:
                    return str(ch.get("text") or "").strip()
            except Exception:
                pass
        return str(res.get("content") or res.get("text") or res.get("answer") or "").strip()
    content = getattr(res, "content", None)
    if content is not None:
        return str(content).strip()
    text = getattr(res, "text", None)
    if text is not None:
        return str(text).strip()
    return str(res).strip()


def _call_teacher(router, messages: list[dict], *, model: Optional[str] = None,
                  max_tokens: int = 400, temperature: float = 0.7) -> str:
    """兼容 router.chat(messages, model=..., max_tokens=..., temperature=...) 与可调用对象。"""
    fn = getattr(router, "chat", router) if not callable(router) else router
    attempts = [
        lambda: fn(messages, model=model, max_tokens=max_tokens, temperature=temperature),
        lambda: fn(messages, model=model, max_tokens=max_tokens),
        lambda: fn(messages, max_tokens=max_tokens, temperature=temperature),
        lambda: fn(messages, model=model),
        lambda: fn(messages),
    ]
    last_exc: Optional[Exception] = None
    for attempt in attempts:
        try:
            return _extract_content(attempt())
        except TypeError as exc:
            last_exc = exc
            continue
        except Exception as exc:
            last_exc = exc
            break
    raise DistillError(f"教师模型调用失败: {type(last_exc).__name__}: {last_exc}")


def synthesize_pairs(router, topics: Iterable[str], *, per_topic: int = 3, styles=None,
                    max_tokens: int = 400, temperature: float = 0.7, model: Optional[str] = None,
                    system_prompt: Optional[str] = None, log_fn: Optional[Callable[[str], None]] = None,
                    ) -> tuple[list[tuple[str, str]], list[str]]:
    """用教师模型围绕主题合成问答对。返回 (pairs, errors)。"""
    if router is None:
        raise DistillError("未提供教师 router，无法合成数据")
    topic_list = [str(t).strip() for t in (topics or []) if str(t or "").strip()]
    use_styles = list(styles) if styles else list(DEFAULT_STYLES)
    per = max(1, int(per_topic or 1))
    sys_msg = system_prompt or "你是严谨的教师模型。回答要准确、简洁、可执行；不确定时如实说明。"
    pairs: list[tuple[str, str]] = []
    errors: list[str] = []
    for topic in topic_list:
        for i in range(per):
            name, tpl = use_styles[i % len(use_styles)]
            question = tpl.replace("{topic}", topic)
            messages = [{"role": "system", "content": sys_msg}, {"role": "user", "content": question}]
            try:
                answer = normalize_text(_call_teacher(router, messages, model=model, max_tokens=max_tokens,
                                                     temperature=temperature))
            except Exception as exc:
                errors.append(f"{topic}/{name}: {type(exc).__name__}: {exc}")
                continue
            if answer:
                pairs.append((question, answer))
                if log_fn:
                    log_fn(f"[distill] 合成 {topic} · {name}（{len(answer)} 字）")
            else:
                errors.append(f"{topic}/{name}: 教师返回空内容")
    return pairs, errors


# ---------------------------------------------------------------------------- 蒸馏主流程
def _ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _builtin_meta(config=None) -> dict:
    """读取随程序内置模型的 meta.json（只读，不复制文件）。"""
    try:
        b = train_mod.builtin_dir()
        if b is not None:
            mp = Path(b) / "meta.json"
            if mp.is_file():
                data = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
    except Exception:
        pass
    return {}


def distill_data(config: Optional[dict] = None, *, sources=None, pairs: Optional[list] = None,
                 synthesize_topics: Optional[list] = None, router=None, pairs_per_topic: int = 3,
                 steps: Optional[int] = None, lr: Optional[float] = None, batch: Optional[int] = None,
                 dry_run: bool = False, store_dir=None, max_new_pairs: Optional[int] = None,
                 rollback_tolerance: Optional[float] = None, verbose: bool = False,
                 log_fn: Optional[Callable[[str], None]] = None, trainer: Optional[Callable] = None,
                 model: Optional[str] = None, max_tokens: int = 400, temperature: float = 0.7,
                 fresh: bool = False, min_q: int = 2, min_a: int = 4,
                 teacher_provider: Optional[str] = None,
                 teacher_thinking: Optional[str] = None) -> dict:
    """教师蒸馏：导入教师数据（文件/目录/直接传入/教师模型合成）→ 清洗去重 → 写入语料 → 续训 → 验证/回滚。

    dry_run=True 时只做解析/清洗/去重统计，不写语料、不训练。
    """
    sc = dict((config or {}).get("selfmodel") or {})
    tr = dict(sc.get("train") or {})
    paths = train_mod.model_paths(config, store_dir)
    sd: Path = paths["dir"]
    sd.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        if verbose:
            (log_fn or print)(msg)

    # 1) 采集原始样本
    raw_pairs: list[tuple[str, str]] = []
    report: dict = {"sources": [], "loaded": 0, "synthesized": 0, "errors": [], "files": 0, "ok_files": 0}

    if sources:
        loaded, rep = load_teacher_sources(sources)
        raw_pairs.extend(loaded)
        report["sources"] = [str(s) for s in (sources if not isinstance(sources, (str, Path)) else [sources])]
        report["loaded"] = len(loaded)
        report["files"] = rep["files"]
        report["ok_files"] = rep["ok"]
        report["errors"].extend([f"{e['path']}: {e['error']}" for e in rep["errors"]])
        log(f"[distill] 读取教师文件 {rep['ok']}/{rep['files']} 个 → {len(loaded)} 对")
    if pairs:
        extra = [(str(u), str(a)) for u, a in pairs if str(u or "").strip() and str(a or "").strip()]
        raw_pairs.extend(extra)
        report["loaded"] += len(extra)
    teacher_meta: dict = {}
    owned_teacher = None
    if synthesize_topics:
        if teacher_provider:
            from . import teacher as teacher_mod
            try:
                owned_teacher, teacher_meta = teacher_mod.build_teacher(
                    config, teacher_provider, model=model, thinking_level=teacher_thinking,
                    router=router)
            except Exception as exc:  # noqa: BLE001
                raise DistillError(f"教师后端构建失败：{exc}") from exc
            router = owned_teacher
            if not model and teacher_meta.get("model"):
                model = str(teacher_meta["model"])
            report["teacher"] = teacher_meta
            log(f"[distill] 教师：{teacher_meta.get('provider_label')} · {teacher_meta.get('model_label') or model}")
        elif router is not None:
            meta_fn = getattr(router, "meta", None)
            if isinstance(meta_fn, dict):
                teacher_meta = dict(meta_fn)
                report["teacher"] = teacher_meta
        try:
            if router is None:
                report["errors"].append("未提供教师 router，已跳过主题合成")
            else:
                syn, errs = synthesize_pairs(router, synthesize_topics, per_topic=pairs_per_topic,
                                             model=model, max_tokens=max_tokens, temperature=temperature,
                                             log_fn=(log if verbose else None))
                raw_pairs.extend(syn)
                report["synthesized"] = len(syn)
                report["errors"].extend(errs)
        finally:
            if owned_teacher is not None:
                try:
                    owned_teacher.close()
                except Exception:
                    pass

    # 2) 清洗 + 与已有对话库去重
    cleaned, clean_stats = clean_pairs(raw_pairs, min_q=min_q, min_a=min_a)
    report["clean"] = clean_stats
    existing = {_pair_key(u, a) for u, a in corpus_mod.load_conversations(paths["conversations"])}
    new_pairs = [(u, a) for (u, a) in cleaned if _pair_key(u, a) not in existing]
    report["dropped_against_store"] = len(cleaned) - len(new_pairs)
    if max_new_pairs is not None:
        new_pairs = new_pairs[: max(0, int(max_new_pairs))]
    report["new_pairs"] = len(new_pairs)

    # 已有模型基线（dry-run 只读不复制：本地没有就从内置模型 meta 读取历史验证损失）
    had_model = paths["model"].is_file()
    prev_meta = evolve_mod._read_meta(config, store_dir) if had_model else _builtin_meta(config)
    prev_val = prev_meta.get("val_loss")
    steps_use = int(steps if steps is not None else (tr.get("distill_steps") or sc.get("distill_steps") or DEFAULT_DISTILL_STEPS))
    tol = float(rollback_tolerance if rollback_tolerance is not None else sc.get("rollback_tolerance", 1e-3))

    base_rec = {"kind": "distill", "prev_val": prev_val, "steps": steps_use,
                "loaded_pairs": report["loaded"], "synthesized": report["synthesized"],
                "report": report, "sources": report["sources"], "topics": list(synthesize_topics or []),
                "teacher": teacher_meta}

    if dry_run:
        rec = {**base_rec, "status": "dry_run", "added_pairs": 0, "new_val": prev_val}
        log(f"[distill] dry-run: 读取 {report['loaded']} + 合成 {report['synthesized']} → 清洗保留 {clean_stats['kept']} → 新增 {len(new_pairs)}")
        return rec
    if not new_pairs:
        rec = {**base_rec, "status": "no_data", "added_pairs": 0, "new_val": prev_val,
               "message": "没有可用的新教师样本（全部为空/过短/重复/拒答）"}
        return rec

    # 确保本地有一份可续训的模型副本（首次蒸馏时从内置预训练模型复制）
    try:
        train_mod.seed_from_builtin(config, store_dir)
    except Exception:
        pass
    had_model = paths["model"].is_file()
    if had_model:
        prev_meta = evolve_mod._read_meta(config, store_dir)
        prev_val = prev_meta.get("val_loss")
        base_rec["prev_val"] = prev_val

    # 3) 写入对话库（续训语料）
    added = 0
    for u, a in new_pairs:
        src = "distill:teacher"
        if sources:
            src = "distill:file"
        elif synthesize_topics and not (pairs or sources):
            src = "distill:router"
        if corpus_mod.collect_dialogue(paths["conversations"], u, a, source=src):
            added += 1

    # 4) 备份（回滚用）
    backup_dir = None
    if had_model:
        backup_dir = sd / evolve_mod.BACKUPS_DIR / f"distill-{_ts()}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        for key in ("model", "tokenizer", "meta"):
            if paths[key].is_file():
                shutil.copy2(paths[key], backup_dir / paths[key].name)

    # 5) 续训（候选）
    trainer = trainer or train_mod.train_from_config
    log(f"[distill] 写入 {added} 对教师样本，开始续训 steps={steps_use}，续训前 val={prev_val}")
    try:
        summary = trainer(config if config is not None else {"selfmodel": {"store_dir": str(sd)}},
                          steps=steps_use, lr=lr, batch=batch, fresh=fresh or (not had_model), verbose=verbose)
    except Exception as exc:
        if backup_dir is not None:
            evolve_mod._restore_backup(backup_dir, paths)
        rec = {**base_rec, "status": "train_error", "error": f"{type(exc).__name__}: {exc}", "added_pairs": added}
        evolve_mod.append_history(sd, rec)
        log(f"[distill] 训练失败已回滚: {rec['error']}")
        return rec

    # 6) 验证比较 → 转正 / 回滚
    new_val = (summary or {}).get("val_loss")
    # 新增语料会扩大验证集，旧 meta 的 val_loss 与新的不可直接比较：
    # 优先用本次续训在同一验证集上实测的续训前损失作基线，避免“分数变好却被误回滚”。
    baseline_val = (summary or {}).get("val_loss_before")
    if baseline_val is None:
        baseline_val = prev_val
    base_rec["prev_val"] = baseline_val
    if baseline_val is not None and new_val is not None and float(new_val) > float(baseline_val) + tol:
        status = "rolled_back"
        if backup_dir is not None:
            evolve_mod._restore_backup(backup_dir, paths)
    else:
        status = "promoted"
    rec = {
        **base_rec, "status": status, "added_pairs": added, "new_val": new_val,
        "train_loss": (summary or {}).get("train_loss"), "params": (summary or {}).get("params"),
        "pairs": (summary or {}).get("pairs"),
    }
    evolve_mod.append_history(sd, rec)
    log(f"[distill] 完成: {status} prev={baseline_val} new={new_val} added={added}")
    return rec


def distill_summary_lines(rec: dict) -> list[str]:
    """把 distill_data 的返回值格式化为人类可读的多行文本（CLI/助手共用）。"""
    rep = rec.get("report") or {}
    lines = [f"蒸馏状态: {rec.get('status')}"]
    if rec.get("error"):
        lines.append(f"错误: {rec['error']}")
    if rec.get("message"):
        lines.append(rec["message"])
    tm = rec.get("teacher") or rep.get("teacher") or {}
    if tm:
        lines.append(f"教师: {tm.get('provider_label') or tm.get('provider') or '?'} · "
                     f"{tm.get('model_label') or tm.get('model') or '?'}"
                     + (f"（思考强度 {tm['thinking_level']}）" if tm.get("thinking_level") else ""))
    lines.append(f"教师样本: 文件读取 {rep.get('loaded', 0)} 对 · 模型合成 {rep.get('synthesized', 0)} 对")
    cs = rep.get("clean") or {}
    if cs:
        lines.append(
            f"清洗: 保留 {cs.get('kept', 0)}/{cs.get('total', 0)}（空 {cs.get('dropped_empty', 0)} · 过短 {cs.get('dropped_short', 0)}"
            f" · 过长 {cs.get('dropped_long', 0)} · 拒答 {cs.get('dropped_refusal', 0)} · 重复 {cs.get('dropped_duplicate', 0)}）"
        )
    lines.append(f"与已有语料去重后新增: {rep.get('new_pairs', 0)} 对（本次实际写入 {rec.get('added_pairs', 0)}）")
    lines.append(f"验证损失: 之前 {rec.get('prev_val')} → 之后 {rec.get('new_val')} · steps={rec.get('steps')}")
    errs = rep.get("errors") or []
    if errs:
        lines.append(f"提示: {len(errs)} 条错误，例如 {errs[0]}")
    return lines