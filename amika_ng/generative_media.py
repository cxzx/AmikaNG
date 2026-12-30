"""自研生成式媒体原型：程序化视频生成 + 2.5D 数字人口播视频。

诚实边界（2026-12-31）：
- 本模块能真实输出可播放 MP4，但视频分支是**程序化场景动画原型**，不是在大规模
  视频语料上训练出的神经视频生成模型；数字人分支是**立绘/帧序列 + 音频能量驱动
  的 2.5D 原型**，不是照片级神经数字人。接口返回 grade 字段，禁止把它们写成
  “真人级/神经大模型已达标”。
- 依赖：cv2、numpy、标准库 wave/subprocess/ffmpeg（仅做封装/混音）。
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import time
import wave
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

_ASSETS = Path(__file__).resolve().parent / "assets" / "pet"
DEFAULT_AVATAR = _ASSETS / "longnv_real.png"
FRAME_DIR = _ASSETS / "longnv_video"
DEFAULT_AUDIO = Path(__file__).resolve().parents[1] / "samples" / "demo_zh.wav"


def _ensure_parent(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _write_mp4(frames: list[np.ndarray], out_mp4: str | Path, fps: float) -> str:
    """把 RGB 帧写为 mp4v MP4（cv2 自带编码器）。"""
    if not frames:
        raise ValueError("没有可写入的视频帧")
    p = _ensure_parent(out_mp4)
    h, w = frames[0].shape[:2]
    writer = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), float(fps), (w, h))
    if not writer.isOpened():
        raise RuntimeError("cv2 VideoWriter 无法打开输出视频")
    try:
        for fr in frames:
            if fr.shape[:2] != (h, w):
                fr = cv2.resize(fr, (w, h))
            writer.write(cv2.cvtColor(fr, cv2.COLOR_RGB2BGR))
    finally:
        writer.release()
    if not p.is_file() or p.stat().st_size <= 0:
        raise RuntimeError("视频写入失败")
    return str(p)


def _wav_duration(path: str | Path) -> float:
    with wave.open(str(path), "rb") as w:
        return float(w.getnframes()) / max(1, w.getframerate())


def _wav_envelope(path: str | Path, n: int) -> np.ndarray:
    """读取 WAV 并返回 n 个时间点的归一化能量包络（0~1），用于口型/头部驱动。"""
    with wave.open(str(path), "rb") as w:
        sr, ch, nf = w.getframerate(), w.getnchannels(), w.getnframes()
        raw = w.readframes(nf)
        sw = w.getsampwidth()
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif sw == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    if data.size == 0:
        return np.zeros(n, dtype=np.float32)
    bounds = np.linspace(0, data.size, n + 1).astype(int)
    env = np.zeros(n, dtype=np.float32)
    for i in range(n):
        seg = data[bounds[i]:max(bounds[i] + 1, bounds[i + 1])]
        env[i] = float(np.sqrt(np.mean(seg * seg))) if seg.size else 0.0
    peak = float(env.max())
    return env / peak if peak > 1e-6 else env


def _scene_frame(prompt: str, t: float, size: tuple[int, int]) -> np.ndarray:
    """程序化场景帧：根据提示词关键词选择色调与动态元素。"""
    w, h = size
    p = str(prompt or "")
    # 关键词 → 天空/地面/强调色
    if any(k in p for k in ("夜", "星空", "月亮", "night")):
        top, bottom, accent = (8, 12, 38), (24, 42, 80), (210, 225, 255)
    elif any(k in p for k in ("森林", "树", "草", "forest")):
        top, bottom, accent = (30, 95, 70), (12, 38, 28), (150, 230, 140)
    elif any(k in p for k in ("沙漠", "沙", "金色", "desert")):
        top, bottom, accent = (220, 160, 70), (110, 60, 25), (255, 230, 160)
    elif any(k in p for k in ("雪", "冬", "snow")):
        top, bottom, accent = (200, 220, 235), (105, 125, 145), (255, 255, 255)
    elif any(k in p for k in ("海", "浪", "龙", "云", "sea", "ocean")):
        top, bottom, accent = (20, 70, 130), (5, 24, 58), (120, 220, 255)
    else:
        top, bottom, accent = (25, 35, 70), (60, 45, 90), (255, 190, 120)

    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    grad = (np.array(top, np.float32) * (1 - yy) + np.array(bottom, np.float32) * yy)
    img = np.repeat(grad, w, axis=1).astype(np.uint8).copy()
    # 地平线波光/地面
    horizon = int(h * 0.62)
    if any(k in p for k in ("海", "浪", "sea", "ocean")):
        for y in range(horizon, h):
            wave = 0.5 + 0.5 * math.sin((y - horizon) * 0.11 + t * 3.0)
            col = np.array([10, 45, 85], np.float32) * (0.7 + 0.5 * wave)
            img[y, :, :] = np.clip(col, 0, 255).astype(np.uint8)
        # 月亮/太阳倒影
        cx = int(w * 0.72)
        cy = int(h * 0.28)
        cv2.circle(img, (cx, cy), max(6, w // 28), accent, -1)
    else:
        img[horizon:, :, :] = (img[horizon:, :, :].astype(np.float32) * 0.65).astype(np.uint8)
        # 太阳
        cv2.circle(img, (int(w * 0.72), int(h * 0.26)), max(6, w // 26), accent, -1)
    # 漂浮粒子/云/星
    for i in range(14):
        phase = t * (0.4 + (i % 5) * 0.13) + i * 1.7
        px = int((0.5 + 0.45 * math.sin(phase)) * (w - 1))
        py = int((0.12 + 0.55 * ((i * 37) % 100) / 100.0) * h * 0.65
                 + 6 * math.sin(t * 2 + i))
        r = 2 + (i % 3)
        cv2.circle(img, (px, py), r, accent, -1, lineType=cv2.LINE_AA)
    # 龙形/主体剪影：沿正弦轨迹运动的抽象弧形
    cx = int(w * (0.5 + 0.22 * math.sin(t * 1.3)))
    cy = int(h * (0.42 + 0.08 * math.cos(t * 1.7)))
    pts = []
    for k in range(24):
        a = k * 0.35 + t * 2.0
        rx = (k / 24.0) * w * 0.26
        pts.append([int(cx + rx * math.cos(a * 0.4)), int(cy + 20 * math.sin(a) + k * 0.7)])
    cv2.polylines(img, [np.array(pts, np.int32)], False, accent, 2, lineType=cv2.LINE_AA)
    # 标题与 AI 生成标注
    label = p[:18] if p else "Amika 生成样例"
    cv2.putText(img, label, (10, h - 28), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(img, "AI GENERATED / procedural prototype", (10, 18), cv2.FONT_HERSHEY_SIMPLEX,
                0.32, (230, 235, 245), 1, cv2.LINE_AA)
    return img


def generate_video(prompt: str, out_mp4: str | Path, *, duration: float = 3.0,
                   fps: int = 12, size: tuple[int, int] = (320, 240)) -> dict:
    """文生视频原型：生成可播放 MP4（程序化场景动画，非神经视频模型）。"""
    dur = max(0.4, min(float(duration), 30.0))
    fps = max(4, min(int(fps), 30))
    n = max(2, int(round(dur * fps)))
    frames = [_scene_frame(prompt, i / fps, size) for i in range(n)]
    path = _write_mp4(frames, out_mp4, fps)
    return {"ok": True, "capability": "video_generation", "modality": "video", "task": "text-to-video",
            "engine": "amika-procedural-video", "grade": "procedural_prototype",
            "path": str(Path(path).resolve()), "prompt": str(prompt), "duration_s": dur,
            "fps": fps, "frames": n, "size": list(size), "audio": False,
            "note": "可播放视频原型；未在大规模视频语料上训练，不是神经视频生成大模型"}


def _load_avatar_frames(image_path: str | Path, size: tuple[int, int]) -> list[np.ndarray]:
    """优先使用龙女帧序列；没有则把单张立绘缩放为单帧。返回 RGBA（float 0~1）。"""
    w, h = int(size[0]), int(size[1])
    frames: list[np.ndarray] = []
    if FRAME_DIR.is_dir():
        for p in sorted(FRAME_DIR.glob("f*.png")):
            im = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
            if im is not None and im.shape[2] == 4:
                frames.append(cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA))
    if not frames:
        im = cv2.imread(str(image_path), cv2.IMREAD_UNCHANGED)
        if im is None:
            raise FileNotFoundError(f"找不到角色图：{image_path}")
        if im.shape[2] == 3:
            im = cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
        frames.append(cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA))
    return frames


def _compose_avatar(bg: np.ndarray, rgba: np.ndarray, env: float, sway: float) -> np.ndarray:
    """把 RGBA 角色按呼吸/口型能量做轻微位移与局部挤压，合成到背景。"""
    h, w = bg.shape[:2]
    a = rgba[..., 3:4].astype(np.float32) / 255.0
    rgb = rgba[..., :3].astype(np.float32)
    # 局部口型挤压：面部下半区随声音能量轻微纵向拉伸（仅原型级，不是神经口型）
    if env > 0.01:
        cx, cy = int(w * 0.455), int(h * 0.168)
        mw, mh = max(8, int(w * 0.055)), max(4, int(h * 0.022))
        x0, x1 = max(0, cx - mw), min(w, cx + mw)
        y0, y1 = max(0, cy - mh), min(h, cy + mh)
        if x1 - x0 > 4 and y1 - y0 > 4:
            patch = rgba[y0:y1, x0:x1].copy()
            scale = 1.0 + 0.22 * min(1.0, env)
            nh = max(1, int((y1 - y0) * scale))
            patch = cv2.resize(patch, (x1 - x0, nh))
            rgba = rgba.copy()
            y1n = min(h, y0 + nh)
            rgba[y0:y1n, x0:x1] = patch[:y1n - y0]
    # 整体呼吸/摇摆
    dx = int(round(sway * w * 0.018))
    dy = int(round(math.sin(sway * 2.2) * h * 0.006))
    M = np.float32([[1, 0, dx], [0, 1, dy]])
    rgb = cv2.warpAffine(rgb, M, (w, h), borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0))
    a = cv2.warpAffine(a[..., 0], M, (w, h), borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)[..., None]
    out = rgb * a + bg.astype(np.float32) * (1.0 - a)
    return np.clip(out, 0, 255).astype(np.uint8)


def generate_digital_human(text: str, out_mp4: str | Path, *, audio_path: Optional[str | Path] = None,
                           image_path: Optional[str | Path] = None, fps: int = 15,
                           size: tuple[int, int] = (320, 426)) -> dict:
    """2.5D 数字人口播视频原型：立绘/帧序列 + 语音能量驱动口型摆动 + 音轨混流。"""
    audio = Path(audio_path) if audio_path else DEFAULT_AUDIO
    if not audio.is_file():
        raise FileNotFoundError(f"找不到音频：{audio}")
    img = Path(image_path) if image_path else DEFAULT_AVATAR
    frames_rgba = _load_avatar_frames(img, size)
    dur = max(0.4, _wav_duration(audio))
    fps = max(4, min(int(fps), 30))
    n = max(2, int(round(dur * fps)))
    env = _wav_envelope(audio, n)
    w, h = size
    # 背景渐变
    yy = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    bg = np.repeat((np.array([18, 24, 38], np.float32) * (1 - yy) + np.array([46, 38, 66], np.float32) * yy),
                   w, axis=1).astype(np.uint8)
    out_frames: list[np.ndarray] = []
    for i in range(n):
        rgba = frames_rgba[i % len(frames_rgba)]
        fr = _compose_avatar(bg, rgba, float(env[i]), sway=i / max(1, fps) * 1.4)
        txt = str(text or "你好，我是东方青龙。")[:18]
        cv2.putText(fr, txt, (10, h - 26), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (245, 245, 250), 1, cv2.LINE_AA)
        cv2.putText(fr, "AI GENERATED / 2.5D prototype", (10, 18), cv2.FONT_HERSHEY_SIMPLEX,
                    0.32, (225, 230, 240), 1, cv2.LINE_AA)
        out_frames.append(fr)
    silent = Path(str(_ensure_parent(out_mp4)))
    tmp_silent = silent.with_name(silent.stem + ".video_only.mp4")
    _write_mp4(out_frames, tmp_silent, fps)
    # 混入音频（aac），失败则抛错，避免交付无声假成片
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp_silent), "-i", str(audio),
           "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-shortest", str(silent)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    try:
        tmp_silent.unlink()
    except Exception:
        pass
    if proc.returncode != 0 or not silent.is_file() or silent.stat().st_size <= 0:
        raise RuntimeError("ffmpeg 混音失败：" + (proc.stderr or proc.stdout)[:300])
    return {"ok": True, "capability": "digital_human_generation", "modality": "digital_human", "task": "text+audio-to-talking-video",
            "engine": "amika-2.5d-talking-avatar", "grade": "2.5d_prototype",
            "path": str(silent.resolve()), "image": str(img), "audio": str(audio),
            "text": str(text), "duration_s": dur, "fps": fps, "frames": n, "size": list(size),
            "lip_sync_proxy": float(env.mean()), "audio_track": True,
            "note": "立绘/帧序列+音频能量驱动的 2.5D 原型，不是神经数字人大模型"}


def status() -> dict:
    from .selfmodel import multimodal_modalities as mm
    return {"ok": True,
            "multimodal_registry": mm.status(),
            "video_generation": {"grade": "procedural_prototype", "modality": "video",
                                 "implemented": "程序化场景动画可输出 MP4；未训练神经视频模型"},
            "digital_human_generation": {"grade": "2.5d_prototype", "modality": "digital_human",
                                         "implemented": "帧序列/立绘 + 音频能量口型 + MP4 混音",
                                         "avatar_frames": len(list(FRAME_DIR.glob("f*.png"))) if FRAME_DIR.is_dir() else 0},
            "honesty": "接口 grade 标记原型，不宣称真人级/神经大模型已达标"}


def main() -> int:
    ap = argparse.ArgumentParser(description="Amika 生成式媒体原型（视频/数字人）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    gv = sub.add_parser("video")
    gv.add_argument("--prompt", required=True)
    gv.add_argument("--out", required=True)
    gv.add_argument("--duration", type=float, default=3.0)
    gv.add_argument("--fps", type=int, default=12)
    ga = sub.add_parser("avatar")
    ga.add_argument("--text", required=True)
    ga.add_argument("--audio", default=None)
    ga.add_argument("--image", default=None)
    ga.add_argument("--out", required=True)
    ga.add_argument("--fps", type=int, default=15)
    a = ap.parse_args()
    if a.cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=1))
    elif a.cmd == "video":
        print(json.dumps(generate_video(a.prompt, a.out, duration=a.duration, fps=a.fps),
                         ensure_ascii=False, indent=1))
    else:
        print(json.dumps(generate_digital_human(a.text, a.out, audio_path=a.audio,
                                                image_path=a.image, fps=a.fps), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
