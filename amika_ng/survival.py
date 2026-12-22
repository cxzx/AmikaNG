"""病毒/恶意软件环境下的生存与自愈（0.24.0）。

原则：不假设“杀毒后 AmikaNG 还能被信任”。当宿主机疑似被病毒感染时：

* **先保运行**：安全模式只加载 AmikaNG 自带核心（纯标准库、本地能力、诊断/救援命令），
  关闭联网教师、下载更新、插件扫描、外部脚本执行与自写代码运行；即使第三方依赖损坏也能启动核心；
* **保住可信副本**：`golden_copy` 把 AmikaNG 核心源码做成带 SHA256 清单的金副本；
  自身文件被篡改/删除时可 `self_heal(apply=True, confirm=True)` 从金副本恢复；
* **隔离恢复**：高危感染时建议进入安全模式 + 独立救援环境（见 `rescue.py`）只读挂载宿主机、
  取证、备份、修复引导/包管理器；所有破坏性操作默认只预览；
* **可审计**：进入/退出安全模式、恢复自身文件都写入 `hostguard` 的哈希链审计日志。

边界：AmikaNG 是助手和救援工具，不替代杀毒引擎；反制仅限本机自保，不对外攻击。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path
from typing import Optional

from . import hostguard as hg

SAFE_MODE_FILE = "safe_mode.json"
GOLDEN_DIR = "golden"
GOLDEN_MANIFEST = "golden_manifest.json"

SAFE_MODE_DISABLED = (
    "external_providers", "update_download_apply", "plugin_market_install",
    "selfcode_run", "browser_automation", "remote_webui",
)
SAFE_MODE_ALLOWED = (
    "local_chat_core", "rescue_diagnostics", "fsck_backup_restore", "repair_boot",
    "repair_packages", "host_security_audit", "quarantine_restore", "self_heal",
    "memory_local", "digitalhuman_local",
)


class SurvivalError(RuntimeError):
    pass


def _state_dir(config: Optional[dict]) -> Path:
    p = hg._state_dir(config) / "survival"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _pkg_root() -> Path:
    return Path(__file__).resolve().parent


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_mode_active(config: Optional[dict] = None) -> bool:
    return (_state_dir(config) / SAFE_MODE_FILE).exists()


def safe_mode_status(config: Optional[dict] = None) -> dict:
    p = _state_dir(config) / SAFE_MODE_FILE
    data = {}
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            data = {"active": True, "reason": "状态文件损坏，按安全模式处理"}
    return {"active": p.exists(), **data, "disabled": list(SAFE_MODE_DISABLED),
            "allowed": list(SAFE_MODE_ALLOWED)}


def enter_safe_mode(config: Optional[dict] = None, *, reason: str = "suspected_infection",
                    apply: bool = False) -> dict:
    """进入安全模式（默认仅预览；apply=True 才写入状态文件并广播到子进程）。"""
    out = {"ok": True, "active": safe_mode_active(config), "reason": reason, "apply": bool(apply),
           "disabled": list(SAFE_MODE_DISABLED), "allowed": list(SAFE_MODE_ALLOWED)}
    if not apply:
        out["note"] = "预览：未进入安全模式；确认后加 --apply"
        return out
    p = _state_dir(config) / SAFE_MODE_FILE
    rec = {"active": True, "reason": reason, "entered_at": int(time.time()),
           "pid": os.getpid()}
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    os.environ["AMIKA_SAFE_MODE"] = "1"
    hg.append_audit_log(config, {"op": "enter_safe_mode", "reason": reason})
    out.update({"active": True, "note": "已进入安全模式：仅本地核心/救援/防御能力，外部联网与代码执行已停用"})
    return out


def exit_safe_mode(config: Optional[dict] = None, *, apply: bool = False) -> dict:
    p = _state_dir(config) / SAFE_MODE_FILE
    if not p.exists():
        return {"ok": True, "active": False, "note": "当前不在安全模式"}
    if not apply:
        return {"ok": True, "active": True, "apply": False, "note": "预览：加 --apply 才退出安全模式"}
    try:
        p.unlink()
    except OSError:
        pass
    os.environ.pop("AMIKA_SAFE_MODE", None)
    hg.append_audit_log(config, {"op": "exit_safe_mode"})
    return {"ok": True, "active": False, "apply": True, "note": "已退出安全模式；建议先完成全盘/主机审计"}


def allow_network(config: Optional[dict] = None) -> bool:
    """其他模块在发起外部网络前可调用：安全模式或环境变量禁用时返回 False。"""
    if safe_mode_active(config) or os.environ.get("AMIKA_SAFE_MODE") == "1":
        return False
    return True


def allow_feature(feature: str, config: Optional[dict] = None) -> bool:
    if feature in SAFE_MODE_DISABLED and (safe_mode_active(config) or os.environ.get("AMIKA_SAFE_MODE") == "1"):
        return False
    return True


# ---------------------------------------------------------------------------- 金副本 + 自愈
def _manifest_path(config: Optional[dict]) -> Path:
    return _state_dir(config) / GOLDEN_MANIFEST


def golden_copy(config: Optional[dict] = None, *, apply: bool = False) -> dict:
    """创建 AmikaNG 核心源码金副本（带 SHA256 清单）；默认预览。"""
    root = _pkg_root()
    state = _state_dir(config)
    golden = state / GOLDEN_DIR
    files = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root)
        if "__pycache__" in rel.parts or p.suffix.lower() in (".pyc", ".pyo", ".log", ".db"):
            continue
        if rel.parts and rel.parts[0] == "runtime":
            continue
        files.append(rel)
    manifest = {"created_at": int(time.time()), "root": str(root),
                "files": {str(rel).replace("\\", "/"): {"size": (root / rel).stat().st_size} for rel in files}}
    if not apply:
        return {"ok": True, "apply": False, "files": len(files), "state_dir": str(state),
                "note": "预览：加 --apply 才会写出金副本与 SHA256 清单"}
    try:
        tmp = state / (GOLDEN_DIR + ".tmp")
        if tmp.exists():
            shutil.rmtree(tmp)
        for rel in files:
            dst = tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(root / rel, dst)
        if golden.exists():
            shutil.rmtree(golden)
        tmp.rename(golden)
        for rel in files:
            manifest["files"][str(rel).replace("\\", "/")]["sha256"] = _sha256(root / rel)
        _manifest_path(config).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        hg.append_audit_log(config, {"op": "golden_copy", "files": len(files), "golden": str(golden)})
        return {"ok": True, "apply": True, "files": len(files), "golden": str(golden),
                "manifest": str(_manifest_path(config)), "note": "金副本已创建；可在感染后用于自愈"}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def verify_self(config: Optional[dict] = None) -> dict:
    """比较当前 AmikaNG 核心与金副本清单。"""
    mp = _manifest_path(config)
    if not mp.exists():
        return {"ok": False, "error": "尚未创建金副本；先运行 survival golden --apply",
                "changed": [], "missing": [], "extra": []}
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    golden = _state_dir(config) / GOLDEN_DIR
    changed, missing = [], []
    for rel, meta in (manifest.get("files") or {}).items():
        cur = _pkg_root() / rel
        g = golden / rel
        if cur.exists():
            try:
                if meta.get("sha256") and _sha256(cur) != meta["sha256"]:
                    changed.append(rel)
            except OSError:
                missing.append(rel)
        elif g.exists():
            missing.append(rel)
        else:
            missing.append(rel)
    ok = not changed and not missing
    return {"ok": ok, "changed": changed, "missing": missing, "checked": len(manifest.get("files") or {}),
            "manifest_created_at": manifest.get("created_at"), "golden": str(golden)}


def self_heal(config: Optional[dict] = None, *, apply: bool = False, confirm: bool = False) -> dict:
    """从金副本恢复被病毒篡改/删除的 AmikaNG 文件。默认预览，apply+confirm 才写。"""
    v = verify_self(config)
    if v.get("error"):
        return {"ok": False, "error": v["error"], "apply": bool(apply)}
    targets = list(v.get("changed") or []) + list(v.get("missing") or [])
    out = {"ok": True, "apply": bool(apply), "confirmed": bool(confirm), "targets": targets,
           "changed": v.get("changed"), "missing": v.get("missing")}
    if not targets:
        out["note"] = "AmikaNG 核心文件与金副本一致，无需恢复"
        return out
    if not apply or not confirm:
        out["note"] = "预览：未恢复任何文件；确认自愈需同时 --apply --confirm"
        return out
    golden = _state_dir(config) / GOLDEN_DIR
    root = _pkg_root()
    restored = []
    try:
        for rel in targets:
            src = golden / rel
            if not src.exists():
                continue
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(dst.suffix + ".amika-restore")
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            restored.append(rel)
        hg.append_audit_log(config, {"op": "self_heal", "restored": restored})
        out.update({"restored": restored, "ok": True, "note": f"已从金副本恢复 {len(restored)} 个文件；建议重启 AmikaNG"})
    except Exception as exc:
        out.update({"ok": False, "error": f"{type(exc).__name__}: {exc}", "restored": restored})
    return out


# ---------------------------------------------------------------------------- 感染生存周期
def survival_cycle(config: Optional[dict] = None, *, apply: bool = False,
                   confirm: bool = False) -> dict:
    """病毒生存检查：审计宿主机 + 自身完整性 + 金副本状态，给出运行模式与处置建议。"""
    audit = hg.audit_host(config, save=True)
    host_integrity = hg.check_host_integrity(config)
    self_check = verify_self(config)
    chain = hg.verify_audit_log(config)
    high = int((audit.get("summary") or {}).get("high") or 0)
    self_bad = bool(self_check.get("error")) or not self_check.get("ok", False)
    if high >= 3 or (high >= 1 and not host_integrity.get("ok")):
        mode = "contaminated"
    elif high >= 1 or not host_integrity.get("ok") or self_bad:
        mode = "defensive"
    else:
        mode = "normal"
    actions = []
    recommendations = []
    if mode == "contaminated":
        recommendations += [
            "进入安全模式：`amika-ng survival safe-mode on --apply`",
            "断网/隔离：封禁爆破源 IP（hostsec block <ip> --apply --confirm），停止可疑服务",
            "用金副本自愈自身：`amika-ng survival self-heal --apply --confirm`",
            "重启进入 AmikaNG 独立救援环境（Linux 7.4.0-rc7 + initramfs）只读挂载宿主机取证、备份、修复",
        ]
    elif mode == "defensive":
        recommendations += [
            "运行 `amika-ng hostsec audit` 查看高危项；确认后进入安全模式",
            "如自身文件被改动：`amika-ng survival self-heal`（先预览）",
        ]
    if not self_check.get("ok") and not self_check.get("error"):
        recommendations.append("AmikaNG 自身文件与金副本不一致：先确认变更来源，再从金副本恢复")
    if chain.get("ok") is False:
        recommendations.append("审计哈希链校验失败：保存现场并进入独立救援环境取证")
    out = {
        "ok": mode == "normal", "mode": mode, "contaminated": mode == "contaminated",
        "safe_mode": safe_mode_active(config), "policy": dict(hg.POLICY),
        "host_audit": {"score": audit.get("score"), "grade": audit.get("grade"),
                       "summary": audit.get("summary")},
        "host_integrity": {"ok": host_integrity.get("ok"),
                           "changed": host_integrity.get("changed"),
                           "missing": host_integrity.get("missing")},
        "self_check": {"ok": self_check.get("ok"), "changed": self_check.get("changed"),
                       "missing": self_check.get("missing"), "error": self_check.get("error")},
        "audit_chain_ok": chain.get("ok"), "recommendations": recommendations, "actions": actions,
    }
    if apply and confirm and mode in ("defensive", "contaminated"):
        actions.append({"enter_safe_mode": enter_safe_mode(config, reason=f"survival:{mode}", apply=True)})
        if self_bad and self_check.get("ok") is False and not self_check.get("error"):
            actions.append({"self_heal": self_heal(config, apply=True, confirm=True)})
        out["safe_mode"] = safe_mode_active(config)
    hg.append_audit_log(config, {"op": "survival_cycle", "mode": mode, "apply": bool(apply)})
    return out


def survival_status(config: Optional[dict] = None) -> dict:
    from . import rescue as rs
    sm = safe_mode_status(config)
    sc = verify_self(config)
    return {"ok": True, "safe_mode": sm, "golden": {"exists": not bool(sc.get("error")),
                                                     "ok": sc.get("ok"), "error": sc.get("error"),
                                                     "checked": sc.get("checked")},
            "rescue": rs.rescue_status(config), "policy": dict(hg.POLICY),
            "note": "安全模式下核心本地/救援/防御能力仍可运行；联网与代码执行关闭"}


def format_survival(res: dict) -> str:
    if "mode" in res:
        lines = [f"【AmikaNG 病毒生存评估】运行模式：{res.get('mode')}（感染风险：{'是' if res.get('contaminated') else '否'}）",
                 f"安全模式：{'开启' if res.get('safe_mode') else '关闭'}｜宿主机评分：{(res.get('host_audit') or {}).get('score')}/100",
                 f"宿主机关键文件完整性：{'通过' if (res.get('host_integrity') or {}).get('ok') else '发现变更/未建基线'}"
                 f"｜自身金副本：{'通过' if (res.get('self_check') or {}).get('ok') else '未建或异常'}"
                 f"｜审计链：{'通过' if res.get('audit_chain_ok') else '异常'}"]
        for r in res.get("recommendations") or []:
            lines.append("  · " + r)
        return "\n".join(lines)
    st = res.get("safe_mode") or {}
    g = res.get("golden") or {}
    r = res.get("rescue") or {}
    return "\n".join([
        "【AmikaNG 病毒生存状态】",
        f"  安全模式：{'开启' if st.get('active') else '关闭'}"
        + (f"（原因：{st.get('reason')}）" if st.get("active") and st.get("reason") else ""),
        f"  金副本：{'完整' if g.get('ok') else ('未创建' if g.get('error') else '与当前文件不一致')}",
        f"  独立救援环境：{'就绪' if r.get('ready') else '未就绪'}（目标内核 Linux {r.get('kernel_version')}）",
        "  安全模式下仍可用：本地对话核心、宿主机安全审计、救援诊断/fsck/备份/恢复、修复引导与包管理器、金副本自愈",
        "  策略：仅本机防御；不提供对外攻击/反攻击能力",
    ])