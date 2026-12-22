"""自进化：① 数据驱动——收集对话 → 继续训练 → 验证集评估 → 更优则转正、变差则回滚；
② 代码驱动——用 AmikaNG 自己的编程能力（路由器大模型 + 编程技能 + 工具 Agent 规范）提出代码改进提案，
   在沙盒副本里跑 pytest，通过且被显式要求 apply 时才写回真实仓库（写回前先备份）。
③ 自科研驱动——由 research 模块对「低置信度/升级给大模型」的失败样本做小研究（假设→实验→结论），
   合成新的训练对话再走 ①。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

from . import corpus as corpus_mod
from . import train as train_mod

HISTORY_FILE = "evolve_history.jsonl"
PROPOSALS_DIR = "proposals"
BACKUPS_DIR = "backups"
RESEARCH_LOG = "research_log.jsonl"
MAX_BACKUPS = 6

_SKIP_DIRS = {"build", "dist", "data", "models", "runtime", "__pycache__", ".git", ".pytest_cache", "output", "sandbox", "node_modules"}


# ---------------------------------------------------------------------------- 工具
def _ts() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _paths(config=None, store_dir=None) -> dict:
    return train_mod.model_paths(config, store_dir)


def append_history(store_dir, record: dict) -> None:
    try:
        d = Path(store_dir)
        d.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.time(), "time": time.strftime("%Y-%m-%d %H:%M:%S"), **record}
        with open(d / HISTORY_FILE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


def read_history(store_dir, limit: int = 50) -> list[dict]:
    p = Path(store_dir) / HISTORY_FILE
    out: list[dict] = []
    if not p.exists():
        return out
    try:
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except Exception:
                continue
    except Exception:
        pass
    return out[-limit:]


def _prune_backups(backups_root: Path) -> None:
    try:
        dirs = sorted([d for d in backups_root.iterdir() if d.is_dir()], key=lambda d: d.name)
        for d in dirs[:-MAX_BACKUPS]:
            shutil.rmtree(d, ignore_errors=True)
    except Exception:
        pass


def _read_meta(config=None, store_dir=None) -> dict:
    p = _paths(config, store_dir)["meta"]
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


# ---------------------------------------------------------------------------- ① 数据进化
def evolve_data(config: Optional[dict] = None, *, steps: Optional[int] = None, store_dir=None,
                log_fn: Optional[Callable[[str], None]] = None, verbose: bool = False,
                trainer: Optional[Callable] = None, fresh: bool = False) -> dict:
    """收集语料 → 候选续训 → 验证集比较 → promote / rollback。返回结果字典。"""
    sc = dict((config or {}).get("selfmodel") or {})
    tr = dict(sc.get("train") or {})
    paths = _paths(config, store_dir)
    sd: Path = paths["dir"]
    sd.mkdir(parents=True, exist_ok=True)

    def log(msg: str) -> None:
        if verbose:
            (log_fn or print)(msg)

    steps_use = int(steps if steps is not None else (tr.get("evolve_steps") or sc.get("evolve_steps") or 40))
    trainer = trainer or train_mod.train_from_config
    prev_meta = _read_meta(config, store_dir)
    had_model = paths["model"].is_file()
    prev_val = prev_meta.get("val_loss") if had_model else None

    # 备份当前权重（回滚用）
    backup_dir = None
    if had_model:
        backup_dir = sd / BACKUPS_DIR / _ts()
        backup_dir.mkdir(parents=True, exist_ok=True)
        for key in ("model", "tokenizer", "meta"):
            if paths[key].is_file():
                shutil.copy2(paths[key], backup_dir / paths[key].name)

    conv_before = corpus_mod.count_conversations(paths["conversations"])
    log(f"[evolve] 数据进化开始: 新语料 {conv_before} 条, steps={steps_use}, 续训前 val={prev_val}")
    try:
        summary = trainer(config if config is not None else {"selfmodel": {"store_dir": str(sd)}}, steps=steps_use, fresh=fresh or (not had_model), verbose=verbose)
    except Exception as exc:
        if backup_dir is not None:
            _restore_backup(backup_dir, paths)
        rec = {"kind": "data", "status": "train_error", "error": f"{type(exc).__name__}: {exc}",
               "prev_val": prev_val, "steps": steps_use}
        append_history(sd, rec)
        return rec
    new_val = summary.get("val_loss")
    new_meta = _read_meta(config, store_dir)
    tol = float(sc.get("rollback_tolerance", 1e-3))
    if prev_val is not None and new_val is not None and float(new_val) > float(prev_val) + tol:
        status = "rolled_back"
        if backup_dir is not None:
            _restore_backup(backup_dir, paths)
        elif paths["model"].is_file():
            paths["model"].unlink()
    else:
        status = "promoted"
    rec = {
        "kind": "data", "status": status, "prev_val": prev_val, "new_val": new_val,
        "steps": steps_use, "pairs": summary.get("pairs"), "collected_pairs": summary.get("collected_pairs"),
        "new_conversations": conv_before, "train_loss": summary.get("train_loss"), "params": summary.get("params"),
    }
    append_history(sd, rec)
    log(f"[evolve] 数据进化完成: {status} prev={prev_val} new={new_val}")
    return rec


def _restore_backup(backup_dir: Path, paths: dict) -> None:
    for key in ("model", "tokenizer", "meta"):
        src = Path(backup_dir) / paths[key].name
        if src.is_file():
            shutil.copy2(src, paths[key])
    try:
        _prune_backups(Path(backup_dir).parent)
    except Exception:
        pass


# ---------------------------------------------------------------------------- ② 代码进化（用自身编程能力）
def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def collect_repo_facts(root=None, *, limit: int = 200) -> dict:
    """静态扫描仓库结构，供代码改进提案参考：模块清单、函数/类数量、TODO、测试文件。"""
    root = Path(root) if root else repo_root()
    pkg = root / "amika_ng"
    modules: list[dict] = []
    todos: list[str] = []
    total_lines = 0
    if pkg.is_dir():
        for p in sorted(pkg.rglob("*.py")):
            if "__pycache__" in p.parts:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            lines = text.splitlines()
            total_lines += len(lines)
            funcs = re.findall(r"^(?:async\s+)?def\s+(\w+)", text, re.M)
            classes = re.findall(r"^class\s+(\w+)", text, re.M)
            doc = ""
            m = re.match(r'\s*"""(.*?)"""', text, re.S)
            if m:
                doc = m.group(1).strip().splitlines()[0][:80]
            modules.append({"file": p.relative_to(root).as_posix(), "lines": len(lines),
                            "funcs": len(funcs), "classes": len(classes), "doc": doc})
            for i, ln in enumerate(lines, 1):
                if "TODO" in ln or "FIXME" in ln:
                    todos.append(f"{p.relative_to(root).as_posix()}:{i}: {ln.strip()[:100]}")
    tests: list[dict] = []
    tdir = root / "tests"
    if tdir.is_dir():
        for p in sorted(tdir.glob("test_*.py")):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            tests.append({"file": p.name, "tests": len(re.findall(r"^\s*def\s+test_", text, re.M))})
    return {"root": str(root), "modules": modules[:limit], "tests": tests, "todos": todos[:40],
            "total_lines": total_lines, "n_modules": len(modules), "n_tests": sum(t["tests"] for t in tests)}


def _facts_brief(facts: dict, max_chars: int = 3500) -> str:
    rows = [f"- {m['file']} ({m['lines']} 行, {m['funcs']} 函数, {m['classes']} 类) {m['doc']}" for m in facts.get("modules", [])]
    txt = "\n".join(rows)
    if len(txt) > max_chars:
        txt = txt[:max_chars] + "\n…"
    tests = ", ".join(f"{t['file']}({t['tests']})" for t in facts.get("tests", []))
    todos = "\n".join(facts.get("todos", [])[:15])
    return f"模块总数 {facts.get('n_modules')}，总行数 {facts.get('total_lines')}\n{txt}\n测试: {tests}\n待办:\n{todos}"


_CODE_SYSTEM_PROMPT = """你是 AmikaNG 的首席工程师（Amika 自身的编程能力）。你要给出可以直接应用、可被测试验证的代码改进提案。
要求：
1. 只修改 amika_ng/ 下的 .py 文件；不要引入新的第三方依赖；保持 Python 3.11 兼容；兼容 Windows。
2. 每个 edit 用「精确查找替换」：find 必须是目标文件里出现的**原文片段**（包含足够上下文保证唯一），replace 是替换后的文本。
3. 最多 3 个 edit；改动尽量小、可回退；不要删除已有测试或破坏已有接口。
4. 只输出一个 JSON 对象，不要输出其他文字。格式：
{"summary": "一句话说明改了什么", "rationale": "为什么这样改，有什么风险", "edits": [{"file": "amika_ng/xxx.py", "find": "原文片段", "replace": "新片段", "reason": "原因"}]}
如果认为不需要改代码，返回 {"summary": "无需改动", "rationale": "...", "edits": []}。"""


def _extract_json(text: str) -> Optional[dict]:
    s = str(text or "").strip()
    if not s:
        return None
    # 去掉 ```json 围栏
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    a, b = s.find("{"), s.rfind("}")
    if a == -1 or b <= a:
        return None
    frag = s[a:b + 1]
    for candidate in (frag, frag.replace("\n", "\\n")):
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def _code_skills_hint(goal: str) -> str:
    """把随程序收编的编程技能库中匹配到的技能要点注入提示词（可用则用，不可用静默跳过）。"""
    try:
        from .. import coding_skills  # type: ignore
        for name in ("build_prompt_context", "match_skills", "inject_skills", "select_skills"):
            fn = getattr(coding_skills, name, None)
            if callable(fn):
                try:
                    out = fn(goal, max_chars=1500)
                except TypeError:
                    out = fn(goal)
                if isinstance(out, str) and out.strip():
                    return out[:1800]
                if isinstance(out, list) and out:
                    parts = []
                    for item in out[:2]:
                        if isinstance(item, str):
                            parts.append(item)
                        elif isinstance(item, dict):
                            parts.append(str(item.get("content") or item.get("body") or item.get("description") or ""))
                    return "\n".join(parts)[:1800]
    except Exception:
        pass
    return ""


def propose_code_change(goal: str, *, router, config: Optional[dict] = None, facts: Optional[dict] = None,
                        root=None) -> dict:
    """用 AmikaNG 自己的编程能力（路由器上的大模型 + 编程技能提示）生成代码改进提案。"""
    if router is None:
        raise ValueError("代码进化需要一个可用的推理路由器（router）")
    facts = facts or collect_repo_facts(root)
    skill_hint = _code_skills_hint(goal)
    user_msg = (f"改进目标：{goal}\n\n仓库事实：\n{_facts_brief(facts)}\n\n"
                + (f"可参考的编程技能要点：\n{skill_hint}\n\n" if skill_hint else "")
                + "请给出精确替换式的 JSON 提案。")
    messages = [{"role": "system", "content": _CODE_SYSTEM_PROMPT}, {"role": "user", "content": user_msg}]
    res = router.chat(messages, max_tokens=2048, temperature=0.2)
    content = str(getattr(res, "content", res) or "")
    obj = _extract_json(content)
    proposal = {
        "kind": "code", "goal": str(goal), "created": time.time(),
        "summary": (obj or {}).get("summary", ""), "rationale": (obj or {}).get("rationale", ""),
        "edits": (obj or {}).get("edits") if isinstance((obj or {}).get("edits"), list) else [],
        "parse_ok": obj is not None, "model": str(getattr(res, "model", "") or ""), "raw": content[:4000],
    }
    if obj is None:
        proposal["error"] = "模型输出不是合法 JSON 提案"
    return proposal


def validate_edits(root, edits: list) -> list[str]:
    """校验提案的每一次精确替换是否安全可应用。返回错误列表（空表示通过）。"""
    root = Path(root).resolve()
    errors: list[str] = []
    if not isinstance(edits, list) or not edits:
        return ["提案中没有任何 edits"]
    if len(edits) > 5:
        errors.append("edit 数量过多（>5）")
    for i, ed in enumerate(edits):
        if not isinstance(ed, dict):
            errors.append(f"edit#{i}: 不是对象")
            continue
        rel = str(ed.get("file") or "").replace("\\", "/").strip()
        find = ed.get("find")
        repl = ed.get("replace")
        if not rel or not isinstance(find, str) or not isinstance(repl, str):
            errors.append(f"edit#{i}: 缺少 file/find/replace")
            continue
        if not rel.startswith("amika_ng/") or not rel.endswith(".py") or ".." in rel.split("/"):
            errors.append(f"edit#{i}: 只允许修改 amika_ng/ 下的 .py 文件（收到 {rel}）")
            continue
        if not find.strip():
            errors.append(f"edit#{i}: find 不能为空")
            continue
        if find == repl:
            errors.append(f"edit#{i}: find 与 replace 相同")
            continue
        target = (root / rel).resolve()
        try:
            target.relative_to(root)
        except Exception:
            errors.append(f"edit#{i}: 路径越界 {rel}")
            continue
        if not target.is_file():
            errors.append(f"edit#{i}: 文件不存在 {rel}")
            continue
        try:
            text = target.read_text(encoding="utf-8")
        except Exception as exc:
            errors.append(f"edit#{i}: 读取失败 {rel}: {exc}")
            continue
        n = text.count(find)
        if n == 0:
            errors.append(f"edit#{i}: 在 {rel} 中找不到 find 片段")
        elif n > 1:
            errors.append(f"edit#{i}: find 在 {rel} 中出现 {n} 次，不唯一")
    return errors


def apply_edits(root, edits: list) -> list[str]:
    """把校验通过的精确替换应用到 root（调用前应先 validate_edits）。返回修改过的文件相对路径。"""
    root = Path(root).resolve()
    touched: list[str] = []
    for ed in edits:
        rel = str(ed["file"]).replace("\\", "/")
        target = (root / rel).resolve()
        text = target.read_text(encoding="utf-8")
        if text.count(ed["find"]) != 1:
            raise ValueError(f"edit 不再唯一：{rel}")
        target.write_text(text.replace(ed["find"], ed["replace"], 1), encoding="utf-8")
        if rel not in touched:
            touched.append(rel)
    return touched


def save_proposal(store_dir, proposal: dict) -> str:
    d = Path(store_dir) / PROPOSALS_DIR
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"proposal-{_ts()}-{os.getpid()}.json"
    p.write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(p)


def _ignore_for_copy(directory: str, names: list[str]):
    ignored = []
    for n in names:
        if n in _SKIP_DIRS or n.endswith((".exe", ".pyd", ".dll", ".so", ".npz", ".gguf", ".db")):
            ignored.append(n)
    return ignored


def sandbox_test(root, edits: list, *, tests: str = "tests", python_exe: Optional[str] = None,
                 timeout_s: int = 900, store_dir=None, log_fn: Optional[Callable[[str], None]] = None) -> dict:
    """在临时沙盒副本中应用 edits 并跑 pytest，不触碰真实仓库。"""
    root = Path(root).resolve()
    base = Path(store_dir) if store_dir else Path(tempfile.gettempdir()) / "amika_selfmodel"
    sb_root = base / "sandbox"
    sb_root.mkdir(parents=True, exist_ok=True)
    sandbox = Path(tempfile.mkdtemp(prefix="run-", dir=str(sb_root)))
    try:
        dst = sandbox / "repo"
        shutil.copytree(root, dst, ignore=_ignore_for_copy)
        try:
            apply_edits(dst, edits)
        except Exception as exc:
            return {"ok": False, "stage": "apply", "returncode": -1, "output_tail": f"{type(exc).__name__}: {exc}", "sandbox": str(dst)}
        py = python_exe or sys.executable
        cmd = [py, "-m", "pytest", "-q", "-x", "--no-header", tests]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(dst) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if log_fn:
            log_fn(f"[evolve-code] 沙盒运行: {' '.join(cmd)} (cwd={dst})")
        try:
            proc = subprocess.run(cmd, cwd=str(dst), env=env, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=timeout_s)
            out = (proc.stdout or "") + (proc.stderr or "")
            ok = proc.returncode == 0
            return {"ok": ok, "stage": "pytest", "returncode": proc.returncode,
                    "output_tail": out[-3000:], "sandbox": str(dst)}
        except subprocess.TimeoutExpired as exc:
            return {"ok": False, "stage": "timeout", "returncode": -2, "output_tail": f"pytest 超时（{timeout_s}s）: {exc}", "sandbox": str(dst)}
    finally:
        shutil.rmtree(sandbox, ignore_errors=True)


def backup_files(root, rel_paths: list[str], backup_dir) -> list[str]:
    root = Path(root).resolve()
    bd = Path(backup_dir)
    saved = []
    for rel in rel_paths:
        src = (root / rel).resolve()
        dst = bd / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        saved.append(str(dst))
    return saved


def evolve_code(config: Optional[dict] = None, goal: str = "", *, router=None, apply: bool = False,
                test: bool = False, tests: str = "tests", store_dir=None, root=None,
                log_fn: Optional[Callable[[str], None]] = None, verbose: bool = True) -> dict:
    """完整的代码进化一轮：提提案 → 校验 → (可选)沙盒测试 → (可选)备份并应用。"""
    def log(msg: str) -> None:
        if verbose:
            (log_fn or print)(msg)

    root = Path(root) if root else repo_root()
    paths = _paths(config, store_dir)
    sd: Path = paths["dir"]
    sd.mkdir(parents=True, exist_ok=True)
    rec: dict = {"kind": "code", "goal": str(goal), "status": "proposed"}
    try:
        facts = collect_repo_facts(root)
        proposal = propose_code_change(goal, router=router, config=config, facts=facts, root=root)
    except Exception as exc:
        rec.update({"status": "error", "error": f"{type(exc).__name__}: {exc}"})
        append_history(sd, rec)
        return rec
    prop_path = save_proposal(sd, proposal)
    rec.update({"summary": proposal.get("summary"), "proposal_path": prop_path, "edits": len(proposal.get("edits") or [])})
    if not proposal.get("parse_ok"):
        rec["status"] = "invalid_output"
        append_history(sd, rec)
        return rec
    edits = proposal.get("edits") or []
    if not edits:
        rec["status"] = "no_change"
        rec["rationale"] = proposal.get("rationale")
        append_history(sd, rec)
        return rec
    errors = validate_edits(root, edits)
    if errors:
        rec.update({"status": "invalid_edits", "errors": errors})
        append_history(sd, rec)
        return rec
    log(f"[evolve-code] 提案已生成: {proposal.get('summary')}；{len(edits)} 处修改 → {prop_path}")
    if test or apply:
        sb = sandbox_test(root, edits, tests=tests, store_dir=sd, log_fn=log_fn)
        rec.update({"sandbox_ok": sb.get("ok"), "sandbox_tail": sb.get("output_tail", "")[-800:], "sandbox_stage": sb.get("stage")})
        if not sb.get("ok"):
            rec["status"] = "tests_failed"
            append_history(sd, rec)
            return rec
    if apply:
        touched = []
        for ed in edits:
            rel = str(ed["file"]).replace("\\", "/")
            if rel not in touched:
                touched.append(rel)
        bdir = sd / BACKUPS_DIR / f"code-{_ts()}"
        saved = backup_files(root, touched, bdir)
        try:
            apply_edits(root, edits)
        except Exception as exc:
            for src in saved:  # 回滚
                rel = Path(src).relative_to(bdir)
                shutil.copy2(src, (root / rel))
            rec.update({"status": "apply_failed", "error": f"{type(exc).__name__}: {exc}"})
            append_history(sd, rec)
            return rec
        rec.update({"status": "applied", "files": touched, "backup_dir": str(bdir)})
    append_history(sd, rec)
    log(f"[evolve-code] 结果: {rec['status']}")
    return rec


# ---------------------------------------------------------------------------- ③ 自科研驱动的自我提升
def self_research_evolve(config: Optional[dict] = None, *, router=None, steps: Optional[int] = None,
                         store_dir=None, log_fn: Optional[Callable[[str], None]] = None,
                         verbose: bool = True) -> dict:
    """独立科研 → 自我进化：research 模块研究失败样本并合成新训练对话，然后续训评估。

    没有失败的升级日志或没有 router 时，只做纯数据续训。
    """
    def log(msg: str) -> None:
        if verbose:
            (log_fn or print)(msg)

    sd = _paths(config, store_dir)["dir"]
    study = None
    try:
        from ..research import self_study  # 延迟导入，避免循环依赖
        study = self_study(config, store_dir=store_dir, router=router, log_fn=log_fn)
        if study:
            log(f"[evolve] 自科研: 分析失败样本 {study.get('failures', 0)} 条，合成新对话 {study.get('pairs', 0)} 条 "
                f"(假设: {str(study.get('hypothesis') or '')[:60]})")
    except ImportError:
        study = None
    except Exception as exc:
        study = {"error": f"{type(exc).__name__}: {exc}"}
        log(f"[evolve] 自科研阶段跳过: {exc}")
    rec = evolve_data(config, steps=steps, store_dir=store_dir, log_fn=log_fn, verbose=verbose)
    rec["self_research"] = study
    return rec