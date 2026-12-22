"""自研数字人·实时流媒体/动作编排/离线批量（AmikaNG 0.41.10）。

clean-room 借鉴（仅方法论，不抄代码）：
  * LiveTalking：实时流式输出（网页/MJPEG，可作 OBS 浏览器源/虚拟摄像头式供帧）、动作编排、打断；
  * AIAvatar：前后端分离部署（推理/供帧独立 HTTP 服务，前端只消费流）；
  * gary-ai-live-avatar：OBS 叠层 + 弹幕互动（/danmaku 触发情绪+动作反应）；
  * LatentSync/MuseTalk：离线批量高稳口型合成（batch_synthesize）；
  * Sonic/Duix：单图+音频→情绪+头部动作、移动端轻量（半分辨率快路径 + 纯网页消费）。
全部 NumPy/cv2/标准库 http.server 自研，零外部模型/零 GPU 依赖。
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import digitalhuman_toolbox as dh

DEFAULT_IMAGE = str(Path(__file__).resolve().parent / "assets" / "pet" / "longnv_real.png")

# 动作编排（LiveTalking 式）：name → 随时间变化的 warp 增益
ACTIONS = ("wave", "bow", "dance", "nod", "shake")


def choreography_env(name: str, t: float) -> dict:
    if name == "wave":
        return {"arm_boost": 2.5 * abs(__import__("math").sin(t * 6.0)), "sway": 3.0 * __import__("math").sin(t * 3.0)}
    if name == "bow":
        return {"head_dy": 26.0 * max(0.0, __import__("math").sin(t * 2.0))}
    if name == "dance":
        s = __import__("math").sin(t * 4.0)
        return {"sway": 10.0 * s, "tail_boost": 1.5, "arm_boost": 1.2 * abs(s), "head_dy": 6.0 * s}
    if name == "nod":
        return {"head_dy": 14.0 * abs(__import__("math").sin(t * 3.0))}
    if name == "shake":
        return {"sway": 8.0 * __import__("math").sin(t * 5.0)}
    return {}


class _State:
    def __init__(self):
        self.action = None
        self.action_t0 = 0.0
        self.danmaku: list = []
        self.lock = threading.Lock()

    def set_action(self, name):
        with self.lock:
            self.action = name if name in ACTIONS else None
            self.action_t0 = time.time()

    def env(self, t):
        with self.lock:
            a, t0 = self.action, self.action_t0
        e = dict(dh.CURRENT.expression or {})
        out = {"expr": e}
        if a:
            out.update(choreography_env(a, t - t0))
        return out


STATE = _State()


def _frame(base, st, t, fps):
    env = STATE.env(t)
    env.setdefault("open", 0.30 * max(0.0, __import__("math").sin(t * 1.1)) ** 3)
    env.setdefault("wide", 0.5)
    env.setdefault("blink", float(__import__("math").sin(__import__("math").pi * (t % 3.6) / 0.18)) if (t % 3.6) < 0.18 else 0.0)
    env.setdefault("energy", env["open"])
    return dh._warp_frame(base, env, t, state=st, fast=True, dt=1.0 / fps)


def _jpeg(rgba):
    import cv2
    import numpy as np
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    bg = np.full(rgba.shape[:2] + (3,), (24, 26, 30), np.uint8)
    rgb = (rgba[..., :3].astype(np.float32) * a + bg.astype(np.float32) * (1 - a)).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return buf.tobytes() if ok else b""


class _Handler(BaseHTTPRequestHandler):
    server_version = "AmikaDHLive/0.41.10"

    def log_message(self, *a):
        pass

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        base = self.server.base
        fps = self.server.fps
        if self.path.startswith("/state.json"):
            self._send(200, "application/json", json.dumps({
                "fps": fps, "action": STATE.action, "emotion": dh.CURRENT.expression,
                "avatar": getattr(dh.CURRENT, "avatar", None) or DEFAULT_IMAGE,
                "danmaku": STATE.danmaku[-20:], "backend": "self_research_dh_live",
            }, ensure_ascii=False).encode("utf-8"))
            return
        if self.path.startswith("/snapshot.jpg"):
            st = dh.SpringState()
            self._send(200, "image/jpeg", _jpeg(_frame(base, st, time.time() % 1000, fps)))
            return
        if self.path.startswith("/stream.mjpg"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            st = dh.SpringState()
            t0 = time.time()
            try:
                while True:
                    t = time.time() - t0
                    jpg = _jpeg(_frame(base, st, t, fps))
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                    time.sleep(max(0.0, 1.0 / fps - 0.005))
            except Exception:
                return
        # 首页：OBS 浏览器源 / 手机网页直接消费
        html = ("<!doctype html><meta charset=utf-8><title>Amika DH Live</title>"
                "<body style='margin:0;background:#111'><img src='/stream.mjpg' style='height:100vh;display:block;margin:auto'>"
                "<script>fetch('/state.json').then(r=>r.json()).then(s=>document.title='Amika DH '+s.fps+'fps')</script></body>").encode("utf-8")
        self._send(200, "text/html; charset=utf-8", html)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        if self.path.startswith("/speak"):
            dh.CURRENT.set_emotion(body.get("emotion", "neutral"))
            dh.CURRENT.remember("user", body.get("text", ""))
            self._send(200, "application/json", b'{"ok":true}')
        elif self.path.startswith("/interrupt"):
            dh.CURRENT.interrupt()
            STATE.set_action(None)
            self._send(200, "application/json", b'{"ok":true}')
        elif self.path.startswith("/action"):
            STATE.set_action(body.get("name"))
            self._send(200, "application/json", b'{"ok":true}')
        elif self.path.startswith("/avatar"):
            dh.CURRENT.set_avatar(body.get("path", DEFAULT_IMAGE))
            self.server.base = dh._prep(getattr(dh.CURRENT, "avatar", DEFAULT_IMAGE), 640)
            self._send(200, "application/json", b'{"ok":true}')
        elif self.path.startswith("/danmaku"):
            txt = body.get("text", "")
            STATE.danmaku.append(txt)
            dh.CURRENT.set_emotion("surprise")
            STATE.set_action("wave")   # 弹幕互动反应
            self._send(200, "application/json", b'{"ok":true}')
        else:
            self._send(404, "application/json", b'{"ok":false}')


def start_stream_server(port: int = 8890, image: str = None, fps: int = 20):
    """启动实时供帧 HTTP 服务（前后端分离/OBS 浏览器源/手机网页）。返回 (server, thread)。"""
    img = image or getattr(dh.CURRENT, "avatar", None) or DEFAULT_IMAGE
    srv = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    srv.base = dh._prep(img, 640)
    srv.fps = fps
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, th


def batch_synthesize(jobs: list, fps: int = 25, green: bool = True) -> list:
    """离线批量高稳口型合成（LatentSync/MuseTalk 式离线批跑）。jobs=[{image,audio,out,emotion?}]。"""
    out = []
    for j in jobs:
        r = dh.synthesize_talking_video(j["image"], j["audio"], j["out"], fps=fps, green=green,
                                      emotion=j.get("emotion", "neutral"))
        out.append(r)
    return out


def capabilities() -> dict:
    return {"id": "dh_live", "name": "自研数字人·实时流/动作编排/离线批量",
            "reference": "LiveTalking+AIAvatar+gary-ai-live-avatar+LatentSync+Sonic+Duix 方法论，clean-room 自研",
            "functions": ["start_stream_server", "batch_synthesize", "choreography_env"],
            "endpoints": ["/stream.mjpg", "/snapshot.jpg", "/state.json", "/speak", "/interrupt", "/action", "/avatar", "/danmaku"],
            "actions": list(ACTIONS)}