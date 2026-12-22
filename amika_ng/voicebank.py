"""自研音色库 VoiceBank（0.25.0，纯标准库）。

目标：不依赖 llama.cpp / Piper / 第三方 TTS 模型，也能让 AmikaNG 更换音色、
编译参考音色、从语音包资料中提取声音特征并生成自有音色。

组成：
1. 内置参数化音色：东方青龙·小龙女、茉莉系列、萌娃、少年、播音旁白、男声、长者、
   以及参考开源 TTS 社区常见分类自研的「自然女声 / 温暖男声」。
2. 参考音色编译：读取 WAV / 原始 PCM，分析基频（自相关）、亮度（过零率）、
   低频能量、气声比例与 24 段频谱，编译成自研 `.amvoice` 容器（魔数 AMVOX1 +
   JSON 画像 + 浮点系数），可随时加载、删除、复用。
3. 上传语音包导入：解析 zip/目录中的 pcvoicedata.dat、voice_list 等 zlib/JSON/CSV
   元数据，提取音色名称并映射到自研参数化音色；不复制第三方专有音频或模型，
   只把「御姐/甜声/活力/知性/童声/男声」等听感描述编译成本项目自有 DSP 参数。
4. 自研 DSP 变声：线性重采样变调 + WSOLA 重叠相加保持时长 + 低/高频搁架均衡 +
   气声与轻微颤音，对 Windows 原生 TTS / Piper / VoiceStudio 回退的 WAV 做后处理。

边界说明：音色是参数化自研合成，不是任何第三方专有模型的权重；无法保证与参考录音
逐样本一致，但能稳定改变音高、亮度、温暖度、气声与语速，形成可区分的音色家族。
"""
from __future__ import annotations

import array
import csv
import hashlib
import io
import json
import math
import os
import random
import re
import struct
import tempfile
import time
import wave
import zipfile
import zlib
from pathlib import Path
from typing import Any, Iterable, Optional

MAGIC = b"AMVOX1\x00\x00"
VOICE_EXT = ".amvoice"

# --------------------------------------------------------------------------- 内置音色
# pitch: 半音偏移（正=更高）；brightness: -1..1 高频亮度；warmth: -1..1 低频温暖度；
# breath: 0..1 气声；rate: 语速倍率；vibrato: 颤音幅度（相对采样率的小数）
BUILTIN_VOICES: list[dict[str, Any]] = [
    {
        "id": "longnv", "name": "东方青龙 · 小龙女", "aliases": ["小龙女", "龙女", "默认", "longnv"],
        "description": "AmikaNG 默认音色：清润、略带气声的东方青龙女声",
        "pitch": 1.8, "brightness": 0.10, "warmth": 0.26, "breath": 0.06, "rate": 1.0,
        "vibrato": 0.0, "gain": 0.92, "source": "builtin", "family": "东方青龙",
    },
    {
        "id": "moli_yujie", "name": "茉莉 · 御姐", "aliases": ["茉莉御姐", "御姐", "moli_yujie", "御女茉莉"],
        "description": "偏低沉、温暖、有距离感的御姐声线（参考语音包听感分类自研）",
        "pitch": -2.6, "brightness": 0.06, "warmth": 0.36, "breath": 0.12, "rate": 0.98,
        "vibrato": 0.0, "gain": 0.92, "source": "builtin", "family": "茉莉",
    },
    {
        "id": "moli_tianmei", "name": "茉莉 · 甜声", "aliases": ["茉莉甜声", "甜声", "甜美", "moli_tianmei"],
        "description": "明亮、轻快、尾音柔和的甜美女声",
        "pitch": 3.2, "brightness": 0.30, "warmth": 0.14, "breath": 0.08, "rate": 1.02,
        "vibrato": 0.0, "gain": 0.90, "source": "builtin", "family": "茉莉",
    },
    {
        "id": "moli_zhixing", "name": "茉莉 · 知性", "aliases": ["茉莉知性", "知性", "moli_zhixing"],
        "description": "平稳、清晰的知性女声，适合讲解与播报",
        "pitch": -0.8, "brightness": 0.10, "warmth": 0.30, "breath": 0.06, "rate": 0.97,
        "vibrato": 0.0, "gain": 0.92, "source": "builtin", "family": "茉莉",
    },
    {
        "id": "moli_huoli", "name": "茉莉 · 活力", "aliases": ["茉莉活力", "活力", "moli_huoli"],
        "description": "节奏明快、明亮靠前的活力女声",
        "pitch": 1.3, "brightness": 0.26, "warmth": 0.12, "breath": 0.04, "rate": 1.08,
        "vibrato": 0.0, "gain": 0.90, "source": "builtin", "family": "茉莉",
    },
    {
        "id": "moli_rouhe", "name": "茉莉 · 柔和", "aliases": ["茉莉柔和", "柔和", "moli_rouhe"],
        "description": "轻柔、低刺激的柔和女声，适合长时间陪伴",
        "pitch": -0.3, "brightness": 0.08, "warmth": 0.40, "breath": 0.15, "rate": 0.96,
        "vibrato": 0.0, "gain": 0.90, "source": "builtin", "family": "茉莉",
    },
    {
        "id": "mengwa", "name": "萌娃 · 童声", "aliases": ["萌娃", "童声", "mengwa", "萌娃童声"],
        "description": "高音高、明亮俏皮的童声（参考萌娃语音包听感描述自研）",
        "pitch": 5.0, "brightness": 0.34, "warmth": 0.06, "breath": 0.05, "rate": 1.05,
        "vibrato": 0.0, "gain": 0.88, "source": "builtin", "family": "萌娃",
    },
    {
        "id": "shaonian", "name": "清朗 · 少年声", "aliases": ["少年", "少年声", "shaonian"],
        "description": "干净、清亮、略带少年感的声线",
        "pitch": 0.4, "brightness": 0.28, "warmth": 0.08, "breath": 0.03, "rate": 1.01,
        "vibrato": 0.0, "gain": 0.90, "source": "builtin", "family": "清朗",
    },
    {
        "id": "bogao", "name": "沉稳 · 播音旁白", "aliases": ["播音", "旁白", "bogao", "播音旁白"],
        "description": "稳定、低沉的纪录片旁白声线",
        "pitch": -1.8, "brightness": 0.12, "warmth": 0.34, "breath": 0.03, "rate": 0.98,
        "vibrato": 0.0, "gain": 0.94, "source": "builtin", "family": "旁白",
    },
    {
        "id": "qingnian_nan", "name": "青年 · 男声", "aliases": ["男声", "青年男声", "qingnian_nan"],
        "description": "自然偏低音的青年男声",
        "pitch": -4.2, "brightness": 0.05, "warmth": 0.28, "breath": 0.04, "rate": 1.0,
        "vibrato": 0.0, "gain": 0.92, "source": "builtin", "family": "男声",
    },
    {
        "id": "cixiang", "name": "慈祥 · 长者声", "aliases": ["长者", "慈祥", "cixiang"],
        "description": "略慢、略带气声的温和长者声线",
        "pitch": -2.2, "brightness": -0.05, "warmth": 0.46, "breath": 0.18, "rate": 0.93,
        "vibrato": 0.0, "gain": 0.90, "source": "builtin", "family": "长者",
    },
    {
        "id": "open_natural", "name": "开源参考 · 自然女声", "aliases": ["自然女声", "open_natural", "自然"],
        "description": "参考开源 TTS 社区常见“自然女声”分类自研的参数化音色（不含第三方权重）",
        "pitch": 0.6, "brightness": 0.16, "warmth": 0.24, "breath": 0.08, "rate": 1.0,
        "vibrato": 0.0, "gain": 0.92, "source": "open_reference", "family": "开源参考",
    },
    {
        "id": "open_warm_male", "name": "开源参考 · 温暖男声", "aliases": ["温暖男声", "open_warm_male", "暖男声"],
        "description": "参考开源 TTS 社区常见“温暖男声”分类自研的参数化音色（不含第三方权重）",
        "pitch": -3.8, "brightness": 0.04, "warmth": 0.38, "breath": 0.06, "rate": 0.97,
        "vibrato": 0.0, "gain": 0.92, "source": "open_reference", "family": "开源参考",
    },
    {
        "id": "storyteller", "name": "古风 · 说书声", "aliases": ["说书", "古风", "storyteller"],
        "description": "带一点胸腔共鸣的说书/叙事声线",
        "pitch": -1.1, "brightness": 0.07, "warmth": 0.40, "breath": 0.07, "rate": 0.95,
        "vibrato": 0.006, "gain": 0.92, "source": "builtin", "family": "说书",
    },
]

