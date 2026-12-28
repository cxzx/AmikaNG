"""主机：给会话指定工具调用落在哪台机器执行。

本队实际能用的三种：
  local_shell  本机 PowerShell / cmd（默认）
  http         本机网关 5800（探活、列 provider）
  ssh          云主机（没配 host/user/key 就明确报错，不假装能连）
"""
from __future__ import annotations

import json
import subprocess
import urllib.request

from . import cfg, journal


def hosts() -> dict:
    return dict(cfg("host").get("hosts") or {})


def current() -> str:
    return str(cfg("host").get("default") or "local")


def pick(name: str | None = None) -> dict:
    name = name or current()
    hs = hosts()
    if name not in hs:
        raise KeyError(f"没有这台主机：{name}（可选：{', '.join(hs)}）")
    h = dict(hs[name])
    h["name"] = name
    return h


def _local_shell(host: dict, cmd: str, timeout: int) -> dict:
    cwd = host.get("cwd") or "."
    p = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return {"host": host["name"], "kind": "local_shell", "code": p.returncode,
            "out": (p.stdout or "")[-4000:], "err": (p.stderr or "")[-1500:]}


def _http(host: dict, path: str, timeout: int) -> dict:
    base = (host.get("base") or "").rstrip("/")
    url = base + "/" + path.lstrip("/")
    with urllib.request.urlopen(url, timeout=timeout) as r:
        body = r.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(body)
    except Exception:  # noqa: BLE001
        data = {"raw": body[:2000]}
    return {"host": host["name"], "kind": "http", "url": url, "data": data}


def run(cmd: str, host: str | None = None, timeout: int = 120) -> dict:
    """在指定主机执行。cmd 对 local 是 shell 命令，对 http 是接口路径（如 v1/status）。"""
    h = pick(host)
    kind = h.get("kind")
    journal("host_run", host=h["name"], kind=kind, cmd=cmd[:160])
    if kind == "local_shell":
        return _local_shell(h, cmd, timeout)
    if kind == "http":
        return _http(h, cmd, timeout)
    if kind == "ssh":
        if not (h.get("host") and h.get("user") and h.get("key")):
            raise RuntimeError(f"主机 {h['name']} 是 ssh 类型但没配 host/user/key，先补 registry.json")
        import os
        key = os.path.expanduser(h["key"])
        p = subprocess.run(
            ["ssh", "-i", key, "-o", "StrictHostKeyChecking=accept-new",
             f"{h['user']}@{h['host']}", cmd],
            capture_output=True, text=True, timeout=timeout)
        return {"host": h["name"], "kind": "ssh", "code": p.returncode,
                "out": (p.stdout or "")[-4000:], "err": (p.stderr or "")[-1500:]}
    raise RuntimeError(f"未知主机类型：{kind}")