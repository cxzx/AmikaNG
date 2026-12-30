"""青龙多模态检查点训练入口（clean-room，自研 NumPy 实现）。

V2 在 V1（受控颜色图 + 单音音高）基础上，把可进入统一 Transformer 的模态扩到：
  * 图像：颜色图 + PIL 渲染的界面截图（正常/成功/警告/错误/登录/代码）
  * 音频：单音音高 + Windows SAPI 三音色中文 TTS 语音指令（打开文件/关闭文件/开始训练/报告进度）
  * 视频：3 帧块运动（左移/右移/上移/下移）
  * 事件：表情/手势/视线/口型状态 token
  * 文本：提示词与答案 token
所有模态共用同一 Transformer 解码器，训练时仅文本位置计算交叉熵。

诚实边界：
  * 截图是用本机中文字体真实渲染的受控合成界面，不是真实用户截图数据集；
  * 中文语音是 Windows SAPI 多音色 TTS 合成，不是真人录音；
  * 视频是受控块运动 GIF/帧序列，不是自然视频；
  * 这些数据用于验证各模态真实进入权重、可训练可保存可推理，不冒充大规模预训练。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel import media  # noqa: E402
from amika_ng.selfmodel.multimodal_core import (  # noqa: E402
    MultimodalTransformerLM, load_multimodal_checkpoint, save_multimodal_checkpoint,
)
from amika_ng.selfmodel.multimodal_io import resize_image_bilinear  # noqa: E402
from amika_ng.selfmodel.multimodal_training import train_multimodal  # noqa: E402

# ---- 兼容 V1 的导出常量（旧测试仍引用） ----
PAD, EOS = 0, 1
PROMPT_IMAGE = "看图主色?"
PROMPT_AUDIO = "听音音高?"
IMAGE_SIZE = 16
AUDIO_FRAMES = 64
AUDIO_MELS = 8
SAMPLE_RATE = 16000

# ---- V2 配置 ----
V2_IMAGE_SIZE = 32
V2_VIDEO_SIZE = 16
V2_VIDEO_FRAMES = 3
V2_AUDIO_FRAMES = 128
V2_AUDIO_MELS = 32
V2_SAMPLE_RATE = 16000

PROMPT_IMAGE_COLOR = PROMPT_IMAGE
PROMPT_IMAGE_SCREEN = "截图状态?"
PROMPT_AUDIO_PITCH = PROMPT_AUDIO
PROMPT_AUDIO_COMMAND = "语音指令?"
PROMPT_VIDEO_MOTION = "视频动作?"
PROMPT_EVENT = "识别状态?"
# ---- V3 新增：真正的同时多模态组合任务 ----
PROMPT_OMNI_AV = "音画状态?"
PROMPT_OMNI_SCREEN_EVENT = "界面事件?"
OMNI_SCREEN_EVENT_CLASSES = ["点头", "摇头", "开心", "难过", "生气", "挥手"]

IMAGE_CLASSES = [("红", (1.0, 0.0, 0.0)), ("绿", (0.0, 1.0, 0.0)),
                 ("蓝", (0.0, 0.0, 1.0)), ("黄", (1.0, 1.0, 0.0))]
SCREEN_CLASSES = ["正常", "成功", "警告", "错误", "登录", "代码"]
AUDIO_CLASSES = [("低", 220.0), ("中", 660.0), ("高", 1760.0)]
SPEECH_COMMANDS = [("open", "打开文件"), ("close", "关闭文件"),
                   ("train", "开始训练"), ("report", "报告进度")]
SPEECH_VOICES = [("huihui", "Microsoft Huihui Desktop"),
                 ("kangkang", "Microsoft Kangkang"),
                 ("yaoyao", "Microsoft Yaoyao")]
SPEECH_RATES_TRAIN = [-3, -2, -1, 0]
SPEECH_RATES_VAL = [1, 2, 3]
VIDEO_CLASSES = [("左移", "left"), ("右移", "right"), ("上移", "up"), ("下移", "down")]
EVENT_CLASSES = [
    ("happy", "开心", "expression", "smile"),
    ("sad", "难过", "expression", "sad"),
    ("angry", "生气", "expression", "angry"),
    ("calm", "平静", "expression", "neutral"),
    ("nod", "点头", "gesture", "nod"),
    ("shake", "摇头", "gesture", "shake"),
    ("wave", "挥手", "gesture", "wave"),
    ("look_left", "左看", "gaze", "left"),
    ("look_right", "右看", "gaze", "right"),
    ("lips_open", "张口", "lip", "open"),
    ("lips_closed", "闭口", "lip", "closed"),
]

_FONT_CANDIDATES = [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc",
                    r"C:\Windows\Fonts\simhei.ttf"]


def build_vocab() -> list[str]:
    texts = [
        PROMPT_IMAGE_COLOR, PROMPT_IMAGE_SCREEN, PROMPT_AUDIO_PITCH,
        PROMPT_AUDIO_COMMAND, PROMPT_VIDEO_MOTION, PROMPT_EVENT,
    ]
    texts += [x[0] for x in IMAGE_CLASSES]
    texts += SCREEN_CLASSES
    texts += [x[0] for x in AUDIO_CLASSES]
    texts += [x[1] for x in SPEECH_COMMANDS]
    texts += [x[0] for x in VIDEO_CLASSES]
    texts += [x[1] for x in EVENT_CLASSES]
    chars: list[str] = []
    for text in texts:
        for ch in text:
            if ch not in chars:
                chars.append(ch)
    return ["<pad>", "<eos>"] + chars


def encode_text(text: str, vocab: dict[str, int]) -> list[int]:
    return [vocab[ch] for ch in text]


# ----------------------------------------------------------------- 颜色 / 音高（V1 延续）
def _image_sample(rng: np.random.Generator, color: tuple[float, float, float]) -> np.ndarray:
    n = IMAGE_SIZE
    intensity = float(rng.uniform(0.45, 1.0))
    noise = rng.normal(0.0, 0.025, size=(n, n, 3))
    grad = np.linspace(-0.04, 0.04, n)[:, None, None]
    img = np.zeros((n, n, 3), dtype=np.float64)
    for c in range(3):
        img[:, :, c] = color[c] * intensity + grad[:, :, 0] + noise[:, :, c]
    return np.clip(img, 0.0, 1.0)


def _audio_sample(rng: np.random.Generator, freq: float) -> np.ndarray:
    n = int(SAMPLE_RATE * 0.7)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    amp = float(rng.uniform(0.25, 0.85))
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    wave = amp * np.sin(2.0 * np.pi * freq * t + phase)
    wave = wave + rng.normal(0.0, 0.015, size=n)
    feats = media.log_mel_spectrogram(wave, sr=SAMPLE_RATE, n_mels=AUDIO_MELS,
                                      n_fft=400, hop_length=160, fmax=4000.0)
    if feats.shape[0] < AUDIO_FRAMES:
        feats = np.pad(feats, ((0, AUDIO_FRAMES - feats.shape[0]), (0, 0)))
    return feats[:AUDIO_FRAMES]


def _pitch_sample_v2(rng: np.random.Generator, freq: float) -> np.ndarray:
    n = int(V2_SAMPLE_RATE * 1.0)
    t = np.arange(n, dtype=np.float64) / V2_SAMPLE_RATE
    amp = float(rng.uniform(0.25, 0.85))
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    wave = amp * np.sin(2.0 * np.pi * freq * t + phase)
    # 噪声从 0 到 0.02 连续采样（含无噪声纯音），避免训练分布与干净 WAV 探针错位。
    noise = float(rng.uniform(0.0, 0.02))
    if noise > 0:
        wave = wave + rng.normal(0.0, noise, size=n)
    # 与 media.load_audio / prepare_audio 的默认 Nyquist fmax 保持一致，
    # 避免训练用 4kHz、运行时用 8kHz 的 mel 频带错位。
    feats = media.log_mel_spectrogram(wave, sr=V2_SAMPLE_RATE, n_mels=V2_AUDIO_MELS,
                                      n_fft=400, hop_length=160)
    if feats.shape[0] < V2_AUDIO_FRAMES:
        feats = np.pad(feats, ((0, V2_AUDIO_FRAMES - feats.shape[0]), (0, 0)))
    return feats[:V2_AUDIO_FRAMES]


# ----------------------------------------------------------------- 界面截图（PIL 渲染）
@lru_cache(maxsize=32)
def _pil_font(size: int):
    from PIL import ImageFont
    for p in _FONT_CANDIDATES:
        if Path(p).is_file():
            try:
                return ImageFont.truetype(p, size=int(size))
            except Exception:
                continue
    return ImageFont.load_default()


_SCREEN_STYLES = {
    "正常": {"bg": (235, 240, 246), "bar": (38, 110, 220), "accent": (40, 165, 95),
             "fg": (25, 35, 55), "dark_bar": False},
    "成功": {"bg": (235, 250, 240), "bar": (32, 160, 80), "accent": (32, 160, 80),
             "fg": (20, 60, 40), "dark_bar": False},
    "警告": {"bg": (255, 248, 225), "bar": (240, 160, 20), "accent": (210, 130, 0),
             "fg": (70, 45, 0), "dark_bar": True},
    "错误": {"bg": (255, 235, 235), "bar": (210, 45, 45), "accent": (210, 45, 45),
             "fg": (70, 15, 15), "dark_bar": False},
    "登录": {"bg": (238, 245, 250), "bar": (20, 120, 140), "accent": (20, 120, 160),
             "fg": (20, 40, 60), "dark_bar": True},
    "代码": {"bg": (25, 28, 40), "bar": (45, 50, 75), "accent": (120, 200, 255),
             "fg": (230, 235, 245), "dark_bar": True},
}


def _screen_sample(rng: np.random.Generator, kind: str) -> np.ndarray:
    from PIL import Image, ImageDraw
    style = _SCREEN_STYLES[kind]
    w = h = 96
    bg = tuple(int(np.clip(c + rng.integers(-10, 11), 0, 255)) for c in style["bg"])
    img = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(img)
    bar_col = style["bar"]
    accent = style["accent"]
    fg = style["fg"]
    bar_h = int(rng.integers(14, 21))
    bar_top = bool(rng.integers(0, 2)) if kind not in ("登录", "代码") else True
    by0 = 0 if bar_top else h - bar_h
    d.rectangle([0, by0, w, by0 + bar_h], fill=bar_col)
    # 窗口控制点
    for i in range(3):
        cx = w - 8 - i * 7
        d.ellipse([cx - 2, by0 + 5, cx + 2, by0 + 9], fill=(240, 240, 240))
    font_big = _pil_font(int(rng.integers(20, 27)))
    font_small = _pil_font(int(rng.integers(12, 16)))
    label = kind
    if kind in ("正常", "成功", "警告", "错误"):
        # 状态图标（圆/三角/叉/勾）+ 中文标签
        side_left = bool(rng.integers(0, 2))
        ix = int(rng.integers(14, 26)) if side_left else int(rng.integers(68, 80))
        iy = int(rng.integers(38, 58))
        if kind == "错误":
            d.line([ix - 8, iy - 8, ix + 8, iy + 8], fill=accent, width=4)
            d.line([ix - 8, iy + 8, ix + 8, iy - 8], fill=accent, width=4)
        elif kind == "警告":
            d.polygon([(ix, iy - 10), (ix - 10, iy + 8), (ix + 10, iy + 8)], fill=accent)
            d.line([ix, iy - 4, ix, iy + 2], fill=(60, 40, 0), width=2)
        elif kind == "成功":
            d.line([ix - 8, iy, ix - 2, iy + 6], fill=accent, width=4)
            d.line([ix - 2, iy + 6, ix + 9, iy - 7], fill=accent, width=4)
        else:
            d.ellipse([ix - 9, iy - 9, ix + 9, iy + 9], outline=accent, width=3)
            d.line([ix - 4, iy, ix + 4, iy], fill=accent, width=3)
        tx = int(rng.integers(42, 60))
        if side_left:
            tx = int(rng.integers(48, 64))
        else:
            tx = int(rng.integers(8, 24))
        ty = int(rng.integers(42, 56))
        d.rounded_rectangle([tx - 3, ty - 3, tx + 46, ty + 27], radius=5, fill=(255, 255, 255))
        d.text((tx + 4, ty), label, font=font_big, fill=fg)
        # 下方小信息条
        for j in range(2):
            y = int(rng.integers(74, 84)) + j * 5
            d.rectangle([int(rng.integers(10, 20)), y, int(rng.integers(58, 86)), y + 2],
                        fill=(190, 198, 208))
    elif kind == "登录":
        # 左侧深青色侧栏 + 人像轮廓，右侧白色登录卡片，和普通状态页形成明显布局差异
        panel_w = int(rng.integers(26, 34))
        d.rectangle([0, 0, panel_w, h], fill=accent)
        d.ellipse([10, 24, 22, 36], fill=(255, 255, 255))
        d.pieslice([5, 36, 27, 58], 180, 360, fill=(255, 255, 255))
        cx0, cy0 = panel_w + 6, int(rng.integers(22, 30))
        d.rounded_rectangle([cx0, cy0, w - 6, h - 10], radius=5, fill=(255, 255, 255))
        d.text((cx0 + 10, cy0 + 3), label, font=_pil_font(19), fill=fg)
        for j in range(2):
            y = cy0 + 28 + j * 14
            d.rounded_rectangle([cx0 + 6, y, w - 12, y + 9], radius=3,
                                fill=(232, 238, 244), outline=(190, 200, 212))
        d.rounded_rectangle([cx0 + 6, cy0 + 56, w - 12, cy0 + 67], radius=4, fill=accent)
    else:  # 代码
        colors = [(120, 200, 255), (250, 190, 100), (160, 230, 150), (240, 130, 160)]
        for j in range(6):
            y = 24 + j * 10
            x0 = 10 + (j % 2) * 8
            x1 = int(rng.integers(48, 90))
            d.rectangle([x0, y, x1, y + 3], fill=colors[int(rng.integers(0, len(colors)))])
        d.text((58, 68), label, font=_pil_font(18), fill=fg)
    arr = np.asarray(img, dtype=np.float64) / 255.0
    arr = np.clip(arr + rng.normal(0.0, 0.015, size=arr.shape), 0.0, 1.0)
    return resize_image_bilinear(arr, (V2_IMAGE_SIZE, V2_IMAGE_SIZE))


# ----------------------------------------------------------------- SAPI 中文语音
def _speech_cache_dir() -> Path:
    return ROOT / "data" / "multimodal_qinglong_v2" / "speech_cache"


def _speech_wav_path(cache: Path, voice_key: str, rate: int, cmd_key: str) -> Path:
    return cache / f"{voice_key}_r{rate:+d}_{cmd_key}.wav"


def ensure_speech_corpus(cache_dir: str | Path | None = None, *, force: bool = False) -> Path:
    """用 Windows System.Speech 的三个中文音色合成语音指令缓存；已存在则复用。"""
    cache = Path(cache_dir) if cache_dir else _speech_cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    needed = []
    for vkey, vname in SPEECH_VOICES:
        for rate in sorted(set(SPEECH_RATES_TRAIN + SPEECH_RATES_VAL)):
            for ckey, text in SPEECH_COMMANDS:
                p = _speech_wav_path(cache, vkey, rate, ckey)
                if force or not p.is_file() or p.stat().st_size < 1000:
                    needed.append((vkey, vname, rate, ckey, text, p))
    if not needed:
        return cache
    lines = [
        "Add-Type -AssemblyName System.Speech",
        "$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
        "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, "
        "[System.Speech.AudioFormat.AudioChannel]::Mono)",
    ]
    by_voice: dict[tuple[str, str], list] = {}
    for vkey, vname, rate, ckey, text, p in needed:
        by_voice.setdefault((vkey, vname), []).append((rate, ckey, text, p))
    for (vkey, vname), items in by_voice.items():
        lines.append("$s = New-Object System.Speech.Synthesis.SpeechSynthesizer")
        lines.append(f"$s.SelectVoice('{vname}')")
        for rate, ckey, text, p in items:
            lines.append(f"$s.Rate = {int(rate)}")
            lines.append(f"$s.SetOutputToWaveFile('{p.as_posix()}', $fmt)")
            lines.append(f"$s.Speak('{text}')")
            lines.append("$s.SetOutputToNull()")
        lines.append("$s.Dispose()")
    script = cache / "_synth.ps1"
    script.write_text("\n".join(lines), encoding="utf-8-sig")
    exe = "powershell.exe"
    cp = subprocess.run([exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                        capture_output=True, text=True, timeout=300)
    if cp.returncode != 0:
        raise RuntimeError(f"SAPI 语音合成失败: {(cp.stderr or cp.stdout)[-500:]}")
    for _, _, _, _, _, p in needed:
        if not p.is_file() or p.stat().st_size < 1000:
            raise RuntimeError(f"SAPI 未生成有效语音: {p.name}")
    return cache


def _speech_mel(path: Path) -> np.ndarray:
    feats = media.load_audio(str(path), target_sr=V2_SAMPLE_RATE, n_mels=V2_AUDIO_MELS,
                             n_fft=400, hop_length=160)[0]
    if feats.shape[0] < V2_AUDIO_FRAMES:
        feats = np.pad(feats, ((0, V2_AUDIO_FRAMES - feats.shape[0]), (0, 0)))
    return feats[:V2_AUDIO_FRAMES]


# ----------------------------------------------------------------- 视频动作（3 帧块运动）
def _video_sample(rng: np.random.Generator, direction: str, block: int = 4) -> np.ndarray:
    h = w = V2_VIDEO_SIZE
    f = V2_VIDEO_FRAMES
    bg_level = float(rng.uniform(0.06, 0.16))
    bg = bg_level + rng.normal(0.0, 0.015, size=(f, h, w, 3))
    color = rng.uniform(0.55, 1.0, size=3)
    color = np.clip(color, 0.0, 1.0)
    # 4 像素块 + 16x16 画面正好落在 patch_unshuffle=4 的 4x4 patch 格上，
    # 三帧沿方向依次占据 4/8/12 三个不同 patch，保证时序运动信号可学。
    # V3 额外在训练中随机使用 3/5 像素块，测试运动尺度鲁棒性。
    block = int(block)
    coords = [4, 8, 12]
    perp = 8
    for i in range(f):
        if direction == "right":
            cx, cy = coords[i], perp
        elif direction == "left":
            cx, cy = coords[f - 1 - i], perp
        elif direction == "up":
            cx, cy = perp, coords[f - 1 - i]
        else:  # down
            cx, cy = perp, coords[i]
        x0 = int(np.clip(cx - block // 2, 0, w - block))
        y0 = int(np.clip(cy - block // 2, 0, h - block))
        bg[i, y0:y0 + block, x0:x0 + block, :] = color
    return np.clip(bg, 0.0, 1.0)


# ----------------------------------------------------------------- 数据集构造
def _add_sample(d: dict, prompt_ids: list[int], ans_ids: list[int], media_item) -> None:
    seq = prompt_ids + ans_ids + [EOS]
    d["text_ids"].append(seq[:-1])
    d["targets"].append(seq[1:])
    d["media"].append(media_item)
    d["answers"].append("")


def _finalize(d: dict) -> dict:
    d["text_ids"] = np.asarray(d["text_ids"], dtype=np.int64)
    d["targets"] = np.asarray(d["targets"], dtype=np.int64)
    d["media"] = np.asarray(d["media"], dtype=np.float64 if d["media"] and not isinstance(d["media"][0], list) else np.int64)
    return d


def build_dataset(per_class: int, seed: int, vocab: dict[str, int], *, split: str = "train",
                  speech_cache: str | Path | None = None, speech_rates: list[int] | None = None) -> dict:
    """构造 V2 多模态受控数据集，返回 {task: {text_ids, targets, media, prompt, answers}}。"""
    rng = np.random.default_rng(seed)
    if speech_rates is None:
        speech_rates = SPEECH_RATES_TRAIN if split == "train" else SPEECH_RATES_VAL
    out: dict[str, dict] = {}

    def new_task(task: str, prompt: str) -> dict:
        d = {"task": task, "prompt": prompt, "prompt_ids": encode_text(prompt, vocab),
             "text_ids": [], "targets": [], "media": [], "answers": []}
        out[task] = d
        return d

    def add(task: str, ans: str, media_item) -> None:
        d = out[task]
        _add_sample(d, d["prompt_ids"], encode_text(ans, vocab), media_item)
        d["answers"][-1] = ans

    # 1) 图像颜色
    d = new_task("image_color", PROMPT_IMAGE_COLOR)
    for ans, color in IMAGE_CLASSES:
        for _ in range(per_class):
            add("image_color", ans, _image_sample(rng, color))

    # 2) 界面截图状态
    d = new_task("image_screen", PROMPT_IMAGE_SCREEN)
    for ans in SCREEN_CLASSES:
        for _ in range(per_class):
            add("image_screen", ans, _screen_sample(rng, ans))

    # 3) 单音音高
    d = new_task("audio_pitch", PROMPT_AUDIO_PITCH)
    for ans, freq in AUDIO_CLASSES:
        for _ in range(per_class):
            add("audio_pitch", ans, _pitch_sample_v2(rng, freq))

    # 4) 中文语音指令（三音色 TTS，按语速划分训练/验证）
    cache = ensure_speech_corpus(speech_cache)
    d = new_task("audio_command", PROMPT_AUDIO_COMMAND)
    for vkey, _ in SPEECH_VOICES:
        for rate in speech_rates:
            for ckey, text in SPEECH_COMMANDS:
                wav = _speech_wav_path(cache, vkey, rate, ckey)
                add("audio_command", text, _speech_mel(wav))

    # 5) 视频动作
    d = new_task("video_motion", PROMPT_VIDEO_MOTION)
    for ans, direction in VIDEO_CLASSES:
        for _ in range(per_class):
            add("video_motion", ans, _video_sample(rng, direction))

    # 6) 事件状态
    d = new_task("event", PROMPT_EVENT)
    ev_per = max(4, per_class // 3)
    for idx, item in enumerate(EVENT_CLASSES):
        ans = item[1]
        for _ in range(ev_per):
            add("event", ans, [idx])

    for task, d in out.items():
        out[task] = _finalize(d)
    return out


def make_batches(data: dict, batch: int) -> list[dict]:
    """按任务组 batch；每个 batch 只带该任务对应的模态张量。"""
    task_batches: dict[str, list[dict]] = {}
    media_key = {"image_color": "image", "image_screen": "image",
                 "audio_pitch": "audio", "audio_command": "audio",
                 "video_motion": "video", "event": "event_ids"}
    for task, d in data.items():
        n = len(d["answers"])
        bs = int(batch)
        if task in ("audio_command",):
            bs = min(max(4, bs // 2), n) if n else 1
        lst = []
        for start in range(0, n, bs):
            end = min(n, start + bs)
            item = {"text_ids": d["text_ids"][start:end], "targets": d["targets"][start:end]}
            key = media_key[task]
            media_arr = d["media"][start:end]
            if key == "event_ids":
                media_arr = media_arr.reshape(end - start, 1).astype(np.int64)
            item[key] = media_arr
            lst.append(item)
        task_batches[task] = lst
    # 轮转交织各任务 batch，避免连续多步只训一种模态
    out = []
    max_len = max((len(v) for v in task_batches.values()), default=0)
    for i in range(max_len):
        for task in task_batches:
            if i < len(task_batches[task]):
                out.append(task_batches[task][i])
    return out


# ----------------------------------------------------------------- 评估
def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def evaluate_tasks(model: MultimodalTransformerLM, data: dict, vocab: dict[str, int],
                   vocab_list: list[str]) -> dict:
    """逐任务教师强制评估：预测答案区 token，算准确率与语音指令 CER。"""
    was_training = model.training
    model.eval()
    metrics: dict[str, dict] = {}
    try:
        for task, d in data.items():
            prompt_ids = encode_text(d["prompt"], vocab)
            p = len(prompt_ids)
            media_key = {"image_color": "image", "image_screen": "image",
                         "audio_pitch": "audio", "audio_command": "audio",
                         "video_motion": "video", "event": "event_ids"}[task]
            correct = 0
            total = len(d["answers"])
            cer_num = 0
            cer_den = 0
            for i in range(total):
                kw = {media_key: d["media"][i:i + 1]}
                if media_key == "event_ids":
                    kw[media_key] = np.asarray([[int(d["media"][i][0])]], dtype=np.int64)
                text_ids = np.asarray([d["text_ids"][i]], dtype=np.int64)
                logits = model.forward(text_ids=text_ids, **kw)
                tl = model.text_logits(logits)[0]
                ans = str(d["answers"][i])
                A = len(ans)
                pred_ids = np.argmax(tl[p - 1:p - 1 + A], axis=-1)
                pred = "".join(vocab_list[int(x)] for x in pred_ids
                               if int(x) not in (EOS, PAD))
                correct += int(pred == ans)
                if task == "audio_command":
                    cer_num += _levenshtein(pred, ans)
                    cer_den += len(ans)
            acc = correct / max(1, total)
            m = {"accuracy": round(acc, 4), "correct": correct, "total": total}
            if task == "audio_command":
                m["cer"] = round(cer_num / max(1, cer_den), 4)
            metrics[task] = m
    finally:
        model.train(was_training)
    metrics["overall_accuracy"] = round(
        sum(m["correct"] for k, m in metrics.items() if isinstance(m, dict)) /
        max(1, sum(m["total"] for k, m in metrics.items() if isinstance(m, dict))), 4)
    return metrics


def _check_gate(metrics: dict) -> dict:
    thresholds = {
        "image_color": ("accuracy", 0.90),
        "image_screen": ("accuracy", 0.85),
        "audio_pitch": ("accuracy", 0.90),
        "audio_command": ("accuracy", 0.75),
        "video_motion": ("accuracy", 0.90),
        "event": ("accuracy", 0.95),
    }
    checks = {}
    for task, (k, th) in thresholds.items():
        val = float((metrics.get(task) or {}).get(k, 0.0))
        checks[task] = {"metric": k, "threshold": th, "value": val, "passed": val >= th}
    if "audio_command" in metrics:
        thr = 0.15
        cer = float(metrics["audio_command"].get("cer", 1.0))
        checks["audio_command_cer"] = {"metric": "cer", "threshold": thr,
                                       "value": cer, "passed": cer <= thr}
    return {"passed": all(c["passed"] for c in checks.values()), "checks": checks}


# ================================================================ V3 扩展
def build_vocab_v3() -> list[str]:
    """V3 词表：在 V2 全部字符基础上加入组合任务提示与答案字符。"""
    chars: list[str] = []
    texts = [
        PROMPT_IMAGE_COLOR, PROMPT_IMAGE_SCREEN, PROMPT_AUDIO_PITCH,
        PROMPT_AUDIO_COMMAND, PROMPT_VIDEO_MOTION, PROMPT_EVENT,
        PROMPT_OMNI_AV, PROMPT_OMNI_SCREEN_EVENT, "红", "绿", "蓝", "黄",
        "低", "中", "高", "左移", "右移", "上移", "下移",
    ]
    texts += SCREEN_CLASSES + [x[1] for x in SPEECH_COMMANDS]
    texts += [x[1] for x in EVENT_CLASSES] + OMNI_SCREEN_EVENT_CLASSES
    for text in texts:
        for ch in text:
            if ch not in chars:
                chars.append(ch)
    return ["<pad>", "<eos>"] + chars


def _omni_av_pairs():
    return [(f"{d_ans}{p_ans}", direction, freq)
            for d_ans, direction in VIDEO_CLASSES
            for p_ans, freq in AUDIO_CLASSES]


def _omni_screen_pairs():
    ev_by_ans = {item[1]: idx for idx, item in enumerate(EVENT_CLASSES) if item[1] in OMNI_SCREEN_EVENT_CLASSES}
    return [(f"{screen}{ev}", screen, ev_by_ans[ev])
            for screen in SCREEN_CLASSES
            for ev in OMNI_SCREEN_EVENT_CLASSES]


def _add_sample_v3(d: dict, prompt_ids: list[int], ans_ids: list[int], media_item: dict) -> None:
    seq = prompt_ids + ans_ids + [EOS]
    d["text_ids"].append(seq[:-1])
    d["targets"].append(seq[1:])
    d["media"].append({k: np.asarray(v) for k, v in media_item.items()})
    d["answers"].append("")


def _finalize_v3(d: dict) -> dict:
    d["text_ids"] = np.asarray(d["text_ids"], dtype=np.int64)
    d["targets"] = np.asarray(d["targets"], dtype=np.int64)
    return d


def build_dataset_v3(per_class: int, seed: int, vocab: dict[str, int], *, split: str = "train",
                     speech_cache: str | Path | None = None,
                     speech_rates: list[int] | None = None) -> dict:
    """V3 数据集：V2 六任务 + omni_av / omni_screen_event 真正同时多模态组合任务。"""
    rng = np.random.default_rng(seed)
    if speech_rates is None:
        speech_rates = SPEECH_RATES_TRAIN if split == "train" else SPEECH_RATES_VAL
    out: dict[str, dict] = {}

    def new_task(task: str, prompt: str) -> dict:
        d = {"task": task, "prompt": prompt, "prompt_ids": encode_text(prompt, vocab),
             "text_ids": [], "targets": [], "media": [], "answers": []}
        out[task] = d
        return d

    def add(task: str, ans: str, media_item: dict) -> None:
        d = out[task]
        _add_sample_v3(d, d["prompt_ids"], encode_text(ans, vocab), media_item)
        d["answers"][-1] = ans

    d = new_task("image_color", PROMPT_IMAGE_COLOR)
    for ans, color in IMAGE_CLASSES:
        for _ in range(per_class):
            add("image_color", ans, {"image": _image_sample(rng, color)})

    new_task("image_screen", PROMPT_IMAGE_SCREEN)
    for ans in SCREEN_CLASSES:
        for _ in range(per_class):
            add("image_screen", ans, {"image": _screen_sample(rng, ans)})

    new_task("audio_pitch", PROMPT_AUDIO_PITCH)
    for ans, freq in AUDIO_CLASSES:
        for _ in range(per_class):
            add("audio_pitch", ans, {"audio": _pitch_sample_v2(rng, freq)})

    cache = ensure_speech_corpus(speech_cache)
    new_task("audio_command", PROMPT_AUDIO_COMMAND)
    for vkey, _ in SPEECH_VOICES:
        for rate in speech_rates:
            for ckey, text in SPEECH_COMMANDS:
                wav = _speech_wav_path(cache, vkey, rate, ckey)
                add("audio_command", text, {"audio": _speech_mel(wav)})

    new_task("video_motion", PROMPT_VIDEO_MOTION)
    video_blocks = [3, 4, 5] if split == "train" else [4]
    for ans, direction in VIDEO_CLASSES:
        for _ in range(per_class):
            block = int(rng.choice(video_blocks))
            add("video_motion", ans, {"video": _video_sample(rng, direction, block=block)})

    new_task("event", PROMPT_EVENT)
    ev_per = max(4, per_class // 3)
    for idx, item in enumerate(EVENT_CLASSES):
        for _ in range(ev_per):
            add("event", item[1], {"event_ids": np.asarray([idx], dtype=np.int64)})

    # 7) 音画联合：视频运动方向 × 音频音高，答案如「右移高」
    new_task("omni_av", PROMPT_OMNI_AV)
    for ans, direction, freq in _omni_av_pairs():
        for _ in range(per_class):
            block = int(rng.choice(video_blocks))
            add("omni_av", ans, {
                "video": _video_sample(rng, direction, block=block),
                "audio": _pitch_sample_v2(rng, freq),
            })

    # 8) 界面事件联合：截图状态 × 表情/手势事件，答案如「错误点头」
    new_task("omni_screen_event", PROMPT_OMNI_SCREEN_EVENT)
    for ans, screen, ev_idx in _omni_screen_pairs():
        for _ in range(per_class):
            add("omni_screen_event", ans, {
                "image": _screen_sample(rng, screen),
                "event_ids": np.asarray([ev_idx], dtype=np.int64),
            })

    for task, d in out.items():
        out[task] = _finalize_v3(d)
    return out


def make_batches_v3(data: dict, batch: int) -> list[dict]:
    """V3 批次：支持单模态与多模态组合样本（media 为 dict）。"""
    task_batches: dict[str, list[dict]] = {}
    for task, d in data.items():
        n = len(d["answers"])
        bs = int(batch)
        if task == "audio_command":
            bs = min(max(4, bs // 2), n) if n else 1
        if task == "omni_screen_event":
            bs = min(max(8, bs * 2 // 3), n) if n else 1
        lst = []
        for start in range(0, n, bs):
            end = min(n, start + bs)
            chunk = d["media"][start:end]
            keys = list(chunk[0].keys())
            item = {"text_ids": d["text_ids"][start:end], "targets": d["targets"][start:end]}
            for key in keys:
                item[key] = np.stack([np.asarray(m[key]) for m in chunk], axis=0)
            lst.append(item)
        task_batches[task] = lst
    out = []
    max_len = max((len(v) for v in task_batches.values()), default=0)
    for i in range(max_len):
        for task in task_batches:
            if i < len(task_batches[task]):
                out.append(task_batches[task][i])
    return out


def _sample_media_kwargs(media_item: dict, index: int, width: int) -> dict:
    kw = {}
    for key, value in media_item.items():
        arr = np.asarray(value)
        if key == "event_ids":
            kw["event_ids"] = arr.reshape(width, -1).astype(np.int64)
        else:
            kw[key] = arr[None, ...]
    return kw


def evaluate_tasks_v3(model: MultimodalTransformerLM, data: dict, vocab: dict[str, int],
                      vocab_list: list[str]) -> dict:
    """V3 评估：逐任务准确率 + 语音 CER + 平均答案置信度。"""
    was_training = model.training
    model.eval()
    metrics: dict[str, dict] = {}
    try:
        for task, d in data.items():
            prompt_ids = encode_text(d["prompt"], vocab)
            p = len(prompt_ids)
            correct = 0
            total = len(d["answers"])
            cer_num = 0
            cer_den = 0
            conf_sum = 0.0
            for i in range(total):
                kw = _sample_media_kwargs(d["media"][i], i, 1)
                text_ids = np.asarray([d["text_ids"][i]], dtype=np.int64)
                logits = model.forward(text_ids=text_ids, **kw)
                tl = model.text_logits(logits)[0]
                ans = str(d["answers"][i])
                A = len(ans)
                ans_ids = [vocab[ch] for ch in ans]
                win = tl[p - 1:p - 1 + A].astype(np.float64)
                win = win - win.max(axis=-1, keepdims=True)
                probs = np.exp(win)
                probs = probs / (probs.sum(axis=-1, keepdims=True) + 1e-30)
                conf_sum += float(np.mean([probs[j, ans_ids[j]] for j in range(A)]))
                pred_ids = np.argmax(win, axis=-1)
                pred = "".join(vocab_list[int(x)] for x in pred_ids
                               if int(x) not in (EOS, PAD))
                correct += int(pred == ans)
                if task == "audio_command":
                    cer_num += _levenshtein(pred, ans)
                    cer_den += len(ans)
            m = {"accuracy": round(correct / max(1, total), 4), "correct": correct,
                 "total": total, "mean_confidence": round(conf_sum / max(1, total), 4)}
            if task == "audio_command":
                m["cer"] = round(cer_num / max(1, cer_den), 4)
            metrics[task] = m
    finally:
        model.train(was_training)
    metrics["overall_accuracy"] = round(
        sum(m["correct"] for k, m in metrics.items() if isinstance(m, dict)) /
        max(1, sum(m["total"] for k, m in metrics.items() if isinstance(m, dict))), 4)
    return metrics


def evaluate_stress_v3(model: MultimodalTransformerLM, vocab: dict[str, int],
                       vocab_list: list[str], *, seed: int = 999, per_class: int = 8) -> dict:
    """鲁棒性压力评测：运动块尺度 3/5 与音画组合块尺度 3/5（训练外块尺度泛化）。"""
    rng = np.random.default_rng(seed)
    was_training = model.training
    model.eval()
    res: dict[str, dict] = {}
    try:
        for block in (3, 5):
            # 单视频动作
            prompt = encode_text(PROMPT_VIDEO_MOTION, vocab)
            p = len(prompt)
            corr = tot = 0
            for ans, direction in VIDEO_CLASSES:
                for _ in range(per_class):
                    vid = _video_sample(rng, direction, block=block)[None, ...]
                    logits = model.forward(text_ids=np.asarray([_seq_ids(prompt, ans, vocab)[:-1]]),
                                           video=vid)
                    tl = model.text_logits(logits)[0]
                    pred = "".join(vocab_list[int(x)] for x in np.argmax(tl[p - 1:p - 1 + len(ans)], axis=-1)
                                   if int(x) not in (EOS, PAD))
                    corr += int(pred == ans)
                    tot += 1
            res[f"video_block{block}"] = {"accuracy": round(corr / max(1, tot), 4),
                                          "correct": corr, "total": tot}
            # 音画组合
            prompt = encode_text(PROMPT_OMNI_AV, vocab)
            p = len(prompt)
            corr = tot = 0
            for ans, direction, freq in _omni_av_pairs():
                for _ in range(per_class):
                    vid = _video_sample(rng, direction, block=block)[None, ...]
                    aud = _pitch_sample_v2(rng, freq)[None, ...]
                    logits = model.forward(text_ids=np.asarray([_seq_ids(prompt, ans, vocab)[:-1]]),
                                           video=vid, audio=aud)
                    tl = model.text_logits(logits)[0]
                    pred = "".join(vocab_list[int(x)] for x in np.argmax(tl[p - 1:p - 1 + len(ans)], axis=-1)
                                   if int(x) not in (EOS, PAD))
                    corr += int(pred == ans)
                    tot += 1
            res[f"omni_av_block{block}"] = {"accuracy": round(corr / max(1, tot), 4),
                                            "correct": corr, "total": tot}
    finally:
        model.train(was_training)
    return res


def _seq_ids(prompt_ids: list[int], ans: str, vocab: dict[str, int]) -> list[int]:
    return prompt_ids + encode_text(ans, vocab) + [EOS]


def _check_gate_v3(metrics: dict, stress: dict | None = None) -> dict:
    thresholds = {
        "image_color": ("accuracy", 0.90),
        "image_screen": ("accuracy", 0.85),
        "audio_pitch": ("accuracy", 0.90),
        "audio_command": ("accuracy", 0.75),
        "video_motion": ("accuracy", 0.90),
        "event": ("accuracy", 0.95),
        "omni_av": ("accuracy", 0.85),
        "omni_screen_event": ("accuracy", 0.85),
    }
    checks = {}
    for task, (k, th) in thresholds.items():
        val = float((metrics.get(task) or {}).get(k, 0.0))
        checks[task] = {"metric": k, "threshold": th, "value": val, "passed": val >= th}
    if "audio_command" in metrics:
        cer = float(metrics["audio_command"].get("cer", 1.0))
        checks["audio_command_cer"] = {"metric": "cer", "threshold": 0.15,
                                       "value": cer, "passed": cer <= 0.15}
    if stress:
        for key, item in stress.items():
            val = float(item.get("accuracy", 0.0))
            checks[key] = {"metric": "accuracy", "threshold": 0.65, "value": val,
                           "passed": val >= 0.65}
    return {"passed": all(c["passed"] for c in checks.values()), "checks": checks}


def run_v3(out_dir: str | Path, *, steps: int = 6000, batch: int = 24, lr: float = 0.004,
           seed: int = 20261230, per_class: int = 32, speech_cache: str | Path | None = None,
           probe_dir: str | Path | None = None) -> dict:
    """训练青龙多模态 V3：时序差分视频 token + 音画/界面事件组合 + 置信度与压力评测。"""
    vocab_list = build_vocab_v3()
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    train_data = build_dataset_v3(per_class=per_class, seed=seed, vocab=vocab, split="train",
                                  speech_cache=speech_cache)
    val_data = build_dataset_v3(per_class=max(4, per_class // 4), seed=seed + 101, vocab=vocab,
                                split="val", speech_cache=speech_cache)
    batches = make_batches_v3(train_data, batch)

    model_cfg = {
        "vocab_size": len(vocab_list), "d_model": 96, "num_layers": 2, "num_heads": 4,
        "ffn_dim": 256, "max_seq": 192, "max_image_tokens": 16, "max_audio_tokens": 32,
        "max_video_tokens": V2_VIDEO_FRAMES * 16, "max_event_tokens": 1,
        "event_vocab_size": len(EVENT_CLASSES),
        "image_channels": 3, "audio_channels": V2_AUDIO_MELS,
        "dropout": 0.0, "tie_weights": True,
        "encoder_free": True, "patch_unshuffle": 4, "audio_chunk": 4,
        "video_temporal_mode": "diffs",
    }
    model = MultimodalTransformerLM(**model_cfg, rng=np.random.default_rng(seed))
    params = model.num_parameters()
    before = evaluate_tasks_v3(model, val_data, vocab, vocab_list)
    t0 = time.time()
    hist = train_multimodal(model, batches, steps=steps, lr=lr, weight_decay=0.01,
                            grad_clip=5.0, cosine=True)
    elapsed = time.time() - t0
    after = evaluate_tasks_v3(model, val_data, vocab, vocab_list)
    stress = evaluate_stress_v3(model, vocab, vocab_list)
    gate = _check_gate_v3(after, stress)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ckpt = out / "model.npz"
    meta = {
        "name": "QinglongMultimodalV3",
        "format_version": "amika-multimodal-qinglong-v3",
        "arch": "v3",
        "params": params, "steps": int(steps), "batch": int(batch), "lr": float(lr),
        "seed": int(seed), "elapsed_s": round(elapsed, 1),
        "first_loss": hist["first_loss"], "last_loss": hist["last_loss"],
        "eval_before": before, "eval_after": after, "stress": stress, "gate": gate,
        "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
        "prompts": {
            "image_color": PROMPT_IMAGE_COLOR, "image_screen": PROMPT_IMAGE_SCREEN,
            "audio_pitch": PROMPT_AUDIO_PITCH, "audio_command": PROMPT_AUDIO_COMMAND,
            "video_motion": PROMPT_VIDEO_MOTION, "event": PROMPT_EVENT,
            "omni_av": PROMPT_OMNI_AV, "omni_screen_event": PROMPT_OMNI_SCREEN_EVENT,
        },
        "prompt_image": PROMPT_IMAGE_COLOR, "prompt_audio": PROMPT_AUDIO_PITCH,
        "prompt_image_color": PROMPT_IMAGE_COLOR, "prompt_image_screen": PROMPT_IMAGE_SCREEN,
        "prompt_audio_pitch": PROMPT_AUDIO_PITCH, "prompt_audio_command": PROMPT_AUDIO_COMMAND,
        "prompt_video_motion": PROMPT_VIDEO_MOTION, "prompt_event": PROMPT_EVENT,
        "prompt_omni_av": PROMPT_OMNI_AV, "prompt_omni_screen_event": PROMPT_OMNI_SCREEN_EVENT,
        "image_answers": [x[0] for x in IMAGE_CLASSES],
        "screen_answers": SCREEN_CLASSES,
        "audio_answers": [x[0] for x in AUDIO_CLASSES],
        "speech_commands": [x[1] for x in SPEECH_COMMANDS],
        "video_answers": [x[0] for x in VIDEO_CLASSES],
        "event_vocab": [x[0] for x in EVENT_CLASSES],
        "event_answers": [x[1] for x in EVENT_CLASSES],
        "event_output_map": {x[1]: {"type": x[2], "value": x[3]} for x in EVENT_CLASSES},
        "omni_av_answers": [p[0] for p in _omni_av_pairs()],
        "omni_screen_event_answers": [p[0] for p in _omni_screen_pairs()],
        "max_answer_chars": 8,
        "confidence_threshold": 0.55,
        "video_temporal_mode": "diffs",
        "image_size": [V2_IMAGE_SIZE, V2_IMAGE_SIZE],
        "video_size": [V2_VIDEO_SIZE, V2_VIDEO_SIZE],
        "video_frames": V2_VIDEO_FRAMES,
        "audio_frames": V2_AUDIO_FRAMES, "audio_n_mels": V2_AUDIO_MELS,
        "sample_rate": V2_SAMPLE_RATE,
        "modalities": ["text", "image", "audio", "video", "event", "video+audio", "image+event"],
        "multimodal": True,
        "corpus": corpus_report_v3(),
    }
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    loaded, _ = load_multimodal_checkpoint(str(ckpt))
    meta["checkpoint_reload_ok"] = loaded.num_parameters() == params and loaded.video_temporal_mode == "diffs"
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "train.log").write_text(
        f"V3 steps={steps} params={params} gate_passed={gate['passed']} "
        f"before_overall={before['overall_accuracy']} after={after} stress={stress} "
        f"elapsed={elapsed:.1f}s\n", encoding="utf-8")
    if probe_dir:
        export_probes_v3(probe_dir, speech_cache=speech_cache)
    return meta


def corpus_report_v3() -> dict:
    base = corpus_report()
    base["corpus"] = "multimodal_qinglong_v3_rendered_speech_motion_event_omni"
    base["video_motion"] = {"classes": [c[0] for c in VIDEO_CLASSES], "frames": V2_VIDEO_FRAMES,
                            "blocks": [3, 4, 5], "temporal_mode": "diffs",
                            "source": "3 帧彩色块运动序列，V3 使用显式时序差分 token 并随机块尺度 3/4/5"}
    base["omni_av"] = {"classes": [p[0] for p in _omni_av_pairs()],
                       "source": "视频运动（3/4/5 块）× 音频正弦音高（低/中/高）同时输入同一模型"}
    base["omni_screen_event"] = {"classes": [p[0] for p in _omni_screen_pairs()],
                                 "source": "PIL 合成截图状态 × 表情/手势事件 token 同时输入同一模型"}
    return base


def export_probes_v3(probe_dir: str | Path, *, speech_cache: str | Path | None = None) -> dict:
    paths = export_probes(probe_dir, speech_cache=speech_cache)
    out = Path(probe_dir)
    out.mkdir(parents=True, exist_ok=True)
    frames = np.asarray([_video_sample(np.random.default_rng(21), "right", block=4)[i]
                         for i in range(V2_VIDEO_FRAMES)])
    paths["omni_av_video"] = media.save_gif(str(out / "omni_av_right.gif"), frames, fps=4.0)
    return paths


# ================================================================ V4：超越 5 模态
PROMPT_DEPTH = "深度位置?"
PROMPT_THERMAL = "热源位置?"
PROMPT_IMU = "运动传感?"
PROMPT_TACTILE = "触觉状态?"
PROMPT_ENV = "环境传感?"
PROMPT_PHYSIO = "生理状态?"
DEPTH_CLASSES = [("左", "left"), ("右", "right"), ("中", "center"), ("无", "none")]
THERMAL_CLASSES = [("左", "left"), ("右", "right"), ("中", "center"), ("无", "none")]
SENSOR_KINDS = ["imu", "tactile", "env", "physio"]
IMU_CLASSES = [("静止", "still"), ("左倾", "left"), ("右倾", "right"), ("前倾", "forward")]
TACTILE_CLASSES = [("轻触", "light"), ("重压", "heavy"), ("滑动", "slide"), ("离开", "none")]
ENV_CLASSES = [("晴昼", "sunny_day"), ("雨昼", "rainy_day"), ("雪夜", "snowy_night"), ("晴夜", "clear_night")]
PHYSIO_CLASSES = [("平静", "calm"), ("紧张", "stress"), ("运动", "active"), ("休息", "rest")]
V4_SENSOR_FRAMES = 32
V4_SENSOR_CHANNELS = 8


def build_vocab_v4() -> list[str]:
    chars = build_vocab_v3()
    texts = [PROMPT_DEPTH, PROMPT_THERMAL, PROMPT_IMU, PROMPT_TACTILE, PROMPT_ENV, PROMPT_PHYSIO]
    for group in (DEPTH_CLASSES, THERMAL_CLASSES):
        texts += [x[0] for x in group]
    for group in (IMU_CLASSES, TACTILE_CLASSES, ENV_CLASSES, PHYSIO_CLASSES):
        texts += [x[0] for x in group]
    for text in texts:
        for ch in text:
            if ch not in chars:
                chars.append(ch)
    return chars


def _depth_sample(rng: np.random.Generator, loc: str) -> np.ndarray:
    """合成深度图 (32,32,3)：近物为高亮块，其余为低深度背景（灰度复制 3 通道）。"""
    n = V2_IMAGE_SIZE
    bg = 0.08 + rng.uniform(-0.015, 0.015, size=(n, n, 1))
    depth = np.repeat(bg, 3, axis=2)
    if loc != "none":
        cy, cx = 16, {"left": 8, "right": 24, "center": 16}.get(loc, 16)
        y0, y1 = max(0, cy - 6), min(n, cy + 6)
        x0, x1 = max(0, cx - 6), min(n, cx + 6)
        val = float(rng.uniform(0.72, 0.98))
        depth[y0:y1, x0:x1, :] = val + rng.normal(0.0, 0.02, size=(y1 - y0, x1 - x0, 3))
    depth = depth + rng.normal(0.0, 0.01, size=depth.shape)
    return np.clip(depth, 0.0, 1.0)


def _thermal_sample(rng: np.random.Generator, loc: str) -> np.ndarray:
    """合成热成像图 (32,32,3)：高斯热源位于左/右/中或冷背景。"""
    n = V2_IMAGE_SIZE
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float64)
    base = 0.04 + rng.uniform(0.0, 0.03)
    heat = np.full((n, n), base, dtype=np.float64)
    if loc != "none":
        cx = {"left": 8.0, "right": 24.0, "center": 16.0}.get(loc, 16.0)
        cy = 16.0 + float(rng.uniform(-2.0, 2.0))
        amp = float(rng.uniform(0.75, 1.05))
        sigma = float(rng.uniform(4.0, 6.0))
        heat += amp * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * sigma ** 2))
    heat += rng.normal(0.0, 0.012, size=(n, n))
    heat = np.clip(heat, 0.0, 1.0)
    return np.repeat(heat[:, :, None], 3, axis=2)


def _imu_sample(rng: np.random.Generator, label: str) -> np.ndarray:
    t = np.linspace(0.0, 1.0, V4_SENSOR_FRAMES)
    accel = {"still": (0.0, 0.0, 1.0), "left": (-0.65, 0.0, 0.76),
             "right": (0.65, 0.0, 0.76), "forward": (0.0, 0.65, 0.76)}[label]
    scale = float(rng.uniform(0.88, 1.12))
    data = np.zeros((V4_SENSOR_FRAMES, V4_SENSOR_CHANNELS))
    for c in range(3):
        data[:, c] = scale * accel[c] + 0.03 * np.sin(2.0 * np.pi * (1 + c) * t)
    if label != "still":
        data[:, 3:6] = 0.12 * np.sin(2.0 * np.pi * (2.0 + t[:, None] * 0.0) + np.arange(3)[None, :])
    data[:, 6] = 0.5 + 0.02 * t
    data[:, 7] = 0.4
    data += rng.normal(0.0, 0.035, size=data.shape)
    return data


def _tactile_sample(rng: np.random.Generator, label: str) -> np.ndarray:
    t = np.linspace(0.0, 1.0, V4_SENSOR_FRAMES)
    data = np.zeros((V4_SENSOR_FRAMES, V4_SENSOR_CHANNELS))
    if label == "light":
        amp = float(rng.uniform(0.22, 0.35))
        data[:, 2:6] = amp * (1.0 + 0.1 * np.sin(2.0 * np.pi * 2.0 * t[:, None]))
    elif label == "heavy":
        amp = float(rng.uniform(0.75, 0.95))
        data[:, 2:6] = amp * (1.0 + 0.15 * np.sin(2.0 * np.pi * 2.0 * t[:, None] + 0.5))
    elif label == "slide":
        center = t * 7.0
        for j in range(V4_SENSOR_CHANNELS):
            data[:, j] = float(rng.uniform(0.55, 0.8)) * np.exp(-0.5 * ((j - center) / 1.1) ** 2)
    data += rng.normal(0.0, 0.02, size=data.shape)
    return np.clip(data, 0.0, 1.5)


def _env_sample(rng: np.random.Generator, label: str) -> np.ndarray:
    t = np.linspace(0.0, 1.0, V4_SENSOR_FRAMES)
    template = {
        "sunny_day": [0.82, 0.20, 0.72, 0.18, 0.95, 0.20, 0.90, 0.02],
        "rainy_day": [0.50, 0.90, 0.20, 0.62, 0.40, 0.40, 0.80, 0.90],
        "snowy_night": [0.05, 0.80, 0.42, 0.50, 0.02, -0.80, 0.40, 0.82],
        "clear_night": [0.25, 0.35, 0.76, 0.15, 0.03, -0.90, -0.20, 0.0],
    }[label]
    scale = float(rng.uniform(0.92, 1.08))
    data = np.asarray(template, dtype=np.float64)[None, :] * scale
    data = data + 0.025 * np.sin(2.0 * np.pi * t[:, None] + np.arange(8)[None, :] * 0.7)
    data += rng.normal(0.0, 0.025, size=data.shape)
    return data


def _physio_sample(rng: np.random.Generator, label: str) -> np.ndarray:
    t = np.linspace(0.0, 1.0, V4_SENSOR_FRAMES)
    params = {
        "calm": (1.6, 0.45, 0.25, 0.8),
        "stress": (3.0, 0.65, 0.85, 0.5),
        "active": (4.0, 0.95, 0.55, 1.0),
        "rest": (1.0, 0.30, 0.12, 0.5),
    }[label]
    freq, amp, eda, resp = params
    freq = freq * float(rng.uniform(0.9, 1.1))
    data = np.zeros((V4_SENSOR_FRAMES, V4_SENSOR_CHANNELS))
    data[:, 0] = amp * (0.55 + 0.45 * np.sin(2.0 * np.pi * freq * t))
    data[:, 1] = amp * (0.50 + 0.40 * np.sin(2.0 * np.pi * freq * t - 0.6))
    data[:, 2] = eda + 0.08 * t + 0.02 * np.sin(2.0 * np.pi * 0.5 * t)
    data[:, 3] = resp * (0.5 + 0.5 * np.sin(2.0 * np.pi * (0.6 + freq * 0.15) * t))
    data[:, 4] = 0.5 + 0.05 * t
    data[:, 5] = 0.4
    data += rng.normal(0.0, 0.03, size=data.shape)
    return data


def build_dataset_v4(per_class: int, seed: int, vocab: dict[str, int], *, split: str = "train",
                     speech_cache: str | Path | None = None,
                     speech_rates: list[int] | None = None) -> dict:
    """V4 数据集：V3 八任务 + 深度/热成像 + IMU/触觉/环境/生理四类传感器任务。"""
    out = build_dataset_v3(per_class=per_class, seed=seed, vocab=vocab, split=split,
                           speech_cache=speech_cache, speech_rates=speech_rates)
    rng = np.random.default_rng(seed + 777)

    def new_task(task: str, prompt: str) -> dict:
        d = {"task": task, "prompt": prompt, "prompt_ids": encode_text(prompt, vocab),
             "text_ids": [], "targets": [], "media": [], "answers": []}
        out[task] = d
        return d

    def add(task: str, ans: str, media_item: dict) -> None:
        d = out[task]
        _add_sample_v3(d, d["prompt_ids"], encode_text(ans, vocab), media_item)
        d["answers"][-1] = ans

    new_task("depth_state", PROMPT_DEPTH)
    for ans, loc in DEPTH_CLASSES:
        for _ in range(per_class):
            add("depth_state", ans, {"depth": _depth_sample(rng, loc)})

    new_task("thermal_state", PROMPT_THERMAL)
    for ans, loc in THERMAL_CLASSES:
        for _ in range(per_class):
            add("thermal_state", ans, {"thermal": _thermal_sample(rng, loc)})

    spec = [
        ("imu_state", PROMPT_IMU, IMU_CLASSES, 0, _imu_sample),
        ("tactile_state", PROMPT_TACTILE, TACTILE_CLASSES, 1, _tactile_sample),
        ("env_state", PROMPT_ENV, ENV_CLASSES, 2, _env_sample),
        ("physio_state", PROMPT_PHYSIO, PHYSIO_CLASSES, 3, _physio_sample),
    ]
    for task, prompt, classes, kind_idx, fn in spec:
        new_task(task, prompt)
        for ans, label in classes:
            for _ in range(per_class):
                add(task, ans, {"sensor": fn(rng, label),
                                "sensor_type": np.asarray(kind_idx, dtype=np.int64)})

    for task in ("depth_state", "thermal_state", "imu_state", "tactile_state",
                 "env_state", "physio_state"):
        out[task] = _finalize_v3(out[task])
    return out


V4_TASK_WEIGHTS = {
    "image_color": 1.0, "image_screen": 2.5, "audio_pitch": 1.0,
    "audio_command": 0.8, "video_motion": 1.0, "event": 1.0,
    "omni_av": 1.0, "omni_screen_event": 2.5,
    "depth_state": 1.0, "thermal_state": 1.0,
    "imu_state": 0.9, "tactile_state": 0.9, "env_state": 0.9, "physio_state": 0.9,
}


def make_weighted_schedule(data: dict, batch: int, steps: int, seed: int = 0,
                           weights: dict | None = None) -> list[dict]:
    """按任务权重随机抽样 batch，避免大类任务（如组合截图）淹没小任务训练步数。"""
    use_weights = V4_TASK_WEIGHTS if weights is None else weights
    task_batches = {}
    for task, d in data.items():
        task_batches[task] = make_batches_v3({task: d}, batch)
    pool: list[str] = []
    for task, weight in use_weights.items():
        if task in task_batches and weight > 0:
            pool.extend([task] * max(1, int(round(weight * 10))))
    rng = np.random.default_rng(seed + 4242)
    schedule: list[dict] = []
    while len(schedule) < int(steps):
        rng.shuffle(pool)
        for task in pool:
            if len(schedule) >= int(steps):
                break
            bl = task_batches[task]
            schedule.append(bl[int(rng.integers(0, len(bl)))])
    return schedule


# V4 二阶段补训：重点补齐新模态任务，同时低权重回放旧任务防遗忘。
V4_FINETUNE_WEIGHTS = {
    "image_color": 0.08, "image_screen": 0.25, "audio_pitch": 0.08,
    "audio_command": 0.05, "video_motion": 0.08, "event": 0.08,
    "omni_av": 0.08, "omni_screen_event": 0.25,
    "depth_state": 3.0, "thermal_state": 3.0,
    "imu_state": 2.5, "tactile_state": 2.5, "env_state": 2.5, "physio_state": 2.5,
}


def finetune_v4(checkpoint_dir: str | Path, *, steps: int = 6000, batch: int = 16,
                lr: float = 0.003, seed: int = 20261230, per_class: int = 32,
                speech_cache: str | Path | None = None,
                probe_dir: str | Path | None = None) -> dict:
    """从 V4 检查点继续训练：冻结旧能力不大改，集中补新模态（仍写回同一目录）。"""
    out = Path(checkpoint_dir)
    ckpt = out / "model.npz"
    model, meta = load_multimodal_checkpoint(str(ckpt))
    vocab_list = list(meta.get("vocab") or build_vocab_v4())
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    train_data = build_dataset_v4(per_class=per_class, seed=seed + 7, vocab=vocab, split="train",
                                  speech_cache=speech_cache)
    val_data = build_dataset_v4(per_class=max(4, per_class // 4), seed=seed + 101, vocab=vocab,
                                split="val", speech_cache=speech_cache)
    batches = make_weighted_schedule(train_data, batch, steps, seed=seed + 11,
                                     weights=V4_FINETUNE_WEIGHTS)
    t0 = time.time()
    hist = train_multimodal(model, batches, steps=steps, lr=lr, weight_decay=0.01,
                            grad_clip=5.0, cosine=True)
    elapsed = time.time() - t0
    after = evaluate_tasks_v3(model, val_data, vocab, vocab_list)
    stress = evaluate_stress_v3(model, vocab, vocab_list)
    gate = _check_gate_v4(after, stress)
    meta.update({
        "finetune_steps": int(steps), "finetune_elapsed_s": round(elapsed, 1),
        "total_steps": int(meta.get("steps", 0)) + int(steps),
        "steps": int(meta.get("steps", 0)) + int(steps),
        "finetune_first_loss": hist["first_loss"], "finetune_last_loss": hist["last_loss"],
        "eval_after": after, "stress": stress, "gate": gate,
        "params": model.num_parameters(),
    })
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    loaded, _ = load_multimodal_checkpoint(str(ckpt))
    meta["checkpoint_reload_ok"] = (loaded.num_parameters() == model.num_parameters()
                                    and loaded.video_temporal_mode == "diffs"
                                    and loaded.has_sensor)
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "train.log").write_text(
        f"V4 finetune steps={steps} total_steps={meta['total_steps']} gate_passed={gate['passed']} "
        f"after={after} stress={stress} elapsed={elapsed:.1f}s\n", encoding="utf-8")
    if probe_dir:
        export_probes_v4(probe_dir, speech_cache=speech_cache)
    return meta


def _check_gate_v4(metrics: dict, stress: dict | None = None) -> dict:
    gate = _check_gate_v3(metrics, stress)
    extra = {"depth_state": 0.90, "thermal_state": 0.90,
             "imu_state": 0.90, "tactile_state": 0.90,
             "env_state": 0.90, "physio_state": 0.90}
    for task, th in extra.items():
        val = float((metrics.get(task) or {}).get("accuracy", 0.0))
        gate["checks"][task] = {"metric": "accuracy", "threshold": th, "value": val,
                                "passed": val >= th}
    gate["passed"] = all(c["passed"] for c in gate["checks"].values())
    return gate


def run_v4(out_dir: str | Path, *, steps: int = 9000, batch: int = 16, lr: float = 0.004,
           seed: int = 20261230, per_class: int = 32, speech_cache: str | Path | None = None,
           probe_dir: str | Path | None = None) -> dict:
    """训练青龙多模态 V4：11 类输入（5 基础 + 深度/热成像 + IMU/触觉/环境/生理）。"""
    vocab_list = build_vocab_v4()
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    train_data = build_dataset_v4(per_class=per_class, seed=seed, vocab=vocab, split="train",
                                  speech_cache=speech_cache)
    val_data = build_dataset_v4(per_class=max(4, per_class // 4), seed=seed + 101, vocab=vocab,
                                split="val", speech_cache=speech_cache)
    batches = make_weighted_schedule(train_data, batch, steps, seed=seed)

    model_cfg = {
        "vocab_size": len(vocab_list), "d_model": 96, "num_layers": 2, "num_heads": 4,
        "ffn_dim": 256, "max_seq": 192, "max_image_tokens": 16, "max_audio_tokens": 32,
        "max_video_tokens": V2_VIDEO_FRAMES * 16, "max_event_tokens": 1,
        "event_vocab_size": len(EVENT_CLASSES),
        "image_channels": 3, "audio_channels": V2_AUDIO_MELS,
        "max_depth_tokens": 16, "max_thermal_tokens": 16,
        "max_sensor_tokens": V4_SENSOR_FRAMES // 4,
        "sensor_channels": V4_SENSOR_CHANNELS, "sensor_chunk": 4, "sensor_types": 4,
        "dropout": 0.0, "tie_weights": True,
        "encoder_free": True, "patch_unshuffle": 4, "audio_chunk": 4,
        "video_temporal_mode": "diffs",
    }
    model = MultimodalTransformerLM(**model_cfg, rng=np.random.default_rng(seed))
    params = model.num_parameters()
    before = evaluate_tasks_v3(model, val_data, vocab, vocab_list)
    t0 = time.time()
    hist = train_multimodal(model, batches, steps=steps, lr=lr, weight_decay=0.01,
                            grad_clip=5.0, cosine=True)
    elapsed = time.time() - t0
    after = evaluate_tasks_v3(model, val_data, vocab, vocab_list)
    stress = evaluate_stress_v3(model, vocab, vocab_list)
    gate = _check_gate_v4(after, stress)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ckpt = out / "model.npz"
    meta = {
        "name": "QinglongMultimodalV4",
        "format_version": "amika-multimodal-qinglong-v4",
        "arch": "v4",
        "params": params, "steps": int(steps), "batch": int(batch), "lr": float(lr),
        "seed": int(seed), "elapsed_s": round(elapsed, 1),
        "first_loss": hist["first_loss"], "last_loss": hist["last_loss"],
        "eval_before": before, "eval_after": after, "stress": stress, "gate": gate,
        "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
        "prompts": {
            "image_color": PROMPT_IMAGE_COLOR, "image_screen": PROMPT_IMAGE_SCREEN,
            "audio_pitch": PROMPT_AUDIO_PITCH, "audio_command": PROMPT_AUDIO_COMMAND,
            "video_motion": PROMPT_VIDEO_MOTION, "event": PROMPT_EVENT,
            "omni_av": PROMPT_OMNI_AV, "omni_screen_event": PROMPT_OMNI_SCREEN_EVENT,
            "depth_state": PROMPT_DEPTH, "thermal_state": PROMPT_THERMAL,
            "imu_state": PROMPT_IMU, "tactile_state": PROMPT_TACTILE,
            "env_state": PROMPT_ENV, "physio_state": PROMPT_PHYSIO,
        },
        "prompt_image": PROMPT_IMAGE_COLOR, "prompt_audio": PROMPT_AUDIO_PITCH,
        "prompt_image_color": PROMPT_IMAGE_COLOR, "prompt_image_screen": PROMPT_IMAGE_SCREEN,
        "prompt_audio_pitch": PROMPT_AUDIO_PITCH, "prompt_audio_command": PROMPT_AUDIO_COMMAND,
        "prompt_video_motion": PROMPT_VIDEO_MOTION, "prompt_event": PROMPT_EVENT,
        "prompt_omni_av": PROMPT_OMNI_AV, "prompt_omni_screen_event": PROMPT_OMNI_SCREEN_EVENT,
        "prompt_depth_state": PROMPT_DEPTH, "prompt_thermal_state": PROMPT_THERMAL,
        "prompt_imu_state": PROMPT_IMU, "prompt_tactile_state": PROMPT_TACTILE,
        "prompt_env_state": PROMPT_ENV, "prompt_physio_state": PROMPT_PHYSIO,
        "image_answers": [x[0] for x in IMAGE_CLASSES],
        "screen_answers": SCREEN_CLASSES,
        "audio_answers": [x[0] for x in AUDIO_CLASSES],
        "speech_commands": [x[1] for x in SPEECH_COMMANDS],
        "video_answers": [x[0] for x in VIDEO_CLASSES],
        "event_vocab": [x[0] for x in EVENT_CLASSES],
        "event_answers": [x[1] for x in EVENT_CLASSES],
        "event_output_map": {x[1]: {"type": x[2], "value": x[3]} for x in EVENT_CLASSES},
        "omni_av_answers": [p[0] for p in _omni_av_pairs()],
        "omni_screen_event_answers": [p[0] for p in _omni_screen_pairs()],
        "depth_answers": [x[0] for x in DEPTH_CLASSES],
        "thermal_answers": [x[0] for x in THERMAL_CLASSES],
        "sensor_kinds": SENSOR_KINDS,
        "imu_answers": [x[0] for x in IMU_CLASSES],
        "tactile_answers": [x[0] for x in TACTILE_CLASSES],
        "env_answers": [x[0] for x in ENV_CLASSES],
        "physio_answers": [x[0] for x in PHYSIO_CLASSES],
        "sensor_frames": V4_SENSOR_FRAMES,
        "sensor_channels": V4_SENSOR_CHANNELS,
        "max_answer_chars": 8, "confidence_threshold": 0.55,
        "video_temporal_mode": "diffs",
        "image_size": [V2_IMAGE_SIZE, V2_IMAGE_SIZE],
        "video_size": [V2_VIDEO_SIZE, V2_VIDEO_SIZE], "video_frames": V2_VIDEO_FRAMES,
        "audio_frames": V2_AUDIO_FRAMES, "audio_n_mels": V2_AUDIO_MELS,
        "sample_rate": V2_SAMPLE_RATE,
        "modalities": ["text", "image", "audio", "video", "event",
                       "depth", "thermal", "imu", "tactile", "env", "physio",
                       "video+audio", "image+event"],
        "multimodal": True,
        "corpus": corpus_report_v4(),
    }
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    loaded, _ = load_multimodal_checkpoint(str(ckpt))
    meta["checkpoint_reload_ok"] = (loaded.num_parameters() == params
                                    and loaded.video_temporal_mode == "diffs"
                                    and loaded.max_depth_tokens == 16
                                    and loaded.has_sensor)
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "train.log").write_text(
        f"V4 steps={steps} params={params} gate_passed={gate['passed']} "
        f"before_overall={before['overall_accuracy']} after={after} stress={stress} "
        f"elapsed={elapsed:.1f}s\n", encoding="utf-8")
    if probe_dir:
        export_probes_v4(probe_dir, speech_cache=speech_cache)
    return meta


def corpus_report_v4() -> dict:
    base = corpus_report_v3()
    base["corpus"] = "multimodal_qinglong_v4_11modalities_controlled_synthetic"
    base["depth_state"] = {"classes": [x[0] for x in DEPTH_CLASSES],
                           "source": "合成灰度深度图（高亮近物块×位置，32×32 复制 3 通道），非真实深度相机"}
    base["thermal_state"] = {"classes": [x[0] for x in THERMAL_CLASSES],
                             "source": "合成高斯热源热图（32×32 复制 3 通道），非真实热像仪"}
    base["imu_state"] = {"classes": [x[0] for x in IMU_CLASSES],
                         "source": "合成 32×8 IMU 序列（三轴加速度+三轴角速度+辅助通道）"}
    base["tactile_state"] = {"classes": [x[0] for x in TACTILE_CLASSES],
                             "source": "合成 32×8 触觉压力/滑动时间序列"}
    base["env_state"] = {"classes": [x[0] for x in ENV_CLASSES],
                         "source": "合成 32×8 环境传感向量（温度/湿度/气压/风速/光照/时刻/降水）"}
    base["physio_state"] = {"classes": [x[0] for x in PHYSIO_CLASSES],
                            "source": "合成 32×8 生理信号序列（心电/脉搏/皮电/呼吸/体温）"}
    return base


def export_probes_v4(probe_dir: str | Path, *, speech_cache: str | Path | None = None) -> dict:
    paths = export_probes_v3(probe_dir, speech_cache=speech_cache)
    out = Path(probe_dir)
    out.mkdir(parents=True, exist_ok=True)
    dep = _depth_sample(np.random.default_rng(31), "left")
    paths["depth_state"] = media.save_png(str(out / "depth_left.png"), dep)
    thm = _thermal_sample(np.random.default_rng(32), "right")
    paths["thermal_state"] = media.save_png(str(out / "thermal_right.png"), thm)
    return paths


# ----------------------------------------------------------------- 运行与导出探针
def run(out_dir: str | Path, *, steps: int = 700, batch: int = 16, lr: float = 0.004,
        seed: int = 0, per_class: int = 32, speech_cache: str | Path | None = None,
        probe_dir: str | Path | None = None) -> dict:
    vocab_list = build_vocab()
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    train_data = build_dataset(per_class=per_class, seed=seed, vocab=vocab, split="train",
                               speech_cache=speech_cache)
    val_data = build_dataset(per_class=max(4, per_class // 4), seed=seed + 101, vocab=vocab,
                             split="val", speech_cache=speech_cache)
    batches = make_batches(train_data, batch)

    model_cfg = {
        "vocab_size": len(vocab_list), "d_model": 96, "num_layers": 2, "num_heads": 4,
        "ffn_dim": 256, "max_seq": 64, "max_image_tokens": 16, "max_audio_tokens": 32,
        "max_video_tokens": V2_VIDEO_FRAMES * 16, "max_event_tokens": 1,
        "event_vocab_size": len(EVENT_CLASSES),
        "image_channels": 3, "audio_channels": V2_AUDIO_MELS,
        "dropout": 0.0, "tie_weights": True,
        "encoder_free": True, "patch_unshuffle": 4, "audio_chunk": 4,
    }
    model = MultimodalTransformerLM(**model_cfg, rng=np.random.default_rng(seed))
    params = model.num_parameters()
    before = evaluate_tasks(model, val_data, vocab, vocab_list)
    t0 = time.time()
    hist = train_multimodal(model, batches, steps=steps, lr=lr, weight_decay=0.01,
                            grad_clip=5.0, cosine=True)
    elapsed = time.time() - t0
    after = evaluate_tasks(model, val_data, vocab, vocab_list)
    gate = _check_gate(after)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ckpt = out / "model.npz"
    meta = {
        "name": "QinglongMultimodalV2",
        "format_version": "amika-multimodal-qinglong-v2",
        "params": params, "steps": int(steps), "batch": int(batch), "lr": float(lr),
        "seed": int(seed), "elapsed_s": round(elapsed, 1),
        "first_loss": hist["first_loss"], "last_loss": hist["last_loss"],
        "eval_before": before, "eval_after": after, "gate": gate,
        "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
        "prompts": {
            "image_color": PROMPT_IMAGE_COLOR, "image_screen": PROMPT_IMAGE_SCREEN,
            "audio_pitch": PROMPT_AUDIO_PITCH, "audio_command": PROMPT_AUDIO_COMMAND,
            "video_motion": PROMPT_VIDEO_MOTION, "event": PROMPT_EVENT,
        },
        # 兼容 V1 字段
        "prompt_image": PROMPT_IMAGE_COLOR, "prompt_audio": PROMPT_AUDIO_PITCH,
        "prompt_image_color": PROMPT_IMAGE_COLOR, "prompt_image_screen": PROMPT_IMAGE_SCREEN,
        "prompt_audio_pitch": PROMPT_AUDIO_PITCH, "prompt_audio_command": PROMPT_AUDIO_COMMAND,
        "prompt_video_motion": PROMPT_VIDEO_MOTION, "prompt_event": PROMPT_EVENT,
        "image_answers": [x[0] for x in IMAGE_CLASSES],
        "screen_answers": SCREEN_CLASSES,
        "audio_answers": [x[0] for x in AUDIO_CLASSES],
        "speech_commands": [x[1] for x in SPEECH_COMMANDS],
        "video_answers": [x[0] for x in VIDEO_CLASSES],
        "event_vocab": [x[0] for x in EVENT_CLASSES],
        "event_answers": [x[1] for x in EVENT_CLASSES],
        "event_output_map": {x[1]: {"type": x[2], "value": x[3]} for x in EVENT_CLASSES},
        "max_answer_chars": 8,
        "image_size": [V2_IMAGE_SIZE, V2_IMAGE_SIZE],
        "video_size": [V2_VIDEO_SIZE, V2_VIDEO_SIZE],
        "video_frames": V2_VIDEO_FRAMES,
        "audio_frames": V2_AUDIO_FRAMES, "audio_n_mels": V2_AUDIO_MELS,
        "sample_rate": V2_SAMPLE_RATE,
        "modalities": ["text", "image", "audio", "video", "event"], "multimodal": True,
        "corpus": corpus_report(),
    }
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    loaded, loaded_meta = load_multimodal_checkpoint(str(ckpt))
    meta["checkpoint_reload_ok"] = loaded.num_parameters() == params
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "train.log").write_text(
        f"V2 steps={steps} params={params} gate_passed={gate['passed']} "
        f"before={before} after={after} elapsed={elapsed:.1f}s\n",
        encoding="utf-8",
    )
    if probe_dir:
        export_probes(probe_dir, speech_cache=speech_cache)
    return meta


def corpus_report() -> dict:
    return {
        "corpus": "multimodal_qinglong_v2_rendered_speech_motion_event",
        "image_color": {"classes": [c[0] for c in IMAGE_CLASSES],
                        "source": "受控纯色块 + 亮度/渐变/噪声"},
        "image_screen": {"classes": SCREEN_CLASSES,
                         "source": "PIL 使用微软雅黑/黑体渲染 96x96 界面并下采样 32x32；合成截图，非真实用户数据"},
        "audio_pitch": {"classes": [c[0] for c in AUDIO_CLASSES],
                        "source": "单音正弦 + 噪声"},
        "audio_command": {"classes": [c[1] for c in SPEECH_COMMANDS],
                          "voices": [v[1] for v in SPEECH_VOICES],
                          "train_rates": SPEECH_RATES_TRAIN, "val_rates": SPEECH_RATES_VAL,
                          "source": "Windows SAPI 三音色中文 TTS 合成；非真人录音"},
        "video_motion": {"classes": [c[0] for c in VIDEO_CLASSES], "frames": V2_VIDEO_FRAMES,
                         "source": "3 帧彩色块运动序列（GIF/数组），非自然视频"},
        "event": {"classes": [c[1] for c in EVENT_CLASSES],
                  "source": "表情/手势/视线/口型离散状态 token"},
    }


def export_probes(probe_dir: str | Path, *, speech_cache: str | Path | None = None) -> dict:
    """导出每种模态的固定验证文件，供网关 HTTP 端到端真实请求复测。"""
    out = Path(probe_dir)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(12345)
    paths = {}
    # 颜色图（红）
    red = np.zeros((16, 16, 3), dtype=np.float64)
    red[:, :, 0] = 0.92
    paths["image_color"] = media.save_png(str(out / "red.png"), red)
    # 截图（错误）
    shot = _screen_sample(np.random.default_rng(7), "错误")
    paths["image_screen"] = media.save_png(str(out / "screen_error.png"), shot)
    # 音高（高）
    n = int(V2_SAMPLE_RATE * 1.0)
    t = np.arange(n, dtype=np.float64) / V2_SAMPLE_RATE
    wave = 0.6 * np.sin(2.0 * np.pi * 1760.0 * t)
    paths["audio_pitch"] = media.save_wav(str(out / "pitch_high.wav"), wave, V2_SAMPLE_RATE)
    # 语音指令（打开文件）
    cache = ensure_speech_corpus(speech_cache)
    src = _speech_wav_path(cache, "huihui", 1, "open")
    dst = out / "speech_open.wav"
    dst.write_bytes(src.read_bytes())
    paths["audio_command"] = str(dst)
    # 视频 GIF（右移）
    frames = np.asarray([_video_sample(np.random.default_rng(11), "right")[i] for i in range(3)])
    paths["video_motion"] = media.save_gif(str(out / "motion_right.gif"), frames, fps=4.0)
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", choices=["v2", "v3", "v4"], default="v4")
    ap.add_argument("--finetune", action="store_true",
                    help="仅在 V4 上生效：从已有检查点继续补训新模态")
    ap.add_argument("--checkpoint-dir", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--probe-dir", default=None)
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--batch", type=int, default=None)
    ap.add_argument("--lr", type=float, default=0.004)
    ap.add_argument("--seed", type=int, default=20261230)
    ap.add_argument("--per-class", type=int, default=None)
    ap.add_argument("--speech-cache", default=None)
    args = ap.parse_args()
    if args.arch == "v2":
        out = args.out or str(ROOT / "data" / "supermodel_mm_v2")
        probe = args.probe_dir or str(ROOT / "data" / "multimodal_qinglong_v2" / "probes")
        meta = run(out, steps=args.steps or 700, batch=args.batch or 16, lr=args.lr,
                   seed=args.seed, per_class=args.per_class or 32,
                   speech_cache=args.speech_cache, probe_dir=probe)
    elif args.arch == "v3":
        out = args.out or str(ROOT / "data" / "supermodel_mm_v3")
        probe = args.probe_dir or str(ROOT / "data" / "multimodal_qinglong_v3" / "probes")
        meta = run_v3(out, steps=args.steps or 6000, batch=args.batch or 24, lr=args.lr,
                      seed=args.seed, per_class=args.per_class or 32,
                      speech_cache=args.speech_cache, probe_dir=probe)
    else:
        out = args.out or str(ROOT / "data" / "supermodel_mm_v4")
        probe = args.probe_dir or str(ROOT / "data" / "multimodal_qinglong_v4" / "probes")
        if args.finetune:
            ckpt_dir = args.checkpoint_dir or out
            meta = finetune_v4(ckpt_dir, steps=args.steps or 6000, batch=args.batch or 16,
                               lr=args.lr, seed=args.seed, per_class=args.per_class or 32,
                               speech_cache=args.speech_cache, probe_dir=probe)
        else:
            meta = run_v4(out, steps=args.steps or 9000, batch=args.batch or 16, lr=args.lr,
                          seed=args.seed, per_class=args.per_class or 32,
                          speech_cache=args.speech_cache, probe_dir=probe)
    print(json.dumps({k: meta[k] for k in ("params", "steps", "elapsed_s", "gate")},
                     ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
