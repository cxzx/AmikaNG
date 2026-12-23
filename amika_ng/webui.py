"""移动端 Web / PWA 界面（0.20.0）—— 面向 iPhone / iPad / Android 手机与任意浏览器的 AmikaNG 入口。

纯 Python 标准库实现（http.server + 手写 PNG 图标 + Service Worker），零第三方依赖：

  * `amika-ng web`            本机起服务（默认 127.0.0.1:8765），浏览器打开即用
  * `amika-ng web --lan`      监听 0.0.0.0 并打印局域网地址，iPhone/iPad Safari 打开后
                              「分享 → 添加到主屏幕」即成为全屏 App（PWA）
  * `amika-ng web --token X`  设置访问口令（局域网共享时建议开启）

功能：
  * 移动端优先的对话界面（自绘龙女 SVG 头像 + 气泡对话 + 快捷指令）
  * 文件上传：相册照片、文件 App 文档、任意格式（multipart / 原始字节均可），
    直接进入 AmikaNG 附件库（attachments.py，复用磁盘探测自动换盘）
  * PWA：manifest.webmanifest + Service Worker + apple-touch-icon（iOS 主屏幕图标）
  * /api/status 返回平台、NPU 规划、存储概要；/api/chat 复用 PetAssistant 全部指令
    （/平台 /npu /软件 /生成 /生意 /账本 /技能 …），未配置大模型时给出本地兜底说明。
"""
from __future__ import annotations

import hmac
import json
import os
import re
import socket
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from . import __version__

# ---------------------------------------------------------------------------- 纯 Python PNG 图标
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _seg_dist(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    vx, vy = bx - ax, by - ay
    wx, wy = px - ax, py - ay
    denom = vx * vx + vy * vy
    t = 0.0 if denom == 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / denom))
    cx, cy = ax + t * vx, ay + t * vy
    return ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5


def make_icon_png(size: int = 192) -> bytes:
    """生成 AmikaNG PWA 图标（深蓝渐变圆角底 + 青色龙女徽章 + 白色 A 字），纯标准库按需缓存。"""
    size = max(32, int(size))
    bg_top, bg_bot = _hex("#16233a"), _hex("#0c1422")
    teal, gold, white = _hex("#4fd1c5"), _hex("#f2c14e"), _hex("#f4f9ff")
    r = size * 0.22
    cx = cy = size / 2.0
    rows: list[bytes] = []
    for y in range(size):
        row = bytearray()
        ty = y / max(1, size - 1)
        br, bg, bb = (int(bg_top[i] + (bg_bot[i] - bg_top[i]) * ty) for i in range(3))
        for x in range(size):
            # 圆角矩形遮罩
            qx = min(x, size - 1 - x)
            qy = min(y, size - 1 - y)
            if qx < r and qy < r and ((qx - r) ** 2 + (qy - r) ** 2) > r * r:
                row += b"\x00\x00\x00\x00"
                continue
            rr, gg, bb2, aa = br, bg, bb, 255
            # 外圈青色光环
            d = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5
            if abs(d - size * 0.40) < size * 0.035:
                rr, gg, bb2 = teal
            # 龙角（金色小三角）
            for sx in (-1, 1):
                bx = cx + sx * size * 0.17
                if size * 0.55 < y < size * 0.76:
                    half = (size * 0.76 - y) * 0.42
                    if abs(x + 0.5 - bx) < half:
                        rr, gg, bb2 = gold
            # 龙女脸（浅肤色圆）
            fd = ((x + 0.5 - cx) / (size * 0.22)) ** 2 + ((y + 0.5 - cy - size * 0.04) / (size * 0.20)) ** 2
            if fd <= 1.0:
                rr, gg, bb2 = _hex("#ffe0cf")
                # 眼睛（青色，带眨眼横线）
                for sx in (-1, 1):
                    ex, ey = cx + sx * size * 0.085, cy + size * 0.03
                    if ((x + 0.5 - ex) ** 2 + (y + 0.5 - ey) ** 2) ** 0.5 < size * 0.032:
                        rr, gg, bb2 = teal
                # 腮红
                for sx in (-1, 1):
                    ex, ey = cx + sx * size * 0.15, cy + size * 0.11
                    if ((x + 0.5 - ex) ** 2 + (y + 0.5 - ey) ** 2) ** 0.5 < size * 0.03:
                        rr, gg, bb2 = _hex("#ff9aa2")
            # 白色 A 字（下半部）
            ax, ay = cx, cy + size * 0.005
            col = white
            d1 = _seg_dist(x + 0.5, y + 0.5, ax - size * 0.085, ay + size * 0.10, ax, ay - size * 0.06)
            d2 = _seg_dist(x + 0.5, y + 0.5, ax + size * 0.085, ay + size * 0.10, ax, ay - size * 0.06)
            d3 = _seg_dist(x + 0.5, y + 0.5, ax - size * 0.05, ay + size * 0.05, ax + size * 0.05, ay + size * 0.05)
            if y + 0.5 < cy + size * 0.13 and min(d1, d2, d3) < size * 0.018:
                rr, gg, bb2 = col
            row += bytes((rr, gg, bb2, aa))
        rows.append(b"\x00" + bytes(row))
    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(raw, 9)) + _png_chunk(b"IEND", b""))


