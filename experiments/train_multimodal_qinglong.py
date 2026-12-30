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
def _video_sample(rng: np.random.Generator, direction: str) -> np.ndarray:
    h = w = V2_VIDEO_SIZE
    f = V2_VIDEO_FRAMES
    bg_level = float(rng.uniform(0.06, 0.16))
    bg = bg_level + rng.normal(0.0, 0.015, size=(f, h, w, 3))
    color = rng.uniform(0.55, 1.0, size=3)
    color = np.clip(color, 0.0, 1.0)
    # 4 像素块 + 16x16 画面正好落在 patch_unshuffle=4 的 4x4 patch 格上，
    # 三帧沿方向依次占据 4/8/12 三个不同 patch，保证时序运动信号可学。
    block = 4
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
    ap.add_argument("--out", default=str(ROOT / "data" / "supermodel_mm_v2"))
    ap.add_argument("--probe-dir", default=str(ROOT / "data" / "multimodal_qinglong_v2" / "probes"))
    ap.add_argument("--steps", type=int, default=700)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--lr", type=float, default=0.004)
    ap.add_argument("--seed", type=int, default=20261230)
    ap.add_argument("--per-class", type=int, default=32)
    ap.add_argument("--speech-cache", default=None)
    args = ap.parse_args()
    meta = run(args.out, steps=args.steps, batch=args.batch, lr=args.lr,
               seed=args.seed, per_class=args.per_class, speech_cache=args.speech_cache,
               probe_dir=args.probe_dir)
    print(json.dumps({k: meta[k] for k in ("params", "steps", "elapsed_s", "eval_after", "gate")},
                     ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
