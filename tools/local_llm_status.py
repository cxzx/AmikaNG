# -*- coding: utf-8 -*-
"""本地托底链体检：网关 → 本地模型 → 看守 → 工具调用，一条链全部打一遍。

为什么要有它：托底链的失败方式都很"安静"——模型文件搬到别的盘、看守没起来、
端口被占、patch 层被 DSH 重写、`auto` 预算被云端吃光。这些都不会自己报警，
只有真的去问一次"现在能不能出词"才知道。这个脚本就是那个"问一次"。

用法：
    python status.py              # 人看
    python status.py --json       # 机读（站会/日报引用）
    python status.py --with-tools # 额外真跑一次 function calling（约 10s CPU）
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
GW = "http://127.0.0.1:5800"
LM = "http://127.0.0.1:8090"
CONFIG = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
DSH_PATCH = Path.home() / ".dsh" / "profiles" / "desktop" / "cordis.patch.yml"
WATCHDOG_STATUS = HERE / "watchdog_status.json"
MODEL_CANDIDATES = [
    r"D:\AmikaNG\models\qwen2.5-1.5b-instruct-q4_k_m.gguf",
    r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG\models\qwen2.5-1.5b-instruct-q4_k_m.gguf",
]


def _get(url: str, timeout: float = 8.0):
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _post(url: str, payload: dict, timeout: float = 120.0):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _watchdog_alive() -> bool:
    """看守是否在跑：先看长驻进程的 pid 文件，再看计划任务（双保险，任一在就算）。

    Windows 上 os.kill(pid, 0) 会抛 SystemError(WinError 87)，所以用 tasklist 查 PID。
    """
    import subprocess

    pid_file = HERE / "watchdog.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        pid = 0
    if pid:
        try:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                 capture_output=True, text=True, timeout=15)
            if str(pid) in (out.stdout or ""):
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    # 长驻进程没了也不等于没人在守：计划任务每 5 分钟还会来一次
    try:
        out = subprocess.run(["schtasks", "/Query", "/TN", "AmikaLocalLLMGuard", "/NH"],
                             capture_output=True, text=True, timeout=20)
        return "AmikaLocalLLMGuard" in (out.stdout or "") and not out.returncode
    except (OSError, subprocess.SubprocessError):
        return False


def collect(with_tools: bool = False) -> dict:
    out: dict = {"checked_at": datetime.now().isoformat(timespec="seconds")}

    try:
        st = _get(f"{GW}/v1/status")
        out["gateway"] = {"ok": True, "version": st.get("version")}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out["gateway"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    try:
        models = _get(f"{GW}/v1/models", timeout=6)
        ids = [m.get("id") for m in (models.get("data") or [])]
        out["gateway_models"] = {"count": len(ids), "has_local_qwen": "local-qwen" in ids}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out["gateway_models"] = {"count": 0, "has_local_qwen": False, "error": str(exc)}

    try:
        h = _get(f"{LM}/health", timeout=6)
        out["local_model"] = {"ok": bool(h.get("ok")), "loaded": bool(h.get("loaded")),
                              "load_ms": h.get("load_ms"), "calls": h.get("calls"),
                              "model": h.get("model")}
    except (urllib.error.URLError, OSError, ValueError) as exc:
        out["local_model"] = {"ok": False, "loaded": False, "error": f"{type(exc).__name__}: {exc}"}

    found = [p for p in MODEL_CANDIDATES if Path(p).exists()]
    out["model_file"] = {"found": bool(found), "path": found[0] if found else None,
                         "size_mb": round(Path(found[0]).stat().st_size / 1048576, 1) if found else 0}

    try:
        ws = json.loads(WATCHDOG_STATUS.read_text(encoding="utf-8"))
        out["watchdog"] = {
            "healthy": bool(ws.get("healthy")),
            "restarts": ws.get("restarts", 0),
            "last_healthy_at": ws.get("last_healthy_at"),
            "last_error": ws.get("last_error", ""),
            "alive": _watchdog_alive(),
        }
    except (OSError, ValueError):
        out["watchdog"] = {"healthy": None, "alive": _watchdog_alive(), "note": "还没有 watchdog_status.json"}

    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        r = cfg.get("router") or {}
        out["router"] = {"auto_deadline_s": r.get("auto_deadline_s"),
                         "auto_reserve_s": r.get("auto_reserve_s"),
                         "tail_backends": r.get("tail_backends")}
    except (OSError, ValueError) as exc:
        out["router"] = {"error": str(exc)}

    try:
        text = DSH_PATCH.read_text(encoding="utf-8")
        out["dsh_patch"] = {
            "path": str(DSH_PATCH),
            "has_local_qwen": "local-qwen" in text,
            "default_model_auto": any(line.strip() == "model: auto" for line in text.splitlines()),
        }
    except OSError as exc:
        out["dsh_patch"] = {"error": str(exc)}

    if with_tools:
        try:
            res = _post(f"{GW}/v1/chat/completions", {
                "model": "local-qwen",
                "messages": [{"role": "user", "content": "查一下看板有多少任务，用工具。"}],
                "max_tokens": 160, "temperature": 0.1,
                "tools": [{"type": "function", "function": {
                    "name": "board_stats", "description": "读取团队任务看板统计",
                    "parameters": {"type": "object", "properties": {"scope": {"type": "string"}},
                                   "required": ["scope"]}}}],
            }, timeout=180)
            msg = ((res.get("choices") or [{}])[0] or {}).get("message") or {}
            calls = msg.get("tool_calls") or []
            out["tool_call"] = {"ok": bool(calls),
                                "name": (calls[0].get("function") or {}).get("name") if calls else None}
        except (urllib.error.URLError, OSError, ValueError) as exc:
            out["tool_call"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return out


def verdict(d: dict) -> tuple[bool, list[str]]:
    problems: list[str] = []
    if not d["gateway"].get("ok"):
        problems.append("网关 5800 不通")
    if not d.get("gateway_models", {}).get("has_local_qwen"):
        problems.append("网关模型清单缺 local-qwen")
    if not d["local_model"].get("loaded"):
        problems.append("本地模型 8090 未加载")
    if not d["model_file"].get("found"):
        problems.append("本地模型文件找不到")
    if d["watchdog"].get("alive") is False:
        problems.append("看守进程不在（重启后不会自愈）")
    if d["router"].get("auto_reserve_s") in (None, 0):
        problems.append("auto 没给兜底留预算（云端会吃光份额）")
    if not d.get("dsh_patch", {}).get("has_local_qwen"):
        problems.append("DSH patch 层没有 local-qwen")
    if not d.get("dsh_patch", {}).get("default_model_auto"):
        problems.append("DSH 默认模型不是 auto")
    return (not problems), problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="本地托底链体检")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--with-tools", action="store_true")
    args = ap.parse_args(argv)

    data = collect(with_tools=args.with_tools)
    ok, problems = verdict(data)
    data["ok"] = ok
    data["problems"] = problems

    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return 0 if ok else 1

    gw, lm = data["gateway"], data["local_model"]
    print(f"网关 {GW}：{'OK' if gw.get('ok') else '不通'}"
          + (f"｜版本 {gw.get('version')}" if gw.get("version") else ""))
    print(f"  模型数 {data['gateway_models']['count']}｜含 local-qwen: {data['gateway_models']['has_local_qwen']}")
    print(f"本地模型 {LM}：{'OK' if lm.get('loaded') else '不可用'}"
          + (f"｜{lm.get('model')}｜加载 {lm.get('load_ms')}ms｜累计调用 {lm.get('calls')}" if lm.get("loaded")
             else f"｜{lm.get('error', '')}"))
    mf = data["model_file"]
    print(f"模型文件：{'有' if mf['found'] else '缺失'}｜{mf['path']}｜{mf['size_mb']}MB")
    wd = data["watchdog"]
    print(f"看守：{'在跑' if wd.get('alive') else '不在跑'}｜最近健康 {wd.get('last_healthy_at')}｜累计重拉 {wd.get('restarts')} 次")
    r = data["router"]
    print(f"auto 预算：总 {r.get('auto_deadline_s')}s｜给兜底预留 {r.get('auto_reserve_s')}s｜兜底 {r.get('tail_backends')}")
    dp = data.get("dsh_patch", {})
    print(f"DSH patch：local-qwen {dp.get('has_local_qwen')}｜默认 auto {dp.get('default_model_auto')}")
    if "tool_call" in data:
        tc = data["tool_call"]
        print(f"工具调用实测：{'OK ' + str(tc.get('name')) if tc.get('ok') else '失败 ' + str(tc.get('error'))}")
    print("结论：" + ("托底链完整（云端全挂也能出词，挂了自己会回来）" if ok else "；".join(problems)))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())