_ICON_CACHE: dict[int, bytes] = {}


def icon_png(size: int = 192) -> bytes:
    if size not in _ICON_CACHE:
        _ICON_CACHE[size] = make_icon_png(size)
    return _ICON_CACHE[size]


# ---------------------------------------------------------------------------- 前端页面
# 0.43.0：AmikaNG 龙女 AI 助手自研桌面界面（左侧导航 + 聊天主区 + 设置并入 + 龙女按需侧载）
# 模板位于 assets/desktop/index.html，由 desktop_ui 负责加载与版本注入。
_HTML = ""

_SW_JS = r"""// AmikaNG PWA Service Worker (0.20.0) — 缓存应用外壳；API 始终走网络
const CACHE = 'amika-ng-shell-__VERSION__';
const SHELL = ['/', '/manifest.webmanifest', '/icon.png', '/apple-touch-icon.png'];
self.addEventListener('install', e => { self.skipWaiting(); e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL).catch(()=>{}))); });
self.addEventListener('activate', e => { e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())); });
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (e.request.method !== 'GET' || u.pathname.startsWith('/api/')) return;
  e.respondWith(fetch(e.request).then(r => { const cp = r.clone(); caches.open(CACHE).then(c => c.put(e.request, cp)).catch(()=>{}); return r; })
    .catch(() => caches.match(e.request).then(r => r || caches.match('/'))));
});
"""

