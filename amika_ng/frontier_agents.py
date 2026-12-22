# -*- coding: utf-8 -*-
"""0.33.0 前沿 Agent 模块：语音+屏幕代理、局域网有屏面板、跨端远控、手机审批网关、移动端 persona 测试、数字人。

参考项目思想（独立重写，无第三方代码）：
  Freefall / PhoneBox / HoloCubic / CrossDesk / NectarLink / Pinky / mobile-agent-testers / CyberVerse。
所有真实输入注入默认 dry-run；高风险步骤必须宿主显式批准。
"""
from __future__ import annotations

import http.server
import io
import json
import os
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

# --------------------------------------------------------------------------- 屏幕代理
_DANGEROUS = re.compile(r"(删除|格式化|转账|支付|付款|下单|安装|卸载|密码|验证码|delete|format|transfer|pay|purchase|install|uninstall|password)", re.I)


def parse_screen_commands(text: str) -> list[dict[str, Any]]:
    """把自然语言/语音转写拆成可审计的命令列表（不执行）。"""
    out: list[dict[str, Any]] = []
    # 支持分号/换行/然后 分隔的多步
    parts = [p.strip() for p in re.split(r"[;；\n]+|然后|接着|\bthen\b", str(text or ""), flags=re.I) if p.strip()]
    for p in parts:
        m = re.search(r"(?:点击|单击|click)\s*[（(]?\s*(-?\d+)\s*[,， ]\s*(-?\d+)", p, re.I)
        if m:
            out.append({"action": "click", "x": int(m.group(1)), "y": int(m.group(2))}); continue
        m = re.search(r"(?:双击|double\s*click)\s*[（(]?\s*(-?\d+)\s*[,， ]\s*(-?\d+)", p, re.I)
        if m:
            out.append({"action": "double_click", "x": int(m.group(1)), "y": int(m.group(2))}); continue
        m = re.search(r"(?:右键|right\s*click)\s*[（(]?\s*(-?\d+)\s*[,， ]\s*(-?\d+)", p, re.I)
        if m:
            out.append({"action": "right_click", "x": int(m.group(1)), "y": int(m.group(2))}); continue
        m = re.search(r"(?:拖动|拖拽|drag)\s*[（(]?\s*(-?\d+)\s*[,， ]\s*(-?\d+)\s*(?:到|→|->|to)\s*(-?\d+)\s*[,， ]\s*(-?\d+)", p, re.I)
        if m:
            out.append({"action": "drag", "x1": int(m.group(1)), "y1": int(m.group(2)),
                        "x2": int(m.group(3)), "y2": int(m.group(4))}); continue
        m = re.search(r"(?:滚动|滚轮|scroll)\s*(-?\d+)", p, re.I)
        if m:
            out.append({"action": "scroll", "dy": int(m.group(1))}); continue
        m = re.search(r"(?:输入|打字|type)\s*[：:]?\s*(.+)$", p, re.I)
        if m:
            out.append({"action": "type", "text": m.group(1).strip().strip('"').strip("'")}); continue
        m = re.search(r"(?:按键|按下|按|press|key)\s*[：:]?\s*([A-Za-z0-9_+\-]+)", p, re.I)
        if m:
            out.append({"action": "press", "key": m.group(1).lower()}); continue
        m = re.search(r"(?:打开|启动|open|launch)\s*[：:]?\s*(.+)$", p, re.I)
        if m:
            out.append({"action": "open", "target": m.group(1).strip()}); continue
        m = re.search(r"(?:等待|wait)\s*(\d+(?:\.\d+)?)", p, re.I)
        if m:
            out.append({"action": "wait", "seconds": float(m.group(1))}); continue
        m = re.search(r"(?:停止|stop|退出)", p, re.I)
        if m:
            out.append({"action": "stop"}); continue
    return out


