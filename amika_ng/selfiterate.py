"""AmikaNG 自我完善维护与自我版本升级迭代（0.31.0，纯 Python 标准库自研）。

把已经存在的自维护、自修复和补丁安全策略串成一条可审计、可回滚的迭代闭环：

    status   查看当前版本、体检、待处理补丁与历史
    plan     生成下一步迭代计划（只读，不写源码）
    maintain 运行自维护体检 + 自动修复预览/确认恢复
    apply    应用经确认的补丁（可选）→ 提升语义化版本号 → 刷新金副本 → 写历史
    rollback 回滚最近一次迭代的版本文件与补丁文件
    history  查看迭代审计记录

安全边界：默认只读预览；写核心源码必须 --apply --confirm，
应用源码补丁还必须 --allow-code；安全模式下禁止写源码。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

from . import autorepair as ar
from . import hostguard as hg
from . import selfmaint as sm
from . import survival as sv
from . import __version__

SELFITER_VERSION = "0.31.0"
HISTORY_FILE = "iteration_history.jsonl"
BACKUPS_DIR = "backups"
_VERSION_RE = re.compile(r'(?m)^(__version__\s*=\s*")([^"]+)(")')
_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)")


def _state_dir(config: Optional[dict] = None) -> Path:
    p = sm._state_dir(config) / "iterations"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pkg_root() -> Path:
    return Path(__file__).resolve().parent


def _version_file() -> Path:
    return _pkg_root() / "__init__.py"


def _read_version(path: Optional[Path] = None) -> str:
    p = path or _version_file()
    try:
        m = _VERSION_RE.search(p.read_text(encoding="utf-8"))
        if m:
            return m.group(2)
    except OSError:
        pass
    return __version__


def parse_semver(version: str) -> tuple[int, int, int]:
    m = _SEMVER_RE.match(str(version or "").strip())
    if not m:
        raise ValueError(f"无效语义化版本号：{version!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def bump_semver(version: str, part: str = "patch") -> str:
    major, minor, patch = parse_semver(version)
    part = str(part or "patch").lower()
    if part == "major":
        return f"{major + 1}.0.0"
    if part == "minor":
        return f"{major}.{minor + 1}.0"
    if part == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError("bump 只能是 patch / minor / major")


def _pending_proposals(config: Optional[dict] = None) -> list[dict]:
    out = []
    try:
        pdir = ar._state_dir(config) / ar.PROPOSALS_DIR
        if not pdir.is_dir():
            return out
        for p in sorted(pdir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                item = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if item.get("status") == "proposed" and item.get("syntax_ok"):
                out.append({"id": item.get("id"), "target": item.get("target"),
                            "reason": item.get("reason"), "syntax_ok": item.get("syntax_ok"),
                            "created_at": item.get("created_at")})
    except Exception:
        pass
    return out


def _history_rows(config: Optional[dict] = None, limit: int = 50) -> list[dict]:
    p = _state_dir(config) / HISTORY_FILE
    if not p.is_file():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, int(limit)):]:
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def _append_history(config: Optional[dict], item: dict) -> None:
    p = _state_dir(config) / HISTORY_FILE
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(item, ensure_ascii=False) + "\n")


def _audit(config: Optional[dict], event: dict) -> None:
    try:
        hg.append_audit_log(config, event)
    except Exception:
        pass


def _short_issues(diag: dict) -> list[dict]:
    return [i for i in (diag.get("issues") or [])
            if i.get("kind") in ("syntax_error", "bad_state_json", "unreadable")]


def iteration_status(config: Optional[dict] = None) -> dict:
    cur = _read_version()
    try:
        safe = sv.safe_mode_active(config)
    except Exception:
        safe = False
    return {
        "ok": True, "engine": "amika-self-iteration", "engine_version": SELFITER_VERSION,
        "version": cur, "next_patch": bump_semver(cur, "patch"),
        "next_minor": bump_semver(cur, "minor"), "next_major": bump_semver(cur, "major"),
        "safe_mode": bool(safe), "pending_proposals": _pending_proposals(config),
        "history": _history_rows(config, 10),
        "policy": "默认只读；写核心源码需 --apply --confirm；应用补丁另需 --allow-code；安全模式禁止写源码",
    }


def plan_iteration(config: Optional[dict] = None, *, bump: str = "patch",
                   note: str = "", proposal_id: Optional[str] = None) -> dict:
    cur = _read_version()
    nxt = bump_semver(cur, bump)
    diag = ar.diagnose_self(config)
    pending = _pending_proposals(config)
    blocking = _short_issues(diag)
    steps = [
        "运行自维护体检与安全审计（只读）",
        "检查补丁提案语法、危险调用与沙箱测试状态",
        "备份 __init__.py 与待修改源码",
        "在 --apply --confirm 且必要时 --allow-code 下应用补丁",
        "提升语义化版本号并追加迭代历史",
        "重建金副本基线并记录审计链",
        "运行语法编译检查；失败自动回滚",
    ]
    if proposal_id:
        steps.insert(2, f"应用补丁提案 {proposal_id}")
    return {
        "ok": not blocking, "preview": True, "current": cur, "next": nxt, "bump": bump,
        "note": str(note)[:500], "proposal_id": proposal_id or None,
        "pending_proposals": pending, "blocking_issues": blocking,
        "diagnose_ok": bool(diag.get("ok")), "issues": diag.get("issues") or [],
        "steps": steps, "requires": ["--apply", "--confirm"] + (["--allow-code"] if proposal_id else []),
    }


def maintain_cycle(config: Optional[dict] = None, *, apply: bool = False,
                   confirm: bool = False) -> dict:
    """运行自维护闭环 + 自动修复诊断/金副本恢复；默认只读预览。"""
    maint = sm.self_maintenance_cycle(config, check_updates=False)
    repair = ar.repair_cycle(config, apply=bool(apply), confirm=bool(confirm),
                             allow_source_patch=False)
    return {"ok": bool(maint.get("ok") and repair.get("ok")), "version": _read_version(),
            "maintenance": maint, "repair": repair,
            "note": "默认预览；金副本恢复需 --apply --confirm"}


def _restore_file(target: Path, backup: Optional[str]) -> bool:
    if not backup:
        return False
    bp = Path(backup)
    if not bp.is_file():
        return False
    tmp = target.with_suffix(target.suffix + ".amika-iterate-rb")
    shutil.copy2(bp, tmp)
    os.replace(tmp, target)
    return True


def apply_iteration(config: Optional[dict] = None, *, bump: str = "patch", note: str = "",
                    apply: bool = False, confirm: bool = False,
                    proposal_id: Optional[str] = None, allow_source_patch: bool = False,
                    refresh_golden: bool = True) -> dict:
    """执行一次受控自我迭代：可选补丁 + 版本提升 + 金副本刷新 + 历史记录。"""
    plan = plan_iteration(config, bump=bump, note=note, proposal_id=proposal_id)
    if not plan.get("ok"):
        return {"ok": False, "applied": False, "error": "存在语法/状态文件阻塞问题，先修复后再迭代",
                "plan": plan}
    if sv.safe_mode_active(config):
        return {"ok": False, "applied": False, "error": "安全模式已开启：禁止自动修改核心源码和版本"}
    if not apply or not confirm:
        return {"ok": True, "applied": False, "preview": True, "plan": plan,
                "note": "预览：未写任何文件；真正执行需 --apply --confirm（补丁还需 --allow-code）"}

    old_version = plan["current"]
    new_version = plan["next"]
    vfile = _version_file()
    backup_dir = _state_dir(config) / BACKUPS_DIR
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    version_backup = backup_dir / f"{ts}_init.py.bak"
    old_text = vfile.read_text(encoding="utf-8")
    shutil.copy2(vfile, version_backup)
    patch_backup = None
    patch_target = None
    try:
        if proposal_id:
            val = ar.validate_proposal(proposal_id, config)
            if not val.get("ok"):
                return {"ok": False, "applied": False, "error": val.get("error"), "validation": val}
            res = ar.apply_proposal(proposal_id, config, apply=True, confirm=True,
                                    allow_source_patch=bool(allow_source_patch))
            if not res.get("ok"):
                return {"ok": False, "applied": False, "error": res.get("error"), "patch": res}
            patch_backup = res.get("backup")
            patch_target = res.get("target")
        m = _VERSION_RE.search(old_text)
        if not m:
            raise ValueError("__init__.py 中找不到 __version__ 定义")
        new_text = old_text[:m.start(2)] + new_version + old_text[m.end(2):]
        compile(new_text, str(vfile), "exec")
        tmp = vfile.with_suffix(".py.amika-iterate")
        tmp.write_text(new_text, encoding="utf-8")
        os.replace(tmp, vfile)

        after = ar.diagnose_self(config)
        blocking_after = _short_issues(after)
        if blocking_after:
            raise RuntimeError("迭代后语法/状态检查失败：" + json.dumps(blocking_after, ensure_ascii=False))

        golden = {"ok": True, "skipped": True}
        if refresh_golden:
            golden = sv.golden_copy(config, apply=True)

        rec = {
            "ts": int(time.time()), "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "status": "applied", "from": old_version, "to": new_version,
            "bump": bump, "note": str(note)[:500], "proposal_id": proposal_id,
            "version_backup": str(version_backup), "patch_backup": patch_backup,
            "patch_target": patch_target, "golden_refreshed": bool(golden.get("ok")),
        }
        _append_history(config, rec)
        _audit(config, {"op": "self_iteration_apply", "from": old_version, "to": new_version,
                        "proposal_id": proposal_id, "golden_refreshed": bool(golden.get("ok"))})
        return {"ok": True, "applied": True, "from": old_version, "to": new_version,
                "backup": str(version_backup), "patch_backup": patch_backup,
                "golden": golden, "record": rec,
                "note": f"已迭代到 {new_version}；如异常可运行 selfiterate rollback --confirm"}
    except Exception as exc:
        try:
            vfile.write_text(old_text, encoding="utf-8")
        except Exception:
            _restore_file(vfile, str(version_backup))
        if patch_target and patch_backup:
            try:
                _restore_file(_pkg_root() / patch_target, patch_backup)
            except Exception:
                pass
        return {"ok": False, "applied": False, "error": f"迭代失败并已回滚：{type(exc).__name__}: {exc}"}


def rollback_iteration(config: Optional[dict] = None, *, confirm: bool = False,
                       refresh_golden: bool = True) -> dict:
    rows = [r for r in _history_rows(config, 200) if r.get("status") == "applied"]
    if not rows:
        return {"ok": False, "error": "没有可回滚的迭代记录"}
    rec = rows[-1]
    if not confirm:
        return {"ok": True, "preview": True, "target": rec,
                "note": "预览：未恢复文件；回滚需 --confirm"}
    vfile = _version_file()
    if not _restore_file(vfile, rec.get("version_backup")):
        return {"ok": False, "error": "版本备份不存在，无法回滚"}
    patch_restored = False
    if rec.get("patch_target") and rec.get("patch_backup"):
        patch_restored = _restore_file(_pkg_root() / rec["patch_target"], rec["patch_backup"])
    golden = {"ok": True, "skipped": True}
    if refresh_golden:
        golden = sv.golden_copy(config, apply=True)
    rb = {"ts": int(time.time()), "status": "rolled_back", "from": rec.get("to"),
          "to": rec.get("from"), "note": f"回滚 {rec.get('from')} -> {rec.get('to')}",
          "version_backup": rec.get("version_backup"), "patch_restored": patch_restored}
    _append_history(config, rb)
    _audit(config, {"op": "self_iteration_rollback", "from": rec.get("to"), "to": rec.get("from")})
    return {"ok": True, "rolled_back": True, "from": rec.get("to"), "to": _read_version(),
            "patch_restored": patch_restored, "golden": golden,
            "note": f"已回滚到 {rec.get('from')}；重启后生效"}


def format_iteration(res: dict) -> str:
    if "history" in res and "version" in res and "preview" not in res and "applied" not in res:
        lines = [f"AmikaNG 自我迭代状态（v{res.get('version')} · {res.get('engine_version')}）",
                 f"  安全模式：{'开启' if res.get('safe_mode') else '关闭'}",
                 f"  待处理补丁：{len(res.get('pending_proposals') or [])} 个"]
        for p in (res.get("pending_proposals") or [])[:8]:
            lines.append(f"    - {p.get('id')} → {p.get('target')}（语法={p.get('syntax_ok')}）")
        for h in (res.get("history") or [])[:5]:
            lines.append(f"  历史：{h.get('time','')} {h.get('from','?')} → {h.get('to','?')} [{h.get('status')}]")
        return "\n".join(lines)
    if "steps" in res:
        lines = [f"迭代计划：{res.get('current')} → {res.get('next')}（{res.get('bump')}）",
                 f"  可执行：{res.get('ok')} · 需参数：{' '.join(res.get('requires') or [])}"]
        for s in res.get("steps") or []:
            lines.append("  • " + s)
        if res.get("blocking_issues"):
            lines.append("  阻塞问题：")
            for i in res.get("blocking_issues") or []:
                lines.append(f"    - {i.get('kind')}: {i.get('path')}")
        return "\n".join(lines)
    if "maintenance" in res:
        return (f"自我维护：体检={'通过' if res.get('maintenance', {}).get('ok') else '需关注'} · "
                f"修复诊断={'通过' if res.get('repair', {}).get('ok') else '发现问题'}\n  {res.get('note','')}")
    return res.get("note") or res.get("error") or json.dumps(res, ensure_ascii=False)