_MANIFEST = {
    "name": "AmikaNG · 艾米卡",
    "short_name": "AmikaNG",
    "description": "AmikaNG 本地优先桌面 AI 助手（自研工作台 / PWA）",
    "start_url": "/",
    "scope": "/",
    "display": "standalone",
    "orientation": "any",
    "background_color": "#0c1422",
    "theme_color": "#0c1422",
    "lang": "zh-CN",
    "icons": [
        {"src": "/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/icon.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
        {"src": "/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"},
    ],
}


# ---------------------------------------------------------------------------- 服务端
def _safe_name(raw: str) -> str:
    name = os.path.basename(urllib.parse.unquote(str(raw or "").replace("\\", "/")).strip()) or "upload.bin"
    name = re.sub(r"[\x00-\x1f]", "", name).strip(". ") or "upload.bin"
    return name[:180]


def _extract_upload(content_type: str, body: bytes, query_name: str = "") -> tuple[str, bytes]:
    """从 multipart/form-data 或原始字节中取出 (文件名, 内容)。"""
    ct = str(content_type or "")
    if ct.lower().startswith("multipart/form-data"):
        boundary = ""
        m = re.search(r'boundary=("?)([^";]+)\1', ct)
        if m:
            boundary = m.group(2).strip()
        if boundary:
            delim = ("--" + boundary).encode("utf-8", "replace")
            parts = body.split(delim)
            for part in parts[1:]:
                if part.startswith(b"--"):
                    break
                if part.startswith(b"\r\n"):
                    part = part[2:]
                head, sep, payload = part.partition(b"\r\n\r\n")
                if not sep:
                    continue
                if payload.endswith(b"\r\n"):
                    payload = payload[:-2]
                head_text = head.decode("utf-8", "replace")
                if "filename=" not in head_text and "filename*=" not in head_text:
                    continue
                fn = ""
                fm = re.search(r'filename\*=(?:UTF-8\'\')?([^;\r\n]+)', head_text, re.I)
                if fm:
                    fn = urllib.parse.unquote(fm.group(1).strip().strip('"'))
                else:
                    fm = re.search(r'filename="([^"]*)"', head_text)
                    fn = fm.group(1) if fm else ""
                return _safe_name(fn or query_name or "upload.bin"), payload
            return _safe_name(query_name or "upload.bin"), b""
    return _safe_name(query_name or "upload.bin"), body


def _build_handler():
    class Handler(BaseHTTPRequestHandler):
        server_version = "AmikaNG/" + __version__
        protocol_version = "HTTP/1.1"

        # ---- helpers（0.20.0：参考 fail2ban 的口令失败限速）
        def _auth_throttled(self) -> bool:
            lock = getattr(self.server, "auth_lock", None)
            fails = getattr(self.server, "auth_failures", None)
            if lock is None or fails is None:
                return False
            ip = str(self.client_address[0] if self.client_address else "")
            now = time.time()
            with lock:
                arr = [t for t in fails.get(ip, []) if now - t < 300]
                fails[ip] = arr
                return len(arr) >= 8

        def _auth_record_fail(self) -> None:
            lock = getattr(self.server, "auth_lock", None)
            fails = getattr(self.server, "auth_failures", None)
            if lock is None or fails is None:
                return
            ip = str(self.client_address[0] if self.client_address else "")
            with lock:
                arr = [t for t in fails.get(ip, []) if time.time() - t < 300]
                arr.append(time.time())
                fails[ip] = arr[-32:]

        def _auth_clear(self) -> None:
            lock = getattr(self.server, "auth_lock", None)
            fails = getattr(self.server, "auth_failures", None)
            if lock is None or fails is None:
                return
            ip = str(self.client_address[0] if self.client_address else "")
            with lock:
                fails.pop(ip, None)

        def _token_ok(self, query: dict) -> bool:
            need = getattr(self.server, "token", "") or ""
            if not need:
                return True
            got = ""
            if query.get("token"):
                got = query["token"][0]
            elif self.headers.get("X-Amika-Token"):
                got = self.headers.get("X-Amika-Token") or ""
            elif (self.headers.get("Authorization") or "").lower().startswith("bearer "):
                got = (self.headers.get("Authorization") or "")[7:].strip()
            ok = hmac.compare_digest(str(got), str(need))
            if ok:
                self._auth_clear()
            else:
                self._auth_record_fail()
            return ok

        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[dict] = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _query(self) -> dict:
            q = urllib.parse.urlsplit(self.path).query
            return urllib.parse.parse_qs(q, keep_blank_values=True)

        def _path(self) -> str:
            return urllib.parse.unquote(urllib.parse.urlsplit(self.path).path or "/")

        def log_message(self, fmt, *args):  # 默认安静，--verbose 时由子类打开
            if getattr(self.server, "verbose", False):
                super().log_message(fmt, *args)

        # ---- GET
        def do_GET(self):
            path, query = self._path(), self._query()
            srv = self.server
            if path in ("/", "/index.html"):
                # 0.43.0：AmikaNG 龙女 AI 助手自研桌面界面（左侧导航 + 聊天 + 设置并入 + 龙女按需侧载）
                try:
                    from . import desktop_ui
                    html = desktop_ui.render_html(__version__).encode("utf-8")
                except Exception:
                    html = _HTML.replace("__VERSION__", __version__).encode("utf-8")
                self._send(200, html, "text/html; charset=utf-8")
                return
            if path in ("/branding/logo.png", "/branding/logo_square.png", "/branding/icon.png"):
                fname = path.rsplit("/", 1)[-1]
                fp = Path(__file__).resolve().parent / "assets" / "branding" / fname
                if fp.is_file():
                    self._send(200, fp.read_bytes(), "image/png", {"Cache-Control": "public, max-age=86400"})
                    return
            if path == "/branding/favicon.ico":
                fp = Path(__file__).resolve().parent / "assets" / "branding" / "AmikaNG.ico"
                if fp.is_file():
                    self._send(200, fp.read_bytes(), "image/x-icon", {"Cache-Control": "public, max-age=86400"})
                    return
            if path == "/manifest.webmanifest":
                self._send(200, json.dumps(_MANIFEST, ensure_ascii=False).encode("utf-8"), "application/manifest+json; charset=utf-8")
                return
            if path == "/sw.js":
                self._send(200, _SW_JS.replace("__VERSION__", __version__).encode("utf-8"), "application/javascript; charset=utf-8")
                return
            if path in ("/icon.png", "/apple-touch-icon.png", "/favicon.ico"):
                size = 180 if path == "/apple-touch-icon.png" else 192
                self._send(200, icon_png(size), "image/png", {"Cache-Control": "public, max-age=86400"})
                return
            if path == "/healthz":
                self._json(200, {"ok": True, "app": "AmikaNG", "version": __version__, "time": int(time.time())})
                return
            if path.startswith("/api/"):
                if self._auth_throttled():
                    self._json(429, {"ok": False, "error": "访问口令失败次数过多，请 5 分钟后再试"})
                    return
                if not self._token_ok(query):
                    self._json(401, {"ok": False, "error": "需要访问口令（?token=... 或 X-Amika-Token）"})
                    return
                if path == "/api/status":
                    self._json(200, self._status())
                    return
                if path == "/api/settings":
                    try:
                        self._json(200, self._settings_payload())
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/npu":
                    try:
                        from . import npu as npu_mod
                        plan = npu_mod.plan_npu_inference(srv.config if isinstance(srv.config, dict) else None)
                        self._json(200, {"ok": True, "plan": {k: plan.get(k) for k in
                                      ("device", "vendor", "runtime", "mode", "native_ready", "onnxruntime_provider", "note")},
                                      "npus": [{k: it.get(k) for k in ("vendor", "name", "platform", "runtime", "effective_runtime", "mobile")}
                                               for it in (plan.get("npus") or [])]})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/attachments":
                    try:
                        from . import attachments as att
                        items = att.list_attachments(srv.config, limit=30)
                        self._json(200, {"ok": True, "items": [
                            {k: it.get(k) for k in ("id", "title", "name", "kind", "size", "chars", "preview", "created_at")}
                            for it in items]})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/avatar":
                    try:
                        from . import digitalhuman as dh
                        from . import dh_fusion as df
                        manifest = df.unified_avatar_manifest(srv.config)
                        manifest["current"] = manifest.get("character") or dh.get_character(None, srv.config)
                        manifest["emotions"] = dh.EMOTION_LABELS
                        manifest["fusion"] = {"engine": "unified-avatar", "unified": True,
                                              "surfaces": [x["id"] for x in df.UNIFIED_SURFACES],
                                              "natural_language": True}
                        self._json(200, manifest)
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/smarthome/devices":
                    try:
                        from . import smarthome as sh
                        self._json(200, {"ok": True, "devices": sh.list_devices(srv.config), "summary": sh.summary(srv.config)})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
                if path == "/api/smarthome/status":
                    try:
                        from . import smarthome as sh
                        self._json(200, {"ok": True, "ha": sh.ha_status(srv.config), "summary": sh.summary(srv.config)})
                    except Exception as exc:
                        self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
            self._json(404, {"ok": False, "error": "not found"})

        # ---- POST
        def do_POST(self):
            path, query = self._path(), self._query()
            srv = self.server
            if self._auth_throttled():
                self._json(429, {"ok": False, "error": "访问口令失败次数过多，请 5 分钟后再试"})
                return
            if not self._token_ok(query):
                self._json(401, {"ok": False, "error": "需要访问口令（?token=... 或 X-Amika-Token）"})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if path == "/api/chat":
                if length > 2 * 1024 * 1024:
                    self._json(413, {"ok": False, "error": "请求过大"})
                    return
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8", "replace") or "{}")
                except Exception:
                    data = {}
                text = str(data.get("text") or "").strip()
                if not text:
                    self._json(400, {"ok": False, "error": "没有输入内容"})
                    return
                mode = str(data.get("mode") or "chat").strip().lower()
                if mode not in ("chat", "agent"):
                    mode = "chat"
                self._json(200, self._chat(text, mode=mode))
                return
            if path in ("/api/settings", "/api/settings/test"):
                if length > 512 * 1024:
                    self._json(413, {"ok": False, "error": "请求过大"})
                    return
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8", "replace") or "{}")
                except Exception:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                try:
                    if path == "/api/settings":
                        self._json(200, self._apply_settings(data))
                    else:
                        self._json(200, self._test_settings(data))
                except Exception as exc:
                    self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                return
            if path == "/api/upload":
                max_bytes = int(getattr(srv, "max_upload_bytes", 200 * 1024 * 1024))
                if length > max_bytes + 1024 * 1024:
                    self._json(413, {"ok": False, "error": f"文件过大（上限 {max_bytes // 1024 // 1024} MB）"})
                    return
                body = self.rfile.read(length) if length else b""
                qname = (query.get("name") or [""])[0] or self.headers.get("X-Filename") or ""
                name, payload = _extract_upload(self.headers.get("Content-Type") or "", body, qname)
                self._json(200, self._upload(name, payload))
                return
            if path in ("/api/smarthome/discover", "/api/smarthome/control", "/api/smarthome/ha"):
                if length > 512 * 1024:
                    self._json(413, {"ok": False, "error": "请求过大"})
                    return
                raw = self.rfile.read(length) if length else b"{}"
                try:
                    data = json.loads(raw.decode("utf-8", "replace") or "{}")
                except Exception:
                    data = {}
                if not isinstance(data, dict):
                    data = {}
                try:
                    from . import smarthome as sh
                    if path == "/api/smarthome/discover":
                        deep = bool(data.get("scan"))
                        timeout = float(data.get("timeout") or (0.25 if deep else 1.5))
                        timeout = max(0.05, min(15.0, timeout))
                        if deep:
                            res = sh.discover_all(srv.config, timeout=timeout, scan=True,
                                                  subnet=data.get("subnet"), include_ssdp=False, include_mdns=False,
                                                  include_ha=False, include_hue=False, include_arp=True, save=True)
                        else:
                            res = sh.discover_all(srv.config, timeout=timeout, scan=False, save=True)
                        res["ok"] = True
                        self._json(200, res)
                        return
                    if path == "/api/smarthome/control":
                        target = str(data.get("id") or data.get("target") or "").strip()
                        action = str(data.get("action") or "").strip()
                        if not target or not action:
                            self._json(400, {"ok": False, "error": "缺少 id/target 或 action"})
                            return
                        params = {}
                        for k in ("brightness", "brightness_pct", "temperature", "position", "channel",
                                  "volume_level", "percentage"):
                            if data.get(k) is not None:
                                try:
                                    params[k] = float(data[k]) if k in ("brightness_pct", "temperature", "volume_level") else int(data[k])
                                except (TypeError, ValueError):
                                    pass
                        self._json(200, sh.control_device(srv.config, target, action, **params))
                        return
                    # /api/smarthome/ha
                    ha_action = str(data.get("action") or "status").strip().lower()
                    if ha_action in ("sync", "同步"):
                        r = sh.ha_discover(srv.config)
                        if r.get("error"):
                            self._json(200, {"ok": False, "error": r["error"]})
                            return
                        merged = sh.merge_devices(sh.load_registry(srv.config), r["devices"])
                        sh.save_registry(srv.config, merged)
                        self._json(200, {"ok": True, "count": len(merged), "new_count": len(r["devices"]),
                                         "devices": merged, "summary": sh.summary(srv.config)})
                        return
                    self._json(200, {"ok": True, "ha": sh.ha_status(srv.config)})
                    return
                except Exception as exc:
                    self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                    return
            self._json(404, {"ok": False, "error": "not found"})

        # ---- 设置（0.43.0：设置中心并入 AmikaNG 龙女 AI 助手桌面界面）
        def _settings_payload(self) -> dict:
            srv = self.server
            from . import settings_ui as su
            cfg = srv.config if isinstance(srv.config, dict) else {}
            form = su.form_from_config(cfg)
            ui = cfg.get("ui") if isinstance(cfg.get("ui"), dict) else {}
            dg = ui.get("dragon_girl") if isinstance(ui.get("dragon_girl"), dict) else {}
            dg_out = {
                "mode": str(dg.get("mode") or "auto"),
                "auto_hide": bool(dg.get("auto_hide", True)),
                "open_on_voice": bool(dg.get("open_on_voice", True)),
                "scale": float(dg.get("scale") or 1.0),
            }
            if dg_out["mode"] not in ("auto", "always", "off"):
                dg_out["mode"] = "auto"
            dg_out["scale"] = max(0.85, min(1.35, dg_out["scale"]))
            models = []
            try:
                for m in su._copilot_models():
                    models.append({"id": m.get("id"), "label": m.get("label") or m.get("display") or m.get("id"),
                                   "vendor": m.get("vendor") or "Microsoft", "desc": m.get("desc") or ""})
            except Exception:
                models = [{"id": "auto", "label": "自动", "vendor": "Microsoft", "desc": "任务的最佳模型"}]
            p = {}
            try:
                from . import platforms as pl
                p = pl.detect_platform()
            except Exception:
                pass
            path = srv.config_path or cfg.get("_config_path") or ""
            return {
                "ok": True,
                "mode": form.get("mode") or "local",
                "base_url": form.get("base_url") or "",
                "api_model": form.get("api_model") or "",
                "timeout_s": float(form.get("timeout_s") or 120),
                "api_key": "",
                "api_key_set": bool(str(form.get("api_key") or "").strip()),
                "copilot_model": form.get("copilot_model") or "auto",
                "copilot_account": form.get("copilot_account") or "",
                "copilot_models": models,
                "language": form.get("language") or "auto",
                "tts_enabled": bool(form.get("tts_enabled")),
                "tts_rate": int(form.get("tts_rate") or 0),
                "selfmodel_enabled": bool(form.get("selfmodel_enabled", True)),
                "selfmodel_mode": form.get("selfmodel_mode") or "complement",
                "agent_shell": bool(form.get("agent_shell")),
                "dragon_girl": dg_out,
                "config_path": str(path),
                "version": __version__,
                "platform": {"os": p.get("os"), "os_label": p.get("os_label"), "arch": p.get("arch")} if p else {},
            }

        def _apply_settings(self, data: dict) -> dict:
            srv = self.server
            from . import settings_ui as su
            cfg = srv.config if isinstance(srv.config, dict) else {}
            form = su.form_from_config(cfg)
            for k in ("mode", "base_url", "api_model", "timeout_s", "copilot_model", "copilot_account",
                      "tts_enabled", "tts_rate", "language", "selfmodel_enabled", "selfmodel_mode", "agent_shell"):
                if k in data:
                    form[k] = data[k]
            if data.get("clear_api_key"):
                form["api_key"] = ""
            else:
                new_key = str(data.get("api_key") or "").strip()
                if new_key and new_key != "__KEEP__":
                    form["api_key"] = new_key
            dg_in = data.get("dragon_girl") if isinstance(data.get("dragon_girl"), dict) else None
            ui = cfg.setdefault("ui", {}) if isinstance(cfg, dict) else {}
            if dg_in is not None and isinstance(ui, dict):
                dg = ui.get("dragon_girl") if isinstance(ui.get("dragon_girl"), dict) else {}
                mode = str(dg_in.get("mode", dg.get("mode", "auto")) or "auto").lower()
                dg["mode"] = mode if mode in ("auto", "always", "off") else "auto"
                for key in ("auto_hide", "open_on_voice"):
                    if key in dg_in:
                        dg[key] = bool(dg_in[key])
                if "scale" in dg_in:
                    try:
                        dg["scale"] = max(0.85, min(1.35, float(dg_in["scale"])))
                    except (TypeError, ValueError):
                        pass
                ui["dragon_girl"] = dg
            su.apply_form(cfg, form)
            path = srv.config_path or cfg.get("_config_path")
            persisted = False
            if path:
                su.save_config_file(cfg, path)
                persisted = True
            srv.config = cfg
            # 下一次对话按新配置重建助手 / 路由
            srv.assistant = None
            out = self._settings_payload()
            out["persisted"] = persisted
            return out

        def _test_settings(self, data: dict) -> dict:
            srv = self.server
            from . import settings_ui as su
            cfg = srv.config if isinstance(srv.config, dict) else {}
            form = su.form_from_config(cfg)
            base = str(data.get("base_url") or form.get("base_url") or "").strip()
            model = str(data.get("api_model") or form.get("api_model") or "").strip()
            key = str(data.get("api_key") or "").strip()
            if not key or key == "__KEEP__":
                key = str(form.get("api_key") or "")
            try:
                timeout = float(data.get("timeout_s") or 15)
            except (TypeError, ValueError):
                timeout = 15.0
            timeout = max(5.0, min(30.0, timeout))
            return su.test_ai_endpoint(base, key, model, timeout=timeout)

        # ---- 业务
        def _chat(self, text: str, mode: str = "chat") -> dict:
            srv = self.server
            try:
                with srv.assistant_lock:
                    if srv.assistant is None:
                        from . import crossui
                        srv.assistant = crossui._build_assistant(srv.config, crossui._Companion(config=srv.config))
                    res = srv.assistant.handle(text, mode)
            except Exception as exc:
                res = {"ok": False, "kind": "error", "text": f"处理失败（{type(exc).__name__}: {exc}）", "error": str(exc)}
            if not isinstance(res, dict):
                res = {"ok": True, "kind": "text", "text": str(res)}
            out = {"ok": bool(res.get("ok", True)), "kind": res.get("kind") or "text",
                   "text": str(res.get("text") or "")}
            if res.get("error"):
                out["error"] = str(res["error"])
            # 0.20.0：自研数字人状态（情绪 + 口型 viseme 序列 + 预计朗读时长 + 清理后的朗读文本）
            try:
                from . import digitalhuman as dh
                st = dh.build_state(emotion="auto", text=out["text"], config=srv.config)
                out["emotion"] = st.get("emotion")
                out["emotion_label"] = st.get("emotion_label")
                out["intensity"] = st.get("intensity")
                out["visemes"] = st.get("visemes") or []
                out["duration_ms"] = st.get("duration_ms")
                out["speech_text"] = st.get("speech_text") or ""
                out["digital_human"] = {"character": (st.get("character") or {}).get("id"),
                                        "emotion": st.get("emotion"), "visemes": st.get("visemes")}
            except Exception:
                pass
            return out

        def _upload(self, name: str, payload: bytes) -> dict:
            srv = self.server
            tmp = None
            try:
                suffix = Path(name).suffix[:16]
                fd, tmp = tempfile.mkstemp(prefix="amika_web_", suffix=suffix)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(payload)
                from . import attachments as att
                rec = att.ingest_file(srv.config, tmp, title=name, note="移动端 Web/PWA 上传", origin="web")
                ok = bool(rec.get("ok"))
                out = {"ok": ok}
                for k in ("id", "title", "name", "kind", "size", "chars", "pages", "width", "height",
                          "preview", "warning", "error", "status"):
                    if rec.get(k) is not None:
                        out[k] = rec.get(k)
                return out
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            finally:
                if tmp:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

        def _status(self) -> dict:
            srv = self.server
            from . import platforms as pl
            p = pl.detect_platform()
            out = {"ok": True, "app": "AmikaNG", "version": __version__,
                   "platform": {"os": p["os"], "os_label": p["os_label"], "arch": p["arch"],
                                "arch_label": p["arch_label"], "distro": p["distro_name"], "tag": pl.platform_tag(p)},
                   "web": {"mobile_pwa": True, "upload": True}}
            # 注意：完整 NPU 探测（Windows PnP/WMI）可能耗时数秒，状态接口保持毫秒级响应，
            # 这里只给出轻量结论；完整厂商/运行时矩阵由 `amika-ng npu detect|plan` 或 /api/npu 提供。
            out["npu_plan"] = {"runtime": "auto", "mode": "on-demand",
                               "device": None, "note": "完整 NPU 探测请运行 amika-ng npu 或 GET /api/npu"}
            try:
                from . import storage as st
                disks = st.probe_disks()
                out["storage"] = [{"drive": d.get("drive"), "free_gb": d.get("free_gb"), "total_gb": d.get("total_gb")}
                                  for d in disks[:6]]
            except Exception:
                out["storage"] = []
            return out

    return Handler


class AmikaHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def create_server(config: Optional[dict] = None, host: str = "127.0.0.1", port: int = 8765, *,
                  token: str = "", max_upload_mb: Optional[float] = None, verbose: bool = False,
                  config_path: Optional[str] = None) -> ThreadingHTTPServer:
    """创建（但不启动）移动端 Web/PWA HTTP 服务；port=0 时由系统分配空闲端口。"""
    cfg = dict(config or {})
    if config_path:
        cfg["_config_path"] = config_path
    max_mb = float(max_upload_mb or ((cfg.get("attachments") or {}).get("max_file_mb") if isinstance(cfg.get("attachments"), dict) else None) or 200)
    srv = AmikaHTTPServer((host, int(port)), _build_handler())
    srv.config = cfg  # type: ignore[attr-defined]
    srv.config_path = config_path  # type: ignore[attr-defined]
    srv.token = str(token or "")  # type: ignore[attr-defined]
    srv.max_upload_bytes = int(max_mb * 1024 * 1024)  # type: ignore[attr-defined]
    srv.verbose = bool(verbose)  # type: ignore[attr-defined]
    srv.assistant = None  # type: ignore[attr-defined]
    srv.assistant_lock = threading.Lock()  # type: ignore[attr-defined]
    srv.auth_failures = {}  # type: ignore[attr-defined]
    srv.auth_lock = threading.Lock()  # type: ignore[attr-defined]
    return srv


def _lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


def format_banner(host: str, port: int, token: str = "", *, lan: bool = False, config_path: Optional[str] = None) -> str:
    """生成启动提示（终端 URL / iPhone 使用步骤）。"""
    lines = [f"AmikaNG {__version__} · 移动端 Web/PWA 服务已启动（纯本地，无外网依赖）"]
    suffix = f"/?token={token}" if token else "/"
    if host in ("0.0.0.0", "::", ""):
        lines.append(f"  本机访问：http://127.0.0.1:{port}{suffix}")
        ips = _lan_ips()
        for ip in ips or ["<本机局域网IP>"]:
            lines.append(f"  手机/平板访问：http://{ip}:{port}{suffix}")
    else:
        lines.append(f"  本机访问：http://{host}:{port}{suffix}")
        if lan:
            for ip in _lan_ips() or ["<本机局域网IP>"]:
                lines.append(f"  手机/平板访问：http://{ip}:{port}{suffix}")
        else:
            lines.append("  （仅本机可访问；要让 iPhone/iPad/手机访问，请加 --lan 或 --host 0.0.0.0）")
    lines += [
        "  iPhone / iPad：用 Safari 打开上面地址 → 底部「分享」→「添加到主屏幕」→ 桌面 AmikaNG 图标（全屏 PWA）",
        "  Android：用 Chrome 打开 → 菜单「安装应用/添加到主屏幕」",
        "  支持对话（/平台 /npu /软件 /生成 /生意 /技能 …）与相册/文件上传（进入附件库）",
    ]
    if token:
        lines.append("  访问口令已开启（URL 已带 ?token=；也可用请求头 X-Amika-Token）")
    else:
        lines.append("  提示：局域网共享建议加 --token <口令>，避免同网段其他人访问")
    if config_path:
        lines.append(f"  配置文件：{config_path}")
    lines.append("  按 Ctrl+C 停止服务")
    return "\n".join(lines)


def run_web(config: Optional[dict] = None, *, config_path: Optional[str] = None, host: str = "127.0.0.1",
            port: int = 8765, token: str = "", lan: bool = False, open_browser: bool = False,
            verbose: bool = False, ready_cb=None) -> int:
    """启动移动端 Web/PWA 服务并阻塞运行；Ctrl+C 退出。"""
    if lan and host in ("127.0.0.1", "localhost", "::1"):
        host = "0.0.0.0"
    if lan and not token:
        token = uuid.uuid4().hex[:8]
        print(f"[web] 已自动生成访问口令：{token}", file=sys.stderr)
    srv = create_server(config, host, port, token=token, verbose=verbose, config_path=config_path)
    real_port = srv.server_address[1]
    print(format_banner(host, real_port, token, lan=lan, config_path=config_path), flush=True)
    if ready_cb:
        try:
            ready_cb(srv)
        except Exception:
            pass
    if open_browser:
        url_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        url = f"http://{url_host}:{real_port}/" + (f"?token={token}" if token else "")
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n[web] 正在停止服务…")
    finally:
        try:
            srv.shutdown()
        except Exception:
            pass
        srv.server_close()
    return 0