_BUILTIN_BY_ID = {v["id"]: v for v in BUILTIN_VOICES}


# --------------------------------------------------------------------------- 目录与配置
def voicebank_cfg(config: Optional[dict] = None) -> dict:
    raw = (config or {}).get("voicebank") if isinstance(config, dict) else None
    cfg = raw if isinstance(raw, dict) else {}
    return {
        "dir": cfg.get("dir") or "data/voices",
        "voice": cfg.get("voice") or cfg.get("default_voice") or "",
        "normalize_dialect": bool(cfg.get("normalize_dialect", True)),
    }


def voices_dir(config: Optional[dict] = None) -> Path:
    raw = voicebank_cfg(config).get("dir") or "data/voices"
    p = Path(os.path.expanduser(str(raw)))
    if not p.is_absolute():
        p = Path.cwd() / p
    p.mkdir(parents=True, exist_ok=True)
    return p


def bundled_voices_dir() -> Path:
    """随安装包分发的预编译音色目录（amika_ng/assets/voices）。"""
    return Path(__file__).resolve().parent / "assets" / "voices"


def _iter_voice_files(config: Optional[dict] = None) -> list[Path]:
    seen: set[str] = set()
    files: list[Path] = []
    for d in (bundled_voices_dir(), voices_dir(config)):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*" + VOICE_EXT)):
            key = p.name.lower()
            if key in seen:
                continue
            seen.add(key)
            files.append(p)
    return files


def _default_marker(config: Optional[dict] = None) -> Path:
    return voices_dir(config) / "default_voice.json"


def default_voice(config: Optional[dict] = None) -> Optional[dict]:
    """读取默认音色：配置 voicebank.voice 优先，其次 data/voices/default_voice.json。"""
    cfg = voicebank_cfg(config)
    name = str(cfg.get("voice") or "").strip()
    if not name:
        p = _default_marker(config)
        if p.is_file():
            try:
                name = str(json.loads(p.read_text(encoding="utf-8")).get("voice") or "").strip()
            except Exception:
                name = ""
    if not name:
        return None
    return resolve_voice(name, config)