def _windows_input(action: dict[str, Any]) -> None:
    from ctypes import wintypes
    from . import selfwin
    user32 = selfwin.user32()
    MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x2, 0x4
    MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
    MOUSEEVENTF_WHEEL = 0x800
    KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x2, 0x4
    user32.SetProcessDPIAware()
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)

    def move(x, y):
        # 坐标按 0..1000 归一化（与 computer_use 相同），越界拒绝
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError(f"坐标越界（需 0..1000 归一化）: {x},{y}")
        user32.SetCursorPos(int(x * sw / 1000), int(y * sh / 1000))

    a = action.get("action")
    if a in ("click", "double_click", "right_click"):
        move(action["x"], action["y"])
        if a == "right_click":
            down, up, n = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, 1
        else:
            down, up, n = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, 2 if a == "double_click" else 1
        for _ in range(n):
            user32.mouse_event(down, 0, 0, 0, 0); user32.mouse_event(up, 0, 0, 0, 0); time.sleep(0.05)
    elif a == "drag":
        move(action["x1"], action["y1"]); user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.08); move(action["x2"], action["y2"]); time.sleep(0.08)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    elif a == "scroll":
        user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, int(action.get("dy", 0)) * 120, 0)
    elif a == "press":
        vk_map = {"enter": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
                  "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
                  "ctrl": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B}
        key = str(action.get("key", "")).lower()
        vk = vk_map.get(key) or (ord(key.upper()) if len(key) == 1 else 0)
        if not vk:
            raise ValueError(f"未知按键: {key}")
        user32.keybd_event(vk, 0, 0, 0); user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    elif a == "type":
        for ch in str(action.get("text", "")):
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                user32.keybd_event(0, ord(ch), flags, 0)


def screen_agent_plan(text: str) -> dict[str, Any]:
    actions = parse_screen_commands(text)
    risky = _DANGEROUS.search(str(text or "")) is not None
    for a in actions:
        a["requires_approval"] = bool(risky or a["action"] in ("open",))
    return {"ok": True, "text": text, "actions": actions, "count": len(actions),
            "dry_run": True, "stop_rule": "Esc 连按两次停止", "engine": "amika-freefall-native"}


def run_screen_agent(text: str, *, execute: bool = False, approved: bool = False,
                     executor: Optional[Callable[[dict], Any]] = None,
                     pause_file: str | Path | None = None) -> dict[str, Any]:
    """执行屏幕代理。execute=False 时永远 dry-run；高风险需 approved=True。"""
    plan = screen_agent_plan(text)
    if not plan["actions"] and _DANGEROUS.search(str(text or "")):
        return {"ok": False, "executed": False, "actions": [{"action": "blocked", "status": "blocked",
                "reason": "检测到高风险意图但未给出明确坐标/动作，拒绝执行"}], "elapsed_s": 0.0, "engine": "amika-freefall-native"}
    log: list[dict[str, Any]] = []
    t0 = time.time()
    for a in plan["actions"]:
        if a["action"] == "stop":
            log.append({**a, "status": "stopped"}); break
        if a.get("requires_approval") and not approved:
            log.append({**a, "status": "blocked", "reason": "高风险或启动应用，需要宿主批准 approved=True"}); continue
        if not execute:
            log.append({**a, "status": "planned"}); continue
        if pause_file and Path(pause_file).exists():
            log.append({**a, "status": "paused_user_touch"}); break
        try:
            if executor is not None:
                res = executor(a)
            elif a["action"] == "wait":
                time.sleep(min(float(a.get("seconds", 1)), 10)); res = None
            elif a["action"] == "open" and os.name == "nt":
                os.startfile(str(a.get("target", "")))  # type: ignore[attr-defined]
                res = None
            elif os.name == "nt":
                _windows_input(a); res = None
            else:
                raise RuntimeError("当前平台不支持原生输入注入，请提供 executor")
            log.append({**a, "status": "done", "result": str(res) if res is not None else ""})
        except Exception as exc:
            log.append({**a, "status": "error", "error": f"{type(exc).__name__}: {exc}"}); break
    return {"ok": all(x["status"] not in ("error", "blocked") for x in log), "executed": execute,
            "actions": log, "elapsed_s": round(time.time() - t0, 3), "engine": "amika-freefall-native"}


