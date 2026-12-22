"""自研 3D 龙女桌面伴侣（AmikaNG 主程序窗口）—— 纯 Win32 ctypes + 自研 3D/GL 引擎，零第三方依赖。

能力：
  * 逐像素透明（UpdateLayeredWindow，预乘 BGRA）、置顶、无边框、任意形状点击；
  * 自研 3D 龙女（东方青龙 · 真人感：墨蓝长发、无翼中国青龙、青玉龙角/鳍耳/青龙尾/玄青汉风长裙）+ 18 套动作（待机/走/跳/挥手/点头/摇头/
    张望/跳舞/飞/伸懒腰/害羞/转圈/思考/鞠躬/摇尾/坐下/打盹/吃东西）；
  * 3D 后端：OpenGL GPU（live2d_gl.GL3DRenderer，优先）→ 软件光栅（Software3DRenderer，兜底）→ 2D GDI；
  * 交互：视线跟随鼠标、左键拖动（头发/尾巴惯性摆动）、单击摸头互动、Ctrl+拖动旋转视角、滚轮缩放、
    双击/右键打开 AI 助手对话面板、桌面漫游（沿屏幕底部走动 + 转身 + 停顿）、右键菜单（动作/漫游/缩放/语音/
    看屏幕/设置/隐藏/退出）；
  * 顶部对话气泡 + 左下状态徽标 + 实时同传事件接入（handle_event）；
  * 状态机独立可测（CompanionState），GUI 线程按需启动，失败不影响主程序。
"""
from __future__ import annotations
from . import selfwin

import math
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

EXPRESSIONS = ("neutral", "happy", "sad", "angry", "surprised", "thinking")
STATES = ("idle", "listening", "thinking", "speaking", "translating", "error")
ACTIONS = ("idle", "walk", "jump", "wave", "nod", "shake", "look", "dance", "fly",
           "stretch", "shy", "spin", "think", "bow", "tail_wag", "sit", "sleep", "eat")
ACTION_DURATIONS = {"walk": 2.2, "jump": 0.9, "wave": 1.8, "nod": 1.2, "shake": 1.1, "look": 1.8,
                    "dance": 3.2, "fly": 2.6, "stretch": 2.0, "shy": 2.2, "spin": 1.4,
                    "think": 2.2, "bow": 1.6, "tail_wag": 1.8, "sit": 2.6, "sleep": 4.2, "eat": 3.0}
ACTION_LABELS = {"walk": "走路", "jump": "跳一下", "wave": "挥手", "nod": "点头", "shake": "摇头",
                 "look": "东张西望", "dance": "跳舞", "fly": "飞起来", "stretch": "伸懒腰", "shy": "害羞",
                 "spin": "转圈", "think": "思考", "bow": "鞠躬", "tail_wag": "摇尾巴", "sit": "坐下",
                 "sleep": "打盹", "eat": "吃东西"}
PET_PHRASES = [
    ("shy", "哎呀…别摸头啦～"),
    ("tail_wag", "嘿嘿，尾巴都翘起来啦～"),
    ("jump", "哇！吓我一跳～"),
    ("wave", "主人好呀～有事叫我！"),
    ("nod", "嗯嗯，我在呢～"),
]

WM_APP = 0x8000
WM_REQUEST_CHAT = WM_APP + 10
WM_REQUEST_VISIBLE = WM_APP + 11
WM_REQUEST_VOICE = WM_APP + 12
WM_REQUEST_LOOK = WM_APP + 13
WM_REQUEST_FOREGROUND = WM_APP + 14
PET_WINDOW_CLASS = "AmikaPetLayeredWindow"


# --------------------------------------------------------------------------- 纯状态机（可单测）
@dataclass
class CompanionState:
    state: str = "idle"
    expression: str = "neutral"
    text: str = ""
    source_text: str = ""
    bubble_until: float = 0.0
    mouth_level: float = 0.0
    mouth_smooth: float = 0.0
    point: float = 0.0
    t: float = 0.0
    blink: float = 0.0
    next_blink: float = 2.5
    visible: bool = True
    action: str = "idle"
    action_t: float = 0.0
    action_duration: float = 0.0
    action_until: float = 0.0
    auto_actions: bool = True
    next_auto_action: float = 5.0
    # 交互字段（渲染器 extras / PetCamera 消费）
    gaze_x: float = 0.0
    gaze_y: float = 0.0
    facing: float = 1.0
    roam: bool = False
    drag_vx: float = 0.0
    drag_vy: float = 0.0
    view_yaw: float = 0.0
    view_pitch: float = 0.0
    zoom: float = 1.0
    region: Optional[list] = None
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def set_state(self, state: str) -> None:
        with self._lock:
            if state in STATES:
                self.state = state
            if state == "error":
                self.expression = "sad"
            elif state == "thinking":
                self.expression = "thinking"
            elif state in ("listening", "translating", "speaking") and self.expression in ("neutral", "sad"):
                self.expression = "neutral"

    def set_expression(self, expression: str) -> None:
        with self._lock:
            if expression in EXPRESSIONS:
                self.expression = expression

    def do_action(self, action: str, duration: Optional[float] = None) -> bool:
        """触发一个动作（打断当前动作）；返回是否有效。"""
        a = str(action or "").strip().lower()
        if a == "idle":
            with self._lock:
                self.action = "idle"
                self.action_t = 0.0
                self.action_duration = 0.0
                self.action_until = 0.0
            return True
        if a not in ACTIONS:
            return False
        dur = max(0.3, float(duration if duration is not None else ACTION_DURATIONS.get(a, 2.0)))
        with self._lock:
            self.action = a
            self.action_t = 0.0
            self.action_duration = dur
            self.action_until = self.t + dur
            self.next_auto_action = max(self.next_auto_action, self.action_until + 3.0)
            if a in ("wave", "dance", "jump", "eat"):
                self.expression = "happy"
            elif a == "shy":
                self.expression = "happy"
        return True

    def say(self, text: str, *, duration: float = 6.0, source: str = "") -> None:
        with self._lock:
            self.text = str(text or "").strip()
            if source:
                self.source_text = str(source or "").strip()
            elif not self.text:
                self.source_text = ""
            if self.text:
                self.bubble_until = self.t + max(0.5, float(duration))

    def clear_text(self) -> None:
        with self._lock:
            self.text = ""
            self.source_text = ""
            self.bubble_until = 0.0

    def set_level(self, level: float) -> None:
        with self._lock:
            self.mouth_level = max(0.0, min(1.0, float(level or 0.0)))

    def set_gaze(self, x: float, y: float) -> None:
        with self._lock:
            self.gaze_x = max(-1.0, min(1.0, float(x)))
            self.gaze_y = max(-1.0, min(1.0, float(y)))

    def set_drag(self, vx: float, vy: float) -> None:
        with self._lock:
            self.drag_vx = max(-1.0, min(1.0, float(vx)))
            self.drag_vy = max(-1.0, min(1.0, float(vy)))

    def set_view(self, yaw: Optional[float] = None, pitch: Optional[float] = None,
                 zoom: Optional[float] = None) -> None:
        with self._lock:
            if yaw is not None:
                self.view_yaw = max(-1.35, min(1.35, float(yaw)))
            if pitch is not None:
                self.view_pitch = max(-0.6, min(0.6, float(pitch)))
            if zoom is not None:
                self.zoom = max(0.6, min(2.2, float(zoom)))

    def reset_view(self) -> None:
        with self._lock:
            self.view_yaw = 0.0
            self.view_pitch = 0.0
            self.zoom = 1.0

    def tick(self, dt: float) -> None:
        dt = max(0.0, min(0.25, float(dt or 0.0)))
        with self._lock:
            self.t += dt
            target = self.mouth_level
            rate = 16.0 if target > self.mouth_smooth else 9.0
            self.mouth_smooth += (target - self.mouth_smooth) * min(1.0, dt * rate)
            if self.mouth_smooth < 0.01:
                self.mouth_smooth = 0.0
            self.point += dt
            # 拖拽惯性衰减（指数衰减，头发/尾巴摆动自然回落）
            decay = math.exp(-dt * 2.6)
            self.drag_vx *= decay
            self.drag_vy *= decay
            if abs(self.drag_vx) < 0.01:
                self.drag_vx = 0.0
            if abs(self.drag_vy) < 0.01:
                self.drag_vy = 0.0
            # 眨眼
            if self.blink > 0:
                self.blink = max(0.0, self.blink - dt)
            elif self.t >= self.next_blink:
                self.blink = 0.16
                self.next_blink = self.t + 2.2 + (math.sin(self.t * 7.3) * 0.5 + 0.5) * 2.6
            # 动作推进 / 到期回到待机
            if self.action != "idle":
                self.action_t += dt
                if self.t >= self.action_until:
                    self.action = "idle"
                    self.action_t = 0.0
                    self.action_duration = 0.0
                    self.action_until = 0.0
                    if self.expression == "happy":
                        self.expression = "neutral"
            # 待机自动小动作（不打断说话/聆听/思考/漫游）
            if (self.auto_actions and self.action == "idle" and self.state == "idle"
                    and not self.roam and self.t >= self.next_auto_action and not self.text):
                pool = ("look", "tail_wag", "nod", "shy", "stretch", "sit")
                pick = pool[int(self.t * 7.31) % len(pool)]
                dur = ACTION_DURATIONS.get(pick, 2.0) * (0.85 if pick in ("sit", "stretch") else 1.0)
                self.action = pick
                self.action_t = 0.0
                self.action_duration = dur
                self.action_until = self.t + dur
                self.next_auto_action = self.action_until + 5.0 + (math.sin(self.t * 3.7) * 0.5 + 0.5) * 5.0
                if pick == "shy":
                    self.expression = "happy"
            # 气泡到期自动清空
            if self.text and self.bubble_until and self.t >= self.bubble_until:
                self.text = ""
                self.source_text = ""
                self.bubble_until = 0.0

    def snapshot(self) -> dict:
        with self._lock:
            blink_phase = self.blink / 0.16 if self.blink > 0 else 0.0
            return {
                "state": self.state, "expression": self.expression,
                "text": self.text, "source_text": self.source_text,
                "mouth": self.mouth_smooth, "phase": self.point,
                "blink": blink_phase, "visible": self.visible,
                "action": self.action, "action_t": self.action_t,
                "action_duration": self.action_duration,
                "action_progress": (self.action_t / self.action_duration) if self.action_duration > 0 else 0.0,
                "gaze_x": self.gaze_x, "gaze_y": self.gaze_y,
                "facing": self.facing, "roam": self.roam,
                "drag_vx": self.drag_vx, "drag_vy": self.drag_vy,
                "view_yaw": self.view_yaw, "view_pitch": self.view_pitch,
                "zoom": self.zoom, "region": list(self.region) if self.region else None,
            }

    def handle_event(self, event: dict) -> None:
        """接入实时同传事件流。"""
        if not isinstance(event, dict):
            return
        kind = str(event.get("type") or "")
        if kind == "segment":
            translated = str(event.get("translated_text") or "").strip()
            source = str(event.get("source_text") or "").strip()
            if translated or source:
                self.say(translated or source, duration=7.0, source=source)
                self.set_state("idle")
        elif kind == "tts_start":
            self.set_state("speaking")
            self.say(str(event.get("text") or ""), duration=8.0)
        elif kind == "tts_end":
            self.set_level(0.0)
            if self.state == "speaking":
                self.set_state("idle")
        elif kind == "status":
            st = str(event.get("state") or "")
            if st == "running":
                self.set_state("listening")
                self.do_action("look", 1.6)
            elif st in ("stopped", "idle"):
                self.set_state("idle")
        elif kind == "processing":
            self.set_state("thinking")
            self.do_action("think", 1.8)
        elif kind == "warning":
            self.expression = "surprised"
            self.do_action("jump", 0.8)
        elif kind == "error":
            self.set_state("error")