def set_default_voice(name: str, config: Optional[dict] = None) -> dict:
    v = resolve_voice(name, config)
    if not v:
        raise ValueError(f"找不到音色：{name}")
    _default_marker(config).write_text(
        json.dumps({"voice": v["id"], "name": v.get("name", v["id"]),
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return v


# --------------------------------------------------------------------------- .amvoice 容器
def _coeffs_bytes(weights: Iterable[float]) -> bytes:
    arr = array.array("f", [float(x) for x in list(weights)[:64]])
    return struct.pack("<I", len(arr)) + arr.tobytes()


def _read_coeffs(raw: bytes) -> list[float]:
    if len(raw) < 4:
        return []
    n = struct.unpack("<I", raw[:4])[0]
    n = min(n, max(0, (len(raw) - 4) // 4))
    arr = array.array("f")
    arr.frombytes(raw[4:4 + n * 4])
    return [float(x) for x in arr]


def write_amvoice(path: str | Path, profile: dict, weights: Optional[Iterable[float]] = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    prof = dict(profile)
    prof.setdefault("format", "amvoice/1")
    prof.setdefault("created_at", time.strftime("%Y-%m-%d %H:%M:%S"))
    header = json.dumps(prof, ensure_ascii=False, sort_keys=True).encode("utf-8")
    body = MAGIC + struct.pack("<I", len(header)) + header + _coeffs_bytes(weights or [])
    p.write_bytes(body)
    return p


def read_amvoice(path: str | Path) -> tuple[dict, list[float]]:
    p = Path(path)
    raw = p.read_bytes()
    if not raw.startswith(MAGIC) or len(raw) < len(MAGIC) + 4:
        raise ValueError(f"不是有效的 .amvoice 音色文件：{p}")
    n = struct.unpack("<I", raw[len(MAGIC):len(MAGIC) + 4])[0]
    start = len(MAGIC) + 4
    if n <= 0 or start + n > len(raw):
        raise ValueError(f".amvoice 头部损坏：{p}")
    try:
        prof = json.loads(raw[start:start + n].decode("utf-8"))
    except Exception as exc:
        raise ValueError(f".amvoice 画像无法解析：{p}: {exc}") from exc
    if not isinstance(prof, dict):
        raise ValueError(f".amvoice 画像格式错误：{p}")
    prof.setdefault("id", p.stem)
    prof.setdefault("name", prof["id"])
    prof.setdefault("source", "compiled_reference")
    prof["file"] = str(p)
    return prof, _read_coeffs(raw[start + n:])


def _normalize_profile(prof: dict) -> dict:
    out = dict(prof)
    out["pitch"] = _clamp(float(out.get("pitch", 0.0) or 0.0), -9.0, 9.0)
    out["brightness"] = _clamp(float(out.get("brightness", 0.0) or 0.0), -1.0, 1.0)
    out["warmth"] = _clamp(float(out.get("warmth", 0.2) or 0.2), -1.0, 1.0)
    out["breath"] = _clamp(float(out.get("breath", 0.05) or 0.0), 0.0, 1.0)
    out["rate"] = _clamp(float(out.get("rate", 1.0) or 1.0), 0.55, 1.8)
    out["vibrato"] = _clamp(float(out.get("vibrato", 0.0) or 0.0), 0.0, 0.05)
    out["gain"] = _clamp(float(out.get("gain", 0.92) or 0.92), 0.2, 1.0)
    for k in ("id", "name", "description", "source", "family"):
        out[k] = str(out.get(k) or "").strip()
    out["id"] = _safe_id(out["id"]) or _safe_id(out["name"]) or "voice"
    out["name"] = out["name"] or out["id"]
    return out


def _safe_id(value: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(value or "").strip()).strip("_")
    return s[:64]


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else (hi if v > hi else v)


# --------------------------------------------------------------------------- 音色列表与解析
def list_voices(config: Optional[dict] = None, *, include_builtin: bool = True) -> list[dict]:
    rows: list[dict] = []
    if include_builtin:
        for v in BUILTIN_VOICES:
            rows.append(dict(v, builtin=True))
    seen = {r["id"] for r in rows}
    for p in _iter_voice_files(config):
        try:
            prof, _ = read_amvoice(p)
            prof = _normalize_profile(prof)
            if prof["id"] in seen:
                prof["id"] = _safe_id(p.stem) or (prof["id"] + "_2")
            prof["builtin"] = False
            rows.append(prof)
            seen.add(prof["id"])
        except Exception:
            continue
    return rows


def resolve_voice(name: Optional[str], config: Optional[dict] = None) -> Optional[dict]:
    if not name:
        return None
    key = str(name).strip()
    if not key or key.lower() in ("none", "off", "原始", "原声"):
        return None
    low = key.lower()
    for v in BUILTIN_VOICES:
        names = [v["id"], v.get("name", "")] + list(v.get("aliases") or [])
        if any(str(n).lower() == low for n in names if n):
            return _normalize_profile(dict(v, builtin=True))
    # 直接按文件名或画像 id / name / 别名匹配（含随包预编译音色）
    for p in _iter_voice_files(config):
        try:
            prof, _ = read_amvoice(p)
            prof = _normalize_profile(prof)
            names = [p.stem, prof.get("id", ""), prof.get("name", "")] + list(prof.get("aliases") or [])
            if any(str(n).lower() == low for n in names if n):
                prof["builtin"] = False
                return prof
        except Exception:
            continue
    return None


def format_voices(rows: Optional[list[dict]] = None, *, config: Optional[dict] = None) -> str:
    rows = rows if rows is not None else list_voices(config)
    cur = default_voice(config)
    cur_id = cur["id"] if cur else "longnv"
    lines = ["AmikaNG 自研音色库（VoiceBank）："]
    for v in rows:
        mark = " ← 当前" if v["id"] == cur_id else ""
        src = {"builtin": "内置", "open_reference": "开源参考自研", "compiled_reference": "参考音频编译",
               "pack_inspired": "语音包映射自研"}.get(str(v.get("source")), str(v.get("source") or "自研"))
        lines.append(f"  - {v['id']} · {v.get('name', v['id'])} [{src}]：{v.get('description', '')}{mark}")
    lines.append("切换：`/音色 切换 <id或名称>`；试听：`/音色 试听 <文本>`；编译：`amika-ng voicebank compile <wav> --name 我的音色`。")
    return "\n".join(lines)


def voicebank_status(config: Optional[dict] = None) -> dict:
    rows = list_voices(config)
    cur = default_voice(config) or _normalize_profile(dict(_BUILTIN_BY_ID["longnv"]))
    return {
        "ok": True,
        "count": len(rows),
        "builtin": sum(1 for r in rows if r.get("builtin")),
        "compiled": sum(1 for r in rows if not r.get("builtin")),
        "current": cur["id"],
        "current_name": cur.get("name", cur["id"]),
        "dir": str(voices_dir(config)),
        "voices": rows,
    }


# --------------------------------------------------------------------------- 音频分析 / 参考音色编译
def _read_wav(path: str | Path) -> tuple[list[float], int]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"找不到音频文件：{p}")
    if p.suffix.lower() == ".pcm":
        raw = p.read_bytes()
        n = len(raw) // 2
        arr = array.array("h")
        arr.frombytes(raw[:n * 2])
        return [x / 32768.0 for x in arr], 16000
    with wave.open(str(p), "rb") as w:
        ch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        frames = w.readframes(w.getnframes())
    if sw == 1:
        raw = [(b - 128) / 128.0 for b in frames]
    elif sw == 2:
        arr = array.array("h")
        arr.frombytes(frames[:len(frames) // 2 * 2])
        raw = [x / 32768.0 for x in arr]
    elif sw == 4:
        arr = array.array("i")
        arr.frombytes(frames[:len(frames) // 4 * 4])
        raw = [x / 2147483648.0 for x in arr]
    else:
        raise ValueError(f"暂不支持 {sw * 8} 位 WAV，请转为 16 位 PCM WAV")
    if ch > 1:
        mono = []
        for i in range(0, len(raw) - ch + 1, ch):
            mono.append(sum(raw[i:i + ch]) / ch)
        raw = mono
    return raw, int(sr)


def _write_wav(path: str | Path, samples: list[float], sr: int) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    arr = array.array("h", [max(-32767, min(32767, int(round(x * 32767.0)))) for x in samples])
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(arr.tobytes())
    return p


def _estimate_f0(samples: list[float], sr: int, *, fmin: float = 70.0, fmax: float = 420.0) -> float:
    """自相关基频估计（中位数，抗少量噪声）。"""
    if not samples:
        return 0.0
    n = len(samples)
    frame = min(n, max(256, int(sr * 0.045)))
    hop = max(1, frame // 2)
    lag_min = max(2, int(sr / fmax))
    lag_max = min(frame // 2, int(sr / fmin))
    if lag_max <= lag_min:
        return 0.0
    peaks: list[float] = []
    # 最多分析约 60 帧，控制纯 Python 耗时
    step = max(hop, frame // 2)
    for start in range(0, max(0, n - frame), step):
        seg = samples[start:start + frame]
        rms = math.sqrt(sum(x * x for x in seg) / len(seg))
        if rms < 0.005:
            continue
        # 粗略去掉直流
        mean = sum(seg) / len(seg)
        seg = [x - mean for x in seg]
        energy = sum(x * x for x in seg)
        if energy <= 1e-12:
            continue
        best_lag, best_corr = 0, 0.0
        # 粗搜后细搜，节省纯 Python 运算
        for lag in range(lag_min, lag_max + 1, 3):
            c = 0.0
            lim = frame - lag
            for i in range(lim):
                c += seg[i] * seg[i + lag]
            c /= energy
            if c > best_corr:
                best_corr, best_lag = c, lag
        if best_lag and best_corr >= 0.35:
            for lag in range(max(lag_min, best_lag - 2), min(lag_max, best_lag + 2) + 1):
                c = 0.0
                lim = frame - lag
                for i in range(lim):
                    c += seg[i] * seg[i + lag]
                c /= energy
                if c > best_corr:
                    best_corr, best_lag = c, lag
            if best_lag:
                peaks.append(sr / best_lag)
        if len(peaks) >= 40:
            break
    if not peaks:
        return 0.0
    peaks.sort()
    return float(peaks[len(peaks) // 2])


def _spectral_bands(samples: list[float], sr: int, bands: int = 24) -> list[float]:
    """用低成本的频带能量代理（分帧过零率/短时能量分段）近似频谱包络。"""
    if not samples:
        return [0.0] * bands
    # 简单 DFT 在 24 个对数间隔频点上采样（只用前 2048 个样本，控制耗时）
    seg = samples[:min(len(samples), 4096)]
    n = len(seg)
    # 汉宁窗
    wseg = [seg[i] * (0.5 - 0.5 * math.cos(2 * math.pi * i / max(1, n - 1))) for i in range(n)]
    out: list[float] = []
    for b in range(bands):
        f = 80.0 * (11000.0 / 80.0) ** (b / max(1, bands - 1))
        w = 2.0 * math.pi * f / max(1, sr)
        re = im = 0.0
        for i, x in enumerate(wseg):
            ang = w * i
            re += x * math.cos(ang)
            im -= x * math.sin(ang)
        out.append(math.sqrt(re * re + im * im) / max(1, n))
    mx = max(out) or 1.0
    return [round(x / mx, 5) for x in out]


def analyze_audio(path: str | Path) -> dict:
    """分析参考音频：基频、过零率、低频能量比、高频气声比、时长与 24 段频谱。"""
    samples, sr = _read_wav(path)
    if not samples:
        raise ValueError("音频为空")
    n = len(samples)
    f0 = _estimate_f0(samples, sr)
    rms = math.sqrt(sum(x * x for x in samples) / n)
    zc = sum(1 for i in range(1, n) if (samples[i - 1] >= 0) != (samples[i] >= 0))
    zcr = zc / max(1, n)
    # 低通/高通能量代理：一阶低通 250Hz 与 3kHz 高通
    a_lo = 1.0 - math.exp(-2.0 * math.pi * 250.0 / sr)
    a_hi = 1.0 - math.exp(-2.0 * math.pi * 3000.0 / sr)
    lp = hp = el = eh = 0.0
    for x in samples:
        lp += a_lo * (x - lp)
        hp += a_hi * (x - hp)
        el += lp * lp
        eh += (x - hp) * (x - hp)
    total = sum(x * x for x in samples) or 1e-12
    low_ratio = min(1.0, el / total)
    high_ratio = min(1.0, eh / total)
    bands = _spectral_bands(samples, sr)
    return {
        "sample_rate": sr, "duration_s": round(n / sr, 3), "rms": round(rms, 5),
        "f0_hz": round(f0, 2), "zcr": round(zcr, 4),
        "low_ratio": round(low_ratio, 4), "high_ratio": round(high_ratio, 4),
        "bands": bands,
    }


def compile_reference(audio_path: str | Path, name: str, *, voice_id: Optional[str] = None,
                      description: str = "", config: Optional[dict] = None,
                      aliases: Optional[Iterable[str]] = None) -> dict:
    """把参考 WAV/PCM 编译成自研音色 `.amvoice` 并保存到音色目录。"""
    nm = str(name or "").strip()
    if not nm:
        raise ValueError("编译音色需要名称")
    info = analyze_audio(audio_path)
    f0 = float(info.get("f0_hz") or 0.0)
    # 以 190Hz 为中性女声基线，换算半音偏移；无基频时采用中性值
    pitch = 0.0 if f0 <= 0 else _clamp(12.0 * math.log2(f0 / 190.0), -7.5, 7.5)
    brightness = _clamp((float(info["zcr"]) - 0.09) * 3.2 + (float(info["high_ratio"]) - 0.2) * 0.8, -0.5, 0.6)
    warmth = _clamp(0.2 + (float(info["low_ratio"]) - 0.45) * 1.1, -0.4, 0.75)
    breath = _clamp(0.04 + max(0.0, float(info["high_ratio"]) - 0.28) * 0.9, 0.02, 0.35)
    vid = _safe_id(voice_id or ("ref_" + nm))
    if not vid:
        vid = "ref_" + hashlib.sha1(nm.encode("utf-8")).hexdigest()[:8]
    if _BUILTIN_BY_ID.get(vid):
        vid = "ref_" + vid
    profile = _normalize_profile({
        "id": vid, "name": nm, "description": description or f"参考音频《{Path(audio_path).stem}》编译的自研音色",
        "source": "compiled_reference", "family": "参考编译",
        "pitch": round(pitch, 2), "brightness": round(brightness, 3),
        "warmth": round(warmth, 3), "breath": round(breath, 3),
        "rate": 1.0, "vibrato": 0.0, "gain": 0.92,
        "analysis": {k: info[k] for k in ("sample_rate", "duration_s", "rms", "f0_hz", "zcr", "low_ratio", "high_ratio")},
        "aliases": [str(a) for a in (aliases or []) if str(a).strip()],
        "compiled_from": Path(audio_path).name,
    })
    out = voices_dir(config) / f"{profile['id']}{VOICE_EXT}"
    write_amvoice(out, profile, info.get("bands") or [])
    return {"ok": True, "voice": profile, "file": str(out), "analysis": info}


# --------------------------------------------------------------------------- 语音包资料导入
_CLEAN_PACK_RULES: list[tuple[tuple[str, ...], str, str, dict]] = [
    # (关键词, 新 id 后缀, 干净名称, 参数调整)
    (("御女", "御姐", "烧御", "御"), "yujie", "茉莉 · 御姐(语音包映射)", {"pitch": -2.6, "warmth": 0.36, "breath": 0.12}),
    (("嗲", "甜", "抖音"), "tianmei", "茉莉 · 甜声(语音包映射)", {"pitch": 3.2, "brightness": 0.30, "breath": 0.08}),
    (("烧浪", "浪", "活力"), "huoli", "茉莉 · 活力(语音包映射)", {"pitch": 1.3, "brightness": 0.26, "rate": 1.08}),
    (("巨霪", "巨", "柔和"), "rouhe", "茉莉 · 柔和(语音包映射)", {"pitch": -0.3, "warmth": 0.40, "breath": 0.15}),
    (("茉莉", "简", "高阶"), "zhixing", "茉莉 · 知性(语音包映射)", {"pitch": -0.8, "warmth": 0.30, "breath": 0.06}),
    (("萌娃", "mengwa", "童"), "mengwa", "萌娃 · 童声(语音包映射)", {"pitch": 5.0, "brightness": 0.34, "rate": 1.05}),
    (("哥", "男", "老张"), "nansheng", "温暖 · 男声(语音包映射)", {"pitch": -4.0, "warmth": 0.38, "breath": 0.06}),
    (("中英", "主语", "内置"), "zhongying", "中英 · 自然女声(语音包映射)", {"pitch": 0.4, "brightness": 0.16, "warmth": 0.24}),
]


def _decode_meta(raw: bytes) -> str:
    if raw[:2] == b"\x78\x9c" or raw[:2] == b"\x78\xda" or raw[:2] == b"\x78\x01":
        try:
            raw = zlib.decompress(raw)
        except Exception:
            pass
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def _extract_pack_metadata(root: Path) -> dict:
    names: list[str] = []
    audio_files: list[str] = []
    remote_wavs: list[str] = []
    opaque = 0
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        suffix = p.suffix.lower()
        if suffix in (".wav", ".pcm"):
            audio_files.append(str(p))
            continue
        if suffix in (".dat", ".json", ".txt", ".csv") or p.name == "keyword":
            raw = p.read_bytes()
            text = _decode_meta(raw)
            if suffix == ".dat" and text.startswith(("{\n", "{\t", "{")):
                try:
                    obj = json.loads(text)
                    if isinstance(obj, dict):
                        for v in obj.values():
                            if isinstance(v, list):
                                for it in v:
                                    if isinstance(it, dict) and it.get("text"):
                                        names.append(str(it["text"]))
                                    if isinstance(it, dict) and it.get("url", "").endswith(".wav"):
                                        remote_wavs.append(str(it["url"]))
                except Exception:
                    pass
            if "taskid" in text and "name" in text and "," in text:
                try:
                    for row in csv.DictReader(io.StringIO(text)):
                        nm = str(row.get("name") or "").strip()
                        if nm:
                            names.append(nm)
                except Exception:
                    pass
            elif p.name in ("keyword", "tagvalue") and "*" in text:
                for line in text.splitlines():
                    if "*" in line:
                        names.append(line.split("*", 1)[0].strip())
            if p.stat().st_size > 10000 and suffix == ".dat" and ("BDETTS" in text[:64] or "\x00" in text[:200]):
                opaque += 1
    return {"names": list(dict.fromkeys(n for n in names if n and len(n) <= 40)),
            "audio_files": audio_files, "remote_wavs": list(dict.fromkeys(remote_wavs))[:20],
            "opaque_dat": opaque}


def import_pack(pack_path: str | Path, *, config: Optional[dict] = None,
                name_prefix: str = "pack") -> dict:
    """导入上传的音色语音包资料：解析元数据并把听感分类编译为自研 .amvoice 音色。

    - zip 会自动解压到临时目录；目录直接读取；
    - 包内真实 WAV/PCM 会逐个走 compile_reference；
    - 无法纯标准库解码的专有 .dat 不会复制或伪装成音频，只统计并说明；
    - pcvoicedata / voice_list 中的名字按干净分类映射到自研参数（不保留露骨原名）。
    """
    src = Path(pack_path)
    if not src.exists():
        raise FileNotFoundError(f"找不到语音包：{src}")
    tmp: Optional[tempfile.TemporaryDirectory] = None
    try:
        if src.is_file() and src.suffix.lower() == ".zip":
            tmp = tempfile.TemporaryDirectory(prefix="amika_pack_")
            with zipfile.ZipFile(src) as z:
                z.extractall(tmp.name)
            root = Path(tmp.name)
        elif src.is_dir():
            root = src
        else:
            raise ValueError("语音包需要是 zip 或解压后的目录")
        meta = _extract_pack_metadata(root)
        created: list[dict] = []
        mapping_rows: list[dict] = []
        used_ids: set[str] = set()
        # 1) 真实音频参考编译
        for idx, ap in enumerate(meta.get("audio_files") or []):
            try:
                nm = f"{name_prefix}参考{idx + 1}"
                res = compile_reference(ap, nm, config=config)
                created.append(res["voice"])
                used_ids.add(res["voice"]["id"])
            except Exception as exc:
                mapping_rows.append({"source": Path(ap).name, "status": "failed", "error": str(exc)})
        # 2) 元数据名字映射到自研音色
        for raw_name in meta.get("names") or []:
            nm = str(raw_name or "").strip()
            if not nm or len(nm) > 40:
                continue
            hit = None
            for kws, suffix, clean_name, params in _CLEAN_PACK_RULES:
                if any(k.lower() in nm.lower() for k in kws):
                    hit = (suffix, clean_name, params)
                    break
            if not hit:
                continue
            suffix, clean_name, params = hit
            vid = _safe_id(f"{name_prefix}_{suffix}")
            if _BUILTIN_BY_ID.get(vid):
                vid = _safe_id(f"{name_prefix}_pack_{suffix}")
            if vid in used_ids:
                continue
            used_ids.add(vid)
            base = {"id": vid, "name": clean_name,
                    "description": f"由上传语音包中的听感分类“{_sanitize_pack_name(nm)}”映射生成的自研参数化音色（不含第三方音频/模型）",
                    "source": "pack_inspired", "family": "语音包映射",
                    "aliases": [f"{name_prefix}:{suffix}"],
                    "mapped_from": _sanitize_pack_name(nm), "pack_source": src.name}
            base.update(params)
            prof = _normalize_profile(base)
            out = voices_dir(config) / f"{prof['id']}{VOICE_EXT}"
            write_amvoice(out, prof, [])
            created.append(prof)
            mapping_rows.append({"source": _sanitize_pack_name(nm), "voice_id": prof["id"],
                                 "name": prof["name"], "status": "mapped"})
        # 3) 包摘要保存到 voices_dir
        summary = {
            "ok": True, "pack": src.name, "names_found": len(meta.get("names") or []),
            "audio_files": len(meta.get("audio_files") or []),
            "remote_wavs": len(meta.get("remote_wavs") or []),
            "opaque_dat": int(meta.get("opaque_dat") or 0),
            "created": [{"id": v["id"], "name": v["name"], "source": v["source"]} for v in created],
            "mapping": mapping_rows,
            "note": "仅编译自研参数与参考特征；第三方专有音频数据未复制、未解码、未改写为可播放音频。",
        }
        try:
            p = voices_dir(config) / "reference_packs.json"
            old = []
            if p.is_file():
                try:
                    old = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    old = []
            if not isinstance(old, list):
                old = []
            old = [x for x in old if not (isinstance(x, dict) and x.get("pack") == src.name)]
            old.append(summary)
            p.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return summary
    finally:
        if tmp is not None:
            tmp.cleanup()


def _sanitize_pack_name(name: str) -> str:
    """过滤语音包里不雅的营销字眼，只保留中性名称用于展示。"""
    s = str(name or "").strip()
    for bad in ("巨霪", "烧浪", "烧御", "嗲", "淫", "骚", "浪"):
        s = s.replace(bad, "定制")
    return re.sub(r"\s+", " ", s)[:40]


# --------------------------------------------------------------------------- 自研 DSP 变声
def _resample_linear(samples: list[float], ratio: float) -> list[float]:
    if ratio <= 0 or not samples:
        return list(samples)
    if abs(ratio - 1.0) < 1e-4:
        return list(samples)
    out_n = max(1, int(round(len(samples) / ratio)))
    out = [0.0] * out_n
    last = len(samples) - 1
    for i in range(out_n):
        pos = i * ratio
        j = int(pos)
        if j >= last:
            out[i] = samples[last]
        else:
            frac = pos - j
            out[i] = samples[j] * (1.0 - frac) + samples[j + 1] * frac
    return out


def _ola_stretch(samples: list[float], target_len: int, sr: int) -> list[float]:
    """WSOLA 风格重叠相加：把变调后的音频拉伸/压缩回目标时长。"""
    n = len(samples)
    if n == 0 or target_len <= 0:
        return []
    if abs(target_len - n) <= max(4, sr // 200):
        out = list(samples[:target_len])
        if len(out) < target_len:
            out.extend([0.0] * (target_len - len(out)))
        return out
    frame = max(128, int(sr * 0.04))
    if frame % 2:
        frame += 1
    hop_out = frame // 2
    hop_in = (n / float(target_len)) * hop_out
    window = [0.5 - 0.5 * math.cos(2.0 * math.pi * i / max(1, frame - 1)) for i in range(frame)]
    out = [0.0] * (target_len + frame)
    wsum = [0.0] * (target_len + frame)
    search = max(8, int(sr * 0.008))
    step = max(1, search // 16)
    pos_in = 0.0
    pos_out = 0
    prev_tail: Optional[list[float]] = None
    while pos_out < target_len:
        base = int(pos_in)
        if base >= n - 1:
            break
        chosen = base
        if prev_tail is not None and search > 0:
            ov = min(hop_out, len(prev_tail))
            best_score = -1e30
            lo = max(0, base - search)
            hi = min(n - frame, base + search)
            if hi >= lo:
                for cand in range(lo, hi + 1, step):
                    score = 0.0
                    for i in range(ov):
                        if cand + i >= n:
                            break
                        score += samples[cand + i] * prev_tail[i]
                    if score > best_score:
                        best_score, chosen = score, cand
        grain = [samples[chosen + i] if chosen + i < n else 0.0 for i in range(frame)]
        for i in range(frame):
            idx = pos_out + i
            if idx >= len(out):
                break
            out[idx] += grain[i] * window[i]
            wsum[idx] += window[i]
        prev_tail = [samples[chosen + hop_out + i] if chosen + hop_out + i < n else 0.0
                     for i in range(min(hop_out, frame - hop_out))]
        pos_in += hop_in
        pos_out += hop_out
    result = [0.0] * target_len
    for i in range(target_len):
        result[i] = out[i] / wsum[i] if wsum[i] > 1e-4 else 0.0
    return result


def _one_pole_lp(samples: list[float], sr: int, cutoff: float) -> list[float]:
    a = 1.0 - math.exp(-2.0 * math.pi * max(20.0, cutoff) / max(1000, sr))
    y = 0.0
    out = [0.0] * len(samples)
    for i, x in enumerate(samples):
        y += a * (x - y)
        out[i] = y
    return out


def _normalize_peak(samples: list[float], gain: float = 0.92) -> list[float]:
    peak = max((abs(x) for x in samples), default=0.0)
    if peak <= 1e-6:
        return samples
    target = min(0.98, max(0.1, gain)) * 0.98
    k = target / peak
    return [x * k for x in samples]


def process_samples(samples: list[float], sr: int, voice: dict) -> list[float]:
    """对 PCM 浮点样本执行自研变声（音高/共振峰近似 + 均衡 + 气声 + 颤音）。"""
    if not samples:
        return []
    prof = _normalize_profile(voice)
    n = len(samples)
    # 1) 音高：变调后 WSOLA 拉回目标长度；rate 通过目标长度控制语速
    semitones = float(prof["pitch"])
    if prof.get("vibrato"):
        depth = float(prof["vibrato"]) * sr
        vib = prof.get("vibrato_hz", 5.2)
        ratio = 2.0 ** (semitones / 12.0)
        try:
            import math as _m
            shifted = []
            # 对输入做轻微索引调制后再线性重采样
            f0 = float(prof.get("vibrato_hz", 5.2) or 5.2)
            amp = max(0.0, float(prof.get("vibrato") or 0.0)) * sr
            for i in range(max(1, int(n / ratio))):
                pos = i * ratio + amp * _m.sin(2.0 * _m.pi * f0 * (i / sr))
                if pos < 0:
                    pos = 0.0
                j = int(pos)
                if j >= n - 1:
                    shifted.append(samples[-1])
                else:
                    fr = pos - j
                    shifted.append(samples[j] * (1.0 - fr) + samples[j + 1] * fr)
        except Exception:
            shifted = _resample_linear(samples, ratio)
    else:
        ratio = 2.0 ** (semitones / 12.0)
        shifted = _resample_linear(samples, ratio)
    target_len = max(1, int(round(n / max(0.55, float(prof["rate"])))))
    y = _ola_stretch(shifted, target_len, sr)
    # 2) 均衡：温暖度（低频搁架）与亮度（高频搁架）
    if y:
        lp_low = _one_pole_lp(y, sr, 320.0)
        lp_high = _one_pole_lp(y, sr, 3200.0)
        warmth = float(prof["warmth"])
        bright = float(prof["brightness"])
        y = [y[i] + 0.38 * warmth * lp_low[i] + 0.30 * bright * (y[i] - lp_high[i]) for i in range(len(y))]
    # 3) 气声：确定性的高频噪声乘包络
    breath = float(prof["breath"])
    if breath > 0.001 and y:
        rng = random.Random(0x51A7 + len(y))
        a = 1.0 - math.exp(-2.0 * math.pi * 2600.0 / max(1000, sr))
        lp = 0.0
        env = 0.0
        for i in range(len(y)):
            x = y[i]
            lp += a * (x - lp)
            nz = (x - lp) * (0.6 + 0.4 * rng.random())
            env = max(abs(x), env * 0.995)
            y[i] = x + breath * 0.22 * nz * min(1.0, env * 3.0)
    # 4) 峰值归一 & 增益
    return _normalize_peak(y, float(prof["gain"]))


def process_wav(src: str | Path, dst: str | Path, voice: str | dict,
                config: Optional[dict] = None) -> dict:
    """对 WAV 文件执行音色替换，输出到 dst；返回处理信息。"""
    if isinstance(voice, dict):
        prof = _normalize_profile(voice)
    else:
        prof = resolve_voice(str(voice), config)
        if not prof:
            raise ValueError(f"找不到音色：{voice}")
    samples, sr = _read_wav(src)
    out = process_samples(samples, sr, prof)
    _write_wav(dst, out, sr)
    return {"ok": True, "voice": prof["id"], "name": prof.get("name", prof["id"]),
            "audio": str(dst), "src": str(src), "sample_rate": sr,
            "duration_in_s": round(len(samples) / sr, 3), "duration_out_s": round(len(out) / sr, 3),
            "bytes": Path(dst).stat().st_size}


def apply_wav_inplace(path: str | Path, voice: str | dict,
                      config: Optional[dict] = None) -> dict:
    """原地替换 WAV 音色；先写临时文件再原子替换，失败时保留原音频。"""
    p = Path(path)
    tmp = p.with_name(p.name + ".voicebank.tmp.wav")
    try:
        info = process_wav(p, tmp, voice, config)
        os.replace(tmp, p)
        info["audio"] = str(p)
        info["inplace"] = True
        return info
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def apply_to_text_audio(text: str, voice: str, lang: str = "zh-CN", *,
                        out_path: Optional[str | Path] = None,
                        config: Optional[dict] = None) -> dict:
    """用本地 TTS 合成一句话并应用指定自研音色（无需 VoiceStudio）。"""
    from .interpret.tts_native import WindowsNativeTts
    from .interpret.tts import normalize_lang
    prof = resolve_voice(voice, config)
    if not prof:
        raise ValueError(f"找不到音色：{voice}")
    tts = WindowsNativeTts(cache_dir=None)
    used = "windows-native+voicebank"
    try:
        native_ok = bool(tts.available_languages())
    except Exception:
        native_ok = False
    if native_ok:
        try:
            path = tts.synthesize(text, normalize_lang(lang), out_wav=out_path)
        finally:
            try:
                tts.close()
            except Exception:
                pass
    else:
        try:
            tts.close()
        except Exception:
            pass
        used = "amika-self-formant+voicebank"
        try:
            from .selfmodel.speech import SelfSpeechTts
            speech_tts = SelfSpeechTts(voice=None, config=config)
            if speech_tts.available("zh-CN"):
                path = speech_tts.synthesize(text, normalize_lang(lang), out_wav=out_path)
                used = "amika-self-speech-neural+voicebank"
            else:
                speech_tts = None
        except Exception:
            speech_tts = None
        if speech_tts is None:
            from .selfvoice import SelfVoiceTts
            self_tts = SelfVoiceTts(voice=None, config=config)
            path = self_tts.synthesize(text, normalize_lang(lang), out_wav=out_path)
    info = apply_wav_inplace(path, prof, config)
    info["engine"] = used
    return info


__all__ = [
    "BUILTIN_VOICES", "VOICE_EXT", "MAGIC", "voicebank_cfg", "voices_dir", "default_voice",
    "set_default_voice", "write_amvoice", "read_amvoice", "list_voices", "resolve_voice",
    "format_voices", "voicebank_status", "analyze_audio", "compile_reference", "import_pack",
    "bundled_voices_dir", "process_samples", "process_wav", "apply_wav_inplace", "apply_to_text_audio",
]