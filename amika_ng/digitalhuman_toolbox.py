"""自研数字人·口型/动作合成工具箱 v2（AmikaNG 0.41.8）。

参考两条开源路线的**方法论**（不引入其权重/引擎，全部 NumPy/cv2/wave 自研）：
  * AIGCPanel（modstart-lib/aigcpanel，Apache-2.0）："形象照片 + 音频 → 口型数字人视频" 管线；
  * LongCat-Video-Avatar 1.5（美团开源 SOTA 数字人视频模型）的五个跃升点，蒸馏为轻量自研对应：
      - 唇形同步   → 多频带共振峰 viseme 分类（闭/A/I/U/E/O 六类口型）；
      - 物理合理性 → 弹簧-阻尼二阶动力学（发丝/尾/裙摆惯性、滞后、过冲）；
      - 长视频稳定 → EMA 时序平滑 + 相位连续（长时长不抖不漂移、可循环）；
      - 多人互动   → 多形象同框（各自口型/动作、相位错开）；
      - 高效推理   → 半分辨率 warp + 上采样快路径（CPU 实时）。
并入 selfmodel 统一工具箱；live2d 真人版引擎委托本模块。
"""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Optional, Union

import numpy as np

TOOLBOX_CATEGORY = "media_voice_vision"
VISEME_NAMES = ["closed", "A", "I", "U", "E", "O"]


def _load_wav_mono(path: str) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate(); n = w.getnframes(); ch = w.getnchannels(); sw = w.getsampwidth()
        raw = w.readframes(n)
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 1:
        a = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128) / 128.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"unsupported sampwidth {sw}")
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, sr


def _band_power(spec: np.ndarray, freqs: np.ndarray, lo: float, hi: float) -> float:
    m = (freqs >= lo) & (freqs < hi)
    return float(spec[m].sum())


def audio_viseme_envelope(audio_path: str, fps: int = 25, duration: Optional[float] = None) -> list[dict]:
    """音频 → 逐帧 viseme 包络（六类口型 + 开口度 + 点头 + 眨眼），EMA 平滑保证长视频稳定。"""
    a, sr = _load_wav_mono(audio_path)
    if duration is not None:
        a = a[: int(duration * sr)]
    hop = max(1, int(sr / fps)); win = hop * 2
    frames = []
    ema_open = ema_wide = ema_nod = 0.0
    prev_raw = 0.0
    for i in range(0, max(1, len(a) - win), hop):
        seg = a[i:i + win]
        rms = float(np.sqrt(np.mean(seg ** 2)) + 1e-9)
        w = np.hanning(len(seg))
        spec = np.abs(np.fft.rfft(seg * w))
        freqs = np.fft.rfftfreq(len(seg), 1.0 / sr)
        p_low = _band_power(spec, freqs, 200, 500)     # U/O 圆唇
        p_mid = _band_power(spec, freqs, 500, 1500)    # A 开
        p_high = _band_power(spec, freqs, 1500, 3200)  # I/E 展唇
        tot = p_low + p_mid + p_high + 1e-9
        open_raw = min(1.0, rms / 0.18)
        if open_raw < 0.06:
            vis = 0
        else:
            r_low, r_mid, r_high = p_low / tot, p_mid / tot, p_high / tot
            if r_high > 0.45:
                vis = 2 if r_high > 0.6 else 4   # I / E
            elif r_low > 0.45:
                vis = 3 if r_low > 0.6 else 5   # U / O
            else:
                vis = 1                          # A
        wide_target = {0: 0.3, 1: 0.6, 2: 1.0, 3: 0.2, 4: 0.85, 5: 0.35}[vis]
        onset = max(0.0, open_raw - prev_raw); prev_raw = open_raw
        # 音频驱动手势（EchoMimicV2 半身手部动作思路）：强 onset=切掌/高能量=开掌/展唇=指向
        if onset > 0.25:
            gest = "chop"
        elif open_raw > 0.55:
            gest = "open"
        elif vis in (2, 4) and open_raw > 0.2:
            gest = "point"
        else:
            gest = None
        # EMA 时序平滑（长视频稳定）
        ema_open = 0.65 * ema_open + 0.35 * open_raw
        ema_wide = 0.7 * ema_wide + 0.3 * wide_target
        ema_nod = 0.6 * ema_nod + 0.4 * min(1.0, onset * 6.0)
        t = i / float(sr)
        ph = t % 3.6
        blink = float(np.sin(np.pi * ph / 0.18)) if ph < 0.18 else 0.0
        frames.append({"t": t, "open": ema_open, "wide": ema_wide, "viseme": vis,
                       "nod": ema_nod, "blink": blink, "energy": open_raw, "gesture": gest})
    if not frames:
        frames = [{"t": 0.0, "open": 0.0, "wide": 0.5, "viseme": 0, "nod": 0.0, "blink": 0.0, "energy": 0.0}]
    return frames