# --------------------------------------------------------------------------- Win32 辅助
def _rgb(r: int, g: int, b: int) -> int:
    return (int(r) & 0xFF) | ((int(g) & 0xFF) << 8) | ((int(b) & 0xFF) << 16)


def enable_dpi_awareness() -> None:
    """进程级 DPI 感知（高分屏下窗口/渲染不发虚）；失败静默忽略。"""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        try:
            selfwin.d("shcore").SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        except Exception:
            selfwin.d("user32").SetProcessDPIAware()
    except Exception:
        pass


class Live2DCompanion:
    """3D 龙女桌面伴侣窗口（AmikaNG 主程序窗口）。未在 Windows 或创建失败时 start() 返回 False。"""

    def __init__(self, config: Optional[dict] = None, *, title: str = "Amika 龙女助手", on_chat: Optional[Callable] = None,
                 on_settings: Optional[Callable] = None, on_look: Optional[Callable] = None,
                 on_voice: Optional[Callable] = None, on_quit: Optional[Callable] = None,
                 on_pet: Optional[Callable] = None):
        cfg = (config or {}).get("live2d") or (config or {})
        self.config = config or {}
        self.width = int(cfg.get("width") or 330)
        self.height = int(cfg.get("height") or 460)
        self.fps = max(10, min(60, int(cfg.get("fps") or 30)))
        self.opacity = max(40, min(255, int(float(cfg.get("opacity", 1.0)) * 255)))
        self.always_on_top = bool(cfg.get("topmost", True))
        self.click_through = bool(cfg.get("click_through", False))
        self.x = cfg.get("x")
        self.y = cfg.get("y")
        self.title = title
        self._style = str(cfg.get("style") or "auto").lower()
        self._renderer_opt = str(cfg.get("renderer") or "auto").lower()
        self.detail = str(cfg.get("detail") or "high").lower()
        self.supersample = int(cfg.get("supersample") or 2)
        self.outline = bool(cfg.get("outline", True))
        self.roam_enabled = bool(cfg.get("roam", True))
        self.roam_speed = float(cfg.get("roam_speed") or 42.0)
        # 0.41.5：真人版 billboard 模式（东方青龙真人感立绘）：更大、更亮、默认固定不漫游，保证可见
        self._real_mode = (self._style in ("real", "billboard", "真人", "真人版")
                           or self._renderer_opt in ("real", "billboard"))
        self._real_img = None
        if self._real_mode:
            self.width = int(cfg.get("width") or 430)
            self.height = int(cfg.get("height") or 640)
            self.roam_enabled = bool(cfg.get("roam", False))
        # 0.41.14：视频运动源模式（即梦微电影抠像帧序列循环播放，真运动）
        self._video_mode = (self._style in ("video", "视频", "微电影")
                            or self._renderer_opt in ("video",))
        self._video_files = None
        if self._video_mode:
            self.width = int(cfg.get("width") or 430)
            self.height = int(cfg.get("height") or 640)
            self.roam_enabled = bool(cfg.get("roam", False))
        self.auto_actions = bool(cfg.get("auto_actions", True))
        self._requested_fps = self.fps
        self.render_mode = "2d"
        if self._video_mode:
            self.render_mode = "video"
        elif self._real_mode:
            self.render_mode = "real"
        elif self._style != "2d" and self._renderer_opt != "2d":
            try:
                import numpy as _np  # noqa: F401
                self.render_mode = "3d"
            except Exception:
                self.render_mode = "2d"
        self._renderer3d = None
        self._renderer_kind = ""
        self._renderer_error = ""
        self.state = CompanionState()
        self.state.auto_actions = self.auto_actions
        self.hwnd = None
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._failed_reason = ""
        self._menu_open = False
        self.on_chat = on_chat
        self.on_settings = on_settings
        self.on_look = on_look
        self.on_voice = on_voice
        self.on_quit = on_quit
        self.on_pet = on_pet
        self._gdi_cache: dict = {}
        self._dib = None
        self._dib_dc = None
        self._dib_size = (0, 0)
        self._dib_bits = None
        self._drag = None
        self._roam_state = {"vx": -self.roam_speed, "pause": 0.0}
        self._cursor = (0, 0)
        # 0.23.0：原 Live2D/3D 桌面助手与自研数字人融合（角色/情绪/口型/气泡共享同一状态机）
        self._fusion_auto_say = True
        self.dh_fusion = None
        try:
            from .dh_fusion import DigitalHumanFusion
            self.dh_fusion = DigitalHumanFusion(config=self.config, state=self.state, companion=self)
        except Exception:
            self.dh_fusion = None

    # ------------------------------------------------------------------ 控制
    def start(self, timeout: float = 6.0) -> bool:
        if self.hwnd:
            return True
        if not sys.platform.startswith("win"):
            self._failed_reason = "Live2D 窗口仅支持 Windows"
            return False
        enable_dpi_awareness()
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="amika-pet-ui", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return bool(self.hwnd)

    def stop(self, timeout: float = 2.5) -> None:
        self._stop.set()
        hwnd = self.hwnd
        try:
            if sys.platform.startswith("win") and hwnd:
                import ctypes
                selfwin.d("user32").PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        except Exception:
            pass
        t = self._thread
        if t is not None and t.is_alive() and threading.current_thread() is not t:
            t.join(timeout)
        self.hwnd = None

    def set_state(self, state: str) -> None:
        self.state.set_state(state)
        if self.dh_fusion is not None and state in ("thinking", "error"):
            try:
                self.dh_fusion.set_expression("thinking" if state == "thinking" else "sad")
            except Exception:
                pass

    def set_expression(self, expression: str) -> None:
        self.state.set_expression(expression)

    def do_action(self, action: str, duration: Optional[float] = None) -> bool:
        """触发 3D 龙女动作（walk/jump/wave/nod/shake/look/dance/fly/stretch/shy/spin/think/bow/tail_wag/sit/sleep/eat）。"""
        return self.state.do_action(action, duration)

    def set_level(self, level: float) -> None:
        # 真实 TTS 音频包络优先驱动口型；告知融合层让路
        if self.dh_fusion is not None:
            try:
                self.dh_fusion.note_external_level(level)
            except Exception:
                pass
        self.state.set_level(level)

    def say(self, text: str, *, duration: float = 6.0, source: str = "") -> None:
        self.state.say(text, duration=duration, source=source)
        # 融合层：同步数字人情绪 → 表情/动作 + 口型时间线
        if self.dh_fusion is not None and not getattr(self.dh_fusion, "_applying", False):
            try:
                self.dh_fusion.apply_speech(text, duration=duration, source=source, already_said=True)
            except Exception:
                pass

    def set_digital_human_character(self, key: str):
        """切换数字人角色（longnv / professional / fairy，支持中文名）；原 Live2D 外观保留。"""
        if self.dh_fusion is None:
            return None
        return self.dh_fusion.set_character(key)

    def handle_event(self, event: dict) -> None:
        self.state.handle_event(event)

    def _post(self, msg: int) -> None:
        hwnd = self.hwnd
        if hwnd and sys.platform.startswith("win"):
            try:
                import ctypes
                selfwin.d("user32").PostMessageW(hwnd, msg, 0, 0)
            except Exception:
                pass

    def request_chat(self) -> None:
        """打开/聚焦 AI 助手对话面板（任意线程可调用）。"""
        self._post(WM_REQUEST_CHAT)

    def request_voice(self) -> None:
        self._post(WM_REQUEST_VOICE)

    def request_look(self) -> None:
        self._post(WM_REQUEST_LOOK)

    def show(self) -> None:
        self.state.visible = True
        self._post(WM_REQUEST_VISIBLE)

    def hide(self) -> None:
        self.state.visible = False
        hwnd = self.hwnd
        if hwnd and sys.platform.startswith("win"):
            try:
                import ctypes
                selfwin.d("user32").ShowWindow(hwnd, 0)
            except Exception:
                pass

    def toggle_visible(self) -> None:
        if self.state.visible:
            self.hide()
        else:
            self.show()

    def status(self) -> dict:
        st = self.state.snapshot()
        extra = {"style": getattr(self, "render_mode", "2d"), "renderer_kind": self._renderer_kind or None,
                 "renderer_error": self._renderer_error or None, "roam_enabled": self.roam_enabled}
        if getattr(self, "_renderer3d", None) is not None:
            extra["renderer"] = self._renderer3d.status()
        st.update({"running": bool(self.hwnd), "hwnd": self.hwnd, "width": self.width,
                   "height": self.height, "fps": self.fps, "error": self._failed_reason or None, **extra})
        if self.dh_fusion is not None:
            try:
                extra_dh = self.dh_fusion.snapshot(include_state=False)
                st["digital_human"] = extra_dh
                st["fusion"] = "live2d-desktop+digitalhuman"
                st["unified_avatar"] = True
                st["surfaces"] = ["desktop", "web", "tk", "console"]
            except Exception:
                pass
        return st

    # ------------------------------------------------------------------ 窗口线程
    def _run(self) -> None:  # pragma: no cover - GUI 路径
        try:
            self._create_and_loop()
        except Exception as exc:
            self._failed_reason = f"{type(exc).__name__}: {exc}"
            self.hwnd = None
        finally:
            self._ready.set()

    def _init_renderer(self) -> None:  # pragma: no cover - GUI 路径
        """在窗口线程内初始化 3D 渲染器：GL 优先 → 软件兜底 → 2D。"""
        if self._style == "2d" or self._renderer_opt == "2d":
            self.render_mode = "2d"
            return
        if self._video_mode:
            try:
                import os as _os
                vdir = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "assets", "pet", "longnv_video")
                files = sorted(f for f in _os.listdir(vdir) if f.endswith(".png"))
                if not files:
                    raise FileNotFoundError(vdir)
                self._video_files = [_os.path.join(vdir, f) for f in files]
                self._video_cache = {}
                self._renderer_kind = "video_seq"
                self.render_mode = "video"
                self._renderer_error = ""
                return
            except Exception as exc:
                self._renderer_error = f"video_seq: {type(exc).__name__}: {exc}"
                self._video_mode = False
                self._real_mode = True
        if self._real_mode:
            try:
                self._real_img = self._load_real_image()
                self._renderer_kind = "billboard"
                self.render_mode = "real"
                self._renderer_error = ""
                return
            except Exception as exc:
                self._renderer_error = f"billboard: {type(exc).__name__}: {exc}"
                self._real_mode = False
                self.render_mode = "3d"
        try:
            import numpy as _np  # noqa: F401
        except Exception as exc:
            self.render_mode = "2d"
            self._renderer_error = f"numpy 不可用: {exc}"
            return
        order = ["gl", "soft"] if self._renderer_opt == "auto" else \
            ([self._renderer_opt] if self._renderer_opt in ("gl", "soft") else ["gl", "soft"])
        errs = []
        for kind in order:
            try:
                if kind == "gl":
                    from .live2d_gl import GL3DRenderer
                    r = GL3DRenderer(detail=self.detail, supersample=self.supersample, outline=self.outline)
                else:
                    from .live2d_3d import Software3DRenderer
                    r = Software3DRenderer(region_h=max(120, self.height - 130),
                                           detail="medium" if self.detail == "high" else self.detail)
                self._renderer3d = r
                self._renderer_kind = kind
                self.render_mode = "3d"
                if kind == "soft":
                    self.fps = min(self.fps, 10)  # 软件光栅较慢，限帧
                self._renderer_error = "; ".join(errs) if errs else ""
                return
            except Exception as exc:
                errs.append(f"{kind}: {type(exc).__name__}: {exc}")
        self._renderer_error = "; ".join(errs)
        self.render_mode = "2d"

    def _create_and_loop(self) -> None:  # pragma: no cover - GUI 路径
        import ctypes
        from ctypes import wintypes

        user32 = selfwin.d("user32")
        gdi32 = selfwin.d("gdi32")
        kernel32 = selfwin.d("kernel32")
        LRESULT = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_longlong)
        H = ctypes.c_void_p
        I = ctypes.c_int
        U = ctypes.c_uint

        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL), ("rcPaint", wintypes.RECT),
                        ("fRestore", wintypes.BOOL), ("fIncUpdate", wintypes.BOOL),
                        ("rgbReserved", ctypes.c_byte * 32)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                        ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                        ("lpszClassName", wintypes.LPCWSTR)]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, U, ctypes.c_size_t, ctypes.c_longlong]
        user32.DefWindowProcW.restype = LRESULT
        user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.BeginPaint.restype = wintypes.HDC
        user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.CreateWindowExW.argtypes = [U, wintypes.LPCWSTR, wintypes.LPCWSTR, U, I, I, I, I,
                                           wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
        user32.RegisterClassW.restype = ctypes.c_ushort
        user32.RegisterClassW.argtypes = [ctypes.c_void_p]
        user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
        user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(wintypes.SIZE),
                                               wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
                                               ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
        user32.UpdateLayeredWindow.restype = wintypes.BOOL
        user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, U, ctypes.c_void_p]
        user32.SetTimer.restype = ctypes.c_size_t
        user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
        user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, I, ctypes.POINTER(wintypes.RECT), U]
        user32.GetSystemMetrics.argtypes = [I]
        user32.SystemParametersInfoW.argtypes = [U, U, ctypes.c_void_p, U]
        user32.PostQuitMessage.argtypes = [I]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.SetCapture.argtypes = [wintypes.HWND]
        user32.ReleaseCapture.argtypes = []
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, I, I, I, I, U]
        user32.PostMessageW.argtypes = [wintypes.HWND, U, ctypes.c_size_t, ctypes.c_longlong]
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.TrackPopupMenu.argtypes = [wintypes.HMENU, U, I, I, I, wintypes.HWND, ctypes.c_void_p]
        user32.TrackPopupMenu.restype = ctypes.c_int
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, U, ctypes.c_size_t, wintypes.LPCWSTR]
        user32.ShowWindow.argtypes = [wintypes.HWND, I]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.LoadCursorW.argtypes = [H, H]
        user32.LoadCursorW.restype = H
        user32.GetAsyncKeyState.argtypes = [I]
        user32.GetAsyncKeyState.restype = ctypes.c_short
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, U, U]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.restype = ctypes.c_longlong
        gdi32.GetStockObject.argtypes = [I]
        gdi32.GetStockObject.restype = H
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, I, I]
        gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        gdi32.CreatePen.argtypes = [I, I, wintypes.COLORREF]
        gdi32.CreatePen.restype = wintypes.HPEN
        gdi32.CreateFontW.argtypes = [I, I, I, I, I, U, U, U, U, U, U, U, U, wintypes.LPCWSTR]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, U, ctypes.POINTER(ctypes.c_void_p), H, wintypes.DWORD]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        gdi32.BitBlt.argtypes = [wintypes.HDC, I, I, I, I, wintypes.HDC, I, I, wintypes.DWORD]
        gdi32.SetBkMode.argtypes = [wintypes.HDC, I]
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        gdi32.Ellipse.argtypes = [wintypes.HDC, I, I, I, I]
        gdi32.Polygon.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.POINT), I]
        gdi32.RoundRect.argtypes = [wintypes.HDC, I, I, I, I, I, I]
        gdi32.Rectangle.argtypes = [wintypes.HDC, I, I, I, I]
        gdi32.MoveToEx.argtypes = [wintypes.HDC, I, I, ctypes.c_void_p]
        gdi32.LineTo.argtypes = [wintypes.HDC, I, I]

        self._key = _rgb(1, 2, 3)
        self._class_name = PET_WINDOW_CLASS
        self._own_com = False
        self._init_renderer()
        self._types = {"POINT": POINT, "RECT": wintypes.RECT, "PAINTSTRUCT": PAINTSTRUCT,
                       "BLENDFUNCTION": BLENDFUNCTION, "SIZE": wintypes.SIZE}

        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == 0x000F:  # WM_PAINT
                    if self.render_mode in ("3d", "real", "video"):
                        self._update_layered(hwnd, user32, gdi32)
                    else:
                        self._paint_2d(hwnd, user32, gdi32, PAINTSTRUCT, wintypes.RECT)
                    return 0
                if msg == 0x0113:  # WM_TIMER
                    self._on_timer(hwnd, user32)
                    # 分层窗口（UpdateLayeredWindow 模式）不产生 WM_PAINT，
                    # 必须由定时器直接驱动逐像素合成，否则窗口保持透明。
                    if self.render_mode in ("3d", "real", "video"):
                        self._update_layered(hwnd, user32, gdi32)
                    return 0
                if msg == 0x0201:  # WM_LBUTTONDOWN
                    self._on_lbutton_down(hwnd, user32)
                    return 0
                if msg == 0x0200:  # WM_MOUSEMOVE
                    if self._drag is not None:
                        self._on_mouse_move(hwnd, user32)
                    return 0
                if msg == 0x0202:  # WM_LBUTTONUP
                    self._on_lbutton_up(hwnd, user32)
                    return 0
                if msg == 0x0203:  # WM_LBUTTONDBLCLK
                    self.request_chat()
                    return 0
                if msg == 0x020A:  # WM_MOUSEWHEEL
                    delta = ctypes.c_short((wparam >> 16) & 0xFFFF).value
                    self.state.set_view(zoom=self.state.zoom + (delta / 120.0) * 0.10)
                    return 0
                if msg == 0x0205:  # WM_RBUTTONUP
                    self._show_menu(hwnd, user32)
                    return 0
                if msg == WM_REQUEST_CHAT:
                    if self.on_chat:
                        self.on_chat()
                    return 0
                if msg == WM_REQUEST_VISIBLE:
                    user32.ShowWindow(hwnd, 4)
                    self.state.visible = True
                    user32.SetWindowPos(hwnd, -1 if self.always_on_top else 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                    return 0
                if msg == WM_REQUEST_VOICE:
                    if self.on_voice:
                        self.on_voice()
                    return 0
                if msg == WM_REQUEST_LOOK:
                    if self.on_look:
                        self.on_look()
                    return 0
                if msg == WM_REQUEST_FOREGROUND:
                    user32.ShowWindow(hwnd, 4)
                    user32.SetForegroundWindow(hwnd)
                    return 0
                if msg == 0x0010:  # WM_CLOSE
                    self._on_close(hwnd, user32, gdi32)
                    return 0
                if msg == 0x0002:  # WM_DESTROY
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                pass
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc = WNDPROC(wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.style = 0x0008  # CS_DBLCLKS
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
        wc.lpszClassName = self._class_name
        user32.RegisterClassW(ctypes.byref(wc))  # 已注册（多实例）时返回 0，继续即可

        ex = 0x00080000 | 0x00000080 | 0x08000000  # LAYERED | TOOLWINDOW | NOACTIVATE
        if self.always_on_top:
            ex |= 0x00000008  # TOPMOST
        if self.click_through:
            ex |= 0x00000020  # TRANSPARENT
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        if self._real_mode:
            # 真人版固定在工作区右侧中部，保证不被任务栏/弹窗遮挡、清晰可见
            wa = wintypes.RECT()
            try:
                user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0)
                wl, wt, wr, wb = wa.left, wa.top, wa.right, wa.bottom
            except Exception:
                wl, wt, wr, wb = 0, 0, sw, sh
            if self.x is None:
                self.x = max(wl, wr - self.width - 40)
            if self.y is None:
                self.y = max(wt, min(wb - self.height, wt + (wb - wt - self.height) // 2))
        x = int(self.x) if self.x is not None else max(0, sw - self.width - 30)
        y = int(self.y) if self.y is not None else max(0, sh - self.height - 70)
        hwnd = user32.CreateWindowExW(ex, self._class_name, self.title, 0x80000000, x, y,
                                      self.width, self.height, None, None, hinst, None)
        if not hwnd:
            raise OSError("CreateWindowExW 失败")
        self.hwnd = int(hwnd)
        if self.render_mode not in ("3d", "real", "video"):
            user32.SetLayeredWindowAttributes(hwnd, self._key, self.opacity, 0x00000001 | 0x00000002)
        user32.SetTimer(hwnd, 1, max(16, int(1000 / self.fps)), None)
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        self._ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self._cleanup_renderer(gdi32)
        self.hwnd = None

    def _cleanup_renderer(self, gdi32) -> None:  # pragma: no cover - GUI 路径
        for obj in list(self._gdi_cache.values()):
            try:
                gdi32.DeleteObject(obj)
            except Exception:
                pass
        self._gdi_cache.clear()
        try:
            r = self._renderer3d
            if r is not None and hasattr(r, "close"):
                r.close()
        except Exception:
            pass
        self._renderer3d = None

    def _on_close(self, hwnd, user32, gdi32) -> None:  # pragma: no cover - GUI 路径
        user32.KillTimer(hwnd, 1)
        try:
            w = getattr(self, "_chat_hwnd", None)
            if w:
                user32.PostMessageW(w, 0x0010, 0, 0)
        except Exception:
            pass
        user32.DestroyWindow(hwnd)
        if self.on_quit:
            try:
                self.on_quit()
            except Exception:
                pass

    # ------------------------------------------------------------------ 定时器：动画 / 视线 / 漫游
    def _on_timer(self, hwnd, user32) -> None:  # pragma: no cover - GUI 路径
        dt = 1.0 / max(1, self.fps)
        self.state.tick(dt)
        if self.dh_fusion is not None:
            try:
                self.dh_fusion.tick(dt)
            except Exception:
                pass
        if self.render_mode in ("3d", "real", "video"):
            # 视线跟随鼠标
            try:
                pt = self._types["POINT"]()
                if user32.GetCursorPos(_ctypes_byref(pt)):
                    rect = self._types["RECT"]()
                    user32.GetWindowRect(hwnd, _ctypes_byref(rect))
                    cx = rect.left + self.width * 0.5
                    cy = rect.top + self.height * 0.36
                    gx = max(-1.0, min(1.0, (pt.x - cx) / 380.0))
                    gy = max(-0.6, min(0.9, -(pt.y - cy) / 320.0))
                    self.state.set_gaze(gx, gy)
            except Exception:
                pass
            # 桌面漫游
            self._on_roam(hwnd, user32, dt)
        user32.InvalidateRect(hwnd, None, False)

    def _on_roam(self, hwnd, user32, dt: float) -> None:  # pragma: no cover - GUI 路径
        snap = self.state.snapshot()
        can_roam = (self.roam_enabled and self._drag is None and self.render_mode == "3d"
                    and self.state.state == "idle" and self.state.action == "idle"
                    and not snap.get("text") and self.state.visible)
        if not can_roam:
            self.state.roam = False
            self.state.facing = 1.0
            return
        rs = self._roam_state
        rect = self._types["RECT"]()
        user32.GetWindowRect(hwnd, _ctypes_byref(rect))
        wa = self._types["RECT"]()
        try:
            user32.SystemParametersInfoW(0x0030, 0, _ctypes_byref(wa), 0)  # SPI_GETWORKAREA
            left, right, bottom = wa.left, wa.right, wa.bottom
        except Exception:
            left, right, bottom = 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        base_y = bottom - self.height - 6
        if rs["pause"] > 0:
            rs["pause"] = max(0.0, rs["pause"] - dt)
            self.state.roam = False
            return
        self.state.roam = True
        vx = rs["vx"]
        nx = rect.left + vx * dt
        if nx <= left:
            nx = left
            rs["vx"] = abs(vx)
            rs["pause"] = 1.2 + (self.state.point * 0.37 % 1.8)
        elif nx + self.width >= right:
            nx = right - self.width
            rs["vx"] = -abs(vx)
            rs["pause"] = 1.2 + (self.state.point * 0.53 % 1.8)
        # 0.41.3：龙女始终面向用户（正面），漫游只做位置平移，避免idle/暂停时背对屏幕
        self.state.facing = 1.0
        user32.SetWindowPos(hwnd, 0, int(nx), int(base_y), 0, 0, 0x0001 | 0x0004 | 0x0010)

    # ------------------------------------------------------------------ 鼠标交互
    def _on_lbutton_down(self, hwnd, user32) -> None:  # pragma: no cover - GUI 路径
        pt = self._types["POINT"]()
        user32.GetCursorPos(_ctypes_byref(pt))
        rect = self._types["RECT"]()
        user32.GetWindowRect(hwnd, _ctypes_byref(rect))
        ctrl = bool(user32.GetAsyncKeyState(0x11) & 0x8000)
        self._drag = {"sx": pt.x, "sy": pt.y, "wx": rect.left, "wy": rect.top, "moved": 0,
                      "t0": time.perf_counter(), "ctrl": ctrl, "yaw0": self.state.view_yaw,
                      "pitch0": self.state.view_pitch, "lx": pt.x, "ly": pt.y, "lt": time.perf_counter()}
        user32.SetCapture(hwnd)

    def _on_mouse_move(self, hwnd, user32) -> None:  # pragma: no cover - GUI 路径
        d = self._drag
        if not d:
            return
        pt = self._types["POINT"]()
        user32.GetCursorPos(_ctypes_byref(pt))
        dx, dy = pt.x - d["sx"], pt.y - d["sy"]
        now = time.perf_counter()
        if d["ctrl"]:
            self.state.set_view(yaw=d["yaw0"] + dx * 0.011, pitch=d["pitch0"] + dy * 0.009)
            d["moved"] = 999
            return
        user32.SetWindowPos(hwnd, 0, d["wx"] + dx, d["wy"] + dy, 0, 0, 0x0001 | 0x0004 | 0x0010)
        d["moved"] = max(d["moved"], abs(dx) + abs(dy))
        dt = max(1e-3, now - d["lt"])
        vx = (pt.x - d["lx"]) / dt
        vy = (pt.y - d["ly"]) / dt
        self.state.set_drag(vx / 900.0, vy / 900.0)
        d["lx"], d["ly"], d["lt"] = pt.x, pt.y, now

    def _on_lbutton_up(self, hwnd, user32) -> None:  # pragma: no cover - GUI 路径
        d = self._drag
        self._drag = None
        try:
            user32.ReleaseCapture()
        except Exception:
            pass
        if d is None:
            return
        elapsed = time.perf_counter() - d["t0"]
        if not d["ctrl"] and d["moved"] <= 5 and elapsed <= 0.45:
            self._pet_click()

    def _pet_click(self) -> None:  # pragma: no cover - GUI 路径
        """单击摸头互动：害羞/摇尾/跳/挥手 + 台词。"""
        idx = int(self.state.point * 2.3) % len(PET_PHRASES)
        act, line = PET_PHRASES[idx]
        self.state.set_expression("happy")
        self.state.do_action(act)
        self.state.say(line, duration=2.8)
        if self.on_pet:
            try:
                self.on_pet(act, line)
            except Exception:
                pass

    def _show_menu(self, hwnd, user32) -> None:  # pragma: no cover - GUI 路径
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, 0x0800, 0, "龙女助手")
        user32.AppendMenuW(menu, 0x0000, 1, "打开对话（AI 助手）")
        user32.AppendMenuW(menu, 0x0000, 7, "语音输入（听我说）")
        user32.AppendMenuW(menu, 0x0000, 8, "看屏幕（视觉）")
        user32.AppendMenuW(menu, 0x0800, 0, None)
        menu_actions = [a for a in ACTIONS if a != "idle"]
        sub = user32.CreatePopupMenu()
        for k, a in enumerate(menu_actions):
            user32.AppendMenuW(sub, 0x0000, 100 + k, f"{ACTION_LABELS.get(a, a)}（{a}）")
        user32.AppendMenuW(menu, 0x0010, sub, "动作")
        user32.AppendMenuW(menu, 0x0000, 2, "待机（停止动作）")
        flags = 0x0000 | (0x0008 if self.roam_enabled else 0)
        user32.AppendMenuW(menu, flags, 3, "桌面漫游")
        user32.AppendMenuW(menu, 0x0800, 0, None)
        user32.AppendMenuW(menu, 0x0000, 4, "放大")
        user32.AppendMenuW(menu, 0x0000, 5, "缩小")
        user32.AppendMenuW(menu, 0x0000, 6, "视角复位")
        user32.AppendMenuW(menu, 0x0800, 0, None)
        user32.AppendMenuW(menu, 0x0000, 9, "设置…")
        user32.AppendMenuW(menu, 0x0000, 10, "隐藏")
        user32.AppendMenuW(menu, 0x0000, 11, "退出")
        pt = self._types["POINT"]()
        user32.GetCursorPos(_ctypes_byref(pt))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(menu, 0x0100, pt.x, pt.y, 0, hwnd, None)
        user32.DestroyMenu(menu)
        if cmd == 1:
            self.request_chat()
        elif cmd == 7:
            if self.on_voice:
                threading.Thread(target=self.on_voice, name="amika-pet-voice", daemon=True).start()
        elif cmd == 8:
            if self.on_look:
                threading.Thread(target=self.on_look, name="amika-pet-look", daemon=True).start()
        elif 100 <= cmd < 100 + len(menu_actions):
            self.do_action(menu_actions[cmd - 100])
        elif cmd == 2:
            self.do_action("idle")
        elif cmd == 3:
            self.roam_enabled = not self.roam_enabled
            self.state.roam = False
        elif cmd == 4:
            self.state.set_view(zoom=self.state.zoom + 0.15)
        elif cmd == 5:
            self.state.set_view(zoom=self.state.zoom - 0.15)
        elif cmd == 6:
            self.state.reset_view()
        elif cmd == 9:
            if self.on_settings:
                threading.Thread(target=self.on_settings, name="amika-pet-settings", daemon=True).start()
        elif cmd == 10:
            self.hide()
        elif cmd == 11:
            self._post(0x0010)

    # ------------------------------------------------------------------ GDI 缓存工具
    def _font(self, gdi32, size: int, weight: int = 500):
        key = ("font", int(size), int(weight))
        obj = self._gdi_cache.get(key)
        if obj is None:
            obj = gdi32.CreateFontW(-int(size), 0, 0, 0, int(weight), 0, 0, 0, 1, 0, 0, 4, 0, "Microsoft YaHei UI")
            self._gdi_cache[key] = obj
        return obj

    def _brush(self, gdi32, r: int, g: int, b: int):
        key = ("brush", int(r), int(g), int(b))
        obj = self._gdi_cache.get(key)
        if obj is None:
            obj = gdi32.CreateSolidBrush(_rgb(r, g, b))
            self._gdi_cache[key] = obj
        return obj

    def _pen(self, gdi32, r: int, g: int, b: int, width: int = 1, style: int = 0):
        key = ("pen", int(r), int(g), int(b), int(width), int(style))
        obj = self._gdi_cache.get(key)
        if obj is None:
            obj = gdi32.CreatePen(int(style), int(width), _rgb(r, g, b))
            self._gdi_cache[key] = obj
        return obj

    # ------------------------------------------------------------------ 3D 分层窗口渲染（逐像素 alpha）
    def _ensure_dib(self, gdi32, w: int, h: int) -> None:  # pragma: no cover - GUI 路径
        import ctypes
        if self._dib is not None and self._dib_size == (w, h):
            return
        if self._dib is not None:
            try:
                gdi32.DeleteObject(self._dib)
                gdi32.DeleteDC(self._dib_dc)
            except Exception:
                pass
            self._dib = None
            self._dib_dc = None
        dc = gdi32.CreateCompatibleDC(None)
        # 自研 BITMAPINFO 结构体 + 每次重设 argtypes：规避 tray.py 等模块在进程内共享
        # gdi32.CreateDIBSection 的 argtypes 时互相覆盖，导致第二参数类型冲突。
        class _BMIH(ctypes.Structure):
            _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_int32),
                        ("biHeight", ctypes.c_int32), ("biPlanes", ctypes.c_uint16),
                        ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                        ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_int32),
                        ("biYPelsPerMeter", ctypes.c_int32), ("biClrUsed", ctypes.c_uint32),
                        ("biClrImportant", ctypes.c_uint32)]

        class _BMI(ctypes.Structure):
            _fields_ = [("bmiHeader", _BMIH), ("bmiColors", ctypes.c_uint32 * 3)]

        bmi = _BMI()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BMIH)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        bits = ctypes.c_void_p()
        # 统一用 c_void_p 收口第二参数并每次重设 argtypes：tray.py 与本模块共享同一个
        # selfwin.d("gdi32") 缓存对象，argtypes 会被互相覆盖；用 c_void_p + cast 使两侧一致。
        gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_uint32]
        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        hbmp = gdi32.CreateDIBSection(dc, ctypes.cast(ctypes.byref(bmi), ctypes.c_void_p), 0,
                                      ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise OSError("CreateDIBSection 失败")
        gdi32.SelectObject(dc, hbmp)
        self._dib = hbmp
        self._dib_dc = dc
        self._dib_bits = int(bits.value)
        self._dib_size = (w, h)

    def _load_real_image(self):  # pragma: no cover - GUI 路径
        """加载东方青龙真人感立绘（RGBA）。优先 PIL，兜底 cv2。"""
        import numpy as np
        from pathlib import Path
        p = Path(__file__).resolve().parent / "assets" / "pet" / "longnv_real.png"
        try:
            from . import digitalhuman_toolbox as _dh
            av = getattr(_dh.CURRENT, "avatar", None)
            if av and Path(av).exists():
                p = Path(av)
        except Exception:
            pass
        if not p.exists():
            raise FileNotFoundError(str(p))
        try:
            from PIL import Image
            im = Image.open(p).convert("RGBA")
            return np.ascontiguousarray(np.array(im, dtype=np.uint8))
        except Exception:
            import cv2
            arr = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
            if arr is None:
                raise FileNotFoundError(str(p))
            if arr.ndim == 3 and arr.shape[2] == 4:
                arr = cv2.cvtColor(arr, cv2.COLOR_BGRA2RGBA)
            return np.ascontiguousarray(arr.astype(np.uint8))

    def _animate_real(self, img, snap: dict, t: float):  # pragma: no cover - GUI 路径
        """0.41.7：升级引擎——委托自研数字人模块 viseme warp（口型/眨眼/头/发/衣/手/脚/尾/呼吸）。"""
        import numpy as np
        import time as _time
        from . import digitalhuman_toolbox as _dh
        if not hasattr(self, "_dh_state"):
            self._dh_state = _dh.SpringState()
            self._dh_rtp = _dh.RTPMonitor(fps=30)
            self._dh_fast = False
        ph = t % 3.6
        idle_blink = float(np.sin(np.pi * ph / 0.18)) if ph < 0.18 else 0.0
        mouth = float(snap.get("mouth", 0.0))
        idle_mouth = 0.30 * float(max(0.0, np.sin(t * 1.1)) ** 3)
        opn = max(mouth, idle_mouth)
        env = {"open": opn, "wide": 0.5 + 0.3 * opn, "energy": opn,
               "nod": min(1.0, mouth * 1.5),
               "blink": max(float(snap.get("blink", 0.0)), idle_blink),
               "expr": getattr(_dh.CURRENT, "expression", {})}
        _t0 = _time.perf_counter()
        try:
            from . import dh_depth as _dd
            out = _dd.render_frame(img, env, t, state=self._dh_state, fast=self._dh_fast, dt=1.0 / 30.0)
        except Exception:
            out = _dh._warp_frame(img, env, t, state=self._dh_state, fast=self._dh_fast, dt=1.0 / 30.0)
        self._dh_rtp.observe(_time.perf_counter() - _t0)
        self._dh_fast = self._dh_rtp.should_degrade()
        return out

    def _render_video_rgba(self, w: int, h: int, snap: dict):  # pragma: no cover - GUI 路径
        """0.41.14：视频运动源——即梦微电影抠像帧序列按 24fps 循环，真运动透明底。"""
        import numpy as np
        import cv2
        files = self._video_files
        if not files:
            return np.zeros((h, w, 4), dtype=np.uint8)
        t = float(snap.get("phase", 0.0))
        idx = int(t * 24.0) % len(files)
        img = self._video_cache.get(idx)
        if img is None:
            arr = cv2.imread(files[idx], cv2.IMREAD_UNCHANGED)
            if arr is None:
                return np.zeros((h, w, 4), dtype=np.uint8)
            img = cv2.cvtColor(arr, cv2.COLOR_BGRA2RGBA)
            if len(self._video_cache) > 48:
                self._video_cache.clear()
            self._video_cache[idx] = img
        has_text = bool(snap.get("text"))
        top = 94 if has_text else 8
        bottom = 40
        rh = max(60, h - top - bottom)
        H0, W0 = img.shape[:2]
        scale = min((w - 24) / float(W0), rh / float(H0))
        tw, th = max(8, int(W0 * scale)), max(8, int(H0 * scale))
        frame = cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)
        canvas = np.zeros((h, w, 4), dtype=np.uint8)
        x0 = max(0, min(w - tw, (w - tw) // 2))
        y0 = max(0, min(h - th, top + (rh - th) // 2))
        region = canvas[y0:y0 + th, x0:x0 + tw]
        sa = frame[..., 3:4].astype(np.float32) / 255.0
        da = region[..., 3:4].astype(np.float32) / 255.0
        oa = sa + da * (1 - sa)
        oc = (frame[..., :3].astype(np.float32) * sa + region[..., :3].astype(np.float32) * da * (1 - sa))
        oc = np.divide(oc, oa, out=np.zeros_like(oc), where=oa > 0)
        region[..., :3] = oc.astype(np.uint8)
        region[..., 3] = (oa[..., 0] * 255).astype(np.uint8)
        return canvas

    def _render_real_rgba(self, w: int, h: int, snap: dict):  # pragma: no cover - GUI 路径
        """真人版 billboard：等比缩放立绘 + 青金光晕 + 呼吸浮动，返回 (h,w,4)。"""
        import numpy as np
        import cv2
        try:
            from . import digitalhuman_toolbox as _dh
            av = getattr(_dh.CURRENT, "avatar", None)
            if av and av != getattr(self, "_real_avatar", None):
                self._real_avatar = av
                self._real_img = self._load_real_image()
        except Exception:
            pass
        src = self._real_img
        if src is None:
            return np.zeros((h, w, 4), dtype=np.uint8)
        has_text = bool(snap.get("text"))
        top = 94 if has_text else 8
        bottom = 40
        rh = max(60, h - top - bottom)
        H0, W0 = src.shape[:2]
        scale = min((w - 24) / float(W0), rh / float(H0))
        tw, th = max(8, int(W0 * scale)), max(8, int(H0 * scale))
        img = cv2.resize(src, (tw, th), interpolation=cv2.INTER_AREA)
        t = float(snap.get("phase", 0.0))
        # 0.41.6：自研 Live2D 式全身动画（龙尾摆/发丝裙摆飘/呼吸/眨眼/口型，音画同步）
        img = self._animate_real(img, snap, t)
        # 呼吸浮动（±3px）+ 轻微摆动，让立绘"活"起来
        bob = int(round(3.0 * np.sin(t * 1.6)))
        canvas = np.zeros((h, w, 4), dtype=np.uint8)
        x0 = (w - tw) // 2
        y0 = top + (rh - th) // 2 + bob
        y0 = max(0, min(h - th, y0))
        x0 = max(0, min(w - tw, x0))
        # 0.41.12：去除青色光晕背景（避免"背景动龙不动"错觉），只留透明底+龙本体
        region = canvas[y0:y0 + th, x0:x0 + tw]
        def _over(dst, srcx):
            sa = srcx[..., 3:4].astype(np.float32) / 255.0
            da = dst[..., 3:4].astype(np.float32) / 255.0
            oa = sa + da * (1 - sa)
            oc = (srcx[..., :3].astype(np.float32) * sa + dst[..., :3].astype(np.float32) * da * (1 - sa))
            oc = np.divide(oc, oa, out=np.zeros_like(oc), where=oa > 0)
            dst[..., :3] = oc.astype(np.uint8)
            dst[..., 3] = (oa[..., 0] * 255).astype(np.uint8)
        _over(region, img)
        return canvas

    def _update_layered(self, hwnd, user32, gdi32) -> None:  # pragma: no cover - GUI 路径
        import ctypes
        import numpy as np
        r3d = self._renderer3d
        if r3d is None and self.render_mode not in ("real", "video"):
            return
        snap = self.state.snapshot()
        w, h = self.width, self.height
        has_text = bool(snap.get("text"))
        top = 94 if has_text else 8
        bottom = 40
        y0 = float(top)
        rh = float(max(60, h - top - bottom))
        snap["region"] = [y0, rh]
        try:
            if self.render_mode == "video":
                img = self._render_video_rgba(w, h, snap)
            elif self.render_mode == "real":
                img = self._render_real_rgba(w, h, snap)
            else:
                img = r3d.render_rgba(w, h, snap)
        except Exception:
            return
        if img.shape != (h, w, 4):
            return
        # 0.41.2：DIB 创建/映射任一环节失败只降级本帧，不让整条渲染链崩掉
        try:
            self._ensure_dib(gdi32, w, h)
        except Exception:
            return
        nbytes = w * h * 4
        try:
            buf = (ctypes.c_uint8 * nbytes).from_address(self._dib_bits)
        except Exception:
            return
        view = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)
        # 预乘 BGRA
        view[..., 0] = img[..., 2]
        view[..., 1] = img[..., 1]
        view[..., 2] = img[..., 0]
        view[..., 3] = img[..., 3]
        # GDI 叠加气泡与状态徽标（画在同一 DIB 上）
        dc = self._dib_dc
        gdi32.SetBkMode(dc, 1)  # TRANSPARENT
        overlay_rows = []
        if has_text:
            overlay_rows.append((0, min(h, 92)))
            try:
                self._draw_bubble(dc, user32, gdi32, w, snap)
            except Exception:
                pass
        overlay_rows.append((max(0, h - bottom), h))
        try:
            self._draw_badge(dc, user32, gdi32, w, h, snap)
        except Exception:
            pass
        # 修正 GDI 绘制区域 alpha：GDI 不写 alpha 通道 → 对非透明像素强制 alpha=255
        for r0, r1 in overlay_rows:
            seg = view[r0:r1]
            mask = seg[..., :3].any(axis=-1)
            seg[..., 3][mask] = 255
        bf = self._types["BLENDFUNCTION"](0, 0, 255, 1)  # AC_SRC_OVER + AC_SRC_ALPHA
        size = self._types["SIZE"](w, h)
        src = self._types["POINT"](0, 0)
        user32.UpdateLayeredWindow(hwnd, None, None, ctypes.byref(size), dc, ctypes.byref(src), 0,
                                   ctypes.byref(bf), 2)

    def _draw_bubble(self, dc, user32, gdi32, w: int, snap: dict) -> None:  # pragma: no cover - GUI 路径
        import ctypes
        POINT = self._types["POINT"]
        RECT = self._types["RECT"]
        hollow = gdi32.GetStockObject(5)  # HOLLOW_BRUSH
        bx0, by0, bx1, by1 = 10, 6, w - 10, 78
        cx = w // 2
        # 白色填充 + 柔和描边
        gdi32.SelectObject(dc, self._pen(gdi32, 203, 213, 225, 2))
        gdi32.SelectObject(dc, self._brush(gdi32, 255, 255, 255))
        gdi32.RoundRect(dc, bx0, by0, bx1, by1, 16, 16)
        pts = (POINT * 3)(POINT(cx - 10, by1 - 2), POINT(cx + 10, by1 - 2), POINT(cx, by1 + 11))
        gdi32.SelectObject(dc, self._pen(gdi32, 203, 213, 225, 1))
        gdi32.SelectObject(dc, self._brush(gdi32, 255, 255, 255))
        gdi32.Polygon(dc, pts, 3)
        gdi32.SelectObject(dc, self._pen(gdi32, 255, 255, 255, 2))  # 盖住三角与气泡交界线
        gdi32.MoveToEx(dc, cx - 8, by1 - 1, None)
        gdi32.LineTo(dc, cx + 8, by1 - 1)
        gdi32.SelectObject(dc, hollow)
        text = str(snap.get("text") or "")[:120]
        src_text = str(snap.get("source_text") or "")
        if src_text and src_text != text:
            font = self._font(gdi32, 15, 600)
            gdi32.SelectObject(dc, font)
            gdi32.SetTextColor(dc, _rgb(30, 41, 59))
            tr = RECT(bx0 + 8, by0 + 4, bx1 - 8, by1 - 20)
            user32.DrawTextW(dc, text, -1, ctypes.byref(tr), 0x0001 | 0x0004 | 0x0010 | 0x8000)
            small = self._font(gdi32, 11, 400)
            gdi32.SelectObject(dc, small)
            gdi32.SetTextColor(dc, _rgb(100, 116, 139))
            tr2 = RECT(bx0 + 10, by1 - 21, bx1 - 10, by1 - 3)
            user32.DrawTextW(dc, src_text[:60], -1, ctypes.byref(tr2), 0x0001 | 0x0002 | 0x0004 | 0x2000)
        else:
            font = self._font(gdi32, 15, 600)
            gdi32.SelectObject(dc, font)
            gdi32.SetTextColor(dc, _rgb(30, 41, 59))
            tr = RECT(bx0 + 8, by0 + 5, bx1 - 8, by1 - 5)
            user32.DrawTextW(dc, text, -1, ctypes.byref(tr), 0x0001 | 0x0004 | 0x0010 | 0x8000)

    def _draw_badge(self, dc, user32, gdi32, w: int, h: int, snap: dict) -> None:  # pragma: no cover - GUI 路径
        import ctypes
        RECT = self._types["RECT"]
        st = snap.get("state") or "idle"
        state_color = {
            "idle": (94, 234, 212), "listening": (74, 222, 128), "thinking": (251, 191, 36),
            "speaking": (244, 114, 182), "translating": (96, 165, 250), "error": (248, 113, 113),
        }.get(st, (94, 234, 212))
        label = {"idle": "待机", "listening": "聆听中", "thinking": "思考中",
                 "speaking": "说话中", "translating": "同传中", "error": "异常"}.get(st, st)
        gdi32.SelectObject(dc, self._pen(gdi32, *state_color, 2))
        gdi32.SelectObject(dc, self._brush(gdi32, 255, 255, 255))
        gdi32.RoundRect(dc, 10, h - 32, 122, h - 8, 12, 12)
        hollow = gdi32.GetStockObject(5)
        gdi32.SelectObject(dc, hollow)
        gdi32.SelectObject(dc, self._pen(gdi32, *state_color, 1))
        gdi32.SelectObject(dc, self._brush(gdi32, *state_color))
        gdi32.Ellipse(dc, 17, h - 26, 29, h - 14)
        font = self._font(gdi32, 13, 500)
        gdi32.SelectObject(dc, font)
        gdi32.SetTextColor(dc, _rgb(30, 41, 59))
        lr = RECT(34, h - 30, 122, h - 9)
        user32.DrawTextW(dc, label, -1, ctypes.byref(lr), 0x0000 | 0x0004 | 0x0020)

    # ------------------------------------------------------------------ 2D GDI 兜底（色键分层窗口）
    def _blit_3d(self, mem, gdi32, x: int, y: int, w: int, h: int, snap: dict) -> None:  # pragma: no cover - GUI 路径
        """兼容旧接口：软件渲染器 → GDI 内存 DC（色键透明）。"""
        import ctypes
        from ctypes import wintypes
        if self._renderer3d is None:
            from .live2d_3d import Software3DRenderer
            self._renderer3d = Software3DRenderer()
        try:
            img = self._renderer3d.render(w, h, snap)
        except Exception:
            return
        bgra = img[:, :, [2, 1, 0]]
        buf = ctypes.create_string_buffer(bgra.tobytes(), bgra.size)
        bmi = ctypes.create_string_buffer(
            __import__("struct").pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0))
        if not getattr(self, "_stretch_ready", False):
            gdi32.StretchDIBits.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint32]
            gdi32.StretchDIBits.restype = ctypes.c_int
            self._stretch_ready = True
        gdi32.StretchDIBits(mem, x, y, w, h, 0, 0, w, h, buf, bmi, 0, 0x00CC0020)

    def _paint_2d(self, hwnd, user32, gdi32, PAINTSTRUCT, RECT) -> None:  # pragma: no cover - GUI 路径
        import ctypes
        from ctypes import wintypes
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        rect = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rect))
        w, h = rect.right, rect.bottom
        mem = gdi32.CreateCompatibleDC(hdc)
        bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
        old_bmp = gdi32.SelectObject(mem, bmp)
        key_brush = gdi32.CreateSolidBrush(self._key)
        user32.FillRect(mem, ctypes.byref(rect), key_brush)
        gdi32.DeleteObject(key_brush)
        gdi32.SetBkMode(mem, 1)
        defs: list = []

        def brush(r, g, b):
            br = gdi32.CreateSolidBrush(_rgb(r, g, b)); defs.append(br); return br

        def pen(r, g, b, width=1):
            p = gdi32.CreatePen(0, int(width), _rgb(r, g, b)); defs.append(p); return p

        def ellipse(x0, y0, x1, y1, fill, outline=None, width=1):
            gdi32.SelectObject(mem, pen(*outline, width=width) if outline else gdi32.GetStockObject(8))
            gdi32.SelectObject(mem, brush(*fill))
            gdi32.Ellipse(mem, int(x0), int(y0), int(x1), int(y1))

        def poly(points, fill, outline=None, width=1):
            arr = (wintypes.POINT * len(points))(*[wintypes.POINT(int(px), int(py)) for px, py in points])
            gdi32.SelectObject(mem, pen(*outline, width=width) if outline else gdi32.GetStockObject(8))
            gdi32.SelectObject(mem, brush(*fill))
            gdi32.Polygon(mem, arr, len(points))

        def roundrect(x0, y0, x1, y1, rad, fill, outline=None, width=1):
            gdi32.SelectObject(mem, pen(*outline, width=width) if outline else gdi32.GetStockObject(8))
            gdi32.SelectObject(mem, brush(*fill))
            gdi32.RoundRect(mem, int(x0), int(y0), int(x1), int(y1), int(rad), int(rad))

        snap = self.state.snapshot()
        cx = w // 2
        bob = math.sin(snap["phase"] * 2.2) * 3.0
        st = snap["state"]
        if snap["text"]:
            bx0, by0, bx1, by1 = 12, 8, w - 12, 82
            roundrect(bx0, by0, bx1, by1, 16, (255, 255, 255), (203, 213, 225), 2)
            poly([(cx - 10, by1 - 1), (cx + 10, by1 - 1), (cx, by1 + 12)], (255, 255, 255), (203, 213, 225), 2)
            gdi32.SelectObject(mem, brush(255, 255, 255))
            gdi32.SelectObject(mem, pen(255, 255, 255, 1))
            gdi32.Rectangle(mem, cx - 9, by1 - 3, cx + 10, by1 + 1)
            gdi32.SelectObject(mem, self._font(gdi32, 15, 600))
            gdi32.SetTextColor(mem, _rgb(30, 41, 59))
            tr = wintypes.RECT(bx0 + 8, by0 + 6, bx1 - 8, by1 - 4)
            user32.DrawTextW(mem, snap["text"][:120], -1, ctypes.byref(tr), 0x0001 | 0x0004 | 0x0010 | 0x8000)
            if snap["source_text"] and snap["source_text"] != snap["text"]:
                gdi32.SelectObject(mem, self._font(gdi32, 12, 400))
                gdi32.SetTextColor(mem, _rgb(100, 116, 139))
                tr2 = wintypes.RECT(bx0 + 10, by1 - 20, bx1 - 10, by1 - 2)
                user32.DrawTextW(mem, snap["source_text"][:60], -1, ctypes.byref(tr2), 0x0001 | 0x0002 | 0x0004 | 0x2000)
        hy = int(190 + bob)
        ellipse(cx - 82, hy - 10, cx - 44, hy + 118, (45, 55, 105))
        ellipse(cx + 44, hy - 10, cx + 82, hy + 118, (45, 55, 105))
        roundrect(cx - 48, hy + 58, cx + 48, hy + 152, 26, (59, 130, 246), (37, 99, 235), 2)
        poly([(cx - 20, hy + 62), (cx + 20, hy + 62), (cx, hy + 86)], (255, 255, 255))
        roundrect(cx - 5, hy + 78, cx + 5, hy + 104, 4, (250, 204, 21))
        ellipse(cx - 58, hy - 54, cx + 58, hy + 58, (255, 228, 204), (244, 194, 166), 2)
        ellipse(cx - 66, hy - 64, cx + 66, hy + 26, (67, 56, 202))
        ellipse(cx - 50, hy - 28, cx + 50, hy + 54, (255, 228, 204))
        poly([(cx - 58, hy - 44), (cx - 72, hy - 96), (cx - 24, hy - 62)], (67, 56, 202))
        poly([(cx + 58, hy - 44), (cx + 72, hy - 96), (cx + 24, hy - 62)], (67, 56, 202))
        poly([(cx - 55, hy - 49), (cx - 62, hy - 82), (cx - 33, hy - 61)], (244, 114, 182))
        poly([(cx + 55, hy - 49), (cx + 62, hy - 82), (cx + 33, hy - 61)], (244, 114, 182))
        poly([(cx - 58, hy - 55), (cx - 44, hy - 18), (cx - 24, hy - 42), (cx, hy - 12), (cx + 24, hy - 42),
              (cx + 44, hy - 18), (cx + 58, hy - 55), (cx + 40, hy - 66), (cx, hy - 70), (cx - 40, hy - 66)],
             (79, 70, 229))
        ex1, ex2, ey = cx - 22, cx + 22, int(hy + 6)
        expr = snap["expression"]
        blink = snap["blink"]
        eye_h = max(2.0, 18 * (1.0 - blink))
        if expr == "happy":
            for ex in (ex1, ex2):
                gdi32.SelectObject(mem, pen(30, 41, 59, 4))
                gdi32.MoveToEx(mem, ex - 10, ey + 2, None); gdi32.LineTo(mem, ex, ey - 6); gdi32.LineTo(mem, ex + 10, ey + 2)
        else:
            eye_color = (30, 58, 138) if expr != "sad" else (71, 85, 105)
            for ex in (ex1, ex2):
                ellipse(ex - 13, ey - eye_h, ex + 13, ey + eye_h, (255, 255, 255), (203, 213, 225))
                if eye_h > 4:
                    ish = eye_h * 0.82
                    ellipse(ex - 9, ey - ish, ex + 9, ey + ish, eye_color)
                    ellipse(ex - 6, ey - ish * 0.9, ex - 1, ey - ish * 0.3, (255, 255, 255))
        ellipse(cx - 45, hy + 22, cx - 29, hy + 32, (253, 164, 175))
        ellipse(cx + 29, hy + 22, cx + 45, hy + 32, (253, 164, 175))
        mouth = snap["mouth"]
        if expr == "happy":
            gdi32.SelectObject(mem, pen(225, 29, 72, 3))
            gdi32.MoveToEx(mem, cx - 10, hy + 30, None); gdi32.LineTo(mem, cx, hy + 38); gdi32.LineTo(mem, cx + 10, hy + 30)
        elif mouth > 0.05:
            mh = 4 + mouth * 18
            ellipse(cx - 9 - mouth * 3, hy + 29, cx + 9 + mouth * 3, hy + 29 + mh, (190, 24, 93), (136, 19, 60))
            ellipse(cx - 4, hy + 32, cx + 4, hy + 32 + mh * 0.5, (253, 164, 175))
        else:
            gdi32.SelectObject(mem, pen(190, 24, 93, 2))
            gdi32.MoveToEx(mem, cx - 7, hy + 32, None); gdi32.LineTo(mem, cx, hy + 36); gdi32.LineTo(mem, cx + 7, hy + 32)
        self._draw_badge(mem, user32, gdi32, w, h, snap)
        gdi32.BitBlt(hdc, 0, 0, w, h, mem, 0, 0, 0x00CC0020)
        gdi32.SelectObject(mem, old_bmp)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        for obj in defs:
            try:
                gdi32.DeleteObject(obj)
            except Exception:
                pass
        user32.EndPaint(hwnd, ctypes.byref(ps))


def _ctypes_byref(obj):
    import ctypes
    return ctypes.byref(obj)