"""AmikaNG 自动修复与自编程能力（0.24.0）。

把「自动修复」限定在可审计、可回滚的范围内，并允许它在明确授权下写代码修复自身：

* 诊断：只读检查自身 Python 源码语法、金副本完整性、状态 JSON；
* 自动恢复：自身文件被篡改/删除时从金副本恢复（需 apply+confirm，调用 survival）；
* 编程修复：可生成修复代码到沙箱；可把补丁应用到 amika_ng 源码，但必须同时满足
  「显式允许源码补丁 + apply + confirm」，且目标必须在 amika_ng 包内、不能是 assets/
  或本安全策略文件，补丁通过 AST 语法/危险调用检查，先备份、失败自动回滚；
* 禁止：修改内核/引导/宿主机安全配置、对外攻击/反攻击、删除用户数据、绕过确认。
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import time
from pathlib import Path
from typing import Optional

from . import hostguard as hg

HISTORY_FILE = "history.jsonl"
PROPOSALS_DIR = "proposals"
BACKUPS_DIR = "backups"

REPAIR_CAPABILITIES = [
    {"id": "diagnose", "desc": "只读诊断自身源码语法、金副本完整性、状态 JSON", "automatic": True, "confirm": False},
    {"id": "restore_golden", "desc": "从金副本恢复被篡改/删除的自身文件", "automatic": True, "confirm": True},
    {"id": "generate_code", "desc": "生成修复代码/脚本到沙箱（不直接改核心）", "automatic": True, "confirm": False},
    {"id": "propose_patch", "desc": "为 amika_ng/*.py 生成补丁提案并做 AST 校验", "automatic": True, "confirm": False},
    {"id": "apply_code_patch", "desc": "把通过校验的补丁写入自身源码（备份+失败回滚）", "automatic": False, "confirm": True, "requires_allow_source_patch": True},
]
FORBIDDEN_EFFECTS = [
    "修改 Linux 救援内核/引导器/宿主机系统安全配置",
    "对外网络攻击或反攻击",
    "删除用户数据或回收站内容",
    "修改 autorepair.py 安全策略自身",
    "绕过 apply+confirm/allow_source_patch 写核心源码",
]
DANGEROUS_NAMES = {"eval", "exec", "__import__", "compile"}
DANGEROUS_IMPORTS = {"ctypes", "cffi"}


class AutoRepairError(RuntimeError):
    pass


def _state_dir(config: Optional[dict] = None) -> Path:
    p = hg._state_dir(config) / "autorepair"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pkg_root() -> Path:
    return Path(__file__).resolve().parent


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def repair_policy() -> dict:
    return {
        "mode": "propose-and-verify-by-default",
        "capabilities": [dict(x) for x in REPAIR_CAPABILITIES],
        "forbidden": list(FORBIDDEN_EFFECTS),
        "auto_apply": "仅金副本恢复可在 apply+confirm 下自动执行；源码补丁必须显式 --allow-code",
        "rollback": "源码补丁写入前备份原文件，编译/写入失败自动回滚",
        "audit": "修复动作写入 hostguard 哈希链审计日志与 autorepair/history.jsonl",
    }


def _normalize_target(target: str) -> tuple[Optional[Path], Optional[str]]:
    raw = str(target or "").strip().replace("\\", "/")
    if not raw:
        return None, "缺少目标文件"
    p = Path(raw)
    if p.is_absolute() or ".." in p.parts:
        return None, "安全限制：目标必须是 amika_ng 包内的相对路径，且不能包含 .."
    parts = list(p.parts)
    if parts and parts[0] == "amika_ng":
        parts = parts[1:]
    if not parts:
        return None, "安全限制：缺少包内文件路径"
    rel = Path(*parts)
    if rel.suffix.lower() != ".py":
        return None, "安全限制：自动编程修复只允许写入 .py 源码文件"
    if any(part in ("assets", "__pycache__") for part in rel.parts):
        return None, "安全限制：不允许修改 assets/ 或 __pycache__/"
    if rel.as_posix() == "autorepair.py":
        return None, "安全限制：不允许自动修改 autorepair.py 安全策略自身"
    root = _pkg_root().resolve()
    dst = (root / rel).resolve()
    try:
        dst.relative_to(root)
    except ValueError:
        return None, "安全限制：目标解析后越出 amika_ng 包目录"
    if dst.exists() and dst.is_symlink():
        return None, "安全限制：不允许通过符号链接修改目标"
    if dst.exists() and dst.is_dir():
        return None, "目标是目录，不能写入源码"
    return dst, None


def _scan_source(source: str) -> dict:
    if len(source.encode("utf-8")) > 512 * 1024:
        return {"ok": False, "error": "补丁过大（>512KB）"}
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return {"ok": False, "error": f"语法错误: 第 {exc.lineno} 行: {exc.msg}"}
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in DANGEROUS_IMPORTS:
                    bad.append(f"禁止导入 {a.name}")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod in DANGEROUS_IMPORTS:
                bad.append(f"禁止导入 {node.module}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in DANGEROUS_NAMES:
                bad.append(f"禁止调用 {node.func.id}()")
    if bad:
        return {"ok": False, "error": "；".join(sorted(set(bad))), "dangerous": sorted(set(bad))}
    return {"ok": True, "lines": len(source.splitlines()), "sha256": _sha256(source.encode("utf-8"))}


def diagnose_self(config: Optional[dict] = None) -> dict:
    """只读诊断：自身源码语法 + 状态 JSON + 金副本完整性。"""
    root = _pkg_root()
    issues = []
    py_files = sorted(p for p in root.rglob("*.py") if "assets" not in p.parts and "__pycache__" not in p.parts)
    syntax_checked = 0
    for p in py_files:
        try:
            ast.parse(p.read_text(encoding="utf-8", errors="replace"))
            syntax_checked += 1
        except SyntaxError as exc:
            issues.append({"kind": "syntax_error", "path": str(p.relative_to(root)).replace("\\", "/"),
                           "line": exc.lineno, "message": exc.msg})
        except OSError as exc:
            issues.append({"kind": "unreadable", "path": str(p), "message": str(exc)})
    state = hg._state_dir(config)
    json_checked = 0
    for p in sorted(state.rglob("*.json")):
        if "golden" in p.parts or "autorepair" in p.parts:
            continue
        try:
            json.loads(p.read_text(encoding="utf-8"))
            json_checked += 1
        except Exception as exc:
            issues.append({"kind": "bad_state_json", "path": str(p), "message": str(exc)})
    try:
        from . import survival as sv
        golden = sv.verify_self(config)
    except Exception as exc:
        golden = {"ok": False, "error": str(exc)}
    golden_available = not bool(golden.get("error"))
    if golden_available and not golden.get("ok"):
        for rel in (golden.get("changed") or []):
            issues.append({"kind": "self_changed", "path": rel, "message": "与金副本不一致"})
        for rel in (golden.get("missing") or []):
            issues.append({"kind": "self_missing", "path": rel, "message": "文件缺失"})
    return {
        "ok": not issues, "issues": issues, "syntax_checked": syntax_checked,
        "json_checked": json_checked, "golden": golden, "golden_available": golden_available,
        "capabilities": [c["id"] for c in REPAIR_CAPABILITIES],
    }


def generate_code(task: str, *, language: str = "python", config: Optional[dict] = None,
                  name: Optional[str] = None, run_test: bool = True) -> dict:
    """自编程：生成修复/辅助代码到沙箱目录（不改核心源码，安全模式下禁用）。"""
    from . import survival as sv
    if not sv.allow_feature("selfcode_run", config) or sv.safe_mode_active(config):
        return {"ok": False, "error": "安全模式已开启：禁止生成/运行自写代码"}
    if not str(task or "").strip():
        return {"ok": False, "error": "缺少任务描述"}
    from . import selfcode as sc
    res = sc.write_code(task, config=config, name=name, language=language, run_test=run_test)
    if res.get("ok"):
        _record(config, "generate_code", {"path": res.get("path"), "task": str(task)[:200]})
    return res


def propose_patch(target: str, new_source: str, *, reason: str = "", config: Optional[dict] = None) -> dict:
    """为一个 amika_ng/*.py 文件创建修复补丁提案（不修改源码）。"""
    dst, err = _normalize_target(target)
    if err:
        return {"ok": False, "error": err}
    scan = _scan_source(str(new_source or ""))
    pid = "p" + hashlib.sha1((str(dst) + str(new_source) + str(time.time())).encode("utf-8")).hexdigest()[:12]
    prop_dir = _state_dir(config) / PROPOSALS_DIR
    prop_dir.mkdir(parents=True, exist_ok=True)
    old_source = dst.read_text(encoding="utf-8", errors="replace") if dst.exists() else ""
    diff = "".join(difflib.unified_diff(old_source.splitlines(True), str(new_source).splitlines(True),
                                        fromfile="old/" + dst.name, tofile="new/" + dst.name))
    item = {
        "id": pid, "target": str(dst.relative_to(_pkg_root().resolve())).replace("\\", "/"),
        "target_abs": str(dst), "reason": str(reason)[:500], "created_at": int(time.time()),
        "source": str(new_source), "sha256": _sha256(str(new_source).encode("utf-8")),
        "syntax_ok": bool(scan.get("ok")), "validation_error": scan.get("error"),
        "diff": diff[:12000], "diff_lines": len(diff.splitlines()), "status": "proposed",
    }
    (prop_dir / f"{pid}.json").write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    _record(config, "propose_patch", {"id": pid, "target": item["target"], "syntax_ok": item["syntax_ok"]})
    return {"ok": True, "id": pid, "target": item["target"], "syntax_ok": item["syntax_ok"],
            "validation_error": scan.get("error"), "diff_lines": item["diff_lines"],
            "proposal_path": str(prop_dir / f"{pid}.json"),
            "note": "补丁提案已保存；核心源码未被修改，应用需 --apply --confirm --allow-code"}


def _load_proposal(pid: str, config: Optional[dict] = None) -> tuple[Optional[dict], Optional[Path], Optional[str]]:
    safe = "".join(c for c in str(pid or "") if c.isalnum() or c in "_-")
    p = _state_dir(config) / PROPOSALS_DIR / f"{safe}.json"
    if not p.is_file():
        return None, None, f"找不到补丁提案 {pid}"
    try:
        item = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        return None, None, f"提案读取失败: {exc}"
    return item, p, None


def validate_proposal(pid: str, config: Optional[dict] = None) -> dict:
    item, p, err = _load_proposal(pid, config)
    if err:
        return {"ok": False, "error": err}
    dst, terr = _normalize_target(item.get("target"))
    if terr:
        return {"ok": False, "error": terr}
    scan = _scan_source(str(item.get("source") or ""))
    res = {"ok": bool(scan.get("ok")), "id": item.get("id"), "target": item.get("target"),
           "scan": scan, "proposal_path": str(p),
           "note": "校验通过；应用仍需 --apply --confirm --allow-code" if scan.get("ok") else scan.get("error")}
    return res


def apply_proposal(pid: str, config: Optional[dict] = None, *, apply: bool = False,
                   confirm: bool = False, allow_source_patch: bool = False) -> dict:
    item, p, err = _load_proposal(pid, config)
    if err:
        return {"ok": False, "error": err}
    cfg_allow = False
    if isinstance(config, dict):
        cfg_allow = bool((config.get("self_repair") or {}).get("allow_source_patch"))
    allowed = bool(allow_source_patch or cfg_allow)
    val = validate_proposal(pid, config)
    if not val.get("ok"):
        return {"ok": False, "error": val.get("error"), "validation": val}
    dst, terr = _normalize_target(item.get("target"))
    if terr:
        return {"ok": False, "error": terr}
    if not apply or not confirm:
        return {"ok": True, "apply": False, "id": item.get("id"), "target": item.get("target"),
                "note": "预览：未写入源码；应用补丁需 --apply --confirm --allow-code"}
    if not allowed:
        return {"ok": False, "error": "安全限制：写核心源码还需显式 --allow-code（或配置 self_repair.allow_source_patch=true）"}
    from . import survival as sv
    if sv.safe_mode_active(config):
        return {"ok": False, "error": "安全模式已开启：禁止自动修改核心源码"}
    root = _pkg_root().resolve()
    backup_dir = _state_dir(config) / BACKUPS_DIR
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{int(time.time())}_{dst.relative_to(root).as_posix().replace('/', '__')}.bak"
    old_bytes = dst.read_bytes() if dst.exists() else None
    source = str(item.get("source") or "")
    try:
        if old_bytes is not None:
            backup.write_bytes(old_bytes)
        tmp = dst.with_suffix(dst.suffix + ".amika-repair")
        tmp.write_text(source, encoding="utf-8")
        compile(source, str(dst), "exec")  # 写入前再次内存编译校验
        os.replace(tmp, dst)
        item.update({"status": "applied", "applied_at": int(time.time()), "backup": str(backup) if old_bytes is not None else None})
        p.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
        hg.append_audit_log(config, {"op": "autorepair_apply", "id": item.get("id"), "target": item.get("target"),
                                     "backup": str(backup) if old_bytes is not None else None})
        _record(config, "apply_patch", {"id": item.get("id"), "target": item.get("target"), "backup": str(backup)})
        return {"ok": True, "apply": True, "id": item.get("id"), "target": item.get("target"),
                "backup": str(backup) if old_bytes is not None else None,
                "note": "补丁已应用并通过语法编译；如运行异常可回滚到备份"}
    except Exception as exc:
        try:
            if old_bytes is not None:
                dst.write_bytes(old_bytes)
            elif dst.exists():
                dst.unlink()
        except Exception:
            pass
        return {"ok": False, "error": f"应用失败并已回滚: {type(exc).__name__}: {exc}", "target": item.get("target")}


def repair_cycle(config: Optional[dict] = None, *, apply: bool = False,
                 confirm: bool = False, allow_source_patch: bool = False) -> dict:
    """自动修复周期：诊断 → 金副本恢复（需确认）→ 汇总；源码补丁仅显式授权后应用。"""
    diag = diagnose_self(config)
    healed = None
    if diag.get("golden_available") and not (diag.get("golden") or {}).get("ok", True):
        from . import survival as sv
        healed = sv.self_heal(config, apply=apply, confirm=confirm)
    actions = []
    if healed:
        actions.append({"type": "golden_restore", "apply": bool(healed.get("apply")), "restored": healed.get("restored")})
    next_actions = []
    if not diag.get("golden_available"):
        next_actions.append("尚未创建自身金副本：运行 `amika-ng survival golden --apply`")
    kinds = sorted({i.get("kind") for i in diag.get("issues") or []})
    if "syntax_error" in kinds:
        next_actions.append("发现语法错误：先恢复金副本，或生成补丁提案（selfrepair propose ...）再校验应用")
    if "bad_state_json" in kinds:
        next_actions.append("发现状态 JSON 损坏：备份后从金副本/默认配置恢复（需人工确认）")
    if diag.get("issues") and apply and confirm and allow_source_patch:
        next_actions.append("已授权源码补丁；请对具体提案运行 selfrepair apply <id> --apply --confirm --allow-code")
    out = {
        "ok": bool(not diag.get("issues") or (healed and healed.get("ok"))),
        "apply": bool(apply), "confirm": bool(confirm), "allow_source_patch": bool(allow_source_patch),
        "diagnose": diag, "healed": healed, "actions": actions,
        "next_actions": next_actions, "policy": repair_policy(),
        "note": ("自动修复周期完成" if apply and confirm else "预览：诊断完成；破坏性/写入操作需 apply+confirm"),
    }
    _record(config, "repair_cycle", {"ok": out["ok"], "apply": out["apply"], "issues": len(diag.get("issues") or [])})
    return out


def _record(config: Optional[dict], op: str, info: dict) -> None:
    try:
        p = _state_dir(config) / HISTORY_FILE
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"ts": int(time.time()), "op": op, **info}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def history(config: Optional[dict] = None, limit: int = 20) -> list[dict]:
    p = _state_dir(config) / HISTORY_FILE
    if not p.is_file():
        return []
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def repair_status(config: Optional[dict] = None) -> dict:
    return {"ok": True, "policy": repair_policy(), "diagnose": diagnose_self(config),
            "history": history(config, 10)}


def format_repair(res: dict) -> str:
    if not res.get("ok") and res.get("error"):
        return "自动修复：" + str(res["error"])
    if "policy" in res and "diagnose" in res:
        policy = res["policy"]
        diag = res["diagnose"]
        lines = ["【AmikaNG 自动修复与自编程能力】",
                 "允许能力："]
        for c in policy.get("capabilities") or []:
            lock = "需确认" if c.get("confirm") else "自动"
            extra = " + 显式 --allow-code" if c.get("requires_allow_source_patch") else ""
            lines.append(f"  · {c.get('id')}（{lock}{extra}）：{c.get('desc')}")
        lines.append("禁止：")
        for f in policy.get("forbidden") or []:
            lines.append(f"  · {f}")
        lines.append(f"自身诊断：语法检查 {diag.get('syntax_checked')} 个文件，问题 {len(diag.get('issues') or [])} 个")
        for i in (diag.get("issues") or [])[:6]:
            lines.append(f"  ! {i.get('kind')}: {i.get('path')} {i.get('message') or ''}")
        return "\n".join(lines)
    return str(res.get("note") or res.get("error") or json.dumps(res, ensure_ascii=False)[:500])