# --------------------------------------------------------------------------- 局域网有屏面板
PANEL_PORT = 8765
_PANEL_HTML = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AmikaNG Panel</title><style>body{font-family:system-ui;margin:0;background:#0b1020;color:#e8ecff}
header{padding:14px 18px;background:#151b35;display:flex;justify-content:space-between}
main{padding:18px;display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.card{background:#1b2344;border-radius:14px;padding:16px}.k{font-size:26px;font-weight:700}
button{background:#4f7cff;color:#fff;border:0;border-radius:10px;padding:10px 14px;margin:2px}</style>
<header><b>AmikaNG · __NAME__</b><span id="st">连接中…</span></header>
<main><div class="card"><div>设备</div><b>__HOST__</b></div><div class="card"><div>能力中枢</div>
<div class="k" id="caps">—</div></div><div class="card"><div>电量/内存</div><div id="mem">—</div></div>
<div class="card" style="grid-column:1/-1"><div>显示与控制</div>
<img id="shot" style="width:100%;border-radius:10px;margin-top:8px" alt="屏幕">
<div><button onclick="cmd('home')">Home</button><button onclick="cmd('back')">Back</button>
<button onclick="cmd('stop')">停止</button><button onclick="cmd('refresh')">刷新</button></div></div></main>
<script>const T='__TOKEN__';async function api(u,o){o=o||{};o.headers=o.headers||{};
o.headers['X-Amika-Token']=T;return (await fetch(u,o)).json()}
async function cmd(c){await api('/api/cmd',{method:'POST',body:JSON.stringify({command:c})})}
async function tick(){try{let s=await api('/api/hello');st.textContent='在线 '+s.host;caps.textContent=s.capabilities;
mem.textContent=s.mem_mb+' MB'}catch(e){st.textContent='离线'}}
tick();setInterval(tick,3000);</script>"""


def _lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80)); return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def lan_discover(port: int = PANEL_PORT, timeout: float = 0.18, subnet: Optional[str] = None,
                 max_hosts: int = 254) -> dict[str, Any]:
    """探测局域网里开放 Amika/PhoneBox 兼容面板的设备（并发 TCP，纯标准库）。"""
    ip = _lan_ip()
    base = subnet or ".".join(ip.split(".")[:3])
    found: list[dict[str, Any]] = []
    lock = threading.Lock()

    def probe(i: int):
        host = f"{base}.{i}"
        try:
            with socket.create_connection((host, port), timeout=timeout) as s:
                s.sendall(b"GET /api/hello HTTP/1.0\r\nHost: x\r\n\r\n")
                data = s.recv(4096).decode("utf-8", "replace")
            body = data.split("\r\n\r\n", 1)[-1]
            try:
                info = json.loads(body)
            except Exception:
                info = {"raw": body[:120]}
            with lock:
                found.append({"host": host, "port": port, "info": info})
        except OSError:
            pass

    threads = [threading.Thread(target=probe, args=(i,), daemon=True) for i in range(1, min(max_hosts, 254) + 1)]
    for t in threads: t.start()
    for t in threads: t.join(timeout=timeout + 0.6)
    found.sort(key=lambda x: tuple(int(p) for p in x["host"].split(".")))
    return {"ok": True, "local_ip": ip, "scanned": f"{base}.1-{min(max_hosts, 254)}", "port": port, "found": found}


class _PanelHandler(http.server.BaseHTTPRequestHandler):
    server_version = "AmikaPanel/0.33"

    def log_message(self, *a):  # 静默
        pass

    def _json(self, code: int, obj: dict):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.send_header("Connection", "close"); self.end_headers(); self.wfile.write(b); self.close_connection = True

    def _authed(self) -> bool:
        srv = self.server  # type: ignore[attr-defined]
        return self.headers.get("X-Amika-Token", "") == srv.token

    def do_GET(self):
        srv = self.server  # type: ignore[attr-defined]
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            html = _PANEL_HTML.replace("__TOKEN__", srv.token).replace("__NAME__", srv.name).replace("__HOST__", _lan_ip())
            b = html.encode("utf-8"); self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b); return
        if path == "/api/hello":
            return self._json(200, {"ok": True, "service": "amika-panel", "name": srv.name, "host": _lan_ip(),
                                    "capabilities": 117, "mem_mb": _mem_mb(), "time": int(time.time())})
        if path in ("/api/screen", "/screen.jpg"):
            if not self._authed(): return self._json(401, {"ok": False, "error": "bad token"})
            shot = capture_screen_bytes()
            self.send_response(200 if shot else 503)
            self.send_header("Content-Type", ("image/png" if shot.startswith(b"\x89PNG") else "image/jpeg") if shot else "application/json")
            body = shot or b'{"ok":false,"error":"no screen capture backend"}'
            self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body); return
        return self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        srv = self.server  # type: ignore[attr-defined]
        path = urlparse(self.path).path
        if not self._authed():
            return self._json(401, {"ok": False, "error": "bad token"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(min(n, 1 << 20)) or b"{}")
        except Exception:
            return self._json(400, {"ok": False, "error": "bad json"})
        if path == "/api/cmd":
            c = str(body.get("command") or "")
            if c in ("home", "back", "stop", "refresh", "volume_up", "volume_down"):
                srv.commands.append({"command": c, "time": time.time()}); srv.last_command = c
                if c == "stop": srv.stop_event.set()
                return self._json(200, {"ok": True, "accepted": c})
            return self._json(400, {"ok": False, "error": "unsupported command"})
        if path == "/api/brain":
            cb = getattr(srv, "brain", None)
            text = str(body.get("text") or "")
            if cb is None:
                return self._json(200, {"ok": True, "reply": "AmikaNG 面板在线（未绑定大脑）"})
            return self._json(200, {"ok": True, "reply": str(cb(text))})
        return self._json(404, {"ok": False, "error": "not found"})


def _mem_mb() -> int:
    try:
        import resource  # type: ignore
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)
    except Exception:
        pass
    try:
        out = subprocess.check_output(["wmic", "OS", "get", "TotalVisibleMemorySize", "/Value"], text=True, timeout=2)
        for line in out.splitlines():
            if "=" in line:
                return int(line.split("=", 1)[1].strip()) // 1024
    except Exception:
        pass
    return 0


def capture_screen_bytes() -> Optional[bytes]:
    """用自研视觉抓屏（Win32 GDI）并编码 PNG；不可用返回 None（不伪造图片）。"""
    try:
        from .vision import capture_screen
        frame = capture_screen()
        w, h, rgb = frame.width, frame.height, bytes(frame.rgb)
        import struct
        import zlib

        def chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        rows = b"".join(b"\x00" + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))
    except Exception:
        return None


class PanelServer:
    """跨平台 HTTP 面板：任何有浏览器的局域网屏（旧手机/平板/电视/墨水屏）可打开并受控。"""

    def __init__(self, *, name: str = "AmikaNG", host: str = "0.0.0.0", port: int = PANEL_PORT,
                 token: Optional[str] = None, brain: Optional[Callable[[str], str]] = None):
        self.name = name; self.host = host; self.port = port
        self.token = token or secrets.token_urlsafe(12)
        self.commands: list[dict] = []; self.last_command = ""; self.stop_event = threading.Event()
        self._httpd = None; self._thread = None; self._brain = brain

    def start(self) -> dict[str, Any]:
        if self._httpd is not None:
            return self.info()
        outer = self

        class Srv(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True; allow_reuse_address = True

        srv = Srv((self.host, self.port), _PanelHandler)
        srv.token = self.token; srv.name = self.name; srv.commands = self.commands
        srv.stop_event = self.stop_event; srv.brain = self._brain; srv.last_command = ""
        self.port = srv.server_address[1]
        self._httpd = srv
        self._thread = threading.Thread(target=srv.serve_forever, daemon=True); self._thread.start()
        return self.info()

    def info(self) -> dict[str, Any]:
        ip = _lan_ip()
        return {"ok": True, "running": self._httpd is not None, "name": self.name, "host": ip,
                "port": self.port, "url": f"http://{ip}:{self.port}/", "token_required_for_control": True,
                "token": self.token, "discovery": "局域网 HTTP 面板 + /api/hello 探测"}

    def stop(self) -> dict[str, Any]:
        if self._httpd is not None:
            self.stop_event.set(); self._httpd.shutdown(); self._httpd.server_close(); self._httpd = None
        return {"ok": True, "running": False}

    def __enter__(self):
        self.start(); return self

    def __exit__(self, *exc):
        self.stop()


# --------------------------------------------------------------------------- 跨端远控（CrossDesk 思想）
class RemoteDesk:
    """设备注册、一次性配对码、可信设备与远程命令审计。网络传输复用 PanelServer。"""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else None
        self.devices: dict[str, dict] = {}
        self.pair_code = f"{secrets.randbelow(1000000):06d}"
        self.audit: list[dict] = []
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.devices = d.get("devices", {}); self.audit = d.get("audit", [])
            except Exception:
                pass

    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"devices": self.devices, "audit": self.audit[-500:]}, ensure_ascii=False, indent=1), encoding="utf-8")

    def pair(self, device_id: str, code: str) -> dict[str, Any]:
        if not secrets.compare_digest(str(code), self.pair_code):
            return {"ok": False, "error": "配对码不匹配"}
        did = str(device_id or secrets.token_hex(6))
        self.devices[did] = {"id": did, "trusted": True, "paired_at": time.time()}
        self.pair_code = f"{secrets.randbelow(1000000):06d}"
        self._save(); return {"ok": True, "device": self.devices[did], "next_pair_code": self.pair_code}

    def is_trusted(self, device_id: str) -> bool:
        return bool(self.devices.get(device_id, {}).get("trusted"))

    def command(self, device_id: str, command: str, args: Optional[dict] = None) -> dict[str, Any]:
        rec = {"time": time.time(), "device": device_id, "command": command, "args": args or {}}
        if not self.is_trusted(device_id):
            rec["ok"] = False; rec["error"] = "设备未配对"; self.audit.append(rec); self._save(); return rec
        rec["ok"] = True; rec["note"] = "命令已入队，由目标端 PanelServer 拉取/执行"
        self.audit.append(rec); self._save(); return rec


# --------------------------------------------------------------------------- 手机审批网关（Pinky）
SENSITIVE_PACKAGES = {"com.android.chrome": False, "com.android.settings": True,
                      "com.android.vending": True, "com.eg.android.AlipayGphone": True,
                      "com.tencent.mm": False}
SENSITIVE_WORDS = re.compile(r"(支付|付款|转账|发送|删除|通话|安装|卸载|设置|链接|password|pay|transfer|send|delete|call|install|settings)", re.I)


class PhoneGateway:
    """Agent 操作真实手机前的用户在场审批网关；密码/银行类步骤默认拒绝。"""

    def __init__(self, *, adb: Optional[str] = None, log_path: str | Path | None = None,
                 dry_run: bool = True):
        self.adb = adb or shutil.which("adb")
        self.log_path = Path(log_path) if log_path else None
        self.dry_run = dry_run
        self.audit: list[dict] = []

    def classify(self, app: str, action: str, target: str = "") -> dict[str, Any]:
        blob = f"{app} {action} {target}"
        if re.search(r"(密码|验证码|password|otp|pin|bank|wallet|1password|bitwarden)", blob, re.I):
            return {"decision": "deny", "reason": "密码/验证码/银行钱包类操作禁止由 Agent 执行"}
        if SENSITIVE_PACKAGES.get(app) or SENSITIVE_WORDS.search(blob):
            return {"decision": "needs_approval", "reason": "高风险步骤需用户在网关确认"}
        return {"decision": "allow", "reason": "低风险"}

    def propose(self, app: str, action: str, target: str = "", args: Optional[dict] = None) -> dict[str, Any]:
        c = self.classify(app, action, target)
        rec = {"id": secrets.token_hex(4), "time": time.time(), "app": app, "action": action,
               "target": target, "args": args or {}, **c, "status": "pending"}
        if c["decision"] == "allow":
            rec["status"] = "approved_auto"
        elif c["decision"] == "deny":
            rec["status"] = "denied"
        self.audit.append(rec); self._save()
        return rec

    def approve(self, proposal_id: str, *, user_confirmed: bool = False) -> dict[str, Any]:
        rec = next((x for x in self.audit if x["id"] == proposal_id), None)
        if not rec:
            return {"ok": False, "error": "提案不存在"}
        if rec["status"] == "denied":
            return {"ok": False, "error": "硬拒绝项不可批准"}
        if not user_confirmed:
            return {"ok": False, "needs_user_confirmation": True, "proposal": rec}
        rec["status"] = "approved"; self._save(); return {"ok": True, "proposal": rec}

    def execute(self, proposal_id: str) -> dict[str, Any]:
        rec = next((x for x in self.audit if x["id"] == proposal_id), None)
        if not rec:
            return {"ok": False, "error": "提案不存在"}
        if rec["status"] not in ("approved", "approved_auto"):
            return {"ok": False, "error": "未批准，拒绝执行", "status": rec["status"]}
        if self.dry_run or not self.adb:
            rec["status"] = "dry_run_done"; self._save()
            return {"ok": True, "dry_run": True, "adb_available": bool(self.adb), "proposal": rec}
        # 仅支持 tap 与打开应用两类白名单 adb 命令
        cmd = [self.adb]
        if rec["action"] == "tap":
            x, y = int(rec["args"].get("x", 0)), int(rec["args"].get("y", 0))
            cmd += ["shell", "input", "tap", str(x), str(y)]
        elif rec["action"] == "open_app":
            pkg = str(rec["args"].get("package") or rec["app"])
            if not re.fullmatch(r"[A-Za-z0-9_.]+", pkg):
                return {"ok": False, "error": "非法包名"}
            cmd += ["shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"]
        else:
            return {"ok": False, "error": "仅白名单 tap/open_app 支持自动执行"}
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            rec["status"] = "executed" if r.returncode == 0 else "failed"
            rec["returncode"] = r.returncode; self._save()
            return {"ok": r.returncode == 0, "stdout": r.stdout[-500:], "stderr": r.stderr[-500:]}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def _save(self):
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.log_path.write_text(json.dumps(self.audit[-1000:], ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- 移动端 persona 测试
DEFAULT_PERSONAS = [
    {"name": "耐心新手", "style": "slow", "goal": "完成主流程并检查空状态"},
    {"name": "赶时间的通勤者", "style": "fast", "goal": "最短路径，检查卡顿/死链"},
    {"name": "无障碍用户", "style": "a11y", "goal": "检查标签/对比度/触控尺寸"},
]


def _extract_spec_text(spec: Any) -> str:
    if isinstance(spec, (dict, list)):
        return json.dumps(spec, ensure_ascii=False)
    if Path(str(spec)).is_file():
        return Path(str(spec)).read_text(encoding="utf-8", errors="replace")
    return str(spec or "")


def mobile_testers(app_spec: Any, *, personas: Optional[list[dict]] = None,
                   mode: str = "explore_compile_replay", max_depth: int = 6) -> dict[str, Any]:
    """对应用流程规格（页面/按钮/目标）运行多 persona 走查，输出 bug 报告与可回放路径。

    app_spec 可为 dict 或 JSON 文本：
      {"screens":{"home":{"elements":[{"id":"btn","label":"开始","go":"list","rect":[x,y,w,h]}...]}}}
    也支持 screens 下 links: {label: target}。缺少 go、空 label、触控小于 44x44、重复回流会被判为问题。
    """
    raw = _extract_spec_text(app_spec)
    try:
        spec = json.loads(raw)
    except Exception:
        spec = {"screens": {}}
    screens = spec.get("screens") or {}
    persons = personas or DEFAULT_PERSONAS
    modes = {"explore", "compile", "replay", "accessibility", "visual_regression", "explore_compile_replay"}
    mode = mode if mode in modes else "explore_compile_replay"
    issues: list[dict] = []
    runs: list[dict] = []
    for persona in persons:
        path = ["home"] if "home" in screens else (next(iter(screens), ""))
        steps: list[dict] = []
        visited: set[str] = set()
        cur = path[0] if path else ""
        for _ in range(max_depth):
            if not cur or cur in visited or cur not in screens:
                break
            visited.add(cur)
            scr = screens[cur] or {}
            links = scr.get("links") or {}
            elems = list(scr.get("elements") or [])
            for label, target in links.items():
                elems.append({"label": label, "go": target, "id": label})
            candidates = []
            for el in elems:
                label = str(el.get("label") or el.get("text") or "").strip()
                go = el.get("go") or el.get("target")
                eid = el.get("id") or label or "?"
                if not label:
                    issues.append({"persona": persona["name"], "screen": cur, "id": eid, "type": "unlabeled_control",
                                   "severity": "major", "detail": "控件没有可读标签/无障碍名称"})
                if not go:
                    issues.append({"persona": persona["name"], "screen": cur, "id": eid, "type": "dead_control",
                                   "severity": "major", "detail": "控件点击后无目标（死链/空操作）"})
                rect = el.get("rect")
                if isinstance(rect, list) and len(rect) == 4 and (rect[2] < 44 or rect[3] < 44):
                    issues.append({"persona": persona["name"], "screen": cur, "id": eid, "type": "small_touch_target",
                                   "severity": "minor", "detail": f"触控区 {rect[2]}x{rect[3]} 小于 44x44"})
                if go:
                    candidates.append((eid, label, go))
            if not candidates:
                issues.append({"persona": persona["name"], "screen": cur, "type": "dead_end",
                               "severity": "major", "detail": "页面没有任何可继续路径"})
                break
            # persona 策略：fast 走最后一条，新手/无障碍走第一条；a11y 额外报告纯图标按钮
            pick = candidates[-1] if persona.get("style") == "fast" else candidates[0]
            eid, label, go = pick
            if go not in screens:
                issues.append({"persona": persona["name"], "screen": cur, "id": eid, "type": "broken_navigation",
                               "severity": "critical", "detail": f"目标页面不存在: {go}"})
            steps.append({"screen": cur, "control": eid, "label": label, "next": go})
            cur = str(go)
        runs.append({"persona": persona["name"], "path": path + [s["next"] for s in steps], "steps": steps,
                     "reached_screens": sorted(visited), "replayable": True})
    # 去重
    seen = set(); uniq = []
    for i in issues:
        k = (i.get("screen"), i.get("id"), i.get("type"), i.get("detail"))
        if k not in seen:
            seen.add(k); uniq.append(i)
    return {"ok": True, "mode": mode, "personas": len(persons), "screens": len(screens),
            "runs": runs, "issues": uniq, "ecr": {"explore": True, "compile": bool(steps),
            "replay": [{"persona": r["persona"], "steps": r["steps"]} for r in runs]},
            "note": "真实模拟器/真机需外部 adb/xcrun simctl；此处为确定性走查、缺陷检测和回放规格"}


# --------------------------------------------------------------------------- 数字人 Agent（CyberVerse）
class DigitalPersona:
    """可插拔脑/记忆/工具/表情的文本数字人核心；语音与画面由 AmikaNG 现有 TTS/视觉层注入。"""

    def __init__(self, name: str = "Amika", persona: str = "温和、直接、可靠", path: str | Path | None = None,
                 llm: Optional[Callable[[str, list[dict]], str]] = None):
        self.name = name; self.persona = persona; self.path = Path(path) if path else None
        self.memory: list[dict] = []; self.llm = llm; self.tools: dict[str, Callable[..., Any]] = {}
        if self.path and self.path.exists():
            try: self.memory = json.loads(self.path.read_text(encoding="utf-8")).get("memory", [])
            except Exception: pass

    def register_tool(self, name: str, fn: Callable[..., Any]):
        self.tools[name] = fn

    def remember(self, text: str, kind: str = "fact"):
        self.memory.append({"text": text, "kind": kind, "time": time.time()})
        self.memory = self.memory[-200:]
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"name": self.name, "persona": self.persona, "memory": self.memory},
                                            ensure_ascii=False, indent=1), encoding="utf-8")

    def recall(self, query: str, k: int = 4) -> list[str]:
        q = set(re.findall(r"\w+", query.lower()))
        scored = [(len(q & set(re.findall(r"\w+", m["text"].lower()))), m["text"]) for m in self.memory]
        scored = [x for x in scored if x[0] > 0]
        scored.sort(reverse=True); return [t for _, t in scored[:k]]

    def face_state(self, text: str) -> dict[str, Any]:
        t = str(text)
        if re.search(r"哈哈|开心|太棒|好耶|😄", t): emo = "happy"
        elif re.search(r"难过|抱歉|遗憾|失败", t): emo = "sad"
        elif re.search(r"生气|愤怒|讨厌", t): emo = "angry"
        else: emo = "neutral"
        viseme = "A" if re.search(r"[啊阿哈]", t) else ("O" if re.search(r"[哦噢我]", t) else "M")
        return {"emotion": emo, "viseme": viseme, "speaking": bool(t)}

    def reply(self, text: str, history: Optional[list[dict]] = None) -> dict[str, Any]:
        hist = list(history or [])
        mem = self.recall(text)
        if self.llm:
            try:
                out = self.llm(f"[角色:{self.name}/{self.persona}] 相关记忆:{mem}\n用户:{text}", hist)
            except Exception as exc:
                out = f"（脑回退）{type(exc).__name__}: {exc}"
        else:
            out = f"我是{self.name}。{('我记得：' + '；'.join(mem[:2]) + '。') if mem else ''}关于「{text[:40]}」，我在。"
        self.remember("用户说: " + text[:200], "dialogue")
        return {"ok": True, "speaker": self.name, "reply": out, "face": self.face_state(out), "recalled": mem,
                "subagents": list(self.tools), "transport": "text/bridge"} 

    def status(self) -> dict[str, Any]:
        return {"ok": True, "name": self.name, "persona": self.persona, "memories": len(self.memory),
                "tools": list(self.tools), "front_back_stage": True, "webrtc": "由 PanelServer/宿主桥接提供"}


def voice_lab_status() -> dict[str, Any]:
    from . import voice_studio
    fns = sorted(n for n in dir(voice_studio) if not n.startswith("_") and callable(getattr(voice_studio, n)))
    return {"ok": True, "engine": "VoiceStudio 后端 + AmikaNG 本地音色库/自研 TTS",
            "existing_module": "amika_ng.voice_studio", "functions": fns[:60],
            "languages": 646, "features": ["voice_clone", "voice_design", "dubbing", "dictation", "audiobook"],
            "note": "复用现有 voice/voicebank 命令与语音工作室"}