class SpringState:
    """弹簧-阻尼二阶动力学：给各部位惯性/滞后/过冲（物理合理性）。"""

    def __init__(self):
        self._s: dict[str, list[float]] = {}

    def update(self, key: str, target: float, dt: float, k: float = 60.0, c: float = 9.0) -> float:
        v = self._s.setdefault(key, [0.0, 0.0])
        val, vel = v
        acc = k * (target - val) - c * vel
        vel += acc * dt
        val += vel * dt
        v[0], v[1] = val, vel
        return val


def _warp_frame(img: np.ndarray, env: dict, t: float, state: Optional[SpringState] = None,
                fast: bool = False, dt: float = 0.04) -> np.ndarray:
    import cv2
    th, tw = img.shape[:2]
    work = img
    sc = 1.0
    if fast and th > 320:
        sc = 0.5
        work = cv2.resize(img, (max(8, tw // 2), max(8, th // 2)), interpolation=cv2.INTER_AREA)
    wh, ww = work.shape[:2]
    yy, xx = np.mgrid[0:wh, 0:ww].astype(np.float32)
    nx = xx / max(1, ww); ny = yy / max(1, wh)
    dx = np.zeros((wh, ww), np.float32); dy = np.zeros((wh, ww), np.float32)
    st = state if state is not None else SpringState()
    energy = float(env.get("energy", env.get("open", 0.0)))
    # 弹簧驱动的目标（带惯性/过冲 → 物理合理）
    tail = st.update("tail", (32.0 * np.sin(t * 1.3) + 10.0 * energy) * (1.0 + float(env.get("tail_boost", 0.0))), dt)
    hair = st.update("hair", 14.0 * np.sin(t * 1.7) + 5.0 * energy, dt)
    skirt = st.update("skirt", 18.0 * np.sin(t * 1.1) + 6.0 * energy, dt)
    arm = st.update("arm", 10.0 * np.sin(t * 1.2) * (1.0 + float(env.get("arm_boost", 0.0))), dt)
    foot = st.update("foot", 4.0 * np.sin(t * 0.6), dt)
    headx = st.update("headx", 10.0 * np.sin(t * 0.6), dt)
    heady = st.update("heady", 5.0 * np.sin(t * 0.9) + 6.0 * env.get("nod", 0.0) + float(env.get("head_dy", 0.0)), dt)
    dx += float(env.get("sway", 0.0)) + 2.0 * np.sin(t * 0.7)   # 轻微整体重心移动（刚性）
    tail_w = np.clip((nx - 0.55) / 0.45, 0, 1) * np.clip((ny - 0.35) / 0.5, 0, 1)
    dx += tail_w * tail * np.sin(ny * 4.0 + 0.6)
    dy += tail_w * (tail * 0.35) * np.sin(nx * 3.0)
    hair_w = np.clip((0.30 - ny) / 0.30, 0, 1) * (np.clip((0.38 - nx) / 0.38, 0, 1) + np.clip((nx - 0.62) / 0.38, 0, 1))
    dx += hair_w * hair * np.sin(ny * 6.0 + 0.4)
    arm_w = np.exp(-((ny - 0.47) ** 2) / 0.02) * (np.clip((0.36 - nx) / 0.36, 0, 1) + np.clip((nx - 0.60) / 0.40, 0, 1))
    dx += arm_w * arm
    gest = env.get("gesture")
    if gest == "open":
        dx += arm_w * 10.0; dy += arm_w * -6.0
    elif gest == "point":
        dx += arm_w * 14.0; dy += arm_w * -10.0
    elif gest == "chop":
        dy += arm_w * 12.0
    skirt_w = np.clip((ny - 0.55) / 0.45, 0, 1)
    dx += skirt_w * skirt * np.sin(ny * 5.0 + 0.3)
    foot_w = np.clip((ny - 0.90) / 0.10, 0, 1)
    dx += foot_w * foot
    head_w = np.clip((0.26 - ny) / 0.26, 0, 1)
    # 头部刚性旋转+平移（不拉伸脸，避免橡皮感）；锚点对齐新全身立绘
    theta = 0.05 * np.sin(t * 0.5) + 0.02 * np.sin(t * 1.3 + 2.0)
    cx, cy = 0.385 * ww, 0.16 * wh
    rx = xx - cx; ry = yy - cy
    ct, stn = np.cos(theta), np.sin(theta)
    dx += head_w * (-ry * stn + rx * (ct - 1) + headx)
    dy += head_w * (rx * stn + ry * (ct - 1) + heady)
    torso_w = np.exp(-((ny - 0.34) ** 2) / 0.02) * np.exp(-((nx - 0.40) ** 2) / 0.08)
    # 呼吸：躯干刚性缩放+微起伏（不拉伸）
    br = np.sin(t * 1.6)
    dy += torso_w * ((yy - 0.34 * wh) * 0.012 * br - 5.0 * br)
    dx += torso_w * (2.0 * np.sin(t * 0.9))
    blink = float(env.get("blink", 0.0))
    if blink > 0.01:
        eye_c, eye_h = 0.152, 0.022
        band = np.clip(1 - np.abs(ny - eye_c) / eye_h, 0, 1) * np.exp(-((nx - 0.385) ** 2) / 0.010)
        dy += band * (eye_c * wh - yy) * min(1.0, blink) * 0.9
    opn = float(env.get("open", 0.0)); wide = float(env.get("wide", 0.5))
    if opn > 0.01:
        m_top, m_h = 0.182, 0.04
        band = np.clip(1 - np.abs(ny - (m_top + m_h / 2)) / (m_h / 2), 0, 1) * np.exp(-((nx - 0.385) ** 2) / 0.012)
        dy += band * (yy - m_top * wh) * min(1.0, opn) * 0.9
        dx += band * (xx - 0.385 * ww) * (wide - 0.5) * 0.6
    # 情绪 blendshape（眉/嘴角/眼，参考 Fay/CyberVerse 表情输出）
    expr = env.get("expr") or {}
    brow = float(expr.get("brow", 0.0)); smile = float(expr.get("smile", 0.0)); eye = float(expr.get("eye", 0.0))
    if abs(brow) > 0.01:
        bb = np.exp(-((ny - 0.128) ** 2) / 0.0015) * np.exp(-((nx - 0.385) ** 2) / 0.02)
        dy += bb * (-7.0 * brow)
    if abs(smile) > 0.01:
        cb = np.exp(-((ny - 0.192) ** 2) / 0.0012) * (np.exp(-((nx - 0.345) ** 2) / 0.0012) + np.exp(-((nx - 0.425) ** 2) / 0.0012))
        dy += cb * (-5.0 * smile)
    if abs(eye) > 0.01:
        eb = np.clip(1 - np.abs(ny - 0.145) / 0.02, 0, 1) * np.exp(-((nx - 0.385) ** 2) / 0.02)
        dy += eb * (-3.5 * eye)
    out = cv2.remap(work, xx + dx, yy + dy, interpolation=cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    if sc != 1.0:
        out = cv2.resize(out, (tw, th), interpolation=cv2.INTER_LINEAR)
    return out


def _prep(image_path: str, scale_h: int) -> np.ndarray:
    import cv2
    arr = cv2.imread(str(image_path), cv2.IMREAD_UNCHANGED)
    if arr is None:
        raise FileNotFoundError(str(image_path))
    if arr.ndim == 2:
        arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGRA)
    elif arr.shape[2] == 3:
        arr = cv2.cvtColor(arr, cv2.COLOR_BGR2BGRA)
    else:
        arr = cv2.cvtColor(arr, cv2.COLOR_BGRA2RGBA)
    H0, W0 = arr.shape[:2]
    scale = scale_h / float(H0)
    tw = max(8, int(W0 * scale))
    interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LANCZOS4
    return np.ascontiguousarray(cv2.resize(arr, (tw, scale_h), interpolation=interp))


def synthesize_talking_video(image_path: Union[str, list], audio_path: str, out_path: str,
                             fps: int = 25, green: bool = True, scale_h: int = 640,
                             fast: bool = False, emotion: str = "neutral") -> dict:
    """照片级立绘(单/多) + 音频 → 自研口型/动作说话视频（绿幕底便于抠像；多人同框相位错开）。"""
    import cv2
    paths = image_path if isinstance(image_path, (list, tuple)) else [image_path]
    bases = [_prep(p, scale_h) for p in paths]
    th = scale_h
    tw = sum(b.shape[1] for b in bases)
    env = audio_viseme_envelope(audio_path, fps=fps)
    bg = (0, 255, 0) if green else (30, 30, 34)
    vw = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (tw, th))
    states = [SpringState() for _ in bases]
    n = 0
    for e in env:
        canvas = np.full((th, tw, 3), bg, np.uint8)
        x0 = 0
        for k, b in enumerate(bases):
            ek = dict(e)
            ek["t"] = e["t"] + k * 0.35   # 多人相位错开
            ek["expr"] = EMOTION_PRESETS.get(emotion, EMOTION_PRESETS["neutral"])
            rgba = _warp_frame(b, ek, ek["t"], state=states[k], fast=fast, dt=1.0 / fps)
            a = rgba[..., 3:4].astype(np.float32) / 255.0
            rgb = (rgba[..., :3].astype(np.float32) * a + canvas[:, x0:x0 + b.shape[1]].astype(np.float32) * (1 - a)).astype(np.uint8)
            canvas[:, x0:x0 + b.shape[1]] = rgb
            x0 += b.shape[1]
        vw.write(cv2.cvtColor(canvas, cv2.COLOR_RGB2BGR))
        n += 1
    vw.release()
    return {"out": str(out_path), "frames": n, "fps": fps, "size": [tw, th],
            "duration": round(n / float(fps), 2), "green": green, "persons": len(bases),
            "backend": "self_research_viseme_warp_v2",
            "upgrades": ["formant_viseme", "spring_damper_physics", "ema_longvideo_stability",
                         "multi_person", "half_res_fast"]}


def _key_green(rgba: np.ndarray) -> np.ndarray:
    """绿幕抠像：纯绿背景→alpha0，保留形象 alpha（参考 metahuman_overview 抠像合成思路）。"""
    r = rgba[..., 0].astype(np.int16); g = rgba[..., 1].astype(np.int16); b = rgba[..., 2].astype(np.int16)
    green = (g > 120) & (g - r > 60) & (g - b > 60)
    out = rgba.copy()
    out[..., 3] = np.where(green, 0, out[..., 3])
    return out


def synthesize_report_video(image_path: str, audio_path: str, slides: Union[str, list], out_path: str,
                            fps: int = 25, scale_h: int = 360, canvas=(1280, 720)) -> dict:
    """照片+音频+课件 slides → 数字人学术汇报/课件口播视频（抠像后叠在每页 slide 上，参考 metahuman_overview 演示管线）。"""
    import cv2
    if isinstance(slides, (str, Path)):
        p = Path(slides)
        slide_paths = sorted([str(x) for x in p.glob("*.png")] + [str(x) for x in p.glob("*.jpg")]) if p.is_dir() else [str(p)]
    else:
        slide_paths = list(slides)
    if not slide_paths:
        raise ValueError("no slides")
    base = _prep(image_path, scale_h)
    env = audio_viseme_envelope(audio_path, fps=fps)
    n = len(env)
    per = max(1, n // len(slide_paths))
    cw, chh = canvas
    vw = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (cw, chh))
    st = SpringState()
    slide_cache = {}
    for i, e in enumerate(env):
        si = min(len(slide_paths) - 1, i // per)
        if si not in slide_cache:
            sim = cv2.imread(slide_paths[si], cv2.IMREAD_COLOR)
            if sim is None:
                raise FileNotFoundError(slide_paths[si])
            sim = cv2.resize(sim, (cw, chh), interpolation=cv2.INTER_AREA)
            slide_cache[si] = cv2.cvtColor(sim, cv2.COLOR_BGR2RGB)
        canvas_rgb = slide_cache[si].copy()
        rgba = _key_green(_warp_frame(base, e, e["t"], state=st, dt=1.0 / fps))
        ah, aw = rgba.shape[:2]
        x0, y0 = cw - aw - 20, chh - ah - 20
        a = rgba[..., 3:4].astype(np.float32) / 255.0
        region = canvas_rgb[y0:y0 + ah, x0:x0 + aw].astype(np.float32)
        canvas_rgb[y0:y0 + ah, x0:x0 + aw] = (rgba[..., :3].astype(np.float32) * a + region * (1 - a)).astype(np.uint8)
        vw.write(cv2.cvtColor(canvas_rgb, cv2.COLOR_RGB2BGR))
    vw.release()
    return {"out": str(out_path), "frames": n, "fps": fps, "slides": len(slide_paths),
            "duration": round(n / float(fps), 2), "canvas": [cw, chh],
            "backend": "self_research_report_composite"}


class RTPMonitor:
    """实时性能系数 RTP=生成耗时/播放时长（参考 CyberVerse）。<1 有余量；>1 自动降档(fast)。"""

    def __init__(self, fps: int = 25):
        self.fps = fps
        self.ema = 0.0
        self.last = 0.0

    def observe(self, elapsed: float, frames: int = 1) -> float:
        play = frames / float(self.fps)
        rtp = elapsed / max(1e-6, play)
        self.last = rtp
        self.ema = 0.7 * self.ema + 0.3 * rtp if self.ema else rtp
        return rtp

    def should_degrade(self) -> bool:
        return self.ema > 1.0


EMOTION_PRESETS = {
    "neutral": {"brow": 0.0, "smile": 0.0, "eye": 0.0},
    "happy": {"brow": 0.3, "smile": 1.0, "eye": 0.2},
    "sad": {"brow": -0.5, "smile": -0.6, "eye": -0.2},
    "angry": {"brow": -0.8, "smile": -0.3, "eye": 0.4},
    "surprise": {"brow": 0.9, "smile": 0.2, "eye": 0.9},
}


class DHController:
    """clean-room 自研数字人控制器（借鉴 Fay/CyberVerse 架构思路，独立实现，不抄代码）。

    能力：全双工打断(barge-in)、前台 Persona + 后台 SubAgent 异步、角色记忆持久化 + RAG、
    可替换 provider(大脑/声音/听觉/面孔)、自动播报、日程主动对话、voice-only 低耗模式、情绪表情。
    """

    def __init__(self, character: str = "longnv", memory_dir: Optional[str] = None):
        import threading
        self.character = character
        self.expression: dict = {}
        self.voice_only = False
        self.providers: dict = {}   # brain/tts/asr/face 可替换 callable
        self._queue: list = []
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._sub_threads: list = []
        self._memory_dir = Path(memory_dir) if memory_dir else Path.home() / ".amika_dh"
        self._memory_dir.mkdir(parents=True, exist_ok=True)
        self._rag: list = []
        self.history = self._load_history()

    # ---- 角色记忆持久化 ----
    def _hist_path(self) -> Path:
        return self._memory_dir / f"{self.character}_history.json"

    def _load_history(self) -> list:
        import json
        p = self._hist_path()
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return []
        return []

    def remember(self, role: str, text: str):
        import json
        self.history.append({"role": role, "text": text})
        self.history = self.history[-200:]
        self._hist_path().write_text(json.dumps(self.history, ensure_ascii=False), encoding="utf-8")

    # ---- RAG ----
    def index_docs(self, docs: list):
        self._rag = [str(d) for d in docs]

    def retrieve(self, query: str, k: int = 3) -> list:
        qs = set(query.lower().split())
        scored = []
        for d in self._rag:
            overlap = len(qs & set(d.lower().split()))
            scored.append((overlap, d))
        scored.sort(reverse=True)
        return [d for s, d in scored[:k] if s > 0]

    # ---- 情绪 ----
    def set_emotion(self, name: str):
        self.expression = dict(EMOTION_PRESETS.get(name, EMOTION_PRESETS["neutral"]))

    # ---- 一键换形象（DH_live） ----
    def set_avatar(self, path: str):
        self.avatar = str(path)

    def stats(self) -> dict:
        return {"character": self.character, "voice_only": self.voice_only,
                "emotion": self.expression, "avatar": getattr(self, "avatar", None),
                "history": len(self.history), "rag_docs": len(self._rag)}

    # ---- 面试场景（AI-Interview/Light-Interview 思路：提问/聆听/追问+逐题多维评分+错题本） ----
    def start_interview(self, questions: list, driver=None):
        self._iv = {"questions": list(questions), "idx": 0, "rounds": 0,
                    "answers": [], "state": "asking", "driver": driver}
        self._iv_ask(driver)
        return self._iv["state"]

    def _iv_ask(self, driver=None):
        iv = self._iv
        d = driver or iv.get("driver")
        iv["state"] = "asking"
        q = iv["questions"][iv["idx"]]
        self.speak(q, emotion="neutral", driver=d)
        iv["state"] = "listening"

    def _score(self, q: str, a: str) -> dict:
        ql = set(q.lower().split()); al = a.lower()
        rel = min(1.0, len(ql & set(al.split())) / max(1, len(ql)) * 2)
        comp = min(1.0, len(a) / 80.0)
        logic = min(1.0, sum(al.count(w) for w in ("因为", "所以", "首先", "其次", "最后", "因此")) / 3.0)
        star = min(1.0, sum(al.count(w) for w in ("情境", "任务", "行动", "结果", "背景", "目标")) / 4.0)
        filler = sum(al.count(w) for w in ("嗯", "呃", "然后就是", "那个"))
        prof = min(1.0, len(set(al.split())) / max(1, len(al.split())) * 1.5)
        total = round(100 * (0.2 * rel + 0.3 * comp + 0.2 * logic + 0.15 * prof + 0.15 * star) - 2 * filler, 1)
        return {"relevance": round(rel, 2), "completeness": round(comp, 2), "logic": round(logic, 2),
                "professionalism": round(prof, 2), "star": round(star, 2), "filler": filler, "total": max(0.0, total)}

    def answer(self, text: str, driver=None):
        iv = getattr(self, "_iv", None)
        if not iv:
            return None
        d = driver or iv.get("driver")
        q = iv["questions"][iv["idx"]]
        sc = self._score(q, text)
        iv["answers"].append({"q": q, "a": text, "score": sc, "round": iv["rounds"]})
        self.remember("user", text)
        if sc["total"] < 60 and iv["rounds"] < 2:
            iv["rounds"] += 1
            iv["state"] = "followup"
            self.speak("能再具体一点吗？比如举个实际例子。", emotion="neutral", driver=d)
            iv["state"] = "listening"
            return {"followup": True, "score": sc}
        iv["rounds"] = 0
        iv["idx"] += 1
        if iv["idx"] < len(iv["questions"]):
            self._iv_ask(d)
            return {"followup": False, "score": sc, "next": True}
        iv["state"] = "done"
        return {"followup": False, "score": sc, "next": False, "report": self.interview_report()}

    def interview_report(self) -> dict:
        iv = getattr(self, "_iv", None)
        if not iv:
            return {}
        per = iv["answers"]
        avg = round(sum(a["score"]["total"] for a in per) / max(1, len(per)), 1)
        weak = [a["q"] for a in per if a["score"]["total"] < 60]
        return {"per_question": per, "average": avg, "wrong_book": weak, "state": iv["state"]}

    # ---- 全双工打断 ----
    def interrupt(self):
        self._stop.set()
        with self._lock:
            self._queue.clear()
        try:
            print("\a", end="", flush=True)
        except Exception:
            pass
        self.expression = {}

    # ---- 前台 Persona 说话（驱动注入） ----
    def speak(self, text: str, emotion: str = "neutral", driver=None):
        self._stop.clear()
        if emotion == "neutral":
            emotion = _sentiment(text)
        self.set_emotion(emotion)
        self.remember("assistant", text)
        driver = driver or self.providers.get("tts")
        if driver:
            driver(text)
        self.expression = {}

    # ---- 后台 SubAgent 异步（不拖慢前台回合） ----
    def submit_subagent(self, fn, *args, on_done=None, **kwargs):
        import threading

        def run():
            try:
                res = fn(*args, **kwargs)
                if on_done:
                    on_done(res)
            except Exception as e:
                if on_done:
                    on_done({"error": str(e)})
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self._sub_threads.append(t)
        return t

    # ---- 自动播报（虚拟教师/主播） ----
    def broadcast(self, texts: list, driver=None, emotion: str = "neutral"):
        for t in texts:
            if self._stop.is_set():
                break
            self.speak(t, emotion=emotion, driver=driver)

    # ---- 日程主动对话 ----
    def start_proactive(self, interval: float, greetings: list, driver=None):
        import threading
        import time

        def loop():
            i = 0
            while not self._stop.is_set():
                time.sleep(interval)
                if self._stop.is_set():
                    break
                self.speak(greetings[i % len(greetings)], driver=driver)
                i += 1
        t = threading.Thread(target=loop, daemon=True)
        t.start()
        return t


def _sentiment(text: str) -> str:
    t = str(text)
    if any(w in t for w in ("开心", "高兴", "太好了", "喜欢", "哈哈", "棒")):
        return "happy"
    if any(w in t for w in ("难过", "伤心", "抱歉", "遗憾", "哭")):
        return "sad"
    if any(w in t for w in ("生气", "愤怒", "讨厌", "烦")):
        return "angry"
    if any(w in t for w in ("惊讶", "哇", "居然", "没想到", "！")):
        return "surprise"
    return "neutral"


# 全部数字人能力默认只绑定小龙女（形象/角色）
CURRENT = DHController(character="longnv")
CURRENT.set_avatar(str(Path(__file__).resolve().parent / "assets" / "pet" / "longnv_real.png"))


def stream_talking_frames(image_path: str, audio_path: str, fps: int = 25, scale_h: int = 640,
                          emotion: str = "neutral", fast: bool = False):
    """DH_live 式流式逐帧生成器：低延迟实时供帧（桌宠/推流可直接消费），不整段缓存。"""
    base = _prep(image_path, scale_h)
    st = SpringState()
    expr = EMOTION_PRESETS.get(emotion, EMOTION_PRESETS["neutral"])
    for e in audio_viseme_envelope(audio_path, fps=fps):
        ek = dict(e); ek["expr"] = expr
        yield _warp_frame(base, ek, e["t"], state=st, fast=fast, dt=1.0 / fps)


def capabilities() -> dict:
    return {
        "id": "digitalhuman_toolbox",
        "name": "自研数字人·口型/动作合成 v2",
        "reference": "AIGCPanel+LongCat1.5+metahuman_overview+Fay+CyberVerse+DH_live+EchoMimicV2+AI-Interview 方法论，clean-room 自研",
        "functions": ["audio_viseme_envelope", "synthesize_talking_video", "synthesize_report_video",
                      "stream_talking_frames", "SpringState", "RTPMonitor", "DHController"],
        "controller": ["barge_in_interrupt", "persona_foreground_subagent_background", "character_memory_persist",
                       "rag_retrieve", "swappable_providers", "auto_broadcast", "proactive_schedule",
                       "voice_only", "emotion_blendshapes", "audio_driven_gesture", "interview_scoring"],
        "emotions": list(EMOTION_PRESETS),
        "backend": "self_research_viseme_warp_v2 (NumPy/cv2/wave, 零外部模型)",
        "visemes": VISEME_NAMES,
    }