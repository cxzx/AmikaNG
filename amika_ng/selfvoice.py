"""Amika 自研兜底语音合成引擎（0.25.0，纯标准库，无 Piper / Windows SAPI 依赖）。

定位：当系统没有 Piper、也没有 Windows 原生语音（Linux/精简系统/ARM/容器）时，
仍能用自研「共振峰合成」产出可播放的语音化音频，保证 TTS 链路不断。

诚实边界：
    这不是神经声学大模型，不追求真人级可懂度；它把文本按字符/音节映射成
    元音共振峰 + 声门脉冲 + 辅音噪声 + 四声/陈述语调，属于机器人式辅助发音。
    有 Piper 或系统原声时仍优先使用高保真引擎；本引擎只做最终兜底，
    并可用 VoiceBank 的自研 DSP 再变声成所选音色。
"""
from __future__ import annotations
from . import selfwin

import math
import os
import random
import struct
import sys
import time
import wave
from pathlib import Path
from typing import Optional

SR = 16000

# 元音共振峰（F1, F2, F3），单位 Hz
_VOWELS: dict[str, tuple[float, float, float]] = {
    "a": (730.0, 1090.0, 2440.0),
    "e": (530.0, 1840.0, 2480.0),
    "i": (270.0, 2290.0, 3010.0),
    "o": (570.0, 840.0, 2410.0),
    "u": (300.0, 870.0, 2240.0),
    "v": (300.0, 2100.0, 2500.0),
}
_VOWEL_ORDER = ("a", "e", "i", "o", "u", "v")

# 拉丁字母到音节单元（极简 grapheme → vowel 映射）
_LATIN_VOWEL = {"a": "a", "e": "e", "i": "i", "o": "o", "u": "u", "y": "i", "v": "v"}
_LATIN_CONSONANT = set("bcdfghjklmnpqrstwxz")


def _is_cjk(ch: str) -> bool:
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF) or (0x3400 <= o <= 0x4DBF) or (0xF900 <= o <= 0xFAFF)


def _noise_burst(rng: random.Random, ms: float, *, amp: float, center: float, sr: int = SR) -> list[float]:
    n = max(1, int(sr * ms / 1000.0))
    out: list[float] = []
    # 简单高通/带通近似：一阶差分噪声 + 衰减包络
    prev = 0.0
    for i in range(n):
        x = rng.uniform(-1.0, 1.0)
        y = x - 0.72 * prev
        prev = x
        env = math.exp(-4.0 * (i / max(1, n - 1)))
        out.append(amp * env * y * (1.0 if center >= 2500 else 0.7))
    return out


def _syllable(vowel: str, *, ms: float = 110.0, f0_start: float = 125.0, f0_end: float = 125.0,
              amp: float = 0.32, onset: Optional[str] = None, rng: Optional[random.Random] = None,
              sr: int = SR) -> list[float]:
    """合成一个元音音节（加可选辅音起音）：加法谐波近似共振峰包络。"""
    rng = rng or random.Random(0)
    f1, f2, f3 = _VOWELS.get(vowel, _VOWELS["a"])
    n = max(1, int(sr * ms / 1000.0))
    # 每个谐波的共振峰增益（权重）
    max_h = max(1, int(5200.0 / max(60.0, f0_start)))
    harmonics = []
    for k in range(1, max_h + 1):
        fk = k * f0_start
        w = (1.0 / (1.0 + ((fk - f1) / 95.0) ** 4)
             + 0.70 / (1.0 + ((fk - f2) / 130.0) ** 4)
             + 0.42 / (1.0 + ((fk - f3) / 190.0) ** 4)
             + 0.10 / (1.0 + ((fk - 3500.0) / 1800.0) ** 2))
        # 高频衰减与整体谐波衰减
        w *= (1.0 / (1.0 + (fk / 4200.0) ** 2)) * (1.0 / (k ** 0.55))
        if w > 1e-5:
            harmonics.append((k, w))
    out: list[float] = []
    phase = 0.0
    for i in range(n):
        t = i / max(1, n - 1)
        f0 = f0_start + (f0_end - f0_start) * t
        phase += 2.0 * math.pi * f0 / sr
        s = 0.0
        for k, w in harmonics:
            s += w * math.sin(k * phase)
        # 包络：起音 12ms，收音 22ms
        a_ms = 12.0
        r_ms = 22.0
        t_ms = i * 1000.0 / sr
        env = 1.0
        if t_ms < a_ms:
            env = t_ms / a_ms
        rem = (n - i) * 1000.0 / sr
        if rem < r_ms:
            env = min(env, rem / r_ms)
        out.append(amp * 0.55 * env * s)
    if onset:
        if onset in ("s", "sh", "z", "zh", "c", "ch", "f", "h", "x"):
            out = [0.0] * 0 + out
            out = _noise_burst(rng, 22.0, amp=amp * 0.45, center=3200.0) + out
        else:
            out = _noise_burst(rng, 8.0, amp=amp * 0.5, center=1500.0) + out
    return out


