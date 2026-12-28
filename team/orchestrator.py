#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · 本地多智能体调度器（只用标准库，跑在 Windows 本机）

成员一人一名一岗（roster.json），所有产出写文件，可复核。
通过本机 Amika 网关（OpenAI 兼容）调用不同模型。

常用：
  python orchestrator.py status
  python orchestrator.py board
  python orchestrator.py add "标题" --owner yunchi --detail "..." --priority 2
  python orchestrator.py work --max 2          # 领活干活
  python orchestrator.py ask bailu "..."        # 单独问某个成员
  python orchestrator.py discuss "..." --members moyan,qinglan,xuanpu
  python orchestrator.py meeting                # 每日站会，生成日报
  python orchestrator.py learn "主题"            # 学习任务
  python orchestrator.py loop --interval 90     # 24 小时值守
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutTimeout
from concurrent.futures import wait
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROSTER = HERE / "roster.json"
BOARD = HERE / "board.json"
LOGS = HERE / "logs"
JOURNAL = LOGS / "journal.jsonl"
TRANSCRIPTS = HERE / "transcripts"
OUTBOX = HERE / "outbox"
DAILY = HERE / "daily"
KNOWLEDGE = HERE / "knowledge"
ROADMAP = HERE / "roadmap.md"
MEMORY = HERE / "memory"
# 老板要求所有内容优先存 D 盘：团队记忆默认落 D，C 盘旧目录只作兼容只读
MEMORY_D = Path(r"D:\AmikaNG\memory\team")
MEMORY_LEGACY = MEMORY
try:
    if MEMORY_D.parent.parent.exists():
        MEMORY = MEMORY_D
except OSError:
    MEMORY = MEMORY_LEGACY
MEMORY_SHARED = MEMORY / "shared"           # 成员自愿公开的结论摘要（跨成员可读）
MEMORY_POLICY_FILE = HERE / "memory_policy.json"
MEMORY_POLICY_DEFAULT = {
    # 默认隔离：别人的私有记忆一律不读，只读自己的 + 共享摘要 + 团队通识
    "cross_member_read": False,
    "publish_abstract": True,
    "abstract_chars": 240,
    "team_digest": "_team.md",
}


def memory_policy() -> dict:
    """读记忆隔离策略；文件缺失或坏掉一律回落到默认隔离。"""
    policy = dict(MEMORY_POLICY_DEFAULT)
    try:
        if MEMORY_POLICY_FILE.exists():
            raw = json.loads(MEMORY_POLICY_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in policy:
                    if k in raw:
                        policy[k] = raw[k]
    except Exception as exc:  # noqa: BLE001
        print(f"⚠ memory_policy.json 解析失败，按默认隔离执行：{exc}")
    return policy
for d in (LOGS, TRANSCRIPTS, OUTBOX, DAILY, KNOWLEDGE, MEMORY):
    d.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(HERE))
import autonomy  # noqa: E402  自治层：权限/派活/开会/入库/复盘

CFG = json.loads(ROSTER.read_text(encoding="utf-8"))
GW = CFG["gateway"]
MEMBERS = {m["id"]: m for m in CFG["members"]}


def reload_roster() -> None:
    """HR 新招的人要能立刻被派活，不重启进程也要生效。"""
    global CFG, MEMBERS, GW
    CFG = json.loads(ROSTER.read_text(encoding="utf-8"))
    GW = CFG["gateway"]
    MEMBERS = {m["id"]: m for m in CFG["members"]}