def _tone_contour(ch: str, base: float) -> tuple[float, float]:
    tone = (ord(ch) % 4) if ch else 0
    if tone == 0:  # 阴平：高平
        return base * 1.10, base * 1.08
    if tone == 1:  # 阳平：上升
        return base * 0.96, base * 1.16
    if tone == 2:  # 上声：低降升（简化为 dip）
        return base * 0.94, base * 0.90
    return base * 1.14, base * 0.88  # 去声：下降


def _speech_plan(text: str) -> list[tuple[str, str, float]]:
    """把文本切成 (vowel, onset, duration_ms) 单元；标点/空白转静音 None。"""
    plan: list[tuple[str, str, float]] = []
    pending_onset = ""
    for ch in str(text or ""):
        if ch in "，,、；;：:":
            plan.append(("", "", 120.0))
            pending_onset = ""
        elif ch in "。！？!?.":
            plan.append(("", "", 230.0))
            pending_onset = ""
        elif ch in " \t\r\n":
            plan.append(("", "", 70.0))
            pending_onset = ""
        elif _is_cjk(ch):
            code = ord(ch)
            vowel = _VOWEL_ORDER[(code // 7) % len(_VOWEL_ORDER)]
            onset = "s" if (code % 5 == 0) else ("h" if code % 5 == 1 else "")
            plan.append((vowel, pending_onset or onset, 105.0 + (code % 3) * 12.0))
            pending_onset = ""
        else:
            low = ch.lower()
            if low in _LATIN_VOWEL:
                plan.append((_LATIN_VOWEL[low], pending_onset, 92.0))
                pending_onset = ""
            elif low in _LATIN_CONSONANT:
                pending_onset = pending_onset or low
            elif low.isdigit():
                plan.append(("i", "", 85.0))
    if not plan and str(text or "").strip():
        plan.append(("a", "", 100.0))
    return plan


def synthesize_samples(text: str, *, lang: str = "zh-CN", base_f0: float = 125.0,
                       voice_pitch: float = 0.0, sr: int = SR) -> list[float]:
    """自研共振峰合成：返回 [-1, 1] 浮点采样。"""
    del lang
    rng = random.Random(20261220)
    f0_base = base_f0 * (2.0 ** (float(voice_pitch or 0.0) / 12.0))
    out: list[float] = []
    for vowel, onset, ms in _speech_plan(text):
        if not vowel:
            out.extend([0.0] * int(sr * ms / 1000.0))
            continue
        # 每个音节音高轻微漂移，避免机械平调
        drift = 1.0 + ((len(out) // 97) % 5 - 2) * 0.012
        f0s, f0e = _tone_contour("道" if vowel else "啊", f0_base * drift)
        out.extend(_syllable(vowel, ms=ms, f0_start=f0s, f0_end=f0e,
                             onset=onset or None, rng=rng, sr=sr))
    if not out:
        out = [0.0] * int(sr * 0.1)
    # 峰值归一，避免削波
    peak = max(1e-9, max(abs(x) for x in out))
    gain = 0.9 / peak if peak > 0.9 else 1.0
    if gain != 1.0:
        out = [x * gain for x in out]
    return out


def write_wav(path: str | Path, samples: list[float], sr: int = SR) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    frames = bytearray()
    for x in samples:
        v = int(max(-1.0, min(1.0, x)) * 32767.0)
        frames.extend(struct.pack("<h", v))
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(bytes(frames))
    return p


class SelfVoiceTts:
    """自研兜底 TTS，接口与 PiperTts / WindowsNativeTts 兼容。"""

    name = "amika-self-formant"

    def __init__(self, *, voice: Optional[str] = None, config: Optional[dict] = None,
                 cache_dir: Optional[str | Path] = None, sr: int = SR):
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.config = config or {}
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.sr = int(sr or SR)

    def available(self, lang: str = "zh-CN") -> bool:
        del lang
        return True

    def available_languages(self) -> list[str]:
        return ["zh-CN", "en-US", "ru-RU", "yue", "auto"]

    def _out_path(self, out_wav: Optional[str | Path]) -> Path:
        if out_wav:
            return Path(out_wav)
        base = self.cache_dir or Path(os.environ.get("TEMP") or "/tmp") / "amika_self_tts"
        base.mkdir(parents=True, exist_ok=True)
        return base / f"self_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}.wav"

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   use_cache: bool = True, rate: Optional[int] = None, voice: Optional[str] = None) -> Path:
        del use_cache, rate
        t = str(text or "").strip()
        if not t:
            raise ValueError("要合成的文本为空")
        vb_voice = self.voicebank_voice if voice is None else str(voice or "").strip()
        # 若选了音色库音色，取它的音高偏移作为基频，再由 VoiceBank 做完整 DSP（避免双重变调）
        pitch = 0.0
        voice_id = vb_voice
        if vb_voice:
            try:
                from . import voicebank as _vb
                prof = _vb.resolve_voice(vb_voice, self.config or None)
                if prof:
                    voice_id = str(prof.get("id") or vb_voice)
                    pitch = float(prof.get("pitch_semitones") or 0.0)
                    # 自研引擎内部只借音高选基频，完整音色由后处理完成
                    pitch = 0.0
            except Exception:
                prof = None
        base_f0 = 125.0
        if vb_voice:
            try:
                from . import voicebank as _vb
                prof = _vb.resolve_voice(vb_voice, self.config or None) or {}
                p = float(prof.get("pitch_semitones") or 0.0)
                # 仅用一半音高偏移调基频，剩下交给 VoiceBank DSP 变声
                base_f0 = 125.0 * (2.0 ** ((p * 0.5) / 12.0))
            except Exception:
                pass
        samples = synthesize_samples(t, lang=lang, base_f0=base_f0, sr=self.sr)
        path = write_wav(self._out_path(out_wav), samples, self.sr)
        if voice_id:
            try:
                from . import voicebank as _vb
                _vb.apply_wav_inplace(path, voice_id, config=self.config or None)
            except Exception:
                pass
        return path

    def speak(self, text: str, lang: str = "zh-CN", *, voice: Optional[str] = None) -> Path:
        path = self.synthesize(text, lang, voice=voice)
        try:
            if sys.platform.startswith("win"):
                selfwin.play_sound(path, async_=False)
            else:
                import subprocess
                for cmd in (["aplay", "-q", str(path)], ["paplay", str(path)]):
                    try:
                        subprocess.run(cmd, check=False, timeout=120)
                        break
                    except FileNotFoundError:
                        continue
        except Exception:
            pass
        return path


def selfvoice_status() -> dict:
    return {
        "ok": True, "engine": "amika-self-formant", "pure_stdlib": True,
        "description": "自研共振峰兜底 TTS：无 Piper、无 Windows 语音、无网络也可合成可播放音频",
        "sample_rate": SR,
        "boundary": "机器人式辅助发音，可懂度低于神经 TTS；作为最终兜底，不替代高保真引擎。",
    }


__all__ = ["SelfVoiceTts", "synthesize_samples", "write_wav", "selfvoice_status", "SR"]