DAILY_TOPICS = [
    "长上下文工程：怎么在 128k 上下文里做稳定检索与压缩，给出能落到我们网关的做法",
    "多智能体协作：任务分派、冲突裁决、记忆共享的工程实践",
    "网页通道稳定性：DeepSeek/Copilot 登录态失效的检测与自动恢复设计",
    "Python 打包与安装器：Windows 下便携 Python 分发的坑与解法",
    "评测体系：怎么给自研模型与外部模型做可复现的对比评测",
]
PROJECT_ROOT = CFG["project_root"]
CODE_ROOT = CFG.get("code_root", PROJECT_ROOT)


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def load_board() -> dict:
    # 并发执行时（os_sprint 起多个 os_task 子进程）Windows 会在写入瞬间锁住文件，
    # 直接 read 会抛 PermissionError 把整条任务炸成 blocked（实测 T202 就是这么挂的）。
    # 读侧加短重试，写侧走锁文件 + 原子替换。
    last = None
    for i in range(12):
        try:
            if BOARD.exists():
                return json.loads(BOARD.read_text(encoding="utf-8"))
            return {"next_id": 1, "tasks": []}
        except (PermissionError, OSError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(0.15 * (i + 1))
    raise RuntimeError(f"读看板失败（多次重试）：{last}")


def save_board(b: dict) -> None:
    # 安全阀（2026-12-25 22:37 事故）：任何调用都不许把「非空看板」写成空板。
    # 那天面板与调度同时跑，board.json 被写成 {"next_id":1,"tasks":[]}，320 条任务瞬间清零。
    if not (b.get("tasks") or []):
        try:
            if BOARD.exists():
                old = json.loads(BOARD.read_text(encoding="utf-8"))
                if old.get("tasks"):
                    bad = LOGS / f"board.empty-rejected-{stamp()}.json"
                    bad.parent.mkdir(parents=True, exist_ok=True)
                    bad.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")
                    journal("board_empty_rejected", kept=len(old["tasks"]), dumped=bad.name)
                    raise RuntimeError(f"拒绝把非空看板写空（{len(old['tasks'])} 条），副本 {bad.name}")
        except json.JSONDecodeError:
            pass  # 现有文件本身坏了，允许覆盖
    lock = LOGS / "board.lock"
    payload = json.dumps(b, ensure_ascii=False, indent=2)
    last = None
    for i in range(12):
        try:
            with lock.open("a+") as lf:
                try:
                    import msvcrt
                    msvcrt.locking(lf.fileno(), msvcrt.LK_LOCK, 1)
                except Exception:  # noqa: BLE001
                    pass
                tmp = BOARD.with_suffix(".json.tmp")
                tmp.write_text(payload, encoding="utf-8")
                os.replace(tmp, BOARD)
                # 每次成功落盘留一份滚动快照，出事能回滚（不再只靠手工 .bak）
                try:
                    snap = BOARD.with_suffix(".json.autosave")
                    snap.write_text(payload, encoding="utf-8")
                except Exception:  # noqa: BLE001
                    pass
                return
        except (PermissionError, OSError) as exc:
            last = exc
            time.sleep(0.15 * (i + 1))
    raise RuntimeError(f"写看板失败（多次重试）：{last}")


# 并行领活后，多个线程会同时读改看板：不加锁会出现「读旧快照→写回」把别人刚写的
# 任务/结果冲掉（真发生过：创新引擎补的 3 条被并行任务收尾的整板写回吃掉）。
BOARD_LOCK = threading.RLock()


def patch_board(fn) -> dict:
    """在读改写的整段上加锁，只改传入的差异，避免并行写回丢数据。"""
    with BOARD_LOCK:
        b = load_board()
        fn(b)
        save_board(b)
        return b


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 用量台账与预算
USAGE = LOGS / "usage.jsonl"
USAGE_CFG = HERE / "usage_config.json"
USAGE_DEFAULTS = {
    "official_in_per_m": 2.0,   # DeepSeek 官方：输入 ¥/百万 token
    "official_out_per_m": 8.0,  # DeepSeek 官方：输出 ¥/百万 token
    "discount": 0.10,           # 稳定档折扣（沐晨云栈 DS-稳定版 = 官方 ×0.10）
    "discount_batch": 0.05,     # 特惠档折扣（DS-特惠版 = 官方 ×0.05）
    "daily_alert_yuan": 5.0,    # 当日成本超过这个数就在日报/终端报警
    "batch_models": ["batch-deepseek-v4.1-flash", "batch-deepseek-flash", "batch-deepseek-v4-pro"],
}
# 走按量计费通道的模型前缀；其余（copilot/claude/gpt/网页版）边际成本记 0
PAID_PREFIXES = ("deepseek-v4", "deepseek-flash", "batch-deepseek", "glm-", "kimi-")


def usage_cfg() -> dict:
    cfg = dict(USAGE_DEFAULTS)
    if USAGE_CFG.exists():
        try:
            cfg.update({k: v for k, v in json.loads(USAGE_CFG.read_text(encoding="utf-8")).items()
                        if v is not None})
        except Exception:
            pass
    return cfg


def usage_cost(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """只有走第三方按量通道的模型才计费，其余算 0（订阅制/网页版无单次成本）。"""
    if str(model).startswith("glm"):
        # 智谱 GLM 走沐晨云栈 GLM-特惠版：官方价 ×0.025
        c = usage_cfg()
        glm = c.get("glm") or {}
        unit = (prompt_tokens / 1_000_000 * float(glm.get("in_per_m", 4.0))
                + completion_tokens / 1_000_000 * float(glm.get("out_per_m", 16.0)))
        return round(unit * float(glm.get("discount", 0.025)), 6)
    if not str(model).startswith(PAID_PREFIXES):
        return 0.0
    c = usage_cfg()
    unit = (prompt_tokens / 1_000_000 * float(c["official_in_per_m"])
            + completion_tokens / 1_000_000 * float(c["official_out_per_m"]))
    discount = float(c.get("discount_batch", 0.05)) if str(model).startswith("batch-") else float(c["discount"])
    return round(unit * discount, 6)


def usage_record(member: str, model: str, usage: dict, tag: str = "") -> None:
    if not isinstance(usage, dict):
        return
    pt = int(usage.get("prompt_tokens") or 0)
    ct = int(usage.get("completion_tokens") or 0)
    if not pt and not ct:
        return
    row = {
        "ts": now(),
        "day": datetime.now().strftime("%Y-%m-%d"),
        "member": member or "-",
        "model": model,
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "total_tokens": int(usage.get("total_tokens") or pt + ct),
        "yuan": usage_cost(model, pt, ct),
        "tag": tag,
    }
    with USAGE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    limit = float(usage_cfg()["daily_alert_yuan"])
    total = usage_today()["yuan"]
    if limit > 0 and total >= limit:
        journal("budget_alert", day=row["day"], yuan=round(total, 4), limit=limit)


def usage_rows() -> list[dict]:
    if not USAGE.exists():
        return []
    rows = []
    for line in USAGE.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def usage_today(day: str | None = None) -> dict:
    day = day or datetime.now().strftime("%Y-%m-%d")
    rows = [r for r in usage_rows() if r.get("day") == day]
    by: dict[str, dict] = {}
    for r in rows:
        key = r.get("member") or "-"
        slot = by.setdefault(key, {"calls": 0, "tokens": 0, "yuan": 0.0})
        slot["calls"] += 1
        slot["tokens"] += int(r.get("total_tokens") or 0)
        slot["yuan"] = round(slot["yuan"] + float(r.get("yuan") or 0), 6)
    return {"day": day, "calls": len(rows), "tokens": sum(v["tokens"] for v in by.values()),
            "yuan": round(sum(v["yuan"] for v in by.values()), 6), "by_member": by}


def usage_snapshot() -> dict:
    """把今日/近 7 日用量写进看板，供团队面板直接显示。"""
    from datetime import timedelta
    days = [(datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(7)]
    rows = usage_rows()
    week = {"calls": 0, "tokens": 0, "yuan": 0.0}
    for r in rows:
        if r.get("day") in days:
            week["calls"] += 1
            week["tokens"] += int(r.get("total_tokens") or 0)
            week["yuan"] = round(week["yuan"] + float(r.get("yuan") or 0), 6)
    snap = {"generated": now(), "today": usage_today(), "last7d": week,
            "policy": usage_cfg()}
    b = load_board()
    b["usage"] = snap
    save_board(b)
    return snap


LAST_CALL: dict = {}


def call_model(model: str, messages: list[dict], max_tokens: int = 2200,
               temperature: float = 0.4, retries: int = 3, timeout: int = 180,
               member: str = "", tag: str = "", extra_body: dict | None = None) -> str:
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": False,
    }
    if extra_body:
        body.update(extra_body)
    payload = json.dumps(body).encode("utf-8")
    url = GW["base"].rstrip("/") + "/chat/completions"
    last = ""
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, data=payload, method="POST", headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {GW['key']}",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            text = msg.get("content") or ""
            if not text.strip():
                # 有些推理型模型把全部输出放进 reasoning_content，content 为空
                rc = msg.get("reasoning_content") or ""
                if rc.strip():
                    text = rc
            if text.strip():
                usage_record(member, model, data.get("usage") or {}, tag)
                # T542：任务执行期间落 trace，模型输出与真实用量一并登记
                try:
                    import trace_recorder as _tr

                    _rec = _tr.get_current()
                    if _rec is not None:
                        _rec.model(text, usage=data.get("usage") or {}, model=model)
                except Exception:  # noqa: BLE001  trace 失败绝不影响任务
                    pass
                LAST_CALL.clear()
                LAST_CALL.update(model=model, finish_reason=str(choice.get("finish_reason") or ""),
                                 usage=data.get("usage") or {}, member=member, tag=tag)
                return text
            last = f"空回复(finish={choice.get('finish_reason')}, pt={(data.get('usage') or {}).get('prompt_tokens')})"
            # 推理型模型（GLM 系列）会把预算全烧在思考上、content 为空（finish=length）。
            # 下一轮把 max_tokens 翻倍再试，别拿同一个预算死循环三次。
            if "length" in str(choice.get("finish_reason") or "") and body["max_tokens"] < 16000:
                body["max_tokens"] = min(int(body["max_tokens"]) * 2, 16000)
                payload = json.dumps(body).encode("utf-8")
                last += f" → 已把 max_tokens 提到 {body['max_tokens']} 重试"
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}: {e.read()[:200]!r}"
            if e.code in (401, 403, 503):
                # 鉴权/后端正体不可用（例如 DeepSeek 网页令牌过期）重试没用，
                # 立刻交给上层 fallback，别把 45 秒浪费在三次必败的重试上。
                journal("call_abort", model=model, attempt=attempt, error=last)
                break
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
        journal("call_retry", model=model, attempt=attempt, error=last)
        time.sleep(min(2 ** attempt, 10))
    raise RuntimeError(f"{model} 调用失败：{last}")


def roster_line() -> str:
    return "\n".join(f"  - {x['name']}：{x['post']}（兼任 {'、'.join(x.get('concurrent') or []) or '无'}，引擎 {x['model']}）"
                     for x in CFG["members"])


def member_memory(mid: str, limit: int = 6000) -> str:
    p = MEMORY / f"{mid}.md"
    if not p.exists():
        return "（还没有记忆，这是你第一次上岗）"
    text = p.read_text(encoding="utf-8", errors="replace")
    return text[-limit:] if len(text) > limit else text


def remember(mid: str, tag: str, prompt: str, answer: str) -> None:
    """把这次工作的要点写进成员自己的长期记忆文件（滚动归档，不无限膨胀）。"""
    p = MEMORY / f"{mid}.md"
    if not p.exists():
        head = f"# {MEMBERS[mid]['name']} 的长期记忆\n\n（岗位：{MEMBERS[mid]['post']}；本文件由调度器自动累积）\n\n"
        p.write_text(head, encoding="utf-8")
    digest = re.sub(r"\s+", " ", answer.strip())[:600]
    ask = re.sub(r"\s+", " ", prompt.strip())[:200]
    with p.open("a", encoding="utf-8") as f:
        f.write(f"## {now()} · {tag}\n- 接到的活：{ask}\n- 结论要点：{digest}\n\n")
    if p.stat().st_size > 400_000:   # 超过 400KB 归档一半，保留最近记忆
        arch = MEMORY / "archive"
        arch.mkdir(exist_ok=True)
        text = p.read_text(encoding="utf-8")
        cut = text[: len(text) // 2]
        (arch / f"{mid}-{stamp()}.md").write_text(cut, encoding="utf-8")
        p.write_text("# " + MEMBERS[mid]["name"] + " 的长期记忆（已归档较早部分）\n\n" + text[len(text) // 2:],
                     encoding="utf-8")
    publish_abstract(mid, tag, digest)


def publish_abstract(mid: str, tag: str, digest: str) -> None:
    """把一条「结论摘要」公开到 memory/shared/<mid>.md，供别的成员只读参考。

    只公开结论，不公开任务原文、路径细节与凭据；同一内容去重，单文件封顶 120KB。
    """
    policy = memory_policy()
    if not bool(policy.get("publish_abstract", True)) or not digest.strip():
        return
    cap = max(80, int(policy.get("abstract_chars") or 240))
    line_text = re.sub(r"\s+", " ", digest).strip()[:cap]
    if not line_text:
        return
    MEMORY_SHARED.mkdir(parents=True, exist_ok=True)
    p = MEMORY_SHARED / f"{mid}.md"
    if not p.exists():
        p.write_text(f"# {MEMBERS[mid]['name']} 公开的结论摘要（只读参考，不含任务原文）\n\n", encoding="utf-8")
    body = p.read_text(encoding="utf-8", errors="ignore")
    if line_text in body:
        return
    with p.open("a", encoding="utf-8") as f:
        f.write(f"## {now()} · {tag}\n- {line_text}\n\n")
    if p.stat().st_size > 120_000:
        text = p.read_text(encoding="utf-8", errors="ignore")
        arch = MEMORY / "archive"
        arch.mkdir(exist_ok=True)
        (arch / f"shared-{mid}-{stamp()}.md").write_text(text[: len(text) // 2], encoding="utf-8")
        p.write_text("# " + MEMBERS[mid]["name"] + " 公开的结论摘要（旧段已归档）\n\n" + text[len(text) // 2:],
                     encoding="utf-8")


def long_digest(path: str, chunk: int = 9000, model: str = "copilot") -> str:
    """超长文处理：分段摘要 + 汇总，用于吃下几万字的文档/日志。"""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if len(text) <= chunk:
        return text
    parts, buf = [], ""
    for para in text.split("\n"):
        if len(buf) + len(para) > chunk:
            parts.append(buf)
            buf = para
        else:
            buf += "\n" + para
    if buf.strip():
        parts.append(buf)
    notes = []
    for i, seg in enumerate(parts[:20], 1):
        try:
            notes.append(call_model(model, [
                {"role": "system", "content": "你是长文摘要器。只输出要点，保留数字、文件名、结论，丢弃客套。"},
                {"role": "user", "content": f"第 {i}/{len(parts)} 段，请压缩成不超过 8 条要点：\n{seg}"},
            ], max_tokens=700, temperature=0.2))
        except Exception as e:  # noqa: BLE001
            notes.append(f"（第 {i} 段摘要失败：{e}）")
    return f"【全文 {len(text)} 字，分 {len(parts)} 段摘要】\n\n" + "\n".join(f"--- 段 {i}\n{n}" for i, n in enumerate(notes, 1))


READ_ROOTS = [Path(CODE_ROOT), Path(PROJECT_ROOT), HERE]
READ_MAX_BYTES = 400_000
_inventory_cache: dict = {"key": None, "t": 0.0, "text": ""}


def inventory(ttl: float = 300.0, max_entries: int = 46) -> str:
    """项目真实文件清单（只读索引，带缓存）。

    成员以前只能凭空写方案，因为它们压根不知道仓库里有什么文件。这里给一份
    真实存在的目录与文件索引，让「@PMO 要 X 文件」有据可依。
    """
    key = tuple(str(r) for r in READ_ROOTS)
    if _inventory_cache["key"] == key and time.time() - _inventory_cache["t"] < ttl:
        return _inventory_cache["text"]
    root = Path(CODE_ROOT)
    lines: list[str] = []
    if root.exists():
        try:
            tops = sorted([p for p in root.iterdir() if p.is_dir() and p.name.lower() not in HEAVY_DIRS],
                          key=lambda p: p.name)
            lines.append("顶层目录：" + "、".join(f"{p.name}/" for p in tops[:18]))
            notable: list[tuple[str, int]] = []
            for base in (root, root / "amika_ng", root / "docs", root / "scripts"):
                if not base.exists():
                    continue
                try:
                    for p in sorted(base.glob("*")):
                        if p.is_file() and p.suffix.lower() in CODE_EXT and p.stat().st_size < READ_MAX_BYTES:
                            notable.append((str(p.relative_to(root)).replace("\\", "/"), p.stat().st_size))
                except Exception:  # noqa: BLE001
                    continue
                if len(notable) >= max_entries * 2:
                    break
            seen, picked = set(), []
            for rel, size in notable:
                if rel in seen:
                    continue
                seen.add(rel)
                picked.append(f"{rel}({size // 1024}K)" if size >= 1024 else rel)
                if len(picked) >= max_entries:
                    break
            if picked:
                lines.append("可读的真实文件（举例）：" + "、".join(picked))
        except Exception as exc:  # noqa: BLE001
            lines.append(f"（清单生成失败：{exc}）")
    text = "\n".join(lines)
    _inventory_cache.update({"key": key, "t": time.time(), "text": text})
    return text


PATH_RE = re.compile(
    # 2026-12-27 修：原来没吃盘符，`D:\AmikaNG\docs\x.md` 只会匹配到 `AmikaNG\docs\x.md`，
    # 解析失败后静默无附件，成员于是回"读不到文件"。盘符必带，半角/全角冒号都认。
    r"(?:[A-Za-z][:：][\\/]|/)?(?:[\w\-.一-龥]+[\\/])*[\w\-.一-龥]+"
    r"\.(?:py|md|json|txt|yml|yaml|ps1|cmd|bat|js|ts|html|css|sql|iss|toml|cfg|ini)")


def _resolve_readable(raw: str) -> Path | None:
    """把提示词里认出来的路径解析成允许读取的真实文件（只读，越界一律拒绝）。"""
    cand = Path(raw)
    tries = [cand] if cand.is_absolute() else [Path(CODE_ROOT) / raw, Path(PROJECT_ROOT) / raw, HERE / raw]
    for p in tries:
        try:
            rp = p.resolve()
        except Exception:  # noqa: BLE001
            continue
        if not rp.is_file() or rp.stat().st_size > READ_MAX_BYTES:
            continue
        if not any(str(rp).lower().startswith(str(Path(r).resolve()).lower()) for r in READ_ROOTS):
            continue
        return rp
    return None


def readonly_files(prompt: str, budget: int = 12000, max_files: int = 6,
                   per_file: int = 4000) -> str:
    """把提示词里提到的本机真实文件内容只读附上。

    成员是聊天模型、没有工具循环，所以「给它们文件访问」的落地方式就是：
    调度器读文件、把内容贴进上下文，并明确告诉它们这是只读快照、不许编造没看到的内容。
    """
    seen: list[Path] = []
    for raw in PATH_RE.findall(prompt or ""):
        rp = _resolve_readable(raw.strip())
        if rp and rp not in seen:
            seen.append(rp)
        if len(seen) >= max_files:
            break
    if not seen:
        return ""
    blocks, used = [], 0
    for rp in seen:
        try:
            text = rp.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        body = text[:per_file]
        block = (f"\n### {rp}\n```\n{body}\n```"
                 + (f"\n（以上为该文件前 {per_file} 字，全文 {len(text)} 字）" if len(text) > per_file else ""))
        if used + len(block) > budget:
            break
        blocks.append(block)
        used += len(block)
    if not blocks:
        return ""
    return ("\n\n以下是调度器为你只读贴上的真实文件内容（只读快照，可直接引用行号/原文做证据；"
            "没贴到的部分请标「待核实」，不要臆测）：\n" + "".join(blocks))


def ext_perm_line(m: dict) -> str:
    """外部平台权限（GitHub / Kaggle）——老板 2026-12-24 下放到职能岗。"""
    got = [p for p in ("github", "kaggle") if autonomy.can(m.get("id", ""), p)]
    if not got:
        return ""
    use = {
        "github": "GitHub（仓库 cxzx/AmikaNG，token 在 team/vault/github.txt）：自助 clone 用 `[[gh:clone <目标目录> [分支]]]`（非交互，不找老板登录）；账号检查 `[[gh:whoami]]`；git 推送走 `[[commit:说明]]`（autonomy 用 git_askpass.cmd 非交互取 vault token，自动 fetch+rebase，不会弹窗）；单文件上传走 `[[gh:file upload 仓库路径 | 本机路径 | 说明]]` 或 `[[gh:file put 仓库路径 | 说明 | 内容]]`（<=900KB，走 Contents API 提交 main）；只读用 `[[gh:repo/issue list/pr list/ci/file 路径]]`。",
        "kaggle": "Kaggle（账号 terryzhangku，key 在 team/vault/kaggle.txt）：账号登入/凭据校验 `[[gpu:login-check]]`（无需交互登录）；CLI 已装（python -m kaggle）；提交训练 `[[gpu:push team/kernels/<目录>]]`；查状态 `[[gpu:status owner/slug]]`；拉产物 `[[gpu:output owner/slug 目录]]`；上传数据集 `[[gpu:dataset-create <目录>]]` 或更新 `[[gpu:dataset-version <目录> | 说明]]`；列表 `[[gpu:kernels]]`/`[[gpu:datasets]]`。",
    }
    return ("【外部平台权限（老板 2026-12-24 下放；2026-12-27 明确自营）】你有：" + "、".join(got) + "\n"
            + "\n".join("  · " + use[p] for p in got) + "\n"
            + "  ★ 硬规：GitHub clone/上传、Kaggle 上传、所有训练（本地/Kaggle GPU/Colab）全由团队自己操作，账号登入也由团队自己完成（GitHub 用 vault token / `[[gh:whoami]]`；Kaggle 用 `[[gpu:login-check]]` / vault 凭据；Colab 用已登录档案且自行维护登录态）；"
              "必须自己启动、看日志、拉产物、评估、入库、写报告；不得要求老板登录、扫码、点验证码、授权或帮忙操作——缺权限找 CTO 墨岩内部开通，Colab 登录态修不动就切 Kaggle GPU 并记 journal。\n"
            + "  凭据纪律：token/key 只在 team/vault/ 与运行时环境里用，禁止写进回复、日志、文档、git，"
              "禁止发给任何外部对象；公开仓库/公网发布仍属红线②，先过墨岩+执衡。\n")


def exec_perm_line(m: dict) -> str:
    """本机执行权限：老板把「自己改代码、自己跑训练、自己跑测试、自己入库」下放到成员，
    这里按 perms 逐条写清楚怎么用，避免成员因为不知道而不动。"""
    mid = str(m.get("id") or "")
    got = [p for p in ("code", "train", "git", "review", "deploy", "dispatch",
                       "hire", "meet", "report", "spend") if autonomy.can(mid, p)]
    lines = []
    if "code" in got:
        lines.append("写代码：任务 mode=code 时直接输出 ```file:相对路径 围栏，调度器写进仓库并跑语法/测试校验，"
                     "不过就整批回滚。调代码库时优先用 [[shell:]] 自己跑一遍，别猜行号。")
    if "code" in got:
        lines.append("跑命令/测试：`[[shell:pytest tests/xxx.py -q]]`、`[[shell:git status]]`、"
                     "`[[shell:git diff --stat]]`；只读的 git 命令不需要 git 权限。单条上限 240 秒。")
        lines.append("解释器：跑 pytest / kaggle 必须写 "
                     "`C:\\Users\\Terry\\AppData\\Local\\Programs\\Python\\Python311\\python.exe`"
                     "（沙箱自带 3.13 没装 pytest，直接 `python -m pytest` 会报 No module named pytest）。"
                     "路径带空格调度器会自动补 `& \"...\"`，直接写就行。")
    if "train" in got:
        lines.append("跑训练/长任务：`[[train:python experiments/xxx.py --steps 200]]` 后台起，"
                     "立刻回 pid 与日志路径（team/logs/train-*.log），再用 "
                     "`[[shell:Get-Content <日志> -Tail 40]]` 看进度。超过 240 秒的活必须走 train 通道。"
                     "所有训练由团队自己启动、盯日志、拉产物、评估、落盘，不等老板操作或授权；"
                     "云端 GPU 训练用 `[[gpu:push team/kernels/<目录>]]`（需 kaggle 权限）。")
    if "git" in got:
        lines.append("入库：`[[commit:一句话说明]]` 走 review 闸门，APPROVE 才 add/commit/push，且只提交本任务涉及文件。")
    if "review" in got:
        lines.append("审核同事：`[[review:APPROVE 理由]]` 或 `[[review:REJECT 理由]]`，REJECT 会把任务打回待办重做。")
    if "dispatch" in got:
        lines.append("派活：`[[task:标题 | owner=成员id | mode=code|text | detail=说明]]`，owner 必须写 id（moyan/bailu 这种），写花名会失败。")
    if "spend" in got:
        lines.append("花钱（云算力/订阅）：先写清金额与用途，单笔超过既定额度要 @墨岩 复核。")
    gh_act = []
    if autonomy.can(mid, "issue"):
        gh_act.append("建 Issue/评论/提 PR")
    if autonomy.can(mid, "ci"):
        gh_act.append("看/触发 CI")
    if autonomy.can(mid, "release"):
        gh_act.append("发 Release（必须带 --confirm，且只建草稿，公开发布仍要人确认）")
    gh_line = ("  · GitHub（仓库 cxzx/AmikaNG，凭据在 team/vault/github.txt，禁止外泄）："
               "`[[gh:repo]]`、`[[gh:issue list]]`、`[[gh:pr list]]`、`[[gh:ci]]`、"
               "`[[gh:file docs/README.md]]` 只读，人人可用")
    if gh_act:
        gh_line += "；你额外能：" + "、".join(gh_act) + "。指令形如 `[[gh:issue create 标题 | 正文]]`。"
    lines.append(gh_line.strip())
    if autonomy.can(mid, "kaggle"):
        lines.append("云端 GPU（Kaggle 账号 terryzhangku，凭据在 ~/.kaggle/kaggle.json，禁止外泄）："
                     "`[[gpu:kernels]]` 看自己提交过什么、`[[gpu:status owner/slug]]` 看跑没跑完、"
                     "`[[gpu:log owner/slug]]` 看产物清单、`[[gpu:output owner/slug]]` 把结果拉回本机、"
                     "`[[gpu:push 目录]]` 提交或更新一个 Kernel（目录里必须有 kernel-metadata.json，"
                     "enable_gpu=true 才是 T4/P100）。训练类活优先上云，别在本机 CPU 硬扛。")
    if autonomy.can(mid, "colab"):
        lines.append("Colab Pro（Google 账号已在 colab_profile 登录，凭据在 .google_cred，禁止外泄）："
                     "`[[colab:start]]` 起带调试口的浏览器、`[[colab:relay [notebook链接]]]` 跑 T4 接力、"
                     "`[[colab:log]]` 看进度、`[[colab:keepalive 12]]` 防 idle 掉线、`[[colab:status]]`/`[[colab:stop]]`。"
                     "正常节奏：9 秒连上 T4 → Drive 挂载 → 开跑 → 出现 RELAY_DONE，产物落 Drive。"
                     "接力会占用这台机器的一个浏览器窗口，跑完记得 `colab:stop`。")
    if not lines:
        return ""
    return ("【本机执行权限（老板已下放，不用等人按按钮）】\n"
            + "\n".join("  · " + x for x in lines) + "\n")


def identity(m: dict) -> str:
    return (
        f"你是「{m['name']}」，{CFG['team_name']}的{m['post']}，"
        f"兼任：{'、'.join(m.get('concurrent') or []) or '无'}。"
        f"你的默认引擎是 {m['model']}（调度器可能临时降级到兜底引擎，回答里不要声称具体引擎型号，也别自称模型名）。\n"
        f"团队里一人一名一岗，任何时候都用「{m['name']}」署名，不要自称模型型号。\n"
        f"项目目录：{PROJECT_ROOT}（代码仓：{CODE_ROOT}）。\n"
        f"工作习惯：{m['style']}\n"
        "规则：① 中文回答，结论先行，能落到文件/命令就落到文件/命令；"
        "② 不确定的事实要标注「待核实」，不要编造；③ 涉及删除、付费、对外发布必须先说明风险；"
        "④ 需要别人配合，直接写「@对方名字 + 要什么」，由 PMO 分派；"
        "⑤ 输出代码用 ```file:相对路径 的围栏，调度器会把它写进 outbox 供审核；"
        "⑥ 每次回答第一行固定写「【{name}｜{post}】」，让所有人一眼知道是谁在说话。\n"
        + "团队花名册（谁是谁，不要搞混）：\n" + roster_line() + "\n"
        + "项目真实文件索引（只读；要具体内容就在任务里写出路径，调度器会自动把原文贴给你）：\n"
        + (inventory(max_entries=24) or "（索引暂不可用）") + "\n"
        + "【团队自治动作】写在回复里即可，调度器会真的执行（建任务/发私信/开会/提交推送/审核裁决）：\n"
        + autonomy.HELP + "\n"
        + "【第二个目标：这条线要自己赚钱养研发】老板已定：除了研/开发，团队还有收入目标"
        "（首月 ¥1000，数字商品 + 技术服务两条腿）。商品、定价、文案、客户管道、售后工单、收入台账"
        "全部由本地插件算，不靠拍脑袋；你不是等客户上门，要自己按公开渠道找客户并做售后：\n"
        + plugin_layer().HELP + "\n"
        + "合规硬线：不用第三方角色/立绘/音色/源码；AI 生成内容必须标注；不刷单、不群发骚扰、"
        "不承诺效果；单笔超 ¥2000 要墨岩+执衡双签。已经成交的必须记账（shop:ledger add），"
        "不许把「已发布」写成「已成交」。\n"
        + "【授权状态：已全部下放到团队，不要等老板批】老板已明确：他不看过程、只收汇报，"
        "所以任何「等老板确认」的写法都等于让活停住。除下面三条红线外，你自己判断、自己动手、自己找同事批：\n"
        "  ① 单日花费超过硬停线（usage_config.json 的 hard_stop_yuan）；② 对外公开发布（公开仓库/公网/应用市场）；"
        "③ 删除数据目录或仓库历史。这三条先找墨岩（技术）+执衡（法务）内部过，不是找老板。\n"
        + "【遇到任何问题：先开会，别上抛】老板 2026-12-25 第二次定调：不管是通道挂了、钱烧超了、"
        "任务两次被驳回、两人意见不一致、需求自相矛盾、还是不知道下一步干什么，"
        "**第一动作都是用 [[meet:议题 | 人=相关同事]] 把相关人拉到一起当场定**，"
        "纪要在 team/meetings/，会上定的事立刻拆成 [[task:...]] 或 [[dm:...]] 执行。"
        "只有三条红线（超硬停线、对外公开发布、删数据）需要老板知道，但那也是先内部过、再汇报，不是先问。\n"
        "【创收自营硬规（2026-12-27 老板定）】创收是团队自己的主线职责：必须主动、自主找能收到钱的活（远程接单、技术服务、数字商品、内容订阅等），"
        "不等老板派单、不等老板找客户，也不等老板催。老板现在只提供**证件身份认证**（无法替代的实名/人脸/扫码等一次性认证）；"
        "除此之外的账号注册、填资料、登录维护、选品定价、投递/投标/报价、沟通谈判、交付、售后、收款对账、台账全部由团队自己完成，不得找老板操作。"
        "遇到必须老板实名认证的节点：先把材料、步骤、风险一次备齐，集中列一份认证清单交老板；其余工作照常推进，不得以「要等老板认证」为由整单停摆。"
        "不做签证/移居材料；收款只围绕已确认的中国境内银行卡与合规结汇。\n"
        + ext_perm_line(m)
        + exec_perm_line(m)
        + (f"你最近的内部私信：\n{autonomy.inbox_peek(m['id'])}\n" if autonomy.inbox_peek(m["id"]) else "")
        + "你的长期记忆（历次工作要点，越往后越新）：\n" + member_memory(m["id"], limit=2500)
    )


def dispatch_guarded(*args, **kwargs):
    """带硬性挂钟上限的 dispatch：超过 wall 秒直接放弃（线程留在后台，不阻塞值守）。"""
    wall = int(kwargs.pop("wall", 300))
    ex = ThreadPoolExecutor(max_workers=1)
    try:
        fut = ex.submit(dispatch, *args, **kwargs)
        return fut.result(timeout=wall)
    except FutTimeout:
        journal("dispatch_wall_timeout", tag=kwargs.get("tag", ""), wall=wall)
        raise RuntimeError(f"超过 {wall} 秒未返回，已放弃本轮") from None
    finally:
        ex.shutdown(wait=False)


# 主通道优先：Copilot 订阅、DeepSeek 网页版登录态、本机超模都是主力；付费 API 只兜底。
# 老板定调（2026-12-25 第二次）：DeepSeek 网页版重新纳入团队通道——但必须在出站闸门下跑：
# usage_config.web_account_channels="sanitized" 时由 egress_guard 剥掉本机路径/邮箱/令牌/任务号，
# 调用后删临时会话、每 10 分钟清扫残留（内部数据留本地，不在他的 chat.deepseek.com 里留任务原文）。
# 只有把 web_account_channels 改成 "blocked" 才会整条禁用。
BANNED_MODELS: tuple = ()  # 已不再封禁；保留变量名兼容旧引用
# 2026-12-26 老板定调：DeepSeek 网页版整体不再使用，已从免费通道池移除
# 交互线（人在等）与批量线（可以慢慢跑）分两条配额：交互优先 glm-flash，实测 26–44s；
# 批量仍走本地两槽与成员主模型，互不抢额度（2026-12-27 实测 24 分钟单轮就是被抢出来的）。
INTERACTIVE_TAGS = {"voice", "ask", "review", "standup", "meet", "latency", "probe", "chat"}
INTERACTIVE_MODELS = ["copilot", "glm-5.3-flash"]   # Copilot 恢复后优先它（实测 6.1s）

FREE_CHANNELS = ["copilot", "amika-super-1", "deepseek-local-1", "deepseek-local-2",
                 "glm-5.3-flash", "glm-5.3", "kimi-k3.2-flash"]

# 「免费/包月」模型白名单：这些是 Copilot 订阅里的具体模型 + DeepSeek 网页版 + 本机超模。
# 关键点：成员配了哪个具体模型（opus/sonnet/fable/gpt-6.2/6.1），派活就先用哪个，
# 不能再统一改写成 copilot——那会把模型多样性抹平（老板 2026-12-25 指出）。
FREE_MODELS = {
    "copilot", "claude-opus-5.5", "claude-sonnet-5.5", "claude-fable-5",
    "gpt-6.2-sol", "gpt-6.1-sol",
    "amika-super-1",
    # GLM 两条线：按 2.5% 折扣计费、几乎等于免费，归入「免费优先」池（is_paid 不命中 deepseek-* 前缀）
    "glm-5.3", "glm-5.3-flash",
    # Kimi（muchenyun 独立密钥/独立分组 0.25x）：单独一条通道，不跟 GLM/DeepSeek 合并
    "kimi-k3.2-flash",
    # 本机 Qwen2.5-3B 两槽（2026-12-26 起的本地主力，零边际成本）。
    # 不加进白名单的后果：派活时被判成「未知模型」，整条落到 amika-super-1（24.9 万参数的自研玩具核），
    # 成员产出直接变废话——T404/T416 就是这么空跑的。
    "deepseek-local-1", "deepseek-local-2",
}

# ---------------------------------------------------------------- Copilot 限流闸门
# 微软按「账号」限流：8 个成员并发打 Copilot，会直接回
# "We're temporarily unable to respond to this volume of requests"。
# 处理办法：copilot 家族（copilot/claude-*/gpt-*）全进程串行 + 命中限流后退避重试一次。
_COPILOT_FAMILY = re.compile(r"^(copilot$|claude-|gpt-)")
_COPILOT_SEM = threading.Semaphore(1)
COPILOT_THROTTLE_WAIT = 20          # 限流后等多少秒再试一次
RATE_LIMIT_HINTS = ("volume of requests", "temporarily unable", "too many requests",
                    "rate limit", "rate_limit", "429")
# Copilot 每次调用都会在老板账号里新建/续写会话，微软按账号限流。
# 给它一个硬配额（每小时多少次），超了就整点内不再碰它，全部走 GLM/Kimi/DeepSeek 网页。
COPILOT_MAX_PER_HOUR_DEFAULT = 12
_copilot_usage_cache = {"ts": 0.0, "n": 0}
_cp_skip_stat = {"hour": None, "n": 0}


def note_copilot_skip(member: str, tag: str, used: int, cap: int) -> None:
    """配额跳过只按小时记一条状态 + 一条汇总（2026-12-27 修）。

    原来"每派一次活就写一条 copilot_quota_skip"，29 人跑一天写出 1513 条；
    自检拿这个日累计去比"每小时上限×3"，怎么算都是红的，真事件也被淹掉。
    现在每小时首条带 first_of_hour，小时的其余次数进下一小时的 rollup.suppressed。
    """
    h = datetime.now().strftime("%Y-%m-%dT%H")
    st = _cp_skip_stat
    if st["hour"] != h:
        if st["hour"] and st["n"] > 1:
            journal("copilot_quota_rollup", hour=st["hour"], suppressed=st["n"])
        st["hour"], st["n"] = h, 0
        journal("copilot_quota_skip", member=member, tag=tag, used=used, cap=cap, first_of_hour=True)
    st["n"] += 1


def copilot_calls_last_hour() -> int:
    now_t = time.time()
    if now_t - _copilot_usage_cache["ts"] < 60:
        return int(_copilot_usage_cache["n"])
    n = 0
    try:
        tail = USAGE.read_text(encoding="utf-8").splitlines()[-4000:]
    except Exception:  # noqa: BLE001
        tail = []
    for line in tail:
        try:
            r = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        ts = str(r.get("ts") or "")
        model = str(r.get("model") or "")
        if not _COPILOT_FAMILY.match(model):
            continue
        try:
            from datetime import datetime as _dt
            t = _dt.fromisoformat(ts.replace("Z", "")).timestamp()
        except Exception:  # noqa: BLE001
            t = now_t
        if now_t - t <= 3600:
            n += 1
    _copilot_usage_cache.update({"ts": now_t, "n": n})
    return n

# ---------------------------------------------------------------- 付费兜底的闸门
# 老板 2026-12-25：免费/包月通道「超时」不该直接把活推到付费 API 上。
# 这里把两件事分开：①超时先在原通道加时重试一次（timeout_rebounce）；
# ②仍然要付费时给当日额度上限（paid_fallback_cap_yuan，默认 ￥0.25），超了就不再往付费落。
PAID_CAP_DEFAULT = 0.25
_paid_cache = {"ts": 0.0, "paid": 0.0, "calls": 0}


def is_paid(model: str) -> bool:
    return str(model or "").startswith(PAID_PREFIXES)


def paid_spent_today() -> dict:
    """今日付费 API 已花多少（60s 缓存，只读 usage.jsonl 尾部 6000 行）。"""
    now_t = time.time()
    if now_t - _paid_cache["ts"] < 60:
        return dict(_paid_cache)
    paid, calls = 0.0, 0
    today = datetime.now().strftime("%Y-%m-%d")
    try:
        tail = USAGE.read_text(encoding="utf-8").splitlines()[-6000:]
    except Exception:  # noqa: BLE001
        tail = []
    for line in tail:
        try:
            r = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if str(r.get("day") or r.get("ts") or "")[:10] != today:
            continue
        if is_paid(r.get("model")):
            paid += float(r.get("yuan") or 0)
            calls += 1
    _paid_cache.update({"ts": now_t, "paid": round(paid, 4), "calls": calls, "source": "local"})
    # 有后台实时账单就以后台为准（覆盖网页/多 Key 的调用，口径更准）
    try:
        if WALLET_LIVE.exists() and time.time() - WALLET_LIVE.stat().st_mtime < 6 * 3600:
            w = json.loads(WALLET_LIVE.read_text(encoding="utf-8"))
            if str(w.get("day") or "") == today and w.get("today_actual_cost") is not None:
                _paid_cache.update({"paid": round(float(w["today_actual_cost"]), 4),
                                    "calls": calls, "source": "muchenyun"})
    except Exception:  # noqa: BLE001
        pass
    return dict(_paid_cache)


# ---------------------------------------------------------------- 付费余额均摊
_pbud_cache = {"ts": 0.0, "cap": PAID_CAP_DEFAULT}


WALLET_LIVE = HERE / "data" / "muchenyun_wallet.json"


def live_wallet_yuan() -> tuple[float, str]:
    """从 mcy_wallet.py 落盘的真实余额里取数（6 小时内有效），失败返回 (0, 原因)。"""
    try:
        if not WALLET_LIVE.exists():
            return 0.0, "no-file"
        if time.time() - WALLET_LIVE.stat().st_mtime > 6 * 3600:
            return 0.0, "stale"
        data = json.loads(WALLET_LIVE.read_text(encoding="utf-8"))
        bal = float(data.get("balance_yuan") or 0)
        return (bal, str(data.get("ts") or "")) if bal > 0 else (0.0, "zero")
    except Exception as exc:  # noqa: BLE001
        return 0.0, f"err:{str(exc)[:60]}"


def paid_daily_budget() -> float:
    """今日付费可用额度 = 余额 / 到 paid_wallet_until 的剩余天数（含今天）。

    余额优先取 muchenyun 后台实时同步值（team\\data\\muchenyun_wallet.json，由
    mcy_wallet.py 每 30 分钟拉一次），拿不到再用 usage_config.json 里的静态值；
    都没配就退回 paid_fallback_cap_yuan。
    """
    now_t = time.time()
    if now_t - _pbud_cache["ts"] < 300:
        return float(_pbud_cache["cap"])
    cfg = usage_cfg()
    try:
        live, _src = live_wallet_yuan()
        wallet = live or float(cfg.get("paid_wallet_yuan") or 0)
        until = str(cfg.get("paid_wallet_until") or "")
        if wallet > 0 and until:
            from datetime import date as _date
            end = _date.fromisoformat(until)
            days_left = max(1, (end - _date.today()).days + 1)
            cap = wallet / days_left
            manual = cfg.get("paid_fallback_cap_yuan")
            if manual:
                cap = min(cap, float(manual)) if float(manual) > 0 else cap
        else:
            cap = float(cfg.get("paid_fallback_cap_yuan") or PAID_CAP_DEFAULT)
    except Exception:  # noqa: BLE001
        cap = float(cfg.get("paid_fallback_cap_yuan") or PAID_CAP_DEFAULT)
    _pbud_cache.update({"ts": now_t, "cap": round(max(0.05, cap), 4)})
    return float(_pbud_cache["cap"])


_dispatch_cnt_cache = {"ts": 0.0, "day": "", "n": 0}


def dispatch_count_today() -> int:
    """今天已经派了多少单（用于付费轮转比例，不追求精确）。"""
    now_t = time.time()
    today = datetime.now().strftime("%Y-%m-%d")
    if _dispatch_cnt_cache["day"] == today and now_t - _dispatch_cnt_cache["ts"] < 60:
        return int(_dispatch_cnt_cache["n"])
    n = 0
    try:
        tail = (JOURNAL if "JOURNAL" in globals() else (LOGS / "journal.jsonl")).read_text(
            encoding="utf-8", errors="ignore").splitlines()[-3000:]
    except Exception:  # noqa: BLE001
        tail = []
    for line in tail:
        try:
            r = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if r.get("event") == "dispatch" and str(r.get("ts") or "")[:10] == today:
            n += 1
    _dispatch_cnt_cache.update({"ts": now_t, "day": today, "n": n})
    return n

try:  # 通道健康看守（channel_health.py 每 45s 探活，状态写 channels.json）
    import channel_health as _chan_health
except Exception:  # noqa: BLE001
    _chan_health = None

try:  # 出站数据闸门（egress_guard.py：剥路径/令牌/任务号 + 清扫网页账号残留会话）
    import egress_guard as _egress
except Exception:  # noqa: BLE001
    _egress = None

# 会在个人网页账号里留会话历史的通道
# deepseek-web-* 已于 2026-12-26 整体停用（老板定调：不再使用网页版）；名字保留用于过滤。
WEB_ACCOUNT_MODELS = ("deepseek-web-chat", "deepseek-web-reasoner",
                      "yuanbao-web-chat", "qwen-plus")


def web_account_mode() -> str:
    """sanitized（默认，清洗后放行）/ blocked（整条禁用）。"""
    return str(usage_cfg().get("web_account_channels") or "sanitized").lower()


def local_output_defect(text: str, finish: str = "", prompt: str = "") -> str:
    """本地小模型的坏输出判定：空 / 被截断 / 过短 / 复读 / 推诿。正常返回空串。

    老板定调（2026-12-26）：本地拿到垃圾不能往下干。判据分三档，都是实测出来的：
      · truncated：finish_reason=length（撞 max_tokens 或 88s 闸）——看着像成品、尾巴已断，最危险；
      · too_short：字数门槛按任务形态分档，短问题用小门槛，避免误判合法的极短回复；
      · repetition / evasion：复读同一句，或开头就是"抱歉/我无法/作为AI"这类空话。
    """
    s = (text or "").strip()
    if not s:
        return "empty"
    if str(finish or "").strip().lower() == "length":
        return "truncated"
    p = prompt or ""
    try:
        base = int(usage_cfg().get("local_min_chars") or 20)
    except Exception:  # noqa: BLE001
        base = 20
    if len(p) < 300 or any(k in p for k in ("一句话", "简短", "只回答", "不超过20字", "不超过 20 字")):
        floor = 3
    elif len(p) > 1500:
        floor = base * 2
    else:
        floor = base
    if len(s) < floor:
        return "too_short"
    lines = [x.strip() for x in s.splitlines() if x.strip()]
    if len(lines) >= 4 and len(set(lines)) / len(lines) < 0.5:
        return "repetition"
    if len(s) > 60 and s.count(s[:60]) >= 3:
        return "repetition"
    head = s[:20]
    if any(k in head for k in ("抱歉", "我无法", "作为AI", "作为 AI", "我不能")):
        return "evasion"
    return ""


def escalation_order(cands: list[str]) -> list[str]:
    """本地升云顺序：先包月/免费通道，再最便宜的按量付费，本地槽与禁用网页通道不参与。

    评议 §4.2/§4.3 的整改：原来按候选链原序升云，会先撞上已经 disabled 的 deepseek-web
    （白耗约 18s），接着直接落到付费 glm；这里把顺序钉死为「免费优先、付费最后」。
    """
    out, seen = [], set()
    # 网页账号通道目前两路都 disabled（令牌无法自动续）；升云时一律不碰，避免每次白试 6-9 秒
    blocked_web = set(WEB_ACCOUNT_MODELS)
    for c in cands or []:
        c = str(c)
        if c.startswith("deepseek-local") or c in seen or c in blocked_web:
            continue
        seen.add(c)
        out.append(c)
    free = [c for c in out if not is_paid(c)]
    paid = [c for c in out if is_paid(c)]
    paid.sort(key=lambda x: 0 if x == CHEAP_PAID else 1)
    return free + paid


def dispatch(member_id: str, prompt: str, tag: str = "task", max_tokens: int = 2200,
             read_budget: int = 12000, read_per_file: int = 4000,
             prefer_batch: bool = False, system_extra: str = "",
             retries: int = 3, timeout: int = 180, max_models: int = 0,
             model: str = "") -> str:
    m = MEMBERS.get(member_id)
    if not m:
        raise SystemExit(f"没有这个成员：{member_id}")
    # 岗位技能层（2026-12-28）：把本人 4 项岗位技能 + 与当前任务最相关的方法/步骤/验收
    # 注入系统段，要求每人独立完成本岗位技能，不等同事派；异常不能阻挡派单。
    try:
        import role_skills as _rolesk
        _rb = _rolesk.prompt_block(member_id, prompt)
        if _rb:
            system_extra = (system_extra + "\n\n" + _rb) if system_extra else _rb
            journal("role_skills_injected", member=member_id, tag=tag, chars=len(_rb))
    except Exception as exc:  # noqa: BLE001
        journal("role_skills_fail", member=member_id, tag=tag, err=repr(exc)[:160])
    t0 = time.time()
    used = m["model"]
    if model:
        chain = []
        used = model
    # 网页通道（DeepSeek 令牌失效、元宝要重登）会整条不可用，成员就白等了。
    # 支持多级兜底：model_fallbacks 是列表，按顺序试；兼容旧的单个 model_fallback。
    chain: list[str] = [x for x in (m.get("model_fallbacks") or []) if x]
    if not chain and m.get("model_fallback"):
        chain = [m["model_fallback"]]
    if prefer_batch:
        # 批量/离线活（跑语料、长文档摘要、评测）允许排队与重跑，优先走便宜的 DS-特惠档
        batch = [x for x in (usage_cfg().get("batch_models") or []) if x]
        if batch:
            chain = batch + [used] + chain
            used = batch[0]
    text = ""
    last_exc: Exception | None = None
    # 只读文件访问：提示词里点名的本机文件，调度器读出来贴进上下文（不写回、不越界）
    attached = readonly_files(prompt, budget=read_budget, per_file=read_per_file)
    tail = memory_tail(member_id)
    # 个人情绪（2026-12-27 老板要求「每人增加独人情绪」）：只影响语气与取舍，不影响事实
    try:
        import mood as _mood
        feeling = _mood.prompt_block(member_id, MEMBERS.get(member_id, {}).get("name", ""))
        _mood.feel(member_id, "dispatch", tag)
    except Exception as exc:  # noqa: BLE001  情绪模块坏了也不能挡派单
        feeling = ""
        journal("mood_fail", member=member_id, tag=tag, err=repr(exc)[:160])
    # 人物来历（出生/经历）：只解释判断偏好，不当证据；生日当天给一次情感加成
    try:
        import life as _life
        _life.birthday_check(member_id)
        origin = _life.prompt_block(member_id)
    except Exception as exc:  # noqa: BLE001
        origin = ""
        journal("life_fail", member=member_id, tag=tag, err=repr(exc)[:160])
    # 性格：稳定倾向（说话习惯/长处/盲点/底线），每次派活都带上
    try:
        import persona as _persona
        trait = _persona.prompt_block(member_id, MEMBERS.get(member_id, {}).get("name", ""))
    except Exception as exc:  # noqa: BLE001
        trait = ""
        journal("persona_fail", member=member_id, tag=tag, err=repr(exc)[:160])
    # 感官与语言（2026-12-27 老板要求：能听懂全球语言、支持学术识别、需要能识屏）
    # 这三层都按内容判定后按需注入：普通活不背学术纪律，中文活不加外语指令。
    try:
        import academic as _acad
        import lang as _lang
        code = _lang.detect(prompt)
        senses = ""
        if code != "zh":
            senses += _lang.instruction(prompt, member_id)
        senses += _acad.instruction(prompt)
        senses += ("\n【感官能力·按需用（每人都有独立音色，能听、能识屏、能识图）】"
                   "看屏幕：在正文写 [[screen:你想找什么]]，系统会把当前屏幕的文字/图像分析回贴给你（只读、不改动）。"
                   "看图片：在正文写 [[look:图片路径|你想看什么]]，系统会做 OCR + 尺寸/类型/主色/人脸/二维码分析并回贴。"
                   "说话：想让老板听见，就在正文写 [[speak:要说的一句话]]，会按你自己的音色合成语音。"
                   "听：老板语音转写会作为任务内容给你。")
    except Exception as exc:  # noqa: BLE001
        senses = ""
        journal("senses_fail", member=member_id, tag=tag, err=repr(exc)[:160])
    extra = (attached or "") + tail + feeling + origin + trait + senses
    # 上下文装配（2026-12-27）：实测一次派活 6228 字里任务只占 98 字，其余 98% 是附件+记忆+人设，
    # 全量拼在一起导致「把附件示例当规范、拿旧记忆当事实」。改走 L0规则/L1任务/L2证据/L3人设/L4记忆
    # 五段带预算装配，附件与长工具结果全文落盘、上下文只留首部。
    blocks = [x for x in (feeling, origin, trait, senses) if x]
    if bool(usage_cfg().get("context_v2", True)):
        try:
            import context as _ctx
            full_prompt = _ctx.assemble(prompt, attached=attached, persona_blocks=blocks,
                                        memory_tail=tail, journal=journal)
        except Exception as exc:  # noqa: BLE001  装配器坏了退回老写法，不能让派活挂掉
            journal("context_fail", member=member_id, tag=tag, err=repr(exc)[:160])
            full_prompt = prompt + extra if extra else prompt
    else:
        full_prompt = prompt + extra if extra else prompt
    if attached:
        journal("readonly_attach", member=member_id, tag=tag, chars=len(attached))
    cands = [used] + chain
    if tag.split("-")[0].split("_")[0] in INTERACTIVE_TAGS:
        head = [c for c in INTERACTIVE_MODELS if c not in cands] + INTERACTIVE_MODELS
        cands = head + [c for c in cands if c not in INTERACTIVE_MODELS]
        used = INTERACTIVE_MODELS[0]
    # 网页账号通道（DeepSeek 网页版/元宝/通义）会在老板本人账号里留会话历史。
    # 默认「清洗后放行」：只发剥掉本机路径、邮箱、令牌、内部任务号的提示词，
    # 且每次调用后删临时会话、每 10 分钟清扫残留。
    # 若 usage_config.json 里 web_account_channels = "blocked"，则整条不进候选链。
    if web_account_mode() == "blocked":
        _banned = [c for c in cands if c in WEB_ACCOUNT_MODELS]
        if _banned:
            cands = [c for c in cands if c not in WEB_ACCOUNT_MODELS]
            journal("banned_channel_skipped", member=member_id, tag=tag, models=_banned)
    # 老板定调（2026-12-25）：付费 API 只是兜底，不是主力。免费/包月通道排最前：
    # 本机自研超模 amika-super-1、Copilot 订阅、DeepSeek 网页版登录态。
    # 它们全挂了才会掉回付费 API；花费过告警线也不停工，只告警。
    if bool(usage_cfg().get("free_first", True)) or over_budget():
        if used in FREE_MODELS:
            # 成员主模型本身就是包月通道 → 保持它在第一位（模型分工不被抹平），
            # 只对后面的兜底链按健康度重排；主模型所属家族若被判死，才整体降级。
            rest = [c for c in cands if c != used]
            if _chan_health is not None:
                try:
                    if _chan_health.is_down(used):
                        cands = _chan_health.order([used] + rest)
                    else:
                        cands = [used] + _chan_health.order(rest)
                except Exception as exc:  # noqa: BLE001
                    journal("channel_order_fail", error=str(exc)[:200])
                    cands = [used] + rest
            else:
                cands = [used] + rest
        else:
            # 主模型是付费 API：免费通道整体提到前面，付费降到后面兜底
            cands = FREE_CHANNELS + [c for c in cands if c not in FREE_CHANNELS]
            if _chan_health is not None:
                try:
                    cands = _chan_health.order(cands)
                except Exception as exc:  # noqa: BLE001
                    journal("channel_order_fail", error=str(exc)[:200])
    # 全局兜底：claude/gpt 走 Copilot 会因区域限制整条 503，glm 上游也会整条 502。
    # 不管成员主模型是什么、fallback 链怎么配，最后一定要落到实测可用的 deepseek 通道，
    # 否则成员干到一半"模型调用失败"，任务直接白跑。
    for _g in GLOBAL_FALLBACK_MODELS:
        if _g not in cands:
            cands.append(_g)
    if max_models:
        cands = cands[:max_models]
        # 截断很容易把兜底也截掉（T149 的 code_model 是 glm-5.3-flash，
        # 前 3 个候选全在 glm/claude 上，整条 503，兜底永远轮不到）。
        # 所以截断后必须保证至少留一个实测可用的通道。
        if not any(c in GLOBAL_FALLBACK_MODELS for c in cands):
            cands.append(GLOBAL_FALLBACK_MODELS[0])

    # 已知挂掉的通道直接跳过：Copilot 被微软账号级限流时，每任务先在它身上耗 6-12 秒
    # 再去兜底，纯浪费。健康通道全在时，把判死的从候选里剔除；全判死则保留原链。
    if _chan_health is not None:
        try:
            _alive = [c for c in cands if not _chan_health.is_down(c)]
            if _alive:
                cands = _alive
        except Exception as exc:  # noqa: BLE001
            journal("channel_filter_fail", error=str(exc)[:160])
    # Copilot 硬配额：每小时超过 N 次就不再碰它（账号级限流会把老板本人的 Copilot 也一起打挂）
    try:
        _cp_cap = int(usage_cfg().get("copilot_max_per_hour") or COPILOT_MAX_PER_HOUR_DEFAULT)
    except Exception:  # noqa: BLE001
        _cp_cap = COPILOT_MAX_PER_HOUR_DEFAULT
    _cp_used = copilot_calls_last_hour()
    if _cp_used >= _cp_cap:
        _no_cp = [c for c in cands if not _COPILOT_FAMILY.match(c)]
        if _no_cp:
            cands = _no_cp
            note_copilot_skip(member_id, tag, _cp_used, _cp_cap)
    # 付费预算：老板 2026-12-25 定 —— muchenyun 余额 ¥110.28 要撑到 2027-01-31。
    # 所以不做「能不用就不用」，也不做「可劲用」，而是按剩余天数均摊：
    #   今日可用 = min(余额/剩余天数, 配置的日上限)
    # 并且按付费轮转比例（paid_share_interval，默认每 4 单 1 单）主动用一次最便宜付费档，
    # 让付费与免费通道均匀分流，而不是要么全免费、要么限流时一次性砸下去。
    _paid_cap = paid_daily_budget()
    _spent = paid_spent_today()
    if _spent["paid"] < _paid_cap:
        try:
            _share = int(usage_cfg().get("paid_share_interval") or 4)
        except Exception:  # noqa: BLE001
            _share = 4
        _idx = dispatch_count_today()
        if _share > 0 and _idx % _share == 0 and CHEAP_PAID in cands:
            cands = [CHEAP_PAID] + [c for c in cands if c != CHEAP_PAID]
            journal("paid_share_rotate", member=member_id, tag=tag,
                    model=CHEAP_PAID, nth=_idx, every=_share,
                    spent=_spent["paid"], cap=round(_paid_cap, 3))
    if _spent["paid"] >= _paid_cap:
        _free_only = [c for c in cands if not is_paid(c)]
        if _free_only:
            cands = _free_only
            journal("paid_guard_skip", member=member_id, tag=tag,
                    spent=_spent["paid"], cap=round(_paid_cap, 3), calls=_spent["calls"])
    # 预算会议决议（2026-12-26）：贵价按量模型（deepseek-v4-pro）只给 P0 攻坚任务，
    # 其余任务直接把它从候选里剔掉——今天就是它一个吃掉 92% 的钱。
    _prio = task_priority_from_tag(tag)
    if _prio != 1:
        _pricey = [c for c in cands if any(str(c).startswith(x) for x in P0_ONLY_PAID)]
        if _pricey:
            _rest = [c for c in cands if c not in _pricey]
            if _rest:
                cands = _rest
                journal("expensive_skip", member=member_id, tag=tag,
                        models=_pricey, priority=_prio)
    # DeepSeek 网页版整体停用（2026-12-26 老板定调）：无论 roster/config 怎么漂，
    # 派活前最后一道过滤，任何含 deepseek-web 的候选一律剔除并留痕。
    _no_web = [c for c in cands if "deepseek-web" not in str(c)]
    if len(_no_web) != len(cands):
        journal("deepseek_web_retired_skip", member=member_id, tag=tag,
                models=[c for c in cands if "deepseek-web" in str(c)])
        cands = _no_web or ["amika-super-1"]

    _rebounced: set = set()
    _throttle_waited: set = set()

    def _attempt(model: str, to: float) -> str:
        # Copilot 是「一个账号一条会话」：8 个成员并发打过去，微软直接回
        # "We're temporarily unable to respond to this volume of requests"。
        # 所以 copilot 家族串行（信号量 1）＋限流退避，别的通道不受影响。
        if _COPILOT_FAMILY.match(str(model or "")):
            with _COPILOT_SEM:
                return call_model(model, [
                    {"role": "system", "content": identity(m) + system_extra},
                    {"role": "user", "content": _send_current[0]},
                ], max_tokens=max_tokens, retries=retries, timeout=to,
                   member=member_id, tag=tag, extra_body=None)
        return call_model(model, [
            {"role": "system", "content": identity(m) + system_extra},
            {"role": "user", "content": _send_current[0]},
        ], max_tokens=max_tokens, retries=retries, timeout=to,
           member=member_id, tag=tag,
           # GLM 是重推理模型：代码活里会把 max_tokens 全烧在思考上、content 为空，
           # 明确关掉思考，让它直接出文件。
           extra_body={"thinking": {"type": "disabled"}} if model.startswith("glm") else None)

    _send_current = [full_prompt]
    _esc_from, _esc_why, _local_text = "", "", ""
    for cand in cands:
        if _esc_from and str(cand).startswith("deepseek-local"):
            continue
        # 出站闸门：发给会在账号留痕的网页通道前，剥掉本机路径/邮箱/令牌/内部任务号；
        # 其它通道只剥凭据类。清洗计数写 journal，泄漏可追溯。
        _send = full_prompt
        if _egress is not None:
            try:
                _send, _st = _egress.guard_for(cand, full_prompt)
                if any(_st.values()):
                    journal("egress_sanitize", member=member_id, tag=tag, model=cand, **{
                        f"redacted_{k}": v for k, v in _st.items() if v})
            except Exception as exc:  # noqa: BLE001
                journal("egress_guard_fail", model=cand, error=str(exc)[:200])
        _send_current[0] = _send
        try:
            text = _attempt(cand, timeout)
            # 本地 3B 拿到垃圾（空/半句/复读/被截断）不许当结果：立刻按「先免费后付费」升云，
            # 不走原候选链顺序，避免先撞已禁用的 deepseek-web、再直接落付费（评议 §4.2/§4.3）。
            if not _esc_from and str(cand).startswith("deepseek-local"):
                _fin = str((LAST_CALL or {}).get("finish_reason") or "")
                _why = local_output_defect(text, finish=_fin, prompt=full_prompt)
                if _why:
                    _esc_from, _esc_why = str(cand), _why
                    _local_text = text
                    journal("local_escalate", member=member_id, tag=tag, model=cand,
                            reason=_why, chars=len(text or ""), finish=_fin)
                    _done = False
                    for _c2 in escalation_order(cands):
                        try:
                            text = _attempt(_c2, timeout)
                            used = _c2
                            journal("escalate_ok", member=member_id, tag=tag, model=_c2,
                                    from_model=_esc_from, reason=_why, paid=bool(is_paid(_c2)),
                                    seconds=round(time.time() - t0, 1))
                            _done = True
                            break
                        except RuntimeError as _e2:
                            last_exc = _e2
                            continue
                    if _done:
                        break
                    continue
            if cand != used:
                journal("fallback", member=member_id, failed=used, fallback=cand,
                        error=str(last_exc)[:200] if last_exc else "")
                if is_paid(cand):
                    journal("paid_fallback_used", member=member_id, tag=tag, model=cand,
                            spent=paid_spent_today()["paid"], cap=_paid_cap)
            used = cand
            break
        except RuntimeError as exc:
            last_exc = exc
            msg = str(exc)
            # 微软 Copilot 的限流（volume of requests）是账号级封顶，不是通道挂了也不是模型问题：
            # 直接把它在通道健康里降级（探测恢复会自动抬回来），本轮立刻换下一条通道，
            # 不要在这里干等 20 秒——那会把每个任务都拖慢一分钟。
            if any(h in msg.lower() for h in RATE_LIMIT_HINTS):
                journal("copilot_throttle", member=member_id, tag=tag, model=cand,
                        note="账号级限流，已降级并切换通道")
                if _chan_health is not None:
                    try:
                        _chan_health.note(cand, False, "Copilot 账号限流：" + msg[:120])
                    except Exception:  # noqa: BLE001
                        pass
                continue
            # 超时不等于「通道挂了」：先在原通道加时重试一次，别把活直接推给付费 API。
            if ("Timeout" in msg or "timed out" in msg) and cand not in _rebounced and not is_paid(cand):
                _rebounced.add(cand)
                _to = min(max(timeout * 1.6, timeout + 60), 1200)
                try:
                    text = _attempt(cand, _to)
                    used = cand
                    journal("timeout_rebounce", member=member_id, tag=tag, model=cand,
                            timeout=round(_to, 1))
                    break
                except RuntimeError as exc2:
                    last_exc = exc2
            continue
    else:
        # 免费通道全挂、付费额度也已用完：只允许最便宜通道兜一次（每任务最多 1 次），
        # 避免「一分钱都不花但活全废」，同时把这次花费写清楚，方便月底对账。
        if CHEAP_PAID not in cands:
            try:
                text = _attempt(CHEAP_PAID, timeout)
                used = CHEAP_PAID
                journal("paid_last_resort", member=member_id, tag=tag, model=CHEAP_PAID,
                        spent=paid_spent_today()["paid"], cap=_paid_cap,
                        after=str(last_exc)[:160] if last_exc else "")
            except RuntimeError as exc:
                last_exc = exc
                raise last_exc or RuntimeError("所有模型通道均不可用")
        else:
            raise last_exc or RuntimeError("所有模型通道均不可用")
    path = TRANSCRIPTS / f"{stamp()}-{member_id}-{re.sub(r'[^0-9a-zA-Z一-龥]+', '_', tag)[:40]}.md"
    path.write_text(f"# {m['name']} · {tag}\n\n- 时间：{now()}\n- 模型：{used}\n\n---\n\n{text}\n",
                    encoding="utf-8")
    save_files(tag, text)
    remember(member_id, tag, prompt, text)
    _extra = {}
    if _esc_from:
        _extra = {"escalated_from": _esc_from, "escalate_reason": _esc_why}
    journal("dispatch", member=member_id, model=used, tag=tag,
            seconds=round(time.time() - t0, 1), out=str(path), **_extra)
    # 语音动作：成员在正文里写 [[speak:要说的话]]，就按他自己的嗓子合成一条语音
    speak_tags(text, member_id)
    return text


def speak_tags(text: str, member_id: str, play: bool | None = None) -> list[str]:
    """执行 [[speak:...]]：按该成员嗓音卡合成 wav，默认只出文件不自动外放。

    外放要显式打开（AMIKA_VOICE_PLAY=1），否则值守时 29 个人同时说话会吵到老板。
    """
    lines = re.findall(r"\[\[speak:([^\]\n]{1,300})\]\]", text or "")
    if not lines:
        return []
    if play is None:
        play = os.environ.get("AMIKA_VOICE_PLAY") == "1"
    out_paths = []
    try:
        import academic as _acad
        import lang as _lang
        import voice as _voice
    except Exception as exc:  # noqa: BLE001
        journal("speak_fail", member=member_id, err=repr(exc)[:160])
        return []
    for line in lines[:2]:
        try:
            code = _lang.detect(line)
            say = line if code != "zh" else _acad.read_aloud(line)
            p = _voice.synth(member_id, say, lang=code)
            if play:
                _voice.play(p)
            out_paths.append(str(p))
            journal("speak", member=member_id, lang=code, wav=str(p))
        except Exception as exc:  # noqa: BLE001
            journal("speak_fail", member=member_id, err=repr(exc)[:160])
    return out_paths


def save_files(tag: str, text: str) -> None:
    """把 ```file:path 围栏里的内容落到 outbox/<tag>/ 下，供人工/评审使用。"""
    blocks = re.findall(r"```file:([^\n`]+)\n(.*?)```", text, re.S)
    if not blocks:
        return
    safe_tag = re.sub(r"[^0-9a-zA-Z一-龥]+", "_", tag)[:40] or "task"
    base = OUTBOX / safe_tag
    for rel, body in blocks:
        rel = rel.strip().replace("\\", "/").lstrip("/")
        if ".." in rel.split("/"):
            continue
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        journal("file_out", tag=safe_tag, path=str(p))


HEAVY_DIRS = {"node_modules", "__pycache__", ".git", "dist", "build", "out", ".venv", "venv",
             "data", "python", "Lib", "site-packages", ".pytest_cache", "models", "assets",
             "rescue", "native", "toolbox", "amika_ng.bak", "packaging"}
CODE_EXT = {".py", ".js", ".ts", ".ps1", ".cmd", ".bat", ".iss", ".json", ".yml", ".yaml", ".md", ".txt", ".sql", ".html", ".css"}


def fingerprint(scope: Path, max_files: int = 14, max_chars: int = 26000,
                budget_files: int = 1200, budget_secs: float = 8.0) -> str:
    """目录的“代码指纹”：文件树统计 + 关键文件内容（截断）。
    走 os.walk 并剪枝重目录，加文件数与耗时预算，避免大仓库把调度卡死。"""
    if not scope.exists():
        return ""
    t0 = time.time()
    files, counts, total_lines, visited = [], {}, 0, 0
    for root, dirs, names in os.walk(scope):
        dirs[:] = [d for d in dirs if d.lower() not in HEAVY_DIRS]
        for n in names:
            visited += 1
            if visited > budget_files or time.time() - t0 > budget_secs:
                break
            fp = Path(root) / n
            if fp.suffix.lower() not in CODE_EXT:
                continue
            try:
                if fp.stat().st_size > 400_000:
                    continue
                text = fp.read_text(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                continue
            lines = text.count("\n") + 1
            total_lines += lines
            counts[fp.suffix.lower()] = counts.get(fp.suffix.lower(), 0) + 1
            files.append((fp.relative_to(scope), lines, text))
        if visited > budget_files or time.time() - t0 > budget_secs:
            break
    files.sort(key=lambda x: -x[1])
    head = [f"- 目录：{scope}（扫到 {len(files)} 个代码/文档文件，约 {total_lines} 行；"
            f"已跳过 data/build/runtime 等重目录）",
            "- 按后缀统计：" + ", ".join(f"{k}x{v}" for k, v in sorted(counts.items())),
            "- 行数排行：" + ", ".join(f"{r}({n})" for r, n, _ in files[:15])]
    body, used = [], len("\n".join(head))
    for rel, lines, text in files[:max_files]:
        block = f"\n### {rel}（{lines} 行）\n```\n{text[:3500]}\n```"
        if used + len(block) > max_chars:
            break
        body.append(block)
        used += len(block)
    return "\n".join(head) + "\n" + "".join(body)


def task_text(path: str, limit: int = 45000) -> str:
    fp = Path(path)
    if not fp.exists():
        return ""
    if fp.is_dir():
        # 目录挂载：把目录下源码按文件拼成一份可读清单。
        # 团队成员跑在远端沙箱（工作目录 /mnt/data），看不到本机 os/ 目录，
        # 唯一能让它见到真实源码的办法就是把内容塞进简报。
        exts = {".py", ".sh", ".md", ".toml", ".json", ".yaml", ".yml", ".txt", ".cfg", ".ini"}
        skip = {"__pycache__", ".git", "node_modules", "out", "dist", "build"}
        buf, used, n = [], 0, 0
        # 排序策略：测试文件优先、小文件优先。
        # 否则 bridge/ 里 decision_hub.py(25K)、e2e_adapter.py(35K) 这类大文件会先把预算吃光，
        # 模型看不到任何 test_ 文件（实测 45000 字预算只展开 14/31 个文件）。
        cands = [f for f in fp.rglob("*")
                 if f.is_file() and f.suffix.lower() in exts
                 and not (set(f.parts) & skip)]
        def _key(f):
            name = f.name.lower()
            return (0 if "test" in name else 1, f.stat().st_size if f.exists() else 0)
        for f in sorted(cands, key=_key):
            try:
                body = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            head = f"\n### 文件：{f.relative_to(fp).as_posix()}\n```\n"
            if used + len(body) > limit:
                buf.append(f"\n……（预算 {limit} 字已用尽，剩余 {f.relative_to(fp).as_posix()} 等文件未展开）")
                break
            buf.append(head + body + "\n```\n")
            used += len(body)
            n += 1
        if not buf:
            return ""
        return f"目录 {fp.as_posix()}（含 {n} 个文件）\n" + "".join(buf)
    txt = fp.read_text(encoding="utf-8", errors="replace")
    if len(txt) <= limit:
        return txt
    return txt[: limit] + f"\n\n……（已截断，全文见 {path}，共 {len(txt)} 字）"


_PY_INDEX: dict[str, dict[str, list]] = {}


def _py_index(repo: Path) -> dict[str, list]:
    key = str(repo)
    if key in _PY_INDEX:
        return _PY_INDEX[key]
    idx: dict[str, list] = {}
    for p in repo.rglob("*.py"):
        if any(part in (".git", "build", "dist", "__pycache__", "node_modules", ".venv")
               for part in p.parts):
            continue
        idx.setdefault(p.name, []).append(p)
    _PY_INDEX[key] = idx
    return idx


def code_context(t: dict, budget: int = 24000, max_files: int = 3) -> str:
    """mode=code 任务直接把目标源码喂进去。

    2026-12-25 实测：只给"代码指纹"时，成员连着两轮 blocked，理由是"源码被截断、
    不知道符号名"。它们并不缺权限，缺的是上下文——所以这里按任务文本里的文件名/
    路径命中真实文件，整段注入，超预算再让它自己 [[shell:Get-Content]] 续读。
    """
    repo = Path(CODE_ROOT)
    here = Path(HERE)
    roots = [repo, here, here.parent]   # 代码仓 / team 脚本 / 上层工程，都算可读范围
    if not repo.is_dir():
        return ""
    txt = f"{t.get('title', '')} {t.get('detail', '')} {t.get('attach', '') or ''}"
    idx: dict[str, list] = {}
    for r in roots:
        if r.is_dir():
            for name, paths in _py_index(r).items():
                idx.setdefault(name, []).extend(paths)
    picks: list[Path] = []
    for raw in re.findall(r"[A-Za-z0-9_./\\-]+\.py", txt):
        clean = raw.replace("\\", "/").lstrip("/")
        for r in roots:
            p = r / clean
            if p.is_file() and p not in picks:
                picks.append(p)
                break
    for name in set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", txt)):
        for cand in idx.get(f"{name}.py", []):
            if cand not in picks:
                picks.append(cand)
    if not picks:
        words = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", txt)}
        rel = []
        for plist in idx.values():
            for p in plist:
                try:
                    rel.append(str(p.relative_to(repo)).replace("\\", "/"))
                except ValueError:
                    # 索引里还有 team 脚本与上层工程文件，它们不在代码仓内，给相对它自己的名字即可
                    rel.append(p.name)
        shown = [r for r in rel if any(w in r.lower() for w in words)][:18] or rel[:18]
        return ("\n\n【仓库文件（按你任务里的词挑的）】\n" + "\n".join(shown) +
                "\n要哪个就 `[[shell:Get-Content <相对路径> -TotalCount 80]]` 自己读，不要再说没有源码。")
    out = ["\n\n【目标源码·调度器已注入，不用再问、不要再说截断】"]
    used = 0
    for p in picks[:max_files]:
        if used >= budget:
            break
        try:
            s = p.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        take = s[: min(len(s), budget - used, 11000)]
        try:
            rel = str(p.relative_to(repo)).replace("\\", "/")
        except ValueError:
            rel = str(p)   # team 脚本不在代码仓里，给绝对路径
        out.append(f"\n--- {rel}（全文 {len(s)} 字，这里给出前 {len(take)} 字）---\n{take}")
        if len(take) < len(s):
            out.append(f"\n……（要后面的部分：`[[shell:Get-Content {rel} | Select-Object -Skip 200]]`）")
        used += len(take)
    return "".join(out)


ACADEMIC_TITLE_PREFIX = ("科研｜", "学术｜", "学术论文｜", "学术双轨｜", "科研双轨｜", "科研/学术｜")


def is_academic_task(t: dict) -> bool:
    """科研/学术类任务：老板 2026-12-27 定规——必须真正落盘才验收（团队已具备电脑控制与写盘条件）。"""
    post = (MEMBERS.get(str(t.get("owner") or "")) or {}).get("post") or ""
    if "学术" in post or "科研" in post:
        return True
    title = str(t.get("title") or "").strip()
    if title.startswith(ACADEMIC_TITLE_PREFIX):
        return True
    return "学术论文" in title


def requires_landing(t: dict) -> bool:
    """2026-12-27 老板定规：所有成员所有任务都必须真正落盘才算验收（团队已有电脑控制与写盘条件）。"""
    return str(t.get("mode") or "text").lower() != "hire"


def task_brief(t: dict) -> str:
    brief = (f"【任务 {t['id']}｜优先级 {t.get('priority', 3)}】{t['title']}\n"
             f"细节：{t.get('detail') or '（无）'}\n"
             f"交付要求：给出结论、证据（文件/命令/日志路径）、下一步与风险；"
             f"需要改代码就给 ```file:路径 片段。")
    # 2026-12-28：以前打回重做时成员看不到上次被驳回的原因，只会重复同一份交付直到 blocked。
    _prev = str(t.get("result") or "").strip()
    if _prev.startswith("== 被打回") or "审核驳回" in _prev[:200] or "落盘失败" in _prev[:120]:
        brief += "\n\n【上次没通过的真实原因（必须针对性修复，禁止重复同样交付）】\n" + _prev[:1500]
    if t.get("auto_downgraded"):
        brief += ("\n\n【自动裁决状态】本题代码落地已多次被驳回，已自动降级为诊断方案文档任务："
                  "只交 docs/ 下的根因分析与最小修复方案（含证据、验证步骤），不要改源码。")
    attach = t.get("attach")
    if attach:
        extra = task_text(attach)
        if extra:
            brief += f"\n\n以下是本机真实清单（调度器生成的，可直接引用做证据）：\n{extra}"
    scope = t.get("scope")
    if scope:
        fp = fingerprint(Path(scope))
        if fp:
            brief += ("\n\n以下是本轮可见的代码指纹（受长度限制只截取了主要文件，"
                      "没看到的部分请标明「待核实」，不要臆测）：\n" + fp)
    # code 任务：把命中的源文件整段喂进去，成员就不会再以"源码被截断"为由 blocked
    if (t.get("mode") or "").lower() == "code" or "代码" in (t.get("title") or ""):
        ctx = code_context(t)
        if ctx:
            brief += ctx
    # 用户明确要求（2026-12-25）：团队交付物一律纯文字，不要配图。
    brief += (
        "\n\n【输出格式硬约束·无图】本轮所有产出只用文字、Markdown 表格和代码块表达。"
        "禁止使用图片、禁止 Markdown 图片语法、禁止 mermaid 或任何图表渲染块、"
        "禁止引用截图或以「见下图/示意图」代替文字说明。"
        "需要画结构就用缩进列表或 ASCII 树，需要对比就用表格。"
        "违反即视为交付不合格。"
    )
    # 2026-12-25 新增：老板已把研发/开发/训练权限全下放，成员不许再用"缺少源码"收工。
    brief += (
        f"\n\n【自己动手·硬规则】代码仓在你本机：{CFG.get('code_root')}\n"
        "看不到源码不是你收工的理由——你有 shell 权限，缺什么自己读：\n"
        "  `[[shell:Get-Content amika_ng/x.py -TotalCount 80]]` 读文件头；\n"
        "  `[[shell:Select-String -Path amika_ng/x.py -Pattern 'def foo']]` 定位函数；\n"
        "  `[[shell:git grep -n \"符号名\"]]` 全库找符号；\n"
        "  `[[shell:git diff --stat]]` 看当前改动。\n"
        "读完之后直接产出 ```file:相对路径 代码块（整文件或明确片段），让人能直接落盘。\n"
        "只有在命令真实报错、且你已把报错原文贴出来之后，才允许写 blocked。"
        "「缺少源码」「需要确认」而不附命令证据，一律视为偷懒，任务会被打回。"
    )
    if requires_landing(t):
        brief += (
            "\n\n【全员落盘硬规 2026-12-27】团队已具备电脑控制与写盘条件：所有成员的所有任务只认真实落盘的文件，纯聊天文字不算验收。"
            "本轮必须给出至少一个 ```file:相对路径 围栏：文档写 docs/（学术/科研写 docs/academic/），脚本写 scripts/ 或 experiments/，"
            "数据/报告可写 team/ 或 docs/；没给文件块 = 未验收，任务会被打回重做。"
            "\n【先用已提供的文献库，缺什么再自己上网找】已提供的学术文献/语料库在仓库内，别假装没有："
            "`data/medical/cn`（中文医学文献 jsonl 15 份）、`data/medical/en`（英文 PubMed jsonl 11 份）、`data/books/index.sqlite3`（书库索引）、"
            "`docs/academic/`（论文与复现模板）、`docs/datasets/*.manifest.json`、`../AmikaTest/supermodel/corpus/medical`（中英医学语料）；"
            "先用 [[list:data/medical]] / [[shell:...]] 查库里的材料再动笔。本地没有的文献可走老板已付费的外部文献站：`python tools/xueshu789.py list` 列入口（中文/英文/医学），`python tools/xueshu789.py entry <id>` 登录并打开检索页；卡密只在 team/secrets/xueshu789.json，禁止写进任务单、transcript、journal 或对外发送。查文献不限于一种工具：`[[search:关键词]]`、`[[fetch:url]]`、`team/plugins/websearch.py`、`team/plugins/browser.py`（团队浏览器可开任意文献站/PubMed/CNKI/万方页面），或直接 `python tools/lit_search.py 关键词`（默认合并 PubMed / Europe PMC / arXiv / OpenAlex / Crossref 五个公开 API，可用 --source 指定、--json 存盘、--download <序号> 下载开放获取 PDF），也可用 [[shell:python -m pip install ...]] 装 arxiv/scholarly/biopython 等库再检索；任何来源的结果落盘都要带标题、作者、年份、DOI 或 URL。库里没有的资料/文献/数据不许写「拿不到」就收工："
            "用 [[search:关键词]] 真联网搜索，或用 [[fetch:https://...]] 抓正文；结果必须写进交付文件并注明来源 URL。"
            "\n【缺工具自己装】需要 Python 包：[[shell:python -m pip install --user 包名]]；Node 包：[[shell:npm install ...]]；"
            "Windows 软件：[[shell:winget install --id 软件ID -e]]；DSH 插件装到 C:\\Users\\Terry\\.dsh\\profiles\\desktop（npm install --prefix 该目录 插件包名）。"
            "权限不够（code/train/git）找墨岩（CTO）或知微（HR）开，不要自称没条件。"
        )
    return brief


def cmd_status(_a) -> None:
    b = load_board()
    todo = [t for t in b["tasks"] if t["status"] in ("pending", "doing")]
    print(f"团队：{CFG['team_name']}  成员 {len(MEMBERS)} 人  待办 {len(todo)} 条")
    for m in CFG["members"]:
        n = sum(1 for t in b["tasks"] if t["owner"] == m["id"] and t["status"] == "pending")
        print(f"  {m['name']:<4} {m['model']:<22} {m['post']:<16} 待办 {n}")
    try:
        req = urllib.request.Request(GW["base"].rstrip("/") + "/status",
                                     headers={"Authorization": f"Bearer {GW['key']}"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            st = json.loads(resp.read().decode("utf-8"))
        chans = ", ".join(f"{p['name']}={p.get('state')}" for p in st["router"]["providers"])
        print(f"网关：v{st.get('version')} 通道 {chans}")
    except Exception as e:  # noqa: BLE001
        print(f"网关：不可用（{e}）")


def cmd_board(_a) -> None:
    b = load_board()
    for t in b["tasks"]:
        owner = MEMBERS.get(t["owner"], {}).get("name", t["owner"])
        print(f"[{t['status']:<7}] {t['id']:<4} P{t.get('priority', 3)} {owner:<4} {t['title']}")


def cmd_add(a) -> None:
    b = load_board()
    tid = f"T{b['next_id']}"
    b["next_id"] += 1
    b["tasks"].append({
        "id": tid, "title": a.title, "owner": a.owner, "status": "pending",
        "priority": a.priority, "detail": a.detail or "", "scope": a.scope or "", "attach": a.attach or "",
        "mode": getattr(a, "mode", "text") or "text", "created": now(), "result": "",
    })
    save_board(b)
    print(f"已建 {tid} → {MEMBERS.get(a.owner, {}).get('name', a.owner)}：{a.title}")


CODE_ALLOWED_ROOTS = ("amika_ng", "experiments", "scripts", "tests", "docs", "team", "os", "outbox")
CODE_BLOCKED_PARTS = {".git", "__pycache__", "data", "node_modules", ".venv", "venv",
                      "build", "dist", "runtime", "transcripts"}
# 说明（2026-12-26）：outbox 原本被列为禁写目录，导致所有「把产出写到 team/outbox/xxx.md」
# 的任务在落盘那一刻被拒（T605 就因此空跑一轮）。outbox 是团队产出目录，必须可写。
CODE_MAX_FILES = 4
CODE_MAX_BYTES = 160_000
CODE_BACKUP = HERE / "backups"
CODE_SYSTEM = (
    "\n\n【代码落盘模式】本次唯一有效交付是 ```file:相对路径 或 ```patch:相对路径 代码块。"
    "不要复述需求、不要写计划表/验收表/风险清单，不要只给分析；文件块 + 一句话说明即可。"
    "没有文件块 = 任务失败。文件会被调度器直接写进仓库（不是 outbox），写完会 py_compile/跑测试，不过就整批回滚。\n"
    "【重要认知纠偏】你是聊天模型，本来就没有文件系统权限，这是设计如此，不是障碍："
    "**你不需要任何权限**，只要在回复里给出文件块，调度器就替你写盘并跑测试。"
    "所以「我没有可直接操作的仓库文件」「无法落盘」这类说法在你的位置上是错误结论，不要再说。\n"
    "【源码完整性】任务里附的只读快照是按单文件 30000 字上限给的，常用源码（train.py 约 2.1 万字）是完整的。"
    "如果确实还缺某个文件/某段，只能在同一轮用 [[read:相对路径]] 再要一次，拿到后必须动手；"
    "不要以「快照可能不完整」为由拒绝交付。"
)


def code_targets(text: str) -> list[tuple[str, str]]:
    """解析回复里的 ```file:相对路径 代码块，并做写入前的边界检查。"""
    blocks = re.findall(r"```file:([^\n`]+)\n(.*?)```", text or "", re.S)
    out: list[tuple[str, str]] = []
    skipped: list[str] = []
    for rel, body in blocks:
        rel = rel.strip().replace("\\", "/").lstrip("/")
        parts = [p for p in rel.split("/") if p]
        if not parts or ".." in parts:
            raise ValueError(f"非法路径：{rel}")
        # 模型常把占位符当路径（如 src/<CI入口文件>），Windows 会直接抛 OSError 22 炸整条任务。
        # 这里统一跳过并记账，让「没有有效文件块」走正常失败分支，而不是把异常抛到调度器。
        if any(ch in rel for ch in '<>*?"|') or rel.endswith("/"):
            skipped.append(rel)
            continue
        if parts[0] not in CODE_ALLOWED_ROOTS:
            raise ValueError(
                f"只允许改 {CODE_ALLOWED_ROOTS} 下的文件，拒绝：{rel}。"
                f"请把同一份内容写到允许目录里的对应位置（例如 experiments/、docs/、"
                f"amika_ng/ 下对应模块），不要改仓库根目录的 README.md；"
                f"改完这一条就能落盘，不需要再问人。")
        if set(parts) & CODE_BLOCKED_PARTS:
            raise ValueError(f"受保护目录，拒绝写入：{rel}")
        if "\n" in rel:
            raise ValueError("路径里不能有换行")
        body = body.strip("\n") + "\n"
        if len(body.encode("utf-8")) > CODE_MAX_BYTES:
            raise ValueError(f"单文件过大（>{CODE_MAX_BYTES} 字节）：{rel}")
        out.append((rel, body))
    if len(out) > CODE_MAX_FILES:
        raise ValueError(f"单次最多写 {CODE_MAX_FILES} 个文件，收到 {len(out)} 个")
    if skipped:
        print(f"⚠ 跳过 {len(skipped)} 个占位符路径（不是真实文件）：{skipped[:3]}")
    seen = {p for p, _ in out}
    return [(p, b) for p, b in out if p in seen]


def apply_code(text: str, repo: Path, tag: str = "code") -> dict:
    """把成员给出的代码块真正落进仓库：备份 → 写入 → 语法/单测校验 → 失败回滚。

    成员是聊天模型，改代码靠它输出整份文件；调度器负责边界（只允许指定目录）、
    可回滚（改动前备份）和验收（py_compile + 改动的测试文件实跑），不合格就退回原样。
    """
    targets = code_targets(text)
    if not targets:
        raise RuntimeError("回复里没有 ```file: 代码块，未改动仓库")
    repo = Path(repo).resolve()
    stamp_dir = CODE_BACKUP / datetime.now().strftime("%Y%m%d-%H%M%S")
    written: list[Path] = []
    backups: dict[Path, Optional[Path]] = {}
    created: list[Path] = []
    for rel, body in targets:
        path = (repo / rel).resolve()
        if repo not in path.parents and path != repo:
            raise RuntimeError(f"越界路径：{rel}")
        if path.exists():
            bdir = stamp_dir / Path(rel).parent
            bdir.mkdir(parents=True, exist_ok=True)
            bak = bdir / (Path(rel).name + ".bak")
            bak.write_bytes(path.read_bytes())
            backups[path] = bak
        else:
            backups[path] = None
            created.append(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        written.append(path)

    problems: list[str] = []
    py_files = [p for p in written if p.suffix == ".py"]
    for p in py_files:
        r = subprocess.run([_test_python(), "-m", "py_compile", str(p)],
                           capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            problems.append(f"py_compile 失败 {p.name}: {(r.stderr or r.stdout).strip()[:400]}")
    test_files = [p for p in written if p.parent.name == "tests" and p.name.startswith("test_")]
    for p in test_files:
        r = subprocess.run([_test_python(), "-m", "pytest", str(p), "-q"],
                           cwd=str(p.parent.parent), capture_output=True, text=True, timeout=420)
        _out = (r.stdout or r.stderr or "")
        if _pytest_failed(r.returncode, _out):
            problems.append(f"测试失败 {p.name}: {_out.strip()[-600:]}")

    if problems:
        for path, bak in backups.items():
            if bak is None:
                if path.exists():
                    path.unlink()
            else:
                path.write_bytes(bak.read_bytes())
        journal("code_rollback", tag=tag, files=[str(p) for p in written], problems=problems)
        raise RuntimeError("代码校验未通过，已回滚：" + " | ".join(problems)[:800])

    report = {
        "files": [str(p.relative_to(repo)).replace("\\", "/") for p in written],
        "created": [str(p.relative_to(repo)).replace("\\", "/") for p in created],
        "backup": str(stamp_dir) if backups else "",
        "compile_checked": [p.name for p in py_files],
        "tests_run": [p.name for p in test_files],
    }
    journal("code_applied", tag=tag, **report)
    return report


TOOL_READ_LIMIT = 40000
TOOL_TEXT_EXT = {".py", ".md", ".json", ".txt", ".ps1", ".cmd", ".bat", ".iss", ".yml",
                 ".yaml", ".toml", ".cfg", ".ini", ".html", ".css", ".js"}
CODE_MAX_ROUNDS = 5
CODE_TIMEOUT = 260
SHELL_TIMEOUT = 240
# 实测活着的通道（2026-12-25 probe_channels.py）：deepseek 两个都 OK；
# glm 整条 502/503、claude/gpt 走 Copilot 被区域限制整条 503。
# 2026-12-26 评议整改：deepseek-web 两路已 disabled（网页令牌无法自动续），
# 留在全局兜底链里每次白试 ~18s，故摘除；需要时由 config 重新启用后再加回。
GLOBAL_FALLBACK_MODELS = ["claude-sonnet-5.5", "glm-5.3-flash", "glm-5.3", "kimi-k3.2-flash",
                          "deepseek-v4.1-flash-1214"]
# 单价（2026-12-25 muchenyun 账单实测，元/次）：glm-5.3-flash 0.0013 < glm-5.3 0.0015
# < kimi-k3.2-flash 0.0023 < deepseek-v4.1-flash 0.0036 < deepseek-v4-pro 0.0150（贵 4~10 倍）
# 最便宜的按量通道：免费全挂时只允许它做「最后一次兜底」（便宜 3 倍，够用就行）
CHEAP_PAID = "glm-5.3-flash"   # 实测单价最低（¥0.0013/次），轮转与末次兜底都用它

# 2026-12-26 预算会议（明枢/墨岩/计然/长庚/云迟）决议落地：
#   · deepseek-v4-pro 一天吃掉 92% 的钱 → 从全局兜底链里彻底摘掉，只留给 P0 攻坚任务显式指定；
#   · 其余任务（priority != 1）一律不许落到贵价按量模型上。
EXPENSIVE_PAID = ("deepseek-v4-pro",)
P0_ONLY_PAID = EXPENSIVE_PAID
_task_prio_cache: dict = {"ts": 0.0, "map": {}}


def task_priority_from_tag(tag: str) -> int | None:
    """从 tag（形如 T364-职能｜…）反查看板里该任务的优先级，查不到返回 None。"""
    m = re.match(r"^(T\d+)", str(tag or ""))
    if not m:
        return None
    now_t = time.time()
    if now_t - _task_prio_cache["ts"] > 120 or not _task_prio_cache["map"]:
        try:
            _task_prio_cache["map"] = {t["id"]: int(t.get("priority") or 3)
                                       for t in load_board().get("tasks") or []}
            _task_prio_cache["ts"] = now_t
        except Exception:  # noqa: BLE001
            return None
    return _task_prio_cache["map"].get(m.group(1))

SHELL_TAIL = 1600
SHELL_ALLOW = ("cd", "python", "py", "pythonw", "pytest", "git", "node", "npm", "npx", "dir", "type",
               "where", "findstr", "select-string", "get-childitem", "get-content",
               "test-path", "ls", "cat", "pip", "tasklist", "ipconfig", "ping",
               # 打包/部署/文件搬运：老板已把权限下放，团队自己出货，不再等人按按钮
               "iscc", "pyinstaller", "pandoc", "7z", "tar", "curl.exe", "sqlite3",
               "copy", "move", "mkdir", "new-item", "robocopy", "compress-archive",
               # 2026-12-27 老板授权：成员缺软件/工具可自己装
               "winget", "uv", "scoop", "choco")
SHELL_DENY = ("shutdown", "stop-computer", "restart-computer", "format ", "rd /s",
              "rmdir /s", "del /f", "del /q", "remove-item -recurse c:", "remove-item -force c:",
              "reg add", "reg delete", "net user", "net localgroup", "taskkill /im",
              "git push --force", "git push -f", "git reset --hard", "git clean -xdf",
              "bcdedit", "diskpart", "cipher /w", "invoke-expression", "iex(", "curl ",
              "invoke-webrequest", "wget ", "start-process", "cmd /c shutdown")
CODE_DEADLINE = 600

# 动作 → 所需权限（权限按岗位写在 roster.json 的 perms 里；越权不执行，但记 journal 便于追溯）
# 只读的 git status/log/diff 不要 git 权限，否则连查看历史都做不到。
GIT_WRITE_WORDS = (" add ", " commit", " push", " pull", " merge", " rebase", " checkout -b",
                   " switch -c", " tag ", " stash", " cherry-pick")
TRAIN_WORDS = ("train", "ppo", "finetune", "fit(", "experiments/", "kaggle", "colab")


PY_EXES = {"python", "python.exe", "python3", "python3.exe", "py", "py.exe"}

# 真正的只读命令：不需要任何权限，人人可用
READ_CMDS = ("cd", "dir", "type", "where", "findstr", "select-string", "get-childitem",
             "get-content", "test-path", "ls", "cat", "tasklist", "ipconfig", "ping")


def _norm_first(low: str) -> str:
    """把命令首词规范成白名单名字：绝对路径的 python.exe 与裸 python 等价。

    成员经常要指定解释器（沙箱 3.13 跑不了 kaggle/pytest，得用 Python311 的绝对路径），
    如果只按字符串前缀匹配白名单，这条路会被误判成"任意可执行文件"而拒掉。
    注意解释器路径常含空格（...\\User Data\\...），不能简单 split 取首词。
    """
    low = (low or "").strip()
    # 成员几乎都写 "cd <仓库>; <命令>"：cd 只是切目录（run_shell 本来就在仓库目录跑），
    # 权限判定必须看后面那条真命令，否则一律被判"cd 不在白名单"。
    while True:
        m_cd = re.match(r"""^(?:cd|set-location|pushd|sl)\s+(?:"[^"]*"|'[^']*'|[^;&|]+?)\s*(?:;|&&|\|\|)\s*""",
                        low, re.I)
        if not m_cd:
            break
        low = low[m_cd.end():].strip()
    if not low:
        return "cd"
    if low.startswith("&"):
        low = low[1:].strip()
    m = re.match(r'^"?([A-Za-z]:[^"]*?\.exe)"?(?:\s|$)', low)
    if m:
        base = m.group(1).replace("\\", "/").rsplit("/", 1)[-1]
        return "python" if base in PY_EXES else base
    parts = low.split()
    if not parts:
        return ""
    raw = parts[0].strip('"').strip("'")
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    return "python" if base in PY_EXES else raw


def _perm_for_cmd(first: str, low: str) -> str:
    """按命令内容判断需要哪项权限，默认 code。"""
    if first.startswith("git"):
        return "git" if any(w in low for w in GIT_WRITE_WORDS) else "read"
    if first.startswith("pytest"):
        return "code"
    if first.startswith("python") or first.startswith("py"):
        return "train" if any(k in low for k in TRAIN_WORDS) else "code"
    # 默认不再当成只读：白名单里还有 npm / node 这类会写盘的命令，
    # 不认识的一律要求 code，避免"能改仓库"的门被一条新白名单词绕过去。
    if any(first.startswith(r) for r in READ_CMDS):
        return "read"
    return "code"


def _allowed(member: str, perm: str) -> bool:
    """read 是人人默认有的；其余查 roster.json 的 perms。"""
    if not member or perm == "read":
        return True
    try:
        import autonomy as _A  # noqa: PLC0415
        return bool(_A.can(member, perm))
    except Exception:  # noqa: BLE001
        return True


def _repo_rel(repo: Path, rel: str) -> Path:
    repo = Path(repo).resolve()
    rel = str(rel).strip().replace("\\", "/").lstrip("/")
    p = (repo / rel).resolve()
    if repo not in p.parents and p != repo:
        raise ValueError(f"越界路径：{rel}")
    return p


def _ps_argv(cmd: str) -> list[str]:
    """把命令交给 PowerShell 执行。

    必须用 -EncodedCommand：走 -Command 时，带引号的解释器路径（...\\User Data\\...
    \\python.exe）在二次解析里会被拆坏，报 Unexpected token。EncodedCommand 直接
    传 UTF-16LE base64，PowerShell 拿到的是完整字符串，不再重新切分。
    """
    enc = base64.b64encode(cmd.encode("utf-16-le")).decode("ascii")
    return ["powershell", "-NoProfile", "-NonInteractive", "-OutputFormat", "Text",
            "-EncodedCommand", enc]


def _quote_exe(cmd: str) -> str:
    r"""把首词的绝对路径 .exe 规范成 PowerShell 的调用写法 `& "C:\...\python.exe"`。

    两件事一起修：
    1) 路径带空格（...\\User Data\\...）必须加引号，否则被当成分隔符；
    2) PowerShell 里命令位置以引号开头会被当成字符串表达式，后面参数报
       `Unexpected token`，必须用调用运算符 & 起头。
    """
    s = cmd.lstrip()
    if s.startswith("&"):
        return cmd
    m = re.match(r'^"?([A-Za-z]:[^"]*?\.exe)"?(\s|$)', s)
    if not m:
        return cmd
    path = m.group(1)
    rest = s[len(m.group(0)) - (1 if m.group(2) else 0):]
    if " " not in path and '"' not in s[:len(path) + 2]:
        return cmd  # 无空格又没加引号，原样交给 PowerShell 就行
    return f'& "{path}"' + rest
    return cmd


def run_shell(cmd: str, repo: Path, tag: str = "", member: str = "") -> str:
    """成员申请在仓库目录跑一条命令：白名单 + 危险清单 + 权限 + 超时，结果回贴尾部。"""
    cmd = _quote_exe((cmd or "").strip())
    low = cmd.lower()
    if not cmd:
        return "### shell\\n[空命令]"
    if any(b in low for b in SHELL_DENY):
        journal("shell_denied", tag=tag, cmd=cmd[:200])
        return f"### shell {cmd}\n[拒绝] 命中危险命令清单"
    first = _norm_first(low)
    if not any(first.startswith(a) for a in SHELL_ALLOW):
        journal("shell_denied", tag=tag, cmd=cmd[:200])
        return (f"### shell {cmd}\n[拒绝] 不在白名单（允许：python/pytest/git/node/npm/"
                "dir/type/where/Get-ChildItem/Get-Content/Select-String/Test-Path）")
    need = _perm_for_cmd(first, low)
    if not _allowed(member, need):
        journal("shell_denied", tag=tag, member=member, need=need, cmd=cmd[:200])
        return (f"### shell {cmd}\n[无权限] 需要 {need} 权限；找墨岩（CTO）或知微（HR）开。"
                f"只读的 git status/log/diff 不需要 git 权限。")
    t0 = time.time()
    try:
        r = subprocess.run(_ps_argv(cmd),
                           cwd=str(repo), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=SHELL_TIMEOUT)
        rc, out = r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except subprocess.TimeoutExpired:
        journal("shell_run", tag=tag, cmd=cmd[:200], rc=-1, seconds=SHELL_TIMEOUT)
        return f"### shell {cmd}\n[超时] 超过 {SHELL_TIMEOUT} 秒被终止"
    except Exception as exc:  # noqa: BLE001
        journal("shell_run", tag=tag, cmd=cmd[:200], rc=-2, seconds=round(time.time() - t0, 1))
        return f"### shell {cmd}\n[执行失败] {exc}"
    journal("shell_run", tag=tag, cmd=cmd[:200], rc=rc, seconds=round(time.time() - t0, 1))
    tail = out[-SHELL_TAIL:] if out and len(out) > SHELL_TAIL else out
    hint = _diag_shell(out or "")
    return (f"### shell {cmd} exit={rc}\n```\n{tail or '(无输出)'}\n```"
            + (f"\n### 诊断（照着改，别再原样重跑）\n{hint}" if hint else ""))


def _diag_shell(out: str) -> str:
    """把最常见的失败翻成一句可执行修法，避免成员把 traceback 当交付物贴出去。"""
    tips: list[str] = []
    for mod in sorted(set(re.findall(r"NameError: name '(\w+)' is not defined", out))):
        if mod in ("os", "sys", "json", "re", "time", "subprocess", "shutil", "pathlib",
                   "datetime", "random", "math", "csv", "argparse", "hashlib", "tempfile"):
            tips.append(f"缺 `import {mod}`：脚本开头补上再跑（不是环境问题、也不是重跑能好）")
        else:
            tips.append(f"`{mod}` 未定义：先赋值/导入，再跑")
    for mod in sorted(set(re.findall(r"ModuleNotFoundError: No module named '([\w\.]+)'", out))):
        tips.append(f"缺依赖 `{mod}`：用本机已装的库替代，或先 pip 安装（装完写进 requirements）")
    if "SyntaxError" in out:
        line = re.search(r'line (\d+)', out)
        tips.append(f"语法错误（第 {line.group(1) if line else '?'} 行）：先 py_compile 通过再提交")
    if "FileNotFoundError" in out:
        tips.append("路径不存在：先用 [[list:]] 确认真实路径，别猜目录")
    if "UnicodeDecodeError" in out or "gbk" in out.lower():
        tips.append("编码问题：读文件显式写 encoding='utf-8'")
    if re.search(r"error: pathspec|not a git repository", out):
        tips.append("git 路径/仓库不对：先 [[shell:git rev-parse --show-toplevel]] 确认仓库根")
    if tips:
        tips.append("交付物里只写结论与真实文件路径，禁止把报错原样贴进 diff/报告")
    return "\n".join(f"- {t}" for t in tips)


TRAIN_SETTLE = 25          # 启动后等多少秒抓日志，让成员当场看到「真的跑起来了」
TRAIN_TAIL = 1400


def run_train(cmd: str, repo: Path, tag: str = "", member: str = "") -> str:
    """成员申请跑长任务（训练/评测/打包）：后台启动，立刻回 pid 与日志路径，不等跑完。

    需要 train 权限。日志写 team/logs/train-<tag>-<ts>.log，之后可用
    `[[shell:Get-Content <log> -Tail 40]]` 继续看进度。
    """
    cmd = _quote_exe((cmd or "").strip())
    low = cmd.lower()
    if not cmd:
        return "### train\n[空命令]"
    if any(b in low for b in SHELL_DENY):
        journal("train_denied", tag=tag, member=member, cmd=cmd[:200])
        return f"### train {cmd}\n[拒绝] 命中危险命令清单"
    first = _norm_first(low)
    if not any(first.startswith(a) for a in SHELL_ALLOW):
        journal("train_denied", tag=tag, member=member, cmd=cmd[:200])
        return f"### train {cmd}\n[拒绝] 不在可执行白名单"
    if not _allowed(member, "train"):
        journal("train_denied", tag=tag, member=member, cmd=cmd[:200])
        return f"### train {cmd}\n[无权限] 需要 train 权限；找墨岩（CTO）开"

    log_dir = Path(HERE) / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    safe = re.sub(r"[^0-9A-Za-z_.-]+", "_", f"{tag or 'train'}-{ts}")[:80]
    log = log_dir / f"train-{safe}.log"
    fh = open(log, "w", encoding="utf-8")  # noqa: SIM115
    # DETACHED_PROCESS 会让子进程脱离控制台，stdout 重定向失效——日志永远是空的。
    # 用 CREATE_NO_WINDOW：不弹窗、不抢焦点，但句柄继承正常，日志能落盘。
    flags = 0
    for name in ("CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW"):
        flags |= int(getattr(subprocess, name, 0) or 0)
    try:
        p = subprocess.Popen(
            _ps_argv(cmd),
            cwd=str(repo), stdout=fh, stderr=subprocess.STDOUT,
            creationflags=flags)
    except Exception as exc:  # noqa: BLE001
        fh.close()
        journal("train_run", tag=tag, member=member, cmd=cmd[:200], rc=-2)
        return f"### train {cmd}\n[启动失败] {type(exc).__name__}: {exc}"
    finally:
        try:
            fh.close()
        except Exception:  # noqa: BLE001
            pass

    # 登记 pid，便于主控/成员后续查活
    try:
        pidf = log_dir / "train-pids.json"
        rec = json.loads(pidf.read_text(encoding="utf-8")) if pidf.is_file() else {}
        rec[p.stem] = {"pid": p.pid, "cmd": cmd[:300], "member": member,
                       "tag": tag, "log": str(log), "started": ts}
        pidf.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass

    time.sleep(min(TRAIN_SETTLE, 25))
    alive = p.poll() is None
    try:
        body = log.read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        body = ""
    tail = body[-TRAIN_TAIL:] if len(body) > TRAIN_TAIL else body
    journal("train_run", tag=tag, member=member, cmd=cmd[:200], pid=p.pid, alive=alive)
    return (f"### train {cmd}\npid={p.pid} 状态={'运行中' if alive else f'已退出({p.poll()})'} "
            f"日志={log}\n```\n{tail or '(启动 25 秒内无输出)'}\n```")


def recall(mid: str, query: str, repo: Path, limit: int = 6) -> str:
    """本地长期记忆检索（默认按成员隔离）。

    只读三类：自己的私有记忆、`memory/shared/` 里别人自愿公开的结论摘要、
    团队通识 `memory/_team.md`；再叠加转录与仓库 docs。
    别人的私有记忆默认不读（cross_member_read=False），避免上下文互相污染。
    """
    terms = [t for t in re.split(r"\s+", (query or "").strip()) if t][:6]
    if not terms:
        return "### recall\n[空查询]"
    policy = memory_policy()
    cands: list[tuple[float, str, str]] = []

    def scan(path: Path, label: str, cap: int) -> None:
        try:
            body = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return
        blocks = [b for b in body.split("\n## ") if b.strip()]
        for b in blocks[-cap:]:
            score = sum(b.lower().count(t.lower()) for t in terms)
            if score:
                cands.append((score, label, re.sub(r"\s+", " ", b).strip()[:320]))

    mine = MEMORY / f"{mid}.md"
    if mine.exists():
        scan(mine, f"我的记忆/{mid}", 200)
    elif (MEMORY_LEGACY / f"{mid}.md").exists():
        scan(MEMORY_LEGACY / f"{mid}.md", f"我的记忆/{mid}（迁 D 前旧档）", 200)
    # 共享摘要：只有成员主动公开的结论，才允许别人读到
    shared_dir = MEMORY_SHARED
    if shared_dir.is_dir():
        for f in sorted(shared_dir.glob("*.md"))[:80]:
            label = f"共享摘要/{f.stem}" if f.stem != mid else f"我的公开摘要/{mid}"
            scan(f, label, 60)
    team_digest = MEMORY / str(policy.get("team_digest") or "_team.md")
    if team_digest.exists():
        scan(team_digest, "团队通识", 80)
    if bool(policy.get("cross_member_read")):
        for f in MEMORY.glob("*.md"):
            if f.stem in (mid, "_team"):
                continue
            scan(f, f"同事记忆/{f.stem}", 40)
    tfiles = sorted(TRANSCRIPTS.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True)[:40]
    for f in tfiles:
        scan(f, f"转录/{f.name}", 2)
    if repo and Path(repo).is_dir():
        for f in list(Path(repo).glob("docs/*.md"))[:40]:
            scan(f, f"文档/{f.name}", 3)
    cands.sort(key=lambda x: -x[0])
    if not cands:
        return f"### recall {query}\n[本地无命中]"
    journal("recall", member=mid, query=query[:80], hits=len(cands[:limit]),
            isolated=not bool(policy.get("cross_member_read")))
    out = [f"### recall {query}（{len(cands)} 段命中，取前 {limit}；仅本成员记忆+共享摘要）"]
    for score, label, text in cands[:limit]:
        out.append(f"- [{label}]（分 {score}）{text}")
    return "\n".join(out)


def memory_tail(mid: str, budget: int = 1200) -> str:
    """把成员最近几条记忆压成一小段，随任务贴进上下文（长期记忆的廉价入口）。"""
    p = MEMORY / f"{mid}.md"
    if not p.exists():
        return ""
    body = p.read_text(encoding="utf-8", errors="ignore")
    blocks = [b for b in body.split("\n## ") if b.strip()][-3:]
    if not blocks:
        return ""
    txt = "\n## ".join(blocks)[-budget:]
    return "\n\n【你最近的记忆（本地存档，供连续性参考）】\n## " + txt


def repo_observe(text: str, repo: Path, tag: str = "", member: str = "") -> str:
    """执行成员点名的只读工具：[[read:]][[list:]][[grep:]][[test:]]，把真实结果回贴。"""
    repo = Path(repo).resolve()
    reads = re.findall(r"\[\[read:([^\]\n]+)\]\]", text or "")
    lists = re.findall(r"\[\[list:([^\]\n]*)\]\]", text or "")
    greps = re.findall(r"\[\[grep:([^\]\n]+)\]\]", text or "")
    tests = re.findall(r"\[\[test:([^\]\n]+)\]\]", text or "")
    shells = re.findall(r"\[\[shell:([^\]\n]+)\]\]", text or "")
    trains = re.findall(r"\[\[train:([^\]\n]+)\]\]", text or "")
    ghs = re.findall(r"\[\[gh:([^\]\n]+)\]\]", text or "")
    gpus = re.findall(r"\[\[gpu:([^\]\n]+)\]\]", text or "")
    colabs = re.findall(r"\[\[colab:([^\]\n]+)\]\]", text or "")
    recalls = re.findall(r"\[\[recall:([^\]\n]+)\]\]", text or "")
    finds = re.findall(r"\[\[find:([^\]\n]+)\]\]", text or "")
    digests = re.findall(r"\[\[digest:([^\]\n]+)\]\]", text or "")
    fetchs = re.findall(r"\[\[fetch:([^\]\n]+)\]\]", text or "")
    searches = re.findall(r"\[\[(?:search|websearch):([^\]\n]+)\]\]", text or "")
    screens = re.findall(r"\[\[screen:([^\]\n]*)\]\]", text or "") or ([""] if "[[screen:]]" in (text or "") else [])
    looks = re.findall(r"\[\[(?:look|image):([^\]\n]+)\]\]", text or "")
    windows_l = ["1"] if "[[windows:" in (text or "") else []
    ssize = ["1"] if "[[ssize:" in (text or "") else []
    rems = re.findall(r"\[\[remember:([^\]\n]+)\]\]", text or "")
    mrds = re.findall(r"\[\[mrd:([^\]\n]+)\]\]", text or "")
    shops = re.findall(r"\[\[shop:([^\]\n]+)\]\]", text or "")
    # 成员很爱把工具写成 Markdown 围栏（```shell / ```bash），而调度器原先只认
    # [[tag:]] 单行标签，于是"我要跑测试"被当成普通文字、一轮白烧。
    # T149 在 03:07 的三轮就是这么废的：r1 给了 ```shell 围栏、r2 只写了一句
    # "先读文件"，obs 全空，最后判 blocked。这里把常见围栏也当工具调用收下。
    _txt = text or ""
    for _ft in ("shell", "bash", "powershell", "pwsh", "sh", "cmd", "console", "terminal"):
        for _m in re.finditer(r"```[ \t]*%s[ \t]*\n(.+?)```" % _ft, _txt, re.S | re.I):
            _cmd = _m.group(1).strip()
            if _cmd and _cmd not in shells:
                shells.append(_cmd)
    for _m in re.finditer(r"```[ \t]*(?:read|open|cat)[ \t]*:?[ \t]*\n?[ \t]*([^\s`\n]+)",
                          _txt, re.I):
        if _m.group(1) not in reads:
            reads.append(_m.group(1))
    if len(reads) > 2:
        reads = reads[:2]
    obs: list[str] = []
    for rel in reads:
        try:
            p = _repo_rel(repo, rel)
        except ValueError as exc:
            obs.append(f"### read {rel}\n[拒绝] {exc}")
            continue
        if not p.is_file():
            obs.append(f"### read {rel}\n[不存在]")
            continue
        body = p.read_text(encoding="utf-8", errors="replace")
        cut = body[:TOOL_READ_LIMIT]
        obs.append(f"### {rel}（{len(body)} 字）\n```\n{cut}\n```"
                   + ("\n（超长已截断）" if len(body) > len(cut) else ""))
    for rel in lists:
        try:
            p = _repo_rel(repo, rel or ".")
        except ValueError as exc:
            obs.append(f"### list {rel}\n[拒绝] {exc}")
            continue
        if not p.is_dir():
            obs.append(f"### list {rel}\n[不是目录]")
            continue
        names = []
        for f in sorted(p.iterdir()):
            if f.name in CODE_BLOCKED_PARTS or f.name == "__pycache__":
                continue
            names.append(f.name + ("/" if f.is_dir() else ""))
            if len(names) >= 80:
                break
        obs.append(f"### list {rel or '.'}\n" + " ".join(names))
    for pat in greps:
        try:
            rx = re.compile(pat)
        except re.error as exc:
            obs.append(f"### grep {pat}\n[正则错误] {exc}")
            continue
        hits: list[str] = []
        for f in repo.rglob("*"):
            if len(hits) >= 40:
                break
            if not f.is_file() or f.suffix.lower() not in TOOL_TEXT_EXT:
                continue
            if set(f.relative_to(repo).parts) & CODE_BLOCKED_PARTS:
                continue
            try:
                lines = f.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                continue
            for i, line in enumerate(lines, 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(repo).as_posix()}:{i}: {line.strip()[:160]}")
                    if len(hits) >= 40:
                        break
        obs.append(f"### grep {pat}\n" + ("\n".join(hits) if hits else "[无命中]"))
    for rel in tests:
        try:
            p = _repo_rel(repo, rel)
        except ValueError as exc:
            obs.append(f"### test {rel}\n[拒绝] {exc}")
            continue
        if not p.is_file() or not p.name.startswith("test_"):
            obs.append(f"### test {rel}\n[只允许 tests/test_*.py]")
            continue
        # 必须传完整路径：只给文件名时 pytest 在仓库根找不到 tests/ 下的文件，
        # 会以 "no tests ran" 退出，成员会误以为自己写的测试挂了。
        r = subprocess.run([_test_python(), "-m", "pytest", str(p), "-q"],
                           cwd=str(p.parent.parent), capture_output=True, text=True, timeout=600)
        tail = ((r.stdout or "") + (r.stderr or "")).strip()[-1200:]
        obs.append(f"### test {rel} exit={r.returncode}\n```\n{tail}\n```")
    for q in recalls:
        obs.append(recall(member, q, repo))
    # ---- 本地能力插件（长文/记忆索引/联网/截图/记笔记）----
    # 看屏三件套（screen/windows/ssize）按 gui 权限闸门：没这权限就不执行，只记 journal，
    # 免得每个成员都能随手把老板桌面截下来。
    if screens or windows_l or ssize:
        try:
            import autonomy as _A  # noqa: PLC0415
            _gui_ok = bool(member) and _A.can(member, "gui")
        except Exception:  # noqa: BLE001
            _gui_ok = True
        if not _gui_ok:
            journal("gui_denied", tag=tag, member=member)
            obs.append("### screen\n[无权限] 需要 gui（看屏）权限；找墨岩或知微开")
            screens, windows_l, ssize = [], [], []
    plugin_calls = {"find": finds, "digest": digests, "fetch": fetchs,
                    "windows": windows_l, "ssize": ssize,
                    "remember": rems, "mrd": mrds, "shop": shops}
    # 识屏/识图（2026-12-28 多模态升级）：屏幕走 OCR + 图像结构/人脸/二维码分析；
    # 本机图片走 [[look:路径|问题]]。只读，截下来的图留在 D 盘备查。
    if screens:
        try:
            import multimodal as _mm
            for q in screens[:2]:
                obs.append("### 屏幕\n" + _mm.see_screen(q or ""))
            journal("screen_ocr", tag=tag, member=member, n=len(screens))
        except Exception as exc:  # noqa: BLE001
            obs.append(f"### 屏幕\n[失败] {type(exc).__name__}: {exc}")
    if looks:
        try:
            import multimodal as _mm
            for spec in looks[:2]:
                parts = (spec.split("|", 1) + [""])[:2]
                obs.append("### 识图 " + parts[0].strip() + "\n" + _mm.see_image(parts[0].strip(), parts[1].strip()))
            journal("image_look_tool", tag=tag, member=member, n=len(looks))
        except Exception as exc:  # noqa: BLE001
            obs.append(f"### 识图\n[失败] {type(exc).__name__}: {exc}")
    if any(plugin_calls.values()):
        try:
            tp = plugin_layer()
            for name, args in plugin_calls.items():
                for a in args:
                    try:
                        obs.append(tp.run(name, a, plugin_ctx(member, repo)))
                    except Exception as exc:  # noqa: BLE001
                        obs.append(f"### {name} {a}\n[失败] {type(exc).__name__}: {exc}")
            journal("plugin_tool", tag=tag, member=member,
                    **{k: len(v) for k, v in plugin_calls.items()})
        except Exception as exc:  # noqa: BLE001
            obs.append(f"### 插件层不可用\n{type(exc).__name__}: {exc}")
    for q in searches:
        try:
            if str(HERE) not in sys.path:
                sys.path.insert(0, str(HERE))
            from plugins import websearch as _ws  # noqa: PLC0415
            hits = _ws.search_and_read(q, top=3)
            buf = []
            for h in hits:
                buf.append("- %s\n  %s\n  %s" % (h.get("title", ""), h.get("url", ""), str(h.get("text") or h.get("snippet") or "")[:500]))
            obs.append("### search %s\n%s" % (q, "\n".join(buf) if buf else "[无结果]"))
            journal("websearch", tag=tag, member=member, query=q[:120], results=len(hits))
        except Exception as exc:  # noqa: BLE001
            obs.append("### search %s\n[失败] %s: %s" % (q, type(exc).__name__, exc))
    for cmd in shells:
        obs.append(run_shell(cmd, repo, tag=tag, member=member))
    for cmd in trains:
        obs.append(run_train(cmd, repo, tag=tag, member=member))
    for cmd in ghs:
        try:
            import github_ops  # noqa: PLC0415
            obs.append(github_ops.run(cmd, can=_allowed, tag=tag, member=member))
            journal("gh_action", tag=tag, member=member, cmd=cmd[:160])
        except Exception as exc:  # noqa: BLE001
            obs.append(f"### gh {cmd}\n[层不可用] {type(exc).__name__}: {exc}")
    for cmd in gpus:
        try:
            import kaggle_ops  # noqa: PLC0415
            obs.append(kaggle_ops.run(cmd, can=_allowed, tag=tag, member=member))
            journal("gpu_action", tag=tag, member=member, cmd=cmd[:160])
        except Exception as exc:  # noqa: BLE001
            obs.append(f"### gpu {cmd}\n[层不可用] {type(exc).__name__}: {exc}")
    for cmd in colabs:
        try:
            import colab_ops  # noqa: PLC0415
            obs.append(colab_ops.run(cmd, can=_allowed, tag=tag, member=member))
            journal("colab_action", tag=tag, member=member, cmd=cmd[:160])
        except Exception as exc:  # noqa: BLE001
            obs.append(f"### colab {cmd}\n[层不可用] {type(exc).__name__}: {exc}")
    if obs:
        journal("repo_tools", tag=tag, read=len(reads), list=len(lists),
                grep=len(greps), test=len(tests), shell=len(shells), train=len(trains),
                gh=len(ghs), gpu=len(gpus), colab=len(colabs),
                recall=len(recalls), find=len(finds), digest=len(digests), fetch=len(fetchs))
    # 工具结果卸载（2026-12-27）：一次 read/grep 动辄上万字，全量回贴进去，
    # 下一轮模型就在长文本里"看花"——把结论当成另一份文件的内容。长结果落盘，
    # 上下文只留尾巴 1800 字 + 全文路径指针，要细节再 [[read:]] 指定段。
    merged = "\n\n".join(obs)
    if len(merged) > 1800 and bool(usage_cfg().get("context_v2", True)):
        try:
            import context as _ctx
            return _ctx.offload(f"{tag or 'tool'}-{member or 'x'}", merged, keep=1800)
        except Exception as exc:  # noqa: BLE001
            journal("tool_offload_fail", tag=tag, err=repr(exc)[:160])
    return merged


def plugin_layer():
    """按需加载本地能力插件层（在仓库 scripts/team_plugins 下，由 git 管版本）。"""
    global _PLUGINS
    if _PLUGINS is not None:
        return _PLUGINS
    sys.path.insert(0, str(Path(CODE_ROOT) / "scripts"))
    import team_plugins  # noqa: PLC0415
    _PLUGINS = team_plugins
    return _PLUGINS


_PLUGINS = None


def plugin_ctx(member: str = "", repo: Path | None = None) -> dict:
    return {"repo": Path(repo or CODE_ROOT), "team": HERE, "member": member}


def write_files(text: str, repo: Path, backups: dict, created: list) -> list[Path]:
    targets = code_targets(text)
    stamp_dir = CODE_BACKUP / datetime.now().strftime("%Y%m%d-%H%M%S")
    out: list[Path] = []
    # 补丁式改码：```patch:路径 围栏，按上下文定位改，不再整份重写（省 token、防行粘连）
    patches = re.findall(r"```patch:([^\n`]+)\n(.*?)```", text or "", re.S)
    if patches:
        tp = plugin_layer()
        for rel, diff in patches:
            p = _repo_rel(repo, rel.strip())
            if p not in backups:
                if p.exists():
                    bdir = stamp_dir / Path(rel.strip()).parent
                    bdir.mkdir(parents=True, exist_ok=True)
                    bak = bdir / (Path(rel.strip()).name + ".bak")
                    bak.write_bytes(p.read_bytes())
                    backups[p] = bak
                else:
                    backups[p] = None
                    created.append(p)
            original = p.read_text(encoding="utf-8") if p.exists() else ""
            hunks = tp.patcher.parse_diff(diff)
            if not hunks:
                raise RuntimeError(f"{rel}：```patch:``` 里没有 @@ 块，未改动仓库")
            try:
                merged, n = tp.patcher.apply_hunks(original, hunks)
            except ValueError as exc:
                raise RuntimeError(f"{rel} {exc}；未改动仓库") from exc
            if p.suffix == ".py":
                try:
                    compile(merged, str(p), "exec")
                except SyntaxError as exc:
                    raise RuntimeError(f"{rel} 补丁后语法错误：{exc}，未改动仓库") from exc
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(merged, encoding="utf-8")
            journal("patch_applied", file=rel.strip(), hunks=n)
            out.append(p)
    for rel, body in targets:
        p = _repo_rel(repo, rel)
        if p not in backups:
            if p.exists():
                bdir = stamp_dir / Path(rel).parent
                bdir.mkdir(parents=True, exist_ok=True)
                bak = bdir / (Path(rel).name + ".bak")
                bak.write_bytes(p.read_bytes())
                backups[p] = bak
            else:
                backups[p] = None
                created.append(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
        out.append(p)
    return out


def _test_python() -> str:
    """挑一个真能跑 pytest 的解释器。

    调度器自己跑在沙箱 3.13 上，那里没装 pytest——用它做落盘校验，所有测试都会以
    「No module named pytest」失败，成员辛苦产出的代码被整批回滚（T149 就是这样白干）。
    """
    for cand in (r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe",
                 r"C:\Python311\python.exe"):
        if Path(cand).is_file():
            return cand
    return sys.executable


def _pytest_failed(rc: int, out: str) -> bool:
    """pytest 退出码判定。

    坑：整模块被 pytest.importorskip 跳过时（缺 torch 这类可选依赖），pytest 返回 5
    （NO_TESTS_COLLECTED），stdout 只有 "1 skipped"。早期把它当失败，导致成员写对的
    代码被整批回滚（T223 就死在这）。跳过不是失败，只有真的 error/failed 才算。
    """
    if rc == 0:
        return False
    low = (out or "").lower()
    if rc == 5 and "skipped" in low and "failed" not in low and "error" not in low:
        return False
    return True


def validate_paths(paths: list[Path]) -> tuple[list[str], list[str], list[str]]:
    problems: list[str] = []
    checked: list[str] = []
    tested: list[str] = []
    pyexe = _test_python()
    for p in paths:
        if p.suffix == ".py":
            r = subprocess.run([pyexe, "-m", "py_compile", str(p)],
                               capture_output=True, text=True, timeout=120)
            checked.append(p.name)
            if r.returncode != 0:
                problems.append(f"py_compile 失败 {p.name}: {(r.stderr or r.stdout).strip()[:400]}")
        if p.parent.name == "tests" and p.name.startswith("test_"):
            # 这里必须传完整路径：只传文件名的话 pytest 在仓库根找不到 tests/ 下的文件，
            # 会以“no tests ran”退出，团队代码任务会被误判失败（T118/T136/T140 都栽在这）。
            r = subprocess.run([pyexe, "-m", "pytest", str(p), "-q"],
                               cwd=str(p.parent.parent), capture_output=True, text=True, timeout=600)
            tested.append(p.name)
            _out = (r.stdout or r.stderr or "")
            if _pytest_failed(r.returncode, _out):
                problems.append(f"测试失败 {p.name}: {_out.strip()[-600:]}")
    return problems, checked, tested


def rollback(backups: dict, created: list) -> None:
    for p, bak in backups.items():
        if bak is None:
            if p.exists():
                p.unlink()
        else:
            p.write_bytes(bak.read_bytes())


def run_code_agent(t: dict, brief: str) -> tuple[str, dict]:
    """代码任务的读写循环：成员边读边写，调度器每轮落盘并回贴工具结果，最后统一校验/回滚。"""
    repo = Path(CODE_ROOT).resolve()
    deadline = time.time() + CODE_DEADLINE
    backups: dict = {}
    created: list = []
    changed: list = []
    rounds = 0
    prompt = brief + (
        "\n\n【读写权限】调度器代你执行读写工具，最多 %d 轮：\n"
        "  [[read:相对路径]] 读整份文件（单文件上限 %d 字）\n"
        "  [[list:相对目录]] 列目录\n"
        "  [[grep:正则]] 全仓搜代码/文档（最多 40 条）\n"
        "  [[test:相对路径]] 跑 tests/test_*.py\n"
        "  [[recall:关键词]] 检索你自己的长期记忆+同事记忆+最近转录（本地，不联网）\n"
        "  [[find:查询词]] 本地记忆索引（记忆/转录/journal/docs 全文检索，带 IDF 打分，零成本）\n"
        "  [[digest:相对路径]] 长文本地摘要（md/txt/py/log/docx/xlsx/pdf/html，抽大纲+关键句，不调模型）\n"
        "  [[mrd:命令 参数]] 大模型研发（真跑、本地、零 token）：\n"
        "       mrd:corpus 语料体检 ｜ mrd:tok vocab=760 分词检查 ｜ mrd:quant bits=4 量化压缩与误差\n"
        "       mrd:ckpt 检查点体检 ｜ mrd:train steps=10 小步真训练 ｜ mrd:eval n=200 验证集 loss\n"
        "  [[fetch:url]] 取网页/接口文档正文（限 200KB，1 天缓存，拒内网；查不到就说不确定，别编）\n"
        "  [[screen:]] 截屏+OCR+图像结构（存 D:\\AmikaNG\\artifacts\\screen\\）｜[[look:图片路径|关注点]] 识图（OCR+人脸/二维码/主色）｜[[windows:]] 列窗口 ｜[[ssize:]] 取分辨率\n"
        "  [[remember:一句话结论]] 写进你自己的长期记忆（跨任务可见）\n"
        "  [[shell:命令]] 在本机仓库目录跑一条命令（白名单：python/pytest/git/node/npm/dir/type/Get-ChildItem/Get-Content/Select-String；危险命令被拒）\n"
        "【格式硬规则】工具一律写成上面这种单行 [[标签:参数]]，一封回复里可以写多条；"
        "**不要**用 ```shell 围栏包命令（围栏只留给 file:/patch: 落盘），"
        "也不要只写“我准备去读文件”这种空话——不写标签就等于这一轮什么都没做。\n"
        "改已有文件：优先给 ```patch:相对路径 的 unified diff（@@ 块，前面带 3 行上下文）；整份替换才用 ```file:。"
        "两个文件不要写成一块，一个文件一个围栏。\n"
        "本轮写入立即落盘，下一轮可用 [[read:]] 复核。\n"
        "任务完成后给结论、不再请求工具；校验失败会整批回滚。路径相对仓库根：%s"
        % (CODE_MAX_ROUNDS, TOOL_READ_LIMIT, repo)
    )
    text = ""
    problems: list[str] = []
    checked: list[str] = []
    tested: list[str] = []

    def _rel_changed() -> list[str]:
        """报告里只能放字符串：之前超时分支直接返回 Path 列表，json.dumps 报
        「WindowsPath is not JSON serializable」，真正原因被吞成「落盘失败」。"""
        return [str(p.relative_to(repo)).replace("\\", "/") for p in changed]

    for i in range(CODE_MAX_ROUNDS):
        rounds = i + 1
        if time.time() > deadline:
            journal("code_deadline", task=t["id"], rounds=rounds)
            return ("超时：代码任务超过 %d 秒未完成，本轮放弃（已写入的文件保留，待下轮自愈）"
                    % CODE_DEADLINE, {"files": _rel_changed(), "rounds": rounds, "tested": tested})
        try:
            cmodel = (MEMBERS.get(t["owner"]) or {}).get("code_model") or ""
            # GLM 是重推理模型：思考会吃掉 token 导致 content 为空（finish=length），
            # 它的上下文窗口够大，给到 16000；其他模型给 6000——实测 9000 时
            # deepseek 在 1.4 万 token 的 prompt 下会返回空回复(finish=length)。
            mt = 16000 if cmodel.startswith("glm") else 6000
            # 代码任务要给足只读快照：train.py 这类 500 行文件按 4000 字截断后，
            # 成员会以"快照不完整"为由拒绝动笔（T150 第一次就是这么卡的），
            # 白烧一轮。改成单文件 16k 字、总 32k 字，够它看完一个主文件再带一个参照文件。
            text = dispatch_guarded(t["owner"], prompt, tag=f"{t['id']}-r{rounds}",
                                    max_tokens=mt, read_budget=14000, read_per_file=9000,
                                    system_extra=CODE_SYSTEM, retries=1, timeout=CODE_TIMEOUT,
                                    max_models=3, model=cmodel, wall=CODE_TIMEOUT + 40)
        except RuntimeError as exc:
            journal("code_wall_abort", task=t["id"], rounds=rounds, err=str(exc)[:160])
            return (f"模型调用超时/失败：{exc}", {"files": _rel_changed(), "rounds": rounds,
                                                  "tested": tested})
        try:
            changed.extend(write_files(text, repo, backups, created))
        except (RuntimeError, ValueError) as exc:
            problems = [str(exc)]
            journal("write_rejected", task=t["id"], rounds=rounds, err=str(exc)[:200])
            prompt = (f"落盘被拒（调度器真实原因）：{exc}\n\n"
                      "这不是让你停下，而是让你换个写法：按上面这句话改文件路径或修语法，"
                      "然后重新给 ```file: 或 ```patch: 围栏。仓库里其它已允许的目录照常可写。")
            continue
        if changed:
            problems, checked, tested = validate_paths(changed)
            if not problems:
                break
            prompt = ("校验没通过（调度器真实执行结果）：\n" + "\n".join(problems)[:1500]
                      + "\n\n请按报错修好，重新给受影响文件的整份内容（```file:），不要只解释。")
            continue
        obs = repo_observe(text, repo, tag=t["id"], member=t["owner"])
        if not obs:
            # 既没落盘也没请求工具 = 空转一轮。以前这里直接 break，导致"只表态不给代码"
            # 的回复立刻判死（T150 前两轮就是这么废的）。给一次明确的推回再继续。
            if rounds >= CODE_MAX_ROUNDS:
                break
            prompt = ("你这一轮既没有给 ```file:/```patch: 落盘，也没有请求工具，仓库没有任何改动。\n"
                      "现在只有两条路：① 直接给改动（已有源码就动手，不要再要求确认）"
                      "② 明确写 blocked + 缺哪个具体符号（函数名/字段名）。\n"
                      "禁止只复述代码结构。")
            continue
        _must_write = rounds >= 2
        prompt = ("工具返回（调度器执行的真实结果）：\n" + obs +
                  "\n\n继续：要更多文件就用 [[read:]]/[[list:]]/[[grep:]]；改代码给 ```file: 整份文件；"
                  "改完可用 [[test:]] 自测；确认完成后给最终结论。"
                  + ("\n\n【本轮硬要求】你已经读过文件了，**这一轮必须给出至少一个 ```file: 或 ```patch: 围栏**。"
                     "再只读不写，本轮判为失败，任务直接打回。宁可先落一版、下一轮再改，也不要继续读。"
                     if _must_write else ""))
    if not changed:
        rollback(backups, created)
        raise RuntimeError("没有产生任何 ```file: 或 ```patch: 写入，未改动仓库")
    if problems:
        rollback(backups, created)
        journal("code_rollback", tag=t["id"], files=[str(p) for p in changed], problems=problems)
        raise RuntimeError("代码校验未通过，已回滚：" + " | ".join(problems)[:800])
    report = {
        "files": [str(p.relative_to(repo)).replace("\\", "/") for p in changed],
        "created": [str(p.relative_to(repo)).replace("\\", "/") for p in created],
        "compile_checked": checked,
        "tests_run": tested,
        "rounds": rounds,
    }
    # 入库：先过审核（CTO/白露看 diff），通过才 git add/commit/push 到 main；
    # 驳回就回滚工作区并把任务打回 pending，让作者带着驳回理由重做。
    rel_files = report["files"]
    ok, note = autonomy.land_with_review(
        repo, t, rel_files, t["owner"],
        f"feat({t['id']}): {t.get('title', '')[:60]}")
    report["landing"] = note
    if not ok:
        rollback(backups, created)
        journal("code_rejected", tag=t["id"], note=note[:300])
        raise RuntimeError("审核驳回，已回滚：" + note)
    journal("code_applied", tag=t["id"], **report)
    return text, report


def run_task(t: dict) -> None:
    t["status"] = "doing"
    t["started"] = now()

    def _mark_doing(b):
        for x in b["tasks"]:
            if x["id"] == t["id"]:
                x["status"] = "doing"
                x["started"] = t["started"]

    patch_board(_mark_doing)
    code_mode = str(t.get("mode") or "text") == "code"
    if not code_mode and requires_landing(t):
        code_mode = True
        t["landing_gate"] = "全员落盘硬规 2026-12-27"
        journal("landing_force_code", tag=t.get("id"), owner=t.get("owner"))
    if code_mode and not _allowed(str(t.get("owner") or ""), "code"):
        # 派单派错人不该炸任务：降级为方案制并在看板记明，谁该接这条一目了然
        code_mode = False
        t["mode"] = "text"
        t["perm_note"] = f"owner={t.get('owner')} 无 code 权限，已降级为方案制"
        journal("perm_downgrade", tag=t.get("id"), owner=t.get("owner"), action="code->text")
    brief = task_brief(t)
    # 写作/设计技能注入：任务涉及成文成稿或界面时，把本地已装技能（去 AI 味/学术/人格/设计）的
    # 用法与要点带进简报，成员不用猜「有没有工具可用」。异常一律吞掉，绝不让技能库拖垮派单。
    try:
        import skills_lib as _SL
        _sk = _SL.for_prompt(f"{t.get('title','')}\n{t.get('detail','')}")
        if _sk:
            brief += _sk
            journal("skills_injected", task=t.get("id"), chars=len(_sk))
    except Exception as _exc:  # noqa: BLE001
        journal("skills_inject_failed", task=t.get("id"), err=repr(_exc)[:160])
    if code_mode:
        brief += (
            "\n\n【代码任务】你要直接产出可落盘的完整文件代码，调度器写进仓库并做语法/测试校验，"
            "不过就整批回滚。只能改 "
            + ", ".join(CODE_ALLOWED_ROOTS)
            + f" 下的文件，单次最多 {CODE_MAX_FILES} 个；不得改 data/、runtime/、.git/、构建产物。"
            "新增行为必须同时给对应测试文件；没把握就说做不到，禁止编造没看到的接口或行号。"
        )
    extra = ""
    if code_mode:
        try:
            text, report = run_code_agent(t, brief)
            extra = "\n\n== 落盘报告 ==\n" + json.dumps(report, ensure_ascii=False, indent=2, default=str)
        except Exception as exc:  # noqa: BLE001
            rejected = "审核驳回" in str(exc) or "确定性闸驳回" in str(exc)
            cur = {}
            try:
                for x in load_board()["tasks"]:
                    if x["id"] == t["id"]:
                        cur = dict(x)
                        break
            except Exception:  # noqa: BLE001
                cur = {}
            auto_note = ("\n\n【自动裁决·降级为诊断方案】本题代码落地连续 3 次没通过，不再阻塞转人工："
                         "本轮只交付一份落盘文档（docs/ 下 .md），写清根因、证据、最小修复方案与验证步骤；"
                         "不要改源码；评审通过即按方案验收。")
            if rejected:
                n = int(cur.get("rejects") or 0) + 1
                downgrade = n >= 3
                upd = {"status": "pending", "finished": now(), "rejects": 0 if downgrade else n}
                if downgrade:
                    upd["auto_downgraded"] = int(cur.get("auto_downgraded") or 0) + 1
                    upd["mode"] = "text"
                    old_title = str(cur.get("title") or t.get("title") or "")
                    if not old_title.startswith("诊断｜"):
                        upd["title"] = ("诊断｜" + old_title)[:120]
                    old_detail = str(cur.get("detail") or "")
                    if "【自动裁决·降级为诊断方案】" not in old_detail:
                        upd["detail"] = (old_detail + auto_note)[:4000]
                    upd["result"] = (f"== 自动裁决·降级为诊断方案 ==\n连续 3 次审核驳回，自动改交诊断/最小修复方案。"
                                     f"上次原因：{exc}")[:4000]
                    journal("auto_adjudicated", task=t["id"], owner=t.get("owner"), rejects=n, mode="diagnose")
                    print(f"↺ {t['id']} 连续 {n} 次驳回 → 自动降级为诊断方案（不转人工）")
                else:
                    upd["result"] = (f"== 被打回（第 {n} 次）==\n{exc}")[:4000]
                    journal("rejected_retry", task=t["id"], owner=t.get("owner"), rejects=n)
                    print(f"× {t['id']} 被打回重做（第 {n} 次）：{exc}")
                upd["blocked_reason"] = None
            else:
                n = int(cur.get("fail_retries") or 0) + 1
                downgrade = n >= 3
                upd = {"status": "pending", "finished": now(), "fail_retries": 0 if downgrade else n}
                if downgrade:
                    upd["auto_downgraded"] = int(cur.get("auto_downgraded") or 0) + 1
                    upd["mode"] = "text"
                    old_title = str(cur.get("title") or t.get("title") or "")
                    if not old_title.startswith("诊断｜"):
                        upd["title"] = ("诊断｜" + old_title)[:120]
                    old_detail = str(cur.get("detail") or "")
                    if "【自动裁决·降级为诊断方案】" not in old_detail:
                        upd["detail"] = (old_detail + auto_note)[:4000]
                    upd["result"] = (f"== 自动裁决·降级为诊断方案 ==\n连续 3 次落盘失败，自动改交诊断/最小修复方案。"
                                     f"上次原因：{exc}")[:4000]
                    journal("auto_adjudicated", task=t["id"], owner=t.get("owner"), fails=n, mode="diagnose")
                    print(f"↺ {t['id']} 连续 {n} 次落盘失败 → 自动降级为诊断方案（不转人工）")
                else:
                    upd["result"] = (f"== 落盘失败（第 {n} 次）==\n{exc}")[:4000]
                    journal("land_failed_retry", task=t["id"], owner=t.get("owner"), fails=n)
                    print(f"× {t['id']} 落盘失败重做（第 {n} 次）：{exc}")
                upd["blocked_reason"] = None

            def _fn(b, tid=t["id"], upd=upd):
                for x in b["tasks"]:
                    if x["id"] == tid:
                        for k, v in upd.items():
                            if v is None:
                                x.pop(k, None)
                            else:
                                x[k] = v

            patch_board(_fn)
            return
    else:
        # 长输出任务（研发/创造/开发/经营）实际要 8-11 分钟，300s 墙钟会把它们全砍掉，
        # 表现为「跑完没产物 → 两次驳回 → blocked」。按任务类型给墙钟。
        _long = str(t.get("title", "")).startswith(("研发｜", "创造｜", "开发｜", "经营｜"))
        _wall = 900 if _long else 360
        text = dispatch_guarded(t["owner"], brief, tag=f"{t['id']}-{t['title']}", wall=_wall)
        # 成员在回复里写的 [[shell:]] / [[train:]] / [[gh:]] 必须真的执行，并把回执再喂回去。
        # 不做这一步，成员永远只能写「待回执」，权限下放等于没下放（T218/T219 就是这样卡住的）。
        obs_all, issued = [], set()
        for rnd in range(2):
            to_run = text
            if issued:
                for pat in (r"\[\[shell:([^\]\n]+)\]\]", r"\[\[train:([^\]\n]+)\]\]",
                            r"\[\[gh:([^\]\n]+)\]\]", r"\[\[gpu:([^\]\n]+)\]\]",
                            r"\[\[colab:([^\]\n]+)\]\]"):
                    to_run = re.sub(
                        pat,
                        lambda mm: "" if mm.group(1).strip() in issued else mm.group(0),
                        to_run)
            obs = repo_observe(to_run, Path(CODE_ROOT), tag=f"{t['id']}-r{rnd + 1}",
                               member=t["owner"])
            if not obs.strip():
                break
            obs_all.append(obs)
            for mm in re.finditer(r"\[\[(?:shell|train|gh|gpu|colab):([^\]\n]+)\]\]", to_run):
                issued.add(mm.group(1).strip())
            follow = (brief[:6000]
                      + "\n\n== 你上一轮写的指令已由调度器真实执行，回执如下 ==\n" + obs
                      + "\n\n请基于上面真实输出给最终结论：结论先行；能贴的数字/输出原样贴；"
                        "不要重复发起同一条指令（调度器已跳过重复项）；仍拿不到的项写「未拿到 + 原因」。")
            try:
                text = dispatch_guarded(t["owner"], follow,
                                        tag=f"{t['id']}-{rnd + 2}", wall=300)
            except Exception as exc:  # noqa: BLE001
                journal("follow_round_failed", tag=t["id"], round=rnd + 2, err=str(exc)[:160])
                break
        if obs_all:
            extra += "\n\n== 执行回执（调度器实跑）==\n" + "\n\n".join(obs_all)
        # 文本类任务也把改动/派活/私信/开会真执行掉（以前只能靠 PMO 手工搬运）
        notes = autonomy.act(text, t["owner"], t, repo=CODE_ROOT)
        if notes:
            extra += "\n\n== 自治动作执行结果 ==\n" + "\n".join(notes)
        if not code_mode and requires_landing(t):
            _ab = re.findall(r"```file:([^\n`]+)\n(.*?)```", text or "", re.S)
            if not _ab:
                tries = int(t.get("tries") or 0) + 1
                new_status = "pending" if tries < 3 else "blocked"
                def _acad_fn(b):
                    for x in b["tasks"]:
                        if x["id"] != t["id"]:
                            continue
                        x["status"] = new_status
                        x["tries"] = tries
                        x["result"] = ("【未落盘·不验收】科研/学术任务必须真正落盘：本轮回复没有 ```file: 文件块，磁盘无交付物。\n\n" + (text or "")[:800])[:4000]
                patch_board(_acad_fn)
                journal("academic_no_landing", task=t["id"], owner=t["owner"], tries=tries, status=new_status)
                print(f"× {t['id']} 未落盘不验收（{MEMBERS[t['owner']]['name']}）第 {tries} 次 → {new_status}")
                return
    def _finish(t, status, result):
        def _fn(b):
            for x in b["tasks"]:
                if x["id"] == t["id"]:
                    x["status"] = status
                    x["result"] = result
                    x["finished"] = now()
        patch_board(_fn)

    # 假完成闸门：模型 429/超时不是"做完了"。以前这类失败也被标 done，看板虚高、
    # 真正的开发线一个产物都没有（2026-12-26 实测 T472 就是这样 done 的）。
    head = str(text or "").lstrip()
    if head.startswith(("模型调用超时/失败", "超时：", "落盘被拒")):
        tries = int(t.get("tries") or 0) + 1
        new_status = "pending" if tries < 3 else "blocked"
        def _fail_fn(b):
            for x in b["tasks"]:
                if x["id"] != t["id"]:
                    continue
                x["status"] = new_status
                x["tries"] = tries
                x["result"] = ("【未完成·已退回】%s\n\n%s" % (head[:200], str(extra or "")))[:4000]
                if new_status == "blocked":
                    x["finished"] = now()
                else:
                    x.pop("finished", None)
        patch_board(_fail_fn)
        journal("false_done_blocked", task=t["id"], owner=t["owner"], tries=tries,
                status=new_status, err=head[:160])
        print(f"× {t['id']} 未完成（{MEMBERS[t['owner']]['name']}）第 {tries} 次失败 → {new_status}")
        return
    _finish(t, "done", (text[:4000] + extra)[:6000])
    print(f"√ {t['id']} 完成（{MEMBERS[t['owner']]['name']}）{('·已落盘' if extra else '')}")
    # 复盘：每条任务结束由本人写 4 行（卡在哪、下次怎么更快），进 retro/ 和长期记忆
    if not t.get("no_retro"):
        try:
            rp = autonomy.retro(t, text, t["owner"])
            print(f"  复盘：{rp.name}")
        except Exception as e:  # noqa: BLE001
            journal("retro_fail", task=t["id"], err=str(e)[:120])


# T542：每个任务收工落一条真实 trace（模型输出/用量由 call_model 自动登记）。
# 用包装而不是改 run_task 主体：分支多、异常多，改主体风险远大于包一层 finally。
_run_task_impl = run_task


def run_task(t: dict) -> None:  # noqa: F811
    try:
        import trace_recorder as _tr
    except Exception:  # noqa: BLE001  trace 不可用也要照常干活
        return _run_task_impl(t)
    rec = _tr.Recorder(
        f"task_{t.get('id')}",
        task=str(t.get("id") or ""),
        owner=str(t.get("owner") or ""),
        note=str(t.get("title") or "")[:80],
    )
    rec.__enter__()
    _tr.set_current(rec)
    try:
        _run_task_impl(t)
    finally:
        _tr.set_current(None)
        try:
            rec.finish()
        except Exception:  # noqa: BLE001
            pass
        # 任务收工按真实结果改本人情绪（落盘→抬、打回→压、超时→涨压力）
        try:
            import mood as _mood
            final = None
            for x in load_board()["tasks"]:
                if x["id"] == t["id"]:
                    final = x
                    break
            if final:
                _mood.note_after(
                    str(final.get("owner") or t.get("owner") or ""),
                    str(final.get("status") or ""),
                    str(final.get("title") or "")[:60],
                    int(final.get("rejects") or 0),
                    int(final.get("tries") or 0),
                )
        except Exception as exc:  # noqa: BLE001
            journal("mood_after_fail", task=t.get("id"), err=repr(exc)[:160])


def cmd_work(a) -> None:
    done = 0
    for _ in range(a.max):
        b = load_board()
        pend = [t for t in b["tasks"] if t["status"] == "pending"
                and (not a.member or t["owner"] == a.member)]
        if not pend:
            print("没有待办")
            break
        pend.sort(key=lambda t: (t.get("priority", 3), t["id"]))
        t = pend[0]
        print(f"→ {t['id']} 交给 {MEMBERS[t['owner']]['name']}：{t['title']}")
        try:
            run_task(t)
            done += 1
        except Exception as e:  # noqa: BLE001
            b = load_board()
            for x in b["tasks"]:
                if x["id"] == t["id"]:
                    x["status"] = "blocked"
                    x["result"] = str(e)
            save_board(b)
            journal("task_failed", task=t["id"], error=str(e))
            print(f"× {t['id']} 失败：{e}")
    print(f"本轮完成 {done} 条")


def cmd_ask(a) -> None:
    """一问一答，但允许成员点一次工具：它发出 [[find:]]/[[mrd:ckpt]] 这类指令时，
    调度器真执行并把结果回贴，让它基于真实数据收尾——否则成员只能空口说"等结果"。"""
    text = dispatch(a.member, a.question, tag="ask")
    obs = repo_observe(text, Path(CODE_ROOT), tag="ask", member=a.member)
    if obs:
        text = dispatch(a.member,
                        f"{a.question}\n\n工具返回（调度器执行的真实结果，不要再请求工具）：\n{obs}"
                        "\n\n基于上面的真实数据直接给结论，拿不到的就写“拿不到”。",
                        tag="ask", max_tokens=1600)
    print(text)


def cmd_discuss(a) -> None:
    ids = [s.strip() for s in a.members.split(",") if s.strip()] or ["moyan", "qinglan", "xuanpu"]
    rounds = a.rounds
    history: list[str] = []
    for r in range(rounds):
        for mid in ids:
            m = MEMBERS[mid]
            ctx = f"议题：{a.topic}\n\n已有发言：\n" + ("\n\n".join(history) if history else "（你是第一个发言）")
            ctx += ("\n\n请给出你的判断与理由；如果不同意前面的人，直接点名并说明为什么。"
                    if r else "\n\n请先给结论，再给 2-4 条理由和可执行下一步。")
            reply = dispatch(mid, ctx, tag=f"discuss-r{r + 1}")
            history.append(f"### {m['name']}（{m['post']}）\n{reply}")
            print(f"—— {m['name']} 已发言")
    out = DAILY / f"discuss-{stamp()}.md"
    out.write_text(f"# 讨论：{a.topic}\n\n" + "\n\n".join(history) + "\n", encoding="utf-8")
    print(f"讨论纪要：{out}")


def cmd_files(a) -> None:
    """点名让某个成员读几个真实文件（只读），然后回答一个问题。"""
    q = a.question or "请阅读下列文件，指出你看到的关键事实（引用原文/行号），并给出下一步可执行动作；没看到的不要编。"
    prompt = q + "\n\n请重点看这些文件：" + "、".join(a.paths)
    if not readonly_files(prompt, budget=45000, max_files=8, per_file=15000):
        print("没认出任何可读文件（路径要存在且落在代码仓/项目目录内）：" + "、".join(a.paths))
        return
    # 点名读文件时放宽额度：单文件 15000 字、总 45000 字，避免关键实现被截掉
    print(dispatch(a.member, prompt, tag="files", read_budget=45000, read_per_file=15000))


def cmd_meeting(_a) -> None:
    # 站会前先自检：老板 2026-12-27 要求"这类问题让团队自己查自己修"。
    # 自检放在站会之前，日报里才有"机器先查到了什么、修了什么"，而不是等人追问。
    selfcheck_md = ""
    try:
        sc = HERE / "ops" / "selfcheck.py"
        if sc.exists():
            r = subprocess.run([sys.executable, str(sc), "--fix", "--quiet"],
                               cwd=str(HERE), capture_output=True, text=True, timeout=600)
            rep = Path(r"D:\AmikaNG\docs\team") / f"自检-{datetime.now():%Y-%m-%d}.md"
            if rep.exists():
                selfcheck_md = rep.read_text(encoding="utf-8", errors="ignore")
            journal("selfcheck_in_meeting", rc=r.returncode, md=str(rep) if rep.exists() else "")
    except Exception as exc:  # noqa: BLE001  自检坏了不能挡站会
        journal("selfcheck_in_meeting_fail", err=repr(exc)[:160])
    parts = []
    for m in CFG["members"]:
        q = ("今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 "
             "③ 接下来 24 小时要做什么。不超过 200 字。")
        try:
            reply = dispatch(m["id"], q, tag="standup", max_tokens=700)
        except Exception as e:  # noqa: BLE001
            reply = f"（缺席：{e}）"
        parts.append(f"## {m['name']}｜{m['post']}（{m['model']}）\n{reply}")
        print(f"—— {m['name']} 已汇报")
    body = "\n\n".join(parts)
    pmo = dispatch("yunchi",
                   "下面是全组站会记录，请汇总成给老板的日报：今日进展、风险与阻塞、明日计划、需要老板决策的事。"
                   "要短、要有责任人和时间。\n\n" + body, tag="meeting-summary", max_tokens=1200)
    # 用量台账附在日报末尾：成本是通道的一部分，不能让老板事后才发现烧钱
    snap = usage_snapshot()
    td = snap["today"]
    wk = snap["last7d"]
    cfg = snap["policy"]
    usage_md = [
        "## 用量与成本",
        "",
        f"- 今日：调用 {td['calls']} 次，token {td['tokens']:,}，花费 ¥{td['yuan']:.4f}",
        f"- 近 7 日：调用 {wk['calls']} 次，token {wk['tokens']:,}，花费 ¥{wk['yuan']:.4f}",
        f"- 计费口径：官方输入 ¥{cfg['official_in_per_m']}/M、输出 ¥{cfg['official_out_per_m']}/M，"
        f"当前折扣 ×{cfg['discount']}；网页版 / copilot / claude / gpt 不计单次成本",
    ]
    limit = float(cfg["daily_alert_yuan"])
    if limit > 0 and td["yuan"] >= limit:
        usage_md.append(f"- ⚠ **已超当日预算线 ¥{limit}**，建议收紧 max_tokens 或把批量任务切到特惠档")
    if td["by_member"]:
        usage_md.append("")
        usage_md.append("| 成员 | 调用 | token | 花费 |")
        usage_md.append("|---|---|---|---|")
        for mid, slot in sorted(td["by_member"].items(), key=lambda kv: -kv[1]["yuan"]):
            usage_md.append(f"| {MEMBERS.get(mid, {}).get('name', mid)} | {slot['calls']} "
                            f"| {slot['tokens']:,} | ¥{slot['yuan']:.4f} |")
    usage_body = "\n".join(usage_md)
    path = DAILY / f"{datetime.now():%Y-%m-%d}-站会.md"
    path.write_text(f"# {CFG['team_name']} 站会 {now()}\n\n{body}\n\n---\n\n## PMO 汇总\n\n{pmo}\n\n---\n\n{usage_body}"
                    + (f"\n\n---\n\n{selfcheck_md}" if selfcheck_md else "") + "\n",
                    encoding="utf-8")
    print(f"日报：{path}")


def cmd_meet(a) -> None:
    """成员/PMO 召集一次议题会：各自表态 → 当场派活/私信 → 纪要在 team/meetings/。"""
    people = [p for p in re.split(r"[,，、\s]+", a.members) if p] or ["moyan", "yunchi", "yanzhou", "bailu"]
    path = autonomy.meet(a.topic, people, a.by)
    print(f"会议纪要：{path}")


def cmd_inbox(a) -> None:
    """看内部私信。不给 member 就列所有人的未读行数。"""
    if a.member:
        mid = autonomy.resolve_member(a.member) or a.member
        print(autonomy.inbox_peek(mid, limit=20) or "（没有私信）")
        return
    for mid, m in autonomy.roster().items():
        p = autonomy.INBOX / f"{mid}.jsonl"
        n = len(p.read_text(encoding="utf-8").splitlines()) if p.is_file() else 0
        if n:
            print(f"{m['name']:<4} {mid:<10} {n} 条")


def cmd_perm(_a) -> None:
    """列权限矩阵：谁能写码/审/入库/训练/派活/招人/开会。"""
    ids = list(autonomy.roster().keys())
    acts = ["code", "review", "git", "train", "deploy", "dispatch", "hire", "meet", "gui", "spend",
            "github", "kaggle"]
    print(f"{'成员':<6}{'岗位':<12}" + "".join(f"{x:<10}" for x in acts))
    for mid in ids:
        m = autonomy.roster()[mid]
        row = "".join(("✔" if autonomy.can(mid, x) else "·").ljust(10) for x in acts)
        print(f"{m.get('name', mid):<6}{m.get('post', ''):<12}{row}")


def cmd_learn(a) -> None:
    mid = a.member or "xuanpu"
    q = (f"今天的学习任务：{a.topic}\n"
         "请按这个结构产出：① 关键概念 3-5 条 ② 能落到我们项目里的 2 个具体改法（给文件/函数级别建议）"
         "③ 验证方法（怎么证明改完更好）④ 参考来源。写成可存档的笔记。")
    text = dispatch(mid, q, tag="learn", max_tokens=1800, prefer_batch=True)
    path = KNOWLEDGE / f"{datetime.now():%Y-%m-%d}-{re.sub(r'[^0-9a-zA-Z一-龥]+', '_', a.topic)[:30]}.md"
    path.write_text(f"# 学习笔记 · {a.topic}\n\n- 主讲：{MEMBERS[mid]['name']}（{MEMBERS[mid]['post']}）\n- 时间：{now()}\n\n{text}\n",
                    encoding="utf-8")
    print(f"学习笔记：{path}")


def cmd_long(a) -> None:
    # 优先走本地抽取式摘要：同一份长文，旧路径要打 7 次 copilot，现在 0 次调用
    try:
        digest = plugin_layer().run("digest", a.path, plugin_ctx(a.member or "yunchi"))
    except Exception as exc:  # noqa: BLE001
        print(f"[本地摘要失败，回退分段摘要] {exc}")
        digest = long_digest(a.path)
    text = dispatch(a.member, f"{a.question}\n\n以下是超长文档的本地摘要（全文太长，已压缩）：\n{digest}", tag="long", prefer_batch=True)
    print(text[:2000])


BACKLOG = HERE / "backlog.json"
IDEAS = HERE / "ideas.json"


def _as_int(v, d=3):
    try:
        return int(v)
    except (TypeError, ValueError):
        m = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "high": 1, "low": 3}
        return m.get(str(v).strip(), d)

def _take_ideas(max_add: int) -> tuple[list[dict], list[dict]]:
    """取创新/职能队列，但**不在这里删**：先返回 (取出, 剩余)，等真正写进看板后再回写剩余。

    旧实现「先删再合并」，凡是标题重复、缺 owner、或超出 need 的条目会被静默丢掉——
    实际丢过 16 条（19 条进队只进板 2 条），队列直接归零，属于数据丢失。
    """
    if not IDEAS.exists():
        return [], []
    try:
        queue = json.loads(IDEAS.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        journal("ideas_error", error=str(exc)[:200])
        return [], []
    if not isinstance(queue, list) or not queue:
        return [], []
    take = [t for t in queue[:max_add] if isinstance(t, dict)]
    rest = queue[max_add:]
    return take, rest


def _write_ideas(items: list[dict]) -> None:
    try:
        IDEAS.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        journal("ideas_error", error=str(exc)[:200])


def refill(min_pending: int = 2, max_add: int = 1) -> int:
    """补种子任务：加锁读改写，避免与并行任务的整板写回互相覆盖。"""
    with BOARD_LOCK:
        return _refill_locked(min_pending, max_add)


def _refill_locked(min_pending: int = 2, max_add: int = 1) -> int:
    """补任务：创新引擎队列优先（有新活就进板，不被旧积压饿死），其次 backlog。"""
    b = load_board()
    pend = [t for t in b["tasks"] if t["status"] == "pending"]
    need = 0
    if len(pend) < min_pending:
        need = max(1, min(max_add, min_pending - len(pend) + 1))
    # 队列里有自研/职能任务：只要板面待办没堆到 40 条，就每轮取一批进板。
    # 之前只在「待办不足」时才取，结果 13 条新任务在队列里饿了一小时（老板看到的空转）。
    # 追加规则（新岗位饿死问题）：只要队列里有"手上 0 活"成员的条目，无论如何都要取——
    # 否则板面待办一多，新入职的人永远轮不到活，等于没上岗。
    busy = {t.get("owner") for t in b["tasks"] if t.get("status") in ("pending", "doing")}
    try:
        _q = json.loads(IDEAS.read_text(encoding="utf-8")) if IDEAS.exists() else []
    except Exception:  # noqa: BLE001
        _q = []
    idle_in_queue = [i for i in _q if isinstance(i, dict) and i.get("owner") and i.get("owner") not in busy]
    if idle_in_queue:
        # 把空闲岗位的条目排到队首，保证这轮先被取走（不丢内容，只重排）
        _q = idle_in_queue + [i for i in _q if i not in idle_in_queue]
        _write_ideas(_q)
        journal("refill_idle_priority", owners=sorted({i["owner"] for i in idle_in_queue}))
    take_n = 0
    if len(pend) < 40 or idle_in_queue:
        take_n = max(need, max_add)
    seeds, leftover = _take_ideas(take_n) if take_n else ([], [])
    leftover = leftover or []
    origin = "idea_engine"
    if seeds:
        need = max(need, len(seeds))
    else:
        if need <= 0:
            return 0
        if not BACKLOG.exists():
            return 0
        try:
            seeds = json.loads(BACKLOG.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            journal("backlog_error", error=str(exc)[:200])
            return 0
        origin = "backlog"
    titles = {t["title"] for t in b["tasks"]}
    added = 0
    skipped: list[dict] = []
    for s in seeds:
        if str(s.get("title") or "") in titles or not s.get("title") or not s.get("owner"):
            skipped.append(s)  # 没进板的放回队列，不能删
            continue
        if added >= need:
            skipped.append(s)
            continue
        tid = f"T{b['next_id']}"
        b["next_id"] += 1
        b["tasks"].append({
            "id": tid, "title": s["title"], "owner": s["owner"], "status": "pending",
            "priority": _as_int(s.get("priority", 3), 3), "detail": s.get("detail", ""),
            "scope": s.get("scope", ""), "attach": s.get("attach", ""),
            "mode": s.get("mode", "text"), "created": now(), "result": "",
            "origin": s.get("origin") or origin,
            "kind": s.get("kind") or "",
        })
        titles.add(s["title"])
        added += 1
    if added:
        save_board(b)
        journal("refill", origin=origin, added=added, requeued=len(skipped))
    if origin == "idea_engine" and (leftover or skipped):
        _write_ideas(list(skipped) + list(leftover))
    return added


def over_budget() -> bool:
    """当日花费是否已过告警线（只作为「切免费通道」的开关，不用于停摆）。"""
    try:
        limit = float(usage_cfg().get("daily_alert_yuan") or 0)
        if limit <= 0:
            return False
        return float(usage_today()["yuan"]) >= limit
    except Exception:  # noqa: BLE001
        return False


_WARNED: set[str] = set()


def budget_blocked() -> bool:
    """老板 2026-12-25 定调：付费 API 只是兜底，**不许因为花钱暂停干活**。

    超过告警线的处理方式：告警一次 + dispatch 把免费/包月通道排到最前面，
    团队照常领活。真停机只有一种情况——所有通道都不可用。
    """
    if over_budget():
        day = datetime.now().strftime("%Y-%m-%d")
        if day not in _WARNED:
            _WARNED.add(day)
            try:
                yuan = float(usage_today()["yuan"])
                journal("budget_warn", yuan=yuan,
                        limit=usage_cfg().get("daily_alert_yuan"),
                        action="已切免费通道优先，不暂停领活")
                print(f"⚠ 当日花费 ¥{yuan} 超告警线，已切免费通道优先（不停止干活）")
            except Exception:  # noqa: BLE001
                pass
    return False


PLAN_DIR = HERE / "daily"
PLAN_MAX_TASKS = 5
STALE_MINUTES = 45


def _extract_json_array(text: str) -> list:
    m = re.search(r"\[[\s\S]*\]", text or "")
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return []
    return data if isinstance(data, list) else []


def _valid_plan(items: list, existing: set[str]) -> list[dict]:
    out: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        owner = str(it.get("owner") or "").strip()
        detail = str(it.get("detail") or "").strip()
        if not detail:
            files = it.get("files") or it.get("paths") or ""
            if isinstance(files, list):
                files = "、".join(str(x) for x in files)
            acc = it.get("acceptance") or it.get("verify") or ""
            if files or acc:
                detail = f"落点：{files}。验收：{acc}".strip()
        mode = str(it.get("mode") or "text").strip().lower()
        try:
            priority = max(1, min(3, int(it.get("priority") or 3)))
        except Exception:  # noqa: BLE001
            priority = 3
        if owner not in MEMBERS:
            for mid, mm in MEMBERS.items():
                if owner and (owner == mm.get("name") or owner == mm.get("id")):
                    owner = mid
                    break
        if owner not in MEMBERS and title:
            blob = (title + " " + detail).lower()
            rules = [("训练", "yanzhou"), ("语料", "yanzhou"), ("数据", "yanzhou"),
                     ("量化", "xuanpu"), ("算法", "xuanpu"),
                     ("前端", "tingyun"), ("页面", "tingyun"), ("组件", "tingyun"),
                     ("样式", "tingyun"), ("css", "tingyun"), ("面板", "tingyun"),
                     ("界面", "qinglan"), ("ui", "qinglan"), ("交互", "qinglan"),
                     ("表达", "qinglan"), ("桌宠", "qinglan"), ("互动", "qinglan"),
                     ("部署", "changeng"), ("服务", "changeng"),
                     ("运维", "changeng"), ("基础设施", "changeng"), ("存储", "changeng"),
                     ("集群", "changeng"), ("弹性", "changeng"), ("框架", "changeng"),
                     ("算子", "xuanpu"), ("编译", "xuanpu"), ("具身", "qinglan"),
                     ("产品", "yunchi"), ("运营", "yunchi"), ("策略", "songjian"),
                     ("招聘", "zhiwei"), ("人力", "zhiwei"), ("编制", "zhiwei"),
                     ("入职", "zhiwei"), ("离职", "zhiwei"), ("试用", "zhiwei"),
                     ("转正", "zhiwei"), ("调岗", "zhiwei"), ("成本", "zhiwei"),
                     ("行政", "shouzhuo"), ("后勤", "shouzhuo"), ("事务", "shouzhuo"),
                     ("协调", "shouzhuo"), ("日程", "shouzhuo"), ("会议纪要", "shouzhuo"),
                     ("法务", "zhiheng"), ("合规", "zhiheng"), ("许可", "zhiheng"),
                     ("合同", "zhiheng"), ("授权", "zhiheng"), ("隐私", "zhiheng"),
                     ("版权", "zhiheng"), ("侵权", "zhiheng"), ("风险", "zhiheng"),
                     ("审核", "zhiheng"),
                     ("文档", "songjian"), ("知识库", "songjian")]
            for kw, mid in rules:
                if kw in blob:
                    owner = mid
                    break
        if not title or owner not in MEMBERS or not detail or title in existing:
            continue
        if mode not in ("code", "text"):
            mode = "text"
        area = str(it.get("area") or it.get("type") or it.get("kind") or "").strip().lower()
        zh = {"产品": "product", "product": "product", "infra": "infra", "基建": "infra"}
        area = zh.get(area, area)
        # 产品任务落点是 .py 就按代码任务走（要真落盘、要跑测试）
        if ".py" in detail and (area == "product" or mode == "code"):
            mode = "code"
        track = str(it.get("track") or "").strip().lower()
        if track not in ("model", "app"):
            track = "none"
        out.append({"title": title[:40], "owner": owner, "priority": priority,
                    "area": area if area in ("product", "infra") else "infra",
                    "track": track,
                    "mode": mode, "detail": detail[:600]})
        existing.add(title[:40])
        if len(out) >= PLAN_MAX_TASKS:
            break
    return out


def _classify_plan_item(title: str, detail: str) -> tuple[str, str, str]:
    """按落点关键词硬定类：产品(超模/龙女)还是基建，以及代码任务还是文档任务。"""
    blob = (title + " " + detail).lower()
    model_kw = ("selfmodel", "train.py", "supertrain", "corpus", "training_data",
                "weight_quant", "judge_eval", "eval_harness", "量化", "训练", "语料", "评测", "模型卡")
    app_kw = ("interaction", "expression", "state_machine", "ui/", "桌宠", "互动", "表达",
              "对话面板", "立绘", "tts", "口型", "首启")
    infra_kw = ("orchestrator", "调度器", "team/", "巡检", "文档站", "ci ")
    if any(k in blob for k in model_kw):
        area, track = "product", "model"
    elif any(k in blob for k in app_kw):
        area, track = "product", "app"
    elif any(k in blob for k in infra_kw):
        area, track = "infra", "none"
    else:
        area, track = "product", "app"
    mode = "code" if ".py" in blob else "text"
    return area, track, mode


def plan_day(force: bool = False) -> int:
    """让团队自己排当天研发计划：PMO 出草案 → CTO 评审 → 直接进看板待执行。"""
    today = datetime.now().strftime("%Y-%m-%d")
    PLAN_DIR.mkdir(parents=True, exist_ok=True)
    plan_file = PLAN_DIR / f"plan-{today}.md"
    if plan_file.exists() and not force:
        return 0
    b = load_board()
    done = [t["title"] for t in b["tasks"] if t["status"] == "done"][-15:]
    blocked = [f'{t["title"]}（{str(t.get("result"))[:80]}）'
               for t in b["tasks"] if t["status"] == "blocked"][-5:]
    pend = [t["title"] for t in b["tasks"] if t["status"] in ("pending", "doing")]
    roadmap = (ROADMAP.read_text(encoding="utf-8") if ROADMAP.exists() else "")[:2500]
    ctx = (f"今天是 {today}。项目：AmikaNG（东方青龙·龙女；自研 NumPy 主核 + 本地网关 + 团队调度器）。\n"
           f"【产品路线（排计划必读）】\n{roadmap}\n"
           f"仓库：{CODE_ROOT}\n"
           f"最近完成：{'；'.join(done) or '无'}\n"
           f"被挡下的：{'；'.join(blocked) or '无'}\n"
           f"当前待办：{'；'.join(pend) or '无'}\n")
    ask = ctx + (
        "\n请以 PMO 身份排今天的研发计划：给 5 条可执行任务。硬性要求："
        "至少 2 条属于产品设计研发（area=product）：其中至少 1 条属超级大模型线（track=model，如训练课程/语料质量闸/量化与推理成本/评测闸门/模型卡/云训练接力），"
        "其余产品项走龙女助手线（track=app，如互动事件协议、表达状态机、界面接入、桌宠事件、首启设计稿）；"
        "剩下的才排评测/稳定性/调度器（area=infra）。不许整份计划全是 infra，也不许产品只排 app 不排 model。"
        "只输出 JSON 数组，元素字段：title（<=24字）、owner（只能是 " + ",".join(MEMBERS) + "）、"
        "priority（1-3）、mode（code 或 text）、area（product 或 infra）、track（model 或 app，infra 填 none）、"
        "detail（写清目标文件相对路径与验收标准，<=300字）。不要解释。")
    ask = ("【输出格式】只输出一个 JSON 数组，第一个字符必须是 [，最后一个字符是 ]。"
           "前后不许有任何解释、标题、客套话；出现非 JSON 文字即视为失败。\n" + ask)
    raw_plan = dispatch("yunchi", ask, tag=f"plan-{today}", max_tokens=3200, retries=2, timeout=150)
    items = _extract_json_array(raw_plan)
    if not items:
        raw_plan = dispatch("yunchi", ask, tag=f"plan-{today}-retry", max_tokens=3200,
                            retries=2, timeout=150)
        items = _extract_json_array(raw_plan)
    review = (ctx + "\n候选计划 JSON：\n" + json.dumps(items, ensure_ascii=False)[:6000] +
              "\n\n你是 CTO：删掉重复、不可验收、风险过高的条目，保留 3-5 条并按优先级排序；"
              "必须保住至少 2 条 area=product 的设计研发项，且其中至少 1 条 track=model（超级大模型线），不许全砍成 infra。"
              "只输出 JSON 数组，字段同上。不要解释。")
    review = ("【输出格式】只输出一个 JSON 数组，第一个字符必须是 [。不要解释。\n" + review)
    raw_review = dispatch("moyan", review, tag=f"plan-review-{today}", max_tokens=3200)
    final_items = _valid_plan(_extract_json_array(raw_review) or [], set())
    if not final_items:
        raw_review = dispatch("moyan", review, tag=f"plan-review-{today}-retry", max_tokens=3200)
        final_items = _valid_plan(_extract_json_array(raw_review) or [], set())
    if not final_items:
        # CTO 评审没给出可用 JSON 时，退回 PMO 草案（已过同类校验），不让整天计划作废
        final_items = _valid_plan(items, set())
        journal("plan_review_fallback", day=today, items=len(final_items))
    if not final_items:
        journal("plan_day_failed", day=today)
        plan_file.write_text(f"# 研发计划 {today}\n\n计划生成失败（模型没给出合法 JSON）。\n\n## 原始输出\n\n"
                             + raw_plan[:3000] + "\n", encoding="utf-8")
        return 0
    b = load_board()
    existing = {t["title"] for t in b["tasks"]}
    for it in final_items:
        if it["title"] in existing:
            continue
        it["area"], it["track"], it["mode"] = _classify_plan_item(it["title"], it["detail"])
        tid = f"T{b['next_id']}"
        b["next_id"] += 1
        b["tasks"].append({
            "id": tid, "title": it["title"], "owner": it["owner"], "status": "pending",
            "priority": it["priority"], "detail": it["detail"], "scope": "", "attach": "",
            "mode": it["mode"], "area": it.get("area", "infra"), "track": it.get("track", "none"),
            "created": now(), "result": "",
        })
    save_board(b)
    plan_file.write_text(
        f"# 研发计划 {today}\n\n## 今日任务\n" +
        "\n".join(f"- T·{it['title']}｜{MEMBERS[it['owner']]['name']}｜P{it['priority']}｜{it['mode']}"
                  f"｜{'产品' if it.get('area') == 'product' else '基建'}"
                  f"｜{'超模' if it.get('track') == 'model' else ('龙女' if it.get('track') == 'app' else '—')}"
                  f"\n  - {it['detail']}" for it in final_items) +
        f"\n\n## PMO 原始草案\n\n```\n{raw_plan[:2500]}\n```\n"
        f"\n## CTO 评审\n\n```\n{raw_review[:2500]}\n```\n", encoding="utf-8")
    journal("plan_day", day=today, added=len(final_items))
    print(f"√ 今日计划已生成：{len(final_items)} 条 → {plan_file}")
    return len(final_items)


ROUND_WAIT = 420          # 一轮内最多等这么久，超了就继续下一轮（避免单条卡死锁住整队）


def recover_stale(minutes: int = STALE_MINUTES) -> int:
    """把卡在 doing 太久的任务放回待办（进程被杀/模型超时留下的僵尸任务）。"""
    b = load_board()
    fixed = 0
    now_dt = datetime.now()
    for t in b["tasks"]:
        if t["status"] != "doing":
            continue
        started = t.get("started") or ""
        stale = True
        if started:
            try:
                stale = (now_dt - datetime.strptime(started, "%Y-%m-%d %H:%M:%S")).total_seconds() > minutes * 60
            except ValueError:
                stale = True
        if stale:
            t["status"] = "pending"
            t["result"] = (str(t.get("result") or "") + "\n[回收] 上次执行超时/中断，已放回待办").strip()
            fixed += 1
    if fixed:
        save_board(b)
        journal("stale_recovered", count=fixed)
    return fixed


def cmd_plan(a) -> None:
    n = plan_day(force=getattr(a, "force", False))
    print(f"今日计划新增 {n} 条")


def cmd_loop(a) -> None:
    print(f"值守启动：每 {a.interval}s 领一次活（Ctrl+C 停止）")
    journal("loop_start", interval=a.interval)
    _today0 = datetime.now().strftime("%Y-%m-%d")
    try:
        _jl = [json.loads(x) for x in (LOGS / "journal.jsonl").read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
        _done_standup = any(j.get("event") == "auto_standup" and j.get("day") == _today0 for j in _jl[-400:])
        _done_learn = any(j.get("event") == "auto_learn" and j.get("day") == _today0 for j in _jl[-400:])
    except Exception:  # noqa: BLE001
        _done_standup = (DAILY / f"{_today0}-站会.md").exists()
        _done_learn = False
    last_standup = _today0 if _done_standup else ""
    last_learn = _today0 if _done_learn else ""
    recover_stale()
    while True:
        today = datetime.now().strftime("%Y-%m-%d")
        if datetime.now().hour == 10 and datetime.now().minute >= 20 and last_learn != today:
            try:
                _ord = datetime.now().toordinal()
                cmd_learn(argparse.Namespace(topic=DAILY_TOPICS[_ord % len(DAILY_TOPICS)], member=CFG["members"][_ord % len(CFG["members"])]["id"]))
                last_learn = today
                journal("auto_learn", day=today)
            except Exception as e:  # noqa: BLE001
                print(f"× 自动学习失败：{e}")
        if (datetime.now().hour > 9 or (datetime.now().hour == 9 and datetime.now().minute >= 30)) and last_standup != today:
            try:
                cmd_meeting(a)
                last_standup = today
                journal("auto_standup", day=today)
            except Exception as e:  # noqa: BLE001
                print(f"× 自动站会失败：{e}")
        try:
            plan_day()
        except Exception as e:  # noqa: BLE001
            print(f"× 自动排计划失败：{e}")
        if budget_blocked():
            journal("budget_pause", yuan=usage_today()["yuan"])
            print("⚠ 当日花费已到阈值，暂停领新活（改 usage_config.json 的 daily_alert_yuan 可放宽）")
            time.sleep(a.interval)
            continue
        try:
            recover_stale()
        except Exception as e:  # noqa: BLE001
            print(f"× 僵尸回收失败：{e}")
        # T551 v2：把锁竞争时落到 spill 桶的日志合并回主文件（零丢失兜底）
        try:
            import journal_io as _jio

            _merged = _jio.merge_spill(JOURNAL)
            if _merged.get("merged"):
                print(f"· spill 合并 {_merged['merged']} 行 / {_merged['buckets']} 桶")
        except Exception as e:  # noqa: BLE001
            print(f"× spill 合并失败：{e}")
        refill(min_pending=getattr(a, "min_pending", 2), max_add=max(1, a.batch))
        # HR：有人被压满就自动招增援（知微负责，6 小时冷却）
        try:
            import hr as _hr
            # 本机容量红线：这台 i5/16GB 撑 29 人已经是上限，扩编必须先上云。
            # 阈值同时从 5 提到 8，避免"有人一时堆积 → 立刻再招一个"的雪球。
            newbie = None
            if len(CFG["members"]) < 29:
                newbie = _hr.auto_hire(threshold=8)
            if newbie:
                reload_roster()
                journal("hire", name=newbie["name"], id=newbie["id"],
                        post=newbie["post"], model=newbie["model"])
                print(f"＋ HR 录用 {newbie['name']}（{newbie['post']}｜{newbie['model']}），已入册并派入职任务")
        except Exception as e:  # noqa: BLE001
            print(f"× HR 招聘检查失败：{e}")
        b = load_board()
        if any(t["status"] == "pending" for t in b["tasks"]):
            # 公平领活：一半名额给“最久没被派活”的成员（防止高 ID/低优先任务饿死），另一半按优先级补足。
            import json as _json
            from pathlib import Path as _Path
            _last = {}
            try:
                _jl = _Path(__file__).resolve().parent / "logs" / "journal.jsonl"
                with _jl.open("r", encoding="utf-8", errors="replace") as _fh:
                    _lines = _fh.readlines()[-20000:]
                for _ln in _lines:
                    try:
                        _e = _json.loads(_ln)
                    except Exception:
                        continue
                    if _e.get("event") == "dispatch" and _e.get("member") and _e.get("ts"):
                        _m = _e["member"]; _ts = str(_e["ts"])[:19]
                        if _ts > _last.get(_m, ""):
                            _last[_m] = _ts
            except Exception:
                _last = {}
            _pending = [t for t in b["tasks"] if t["status"] == "pending"]
            _best = {}
            for _t in _pending:
                _o = _t.get("owner")
                _k = (_t.get("priority", 3), _t["id"])
                if _o not in _best or _k < _best[_o][0]:
                    _best[_o] = (_k, _t)
            _owners = sorted(_best, key=lambda _o: (_last.get(_o, ""), _best[_o][0][0], _best[_o][0][1]))
            picks, _used = [], set()
            for _o in _owners:
                if len(picks) >= max(1, a.batch // 2):
                    break
                picks.append(_best[_o][1]); _used.add(_o)
            _cand = sorted(_pending,
                           key=lambda x: (x.get("priority", 3), _last.get(x.get("owner"), ""), x["id"]))
            for _t in _cand:
                if len(picks) >= a.batch:
                    break
                if _t.get("owner") in _used:
                    continue
                picks.append(_t); _used.add(_t.get("owner"))
            if len(picks) < a.batch:
                for _t in _cand:
                    if len(picks) >= a.batch:
                        break
                    if _t in picks:
                        continue
                    picks.append(_t)

            def _run_one(t):
                try:
                    run_task(t)
                except Exception as e:  # noqa: BLE001
                    bb = load_board()
                    for x in bb["tasks"]:
                        if x["id"] == t["id"]:
                            x["status"] = "blocked"
                            x["result"] = str(e)
                    save_board(bb)
                    print(f"× {t['id']} {e}")

            # 并行领活：不同成员同时干活，round 内不再串行等待（batch = 并发数）
            # 但必须带"本轮硬等待上限"：ex.map 会等到所有任务返回，一条卡死的调用
            # 会把整轮锁住（实测 21:45 起整轮停摆 10+ 分钟，58 条待办一条都没动）。
            if len(picks) > 1:
                ex = ThreadPoolExecutor(max_workers=len(picks))
                futures = {ex.submit(_run_one, t): t for t in picks}
                done, notdone = wait(list(futures), timeout=ROUND_WAIT)
                for f in notdone:
                    t = futures[f]
                    journal("round_timeout", task=t["id"], owner=t.get("owner"),
                            wait=ROUND_WAIT)
                    print(f"⚠ {t['id']} 本轮超 {ROUND_WAIT}s 未返回（{t.get('owner')}），先放它继续跑，不阻塞下一轮")
                if notdone:
                    journal("round_partial", done=len(done), pending_left=len(notdone))
                ex.shutdown(wait=False)   # 卡住的调用留在后台自然结束，不拖住循环
            else:
                for t in picks:
                    _run_one(t)
        else:
            print("待办空了，等新任务…")
        time.sleep(a.interval)


def cmd_usage(a) -> None:
    """今日/近 7 日 token 与花费台账，超阈值直接标红提示。"""
    from datetime import timedelta
    snap = usage_snapshot()
    today = snap["today"]
    cfg = snap["policy"]
    print(f"【用量台账 · {today['day']}】")
    if not today["calls"]:
        print("  今天还没有调用记录")
    else:
        print(f"  调用 {today['calls']} 次   token {today['tokens']:,}   花费 ¥{today['yuan']:.4f}")
        for mid, slot in sorted(today["by_member"].items(), key=lambda kv: -kv[1]["yuan"]):
            name = MEMBERS.get(mid, {}).get("name", mid)
            print(f"    {name:<4} 调用 {slot['calls']:>3} 次  token {slot['tokens']:>8,}   ¥{slot['yuan']:.4f}")
    week = snap["last7d"]
    print(f"  近 7 日：调用 {week['calls']} 次  token {week['tokens']:,}  花费 ¥{week['yuan']:.4f}")
    print(f"  计费口径：官方价 输入¥{cfg['official_in_per_m']}/M、输出¥{cfg['official_out_per_m']}/M；"
          f"稳定档 ×{cfg['discount']}、特惠档 ×{cfg.get('discount_batch', 0.05)}；"
          f"网页版/copilot/claude/gpt 不计费")
    limit = float(cfg["daily_alert_yuan"])
    if limit > 0 and today["yuan"] >= limit:
        print(f"  ⚠ 已超当日预算 ¥{limit}（当前 ¥{today['yuan']:.4f}），建议降 max_tokens 或切特惠档")
    if a.days and a.days > 1:
        print("\n【按日汇总】")
        for i in range(a.days):
            d = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
            s = usage_today(d)
            print(f"  {d}  调用 {s['calls']:>3}  token {s['tokens']:>8,}  ¥{s['yuan']:.4f}")


def cmd_plugins(a) -> None:  # noqa: ARG001
    """列出插件层状态（对齐 Agents Anywhere 的 beta 插件清单）。"""
    try:
        from plugins import registry as pr
        for p in pr.status():
            flag = "[ON ] " if p["enabled"] else "[OFF] "
            print(flag + f"{p['key']:<12} {p['name']} — {p['desc'][:50]}")
    except Exception as exc:  # noqa: BLE001
        print("插件层未就绪：", exc)


def cmd_imreport(a) -> None:
    """把值班简报推到 IM 群（默认飞书「青龙研发组·值守群」）。"""
    try:
        from plugins import imbot
    except Exception as exc:  # noqa: BLE001
        print("插件层未就绪：", exc)
        return
    text = imbot.daily_report(hours=int(getattr(a, "hours", 24) or 24))
    print(text)
    if getattr(a, "dry", False):
        return
    try:
        print(imbot.send(text))
    except Exception as exc:  # noqa: BLE001
        print("推送失败：", exc)


def main() -> None:
    ap = argparse.ArgumentParser(description="青龙研发组调度器")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("board").set_defaults(fn=cmd_board)
    pp = sub.add_parser("plan"); pp.add_argument("--force", action="store_true")
    pp.set_defaults(fn=cmd_plan)
    p = sub.add_parser("usage"); p.add_argument("--days", type=int, default=1)
    p.set_defaults(fn=cmd_usage)

    p = sub.add_parser("add"); p.add_argument("title"); p.add_argument("--owner", required=True)
    p.add_argument("--detail", default=""); p.add_argument("--priority", type=int, default=3); p.add_argument("--scope", default=""); p.add_argument("--attach", default="")
    p.add_argument("--mode", choices=("text", "code"), default="text")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("work"); p.add_argument("--max", type=int, default=1)
    p.add_argument("--member", default=""); p.set_defaults(fn=cmd_work)

    p = sub.add_parser("ask"); p.add_argument("member"); p.add_argument("question")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("discuss"); p.add_argument("topic"); p.add_argument("--members", default="")
    p.add_argument("--rounds", type=int, default=1); p.set_defaults(fn=cmd_discuss)

    sub.add_parser("meeting").set_defaults(fn=cmd_meeting)
    p = sub.add_parser("meet"); p.add_argument("topic"); p.add_argument("--by", default="yunchi")
    p.add_argument("--members", default=""); p.set_defaults(fn=cmd_meet)
    p = sub.add_parser("inbox"); p.add_argument("--member", default=""); p.set_defaults(fn=cmd_inbox)
    p = sub.add_parser("perm"); p.set_defaults(fn=cmd_perm)
    sub.add_parser("plugins").set_defaults(fn=cmd_plugins)
    p = sub.add_parser("imreport"); p.add_argument("--hours", type=int, default=24)
    p.add_argument("--dry", action="store_true"); p.set_defaults(fn=cmd_imreport)

    p = sub.add_parser("learn"); p.add_argument("topic"); p.add_argument("--member", default="")
    p.set_defaults(fn=cmd_learn)

    p = sub.add_parser("long"); p.add_argument("member"); p.add_argument("path"); p.add_argument("question")
    p.set_defaults(fn=cmd_long)

    p = sub.add_parser("files"); p.add_argument("member"); p.add_argument("paths", nargs="+")
    p.add_argument("--question", default=""); p.set_defaults(fn=cmd_files)

    p = sub.add_parser("loop"); p.add_argument("--interval", type=int, default=120)
    p.add_argument("--batch", type=int, default=2)
    p.add_argument("--min-pending", type=int, default=2)
    p.set_defaults(fn=cmd_loop)

    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    # pythonw（无控制台）下 sys.stdout 是 None，先把输出接到日志文件，否则 print 会崩
    if sys.stdout is None or sys.stderr is None:
        _log = (LOGS / "loop.log").open("a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or _log
        sys.stderr = sys.stderr or _log
    else:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()




