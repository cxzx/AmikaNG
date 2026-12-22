"""NumPy 主核声音层：Piper/系统 TTS 适配、WAV 包络电平、WinMM 播放与口型同步。

实现由 ``amika_ng.interpret.tts`` 并入 ``amika_ng.selfmodel``；NumPy 声学 TTS 见
``selfmodel.speech`` / ``speech_corpus`` / ``speech_pro``，旧路径保留兼容薄导出。
"""

from __future__ import annotations
from .. import selfwin

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
import zipfile
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..interpret.models import InterpretError

PIPER_RELEASE_URL = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip"
VOICE_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
VOICE_ASSETS = {
    "zh-CN": {
        "model": "zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx",
        "config": "zh/zh_CN/huayan/medium/zh_CN-huayan-medium.onnx.json",
        "filename": "zh_CN-huayan-medium",
    },
    "en-US": {
        "model": "en/en_US/amy/medium/en_US-amy-medium.onnx",
        "config": "en/en_US/amy/medium/en_US-amy-medium.onnx.json",
        "filename": "en_US-amy-medium",
    },
    "ru-RU": {
        "model": "ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx",
        "config": "ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx.json",
        "filename": "ru_RU-irina-medium",
    },
}

ALIASES = {
    "zh": "zh-CN", "zh-cn": "zh-CN", "zh_cn": "zh-CN", "zh-hans": "zh-CN", "chs": "zh-CN",
    "en": "en-US", "en-us": "en-US", "en_gb": "en-US", "eng": "en-US",
    "ru": "ru-RU", "ru-ru": "ru-RU", "ru_ru": "ru-RU", "rus": "ru-RU",
}


class TtsError(InterpretError):
    pass


class TtsUnavailable(TtsError):
    pass


def normalize_lang(lang: str) -> str:
    raw = str(lang or "").strip().replace("_", "-")
    if not raw:
        return "zh-CN"
    low = raw.lower()
    if low in ALIASES:
        return ALIASES[low]
    base = low.split("-")[0]
    return ALIASES.get(base, raw)


def clean_text(text: str) -> str:
    """清理 Markdown / 多余空白，避免 Piper 念出符号。"""
    s = str(text or "")
    s = re.sub(r"```.*?```", " ", s, flags=re.S)
    s = re.sub(r"[*_#`>~]+", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def wav_levels(path: str | Path, fps: int = 20) -> list[float]:
    """从 16 位 WAV 读取约 fps 帧/秒的归一化振幅包络（0..1），用于驱动 Live2D 口型。"""
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.getnframes()
            raw = wf.readframes(frames)
    except Exception:
        return []
    if width != 2 or rate <= 0 or channels <= 0 or not raw:
        return []
    usable = (len(raw) // (2 * channels)) * (2 * channels)
    if usable <= 0:
        return []
    pcm = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32)
    frames = pcm[: (pcm.size // channels) * channels].reshape(-1, channels)
    peak_per_frame = np.max(np.abs(frames), axis=1)
    step_frames = max(1, int(rate / max(1, fps)))
    n_blocks = int(np.ceil(peak_per_frame.size / step_frames))
    pad = n_blocks * step_frames - peak_per_frame.size
    if pad:
        peak_per_frame = np.pad(peak_per_frame, (0, pad), mode="constant")
    blocks = peak_per_frame.reshape(n_blocks, step_frames)
    levels = np.minimum(1.0, (blocks.max(axis=1) / 32768.0) * 1.35)
    return levels.astype(np.float32).tolist()


def _winmm():
    try:
        import ctypes
        return selfwin.d("winmm")
    except Exception:
        return None


def stop_playback() -> None:
    wm = _winmm()
    if wm is not None:
        try:
            wm.PlaySoundW(None, 0, 0)
            return
        except Exception:
            pass
    if os.name == "nt":
        try:
            selfwin.stop_sound()
        except Exception:
            pass


def play_wav(path: str | Path, *, block: bool = True, levels: Optional[list[float]] = None,
             on_level: Optional[Callable[[float], None]] = None,
             stop_event: Optional[threading.Event] = None, fps: int = 20) -> bool:
    """用 Windows WinMM（纯 ctypes）播放 WAV；可选按包络异步回调 on_level 做口型同步。"""
    p = Path(path)
    if not p.is_file():
        return False
    wm = _winmm()
    if wm is None:
        if os.name == "nt":
            try:
                selfwin.play_sound(p, async_=False)
                return True
            except Exception:
                return False
        return False
    SND_FILENAME = 0x00020000
    SND_NODEFAULT = 0x00000002
    SND_ASYNC = 0x0001
    flags = SND_FILENAME | SND_NODEFAULT | (SND_ASYNC if (on_level or not block) else 0)
    ok = False
    try:
        ok = bool(wm.PlaySoundW(str(p), None, flags))
    except Exception:
        ok = False
    if not ok:
        return False
    if not block:
        return True
    env = list(levels or [])
    if not env:
        try:
            with wave.open(str(p), "rb") as wf:
                duration = wf.getnframes() / float(wf.getframerate() or 1)
        except Exception:
            duration = 1.0
        env = [0.55] * max(1, int(duration * fps))
    interval = 1.0 / max(1, fps)
    start = time.monotonic()
    try:
        for level in env:
            if stop_event is not None and stop_event.is_set():
                break
            target = start + interval
            if on_level is not None:
                try:
                    on_level(level)
                except Exception:
                    pass
            now = time.monotonic()
            if now < target:
                time.sleep(min(interval, target - now))
            start = target
        remaining = start + interval - time.monotonic()
        if remaining > 0 and not (stop_event is not None and stop_event.is_set()):
            time.sleep(remaining)
    finally:
        if on_level is not None:
            try:
                on_level(0.0)
            except Exception:
                pass
        try:
            wm.PlaySoundW(None, 0, 0)
        except Exception:
            pass
    return True


def download_file(url: str, dest: str | Path, *, timeout: float = 60.0,
                  on_progress: Optional[Callable[[int, int], None]] = None) -> Path:
    """标准库下载到临时文件再原子替换。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG/0.7"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            block = resp.read(256 * 1024)
            if not block:
                break
            fh.write(block)
            done += len(block)
            if on_progress is not None:
                try:
                    on_progress(done, total)
                except Exception:
                    pass
    os.replace(tmp, dest)
    return dest


def install_piper(root: str | Path, *, log: Optional[Callable[[str], None]] = None,
                  force: bool = False) -> Path:
    """下载并解压 Piper Windows 64 位到 <root>/runtime/tts，返回 piper.exe 路径。"""
    root = Path(root)
    tts_dir = root / "runtime" / "tts"
    binary = tts_dir / "piper.exe"
    if binary.is_file() and not force:
        return binary
    tts_dir.mkdir(parents=True, exist_ok=True)
    archive = tts_dir / "piper_windows_amd64.zip"
    if log:
        log(f"下载 Piper：{PIPER_RELEASE_URL}")
    download_file(PIPER_RELEASE_URL, archive, timeout=120)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(tts_dir)
    # 压缩包里通常是 piper/piper.exe：把内部目录内容提升到 runtime/tts
    nested = tts_dir / "piper"
    if (nested / "piper.exe").is_file() and nested.resolve() != tts_dir.resolve():
        for item in list(nested.iterdir()):
            target = tts_dir / item.name
            if target.exists():
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    target.unlink(missing_ok=True)
            shutil.move(str(item), str(target))
        shutil.rmtree(nested, ignore_errors=True)
    archive.unlink(missing_ok=True)
    if not binary.is_file():
        found = next(tts_dir.rglob("piper.exe"), None)
        if found is None:
            raise TtsUnavailable("Piper 压缩包解压后找不到 piper.exe")
        if found != binary:
            shutil.copy2(found, binary)
    if log:
        log(f"Piper 已安装：{binary}")
    return binary


def install_voice(root: str | Path, lang: str, *, log: Optional[Callable[[str], None]] = None,
                  force: bool = False) -> Path:
    """下载某语言的 Piper 语音模型与配置 json 到 runtime/tts/voices。"""
    root = Path(root)
    code = normalize_lang(lang)
    asset = VOICE_ASSETS.get(code)
    if asset is None:
        raise TtsUnavailable(f"没有内置 {code} 的 Piper 语音下载源；可用：{', '.join(VOICE_ASSETS)}")
    voices = root / "runtime" / "tts" / "voices"
    onnx = voices / (asset["filename"] + ".onnx")
    cfg = voices / (asset["filename"] + ".onnx.json")
    if force or not onnx.is_file():
        if log:
            log(f"下载 {code} 语音模型…")
        download_file(f"{VOICE_BASE_URL}/{asset['model']}", onnx, timeout=300)
    if force or not cfg.is_file():
        download_file(f"{VOICE_BASE_URL}/{asset['config']}", cfg, timeout=60)
    return onnx


def install_assets(root: str | Path, langs: Optional[list[str]] = None, *, force: bool = False,
                   log: Optional[Callable[[str], None]] = None) -> dict:
    binary = install_piper(root, log=log, force=force)
    out = {"binary": str(binary), "voices": {}}
    for lang in (langs or list(VOICE_ASSETS)):
        try:
            out["voices"][normalize_lang(lang)] = str(install_voice(root, lang, log=log, force=force))
        except Exception as exc:
            out["voices"][normalize_lang(lang)] = f"ERROR: {exc}"
    return out


class PiperTts:
    def __init__(self, binary: str | Path, voices: dict[str, str], *,
                 timeout_s: float = 120.0, extra_args: tuple[str, ...] = (),
                 cache_dir: Optional[str | Path] = None, volume: float = 1.0,
                 length_scale: Optional[float] = None, speaker_id: Optional[int] = None,
                 voicebank_voice: Optional[str] = None):
        self.binary = Path(binary)
        self.voicebank_voice = str(voicebank_voice).strip() if voicebank_voice else ""
        self.voices = {normalize_lang(str(k)): str(v) for k, v in (voices or {}).items()}
        self.raw_voices = {str(k): str(v) for k, v in (voices or {}).items()}
        self.timeout_s = float(timeout_s)
        self.extra_args = list(extra_args)
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.volume = max(0.0, min(2.0, float(volume or 1.0)))
        self.length_scale = float(length_scale) if length_scale else None
        self.speaker_id = speaker_id
        self._play_lock = threading.RLock()
        self._current_stop = threading.Event()
        self.on_start: Optional[Callable[[str, str, Path], None]] = None
        self.on_end: Optional[Callable[[str, str, Path], None]] = None
        self.on_level: Optional[Callable[[float], None]] = None

    # ------------------------------------------------------------------ 查询
    def available(self, lang: str) -> bool:
        code = normalize_lang(lang)
        return self.binary.is_file() and bool(self.voices.get(code)) and Path(self.voices[code]).is_file()

    def available_languages(self) -> list[str]:
        return sorted(code for code in self.voices if self.available(code))

    def _voice_for(self, lang: str) -> Path:
        code = normalize_lang(lang)
        if not self.binary.is_file():
            raise TtsUnavailable(f"找不到 Piper 可执行文件：{self.binary}")
        voice = self.voices.get(code) or self.voices.get(str(lang)) or self.voices.get(lang.split("-")[0])
        if not voice or not Path(voice).is_file():
            raise TtsUnavailable(f"找不到 {lang} 的语音模型：{voice or '(未配置)'}")
        return Path(voice)

    def _cache_key(self, text: str, lang: str, voice: str = "") -> str:
        payload = f"{normalize_lang(lang)}|{text}|{self.length_scale}|{self.speaker_id}|{self.extra_args}|vb:{voice or self.voicebank_voice}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    def status(self) -> dict:
        return {
            "binary": str(self.binary), "binary_exists": self.binary.is_file(),
            "languages": self.available_languages(),
            "voices": {k: {"path": v, "exists": Path(v).is_file()} for k, v in self.voices.items()},
            "cache_dir": str(self.cache_dir) if self.cache_dir else "",
            "length_scale": self.length_scale, "speaker_id": self.speaker_id,
        }

    # ------------------------------------------------------------------ 合成
    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   use_cache: bool = True, voice: Optional[str] = None) -> Path:
        vpath = self._voice_for(lang)
        voice_override = self.voicebank_voice if voice is None else str(voice or "").strip()
        text = clean_text(text)
        if not text:
            raise TtsError("要合成的文本为空")
        cached: Optional[Path] = None
        if use_cache and self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cached = self.cache_dir / f"{self._cache_key(text, lang, voice_override)}.wav"
            if cached.is_file() and cached.stat().st_size > 44:
                if out_wav and Path(out_wav) != cached:
                    Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cached, out_wav)
                    return Path(out_wav)
                return cached
        if out_wav is None:
            out_wav = Path(tempfile.mkdtemp(prefix="amika_ng_tts_")) / "speech.wav"
        out_path = Path(out_wav)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [str(self.binary), "--model", str(vpath), "--output_file", str(out_path)]
        if self.length_scale:
            cmd += ["--length_scale", f"{float(self.length_scale):.3f}"]
        if self.speaker_id is not None:
            cmd += ["--speaker", str(int(self.speaker_id))]
        cmd += self.extra_args
        kwargs: dict = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        try:
            proc = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True,
                                  timeout=self.timeout_s, **kwargs)
        except subprocess.TimeoutExpired as exc:
            raise TtsError("语音合成超时") from exc
        except OSError as exc:
            raise TtsUnavailable(f"无法启动 Piper：{exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stderr or b"").decode("utf-8", errors="replace").strip()[-400:]
            raise TtsError(f"语音合成失败（退出码 {proc.returncode}）：{detail}")
        if not out_path.is_file():
            raise TtsError("Piper 没有生成音频文件")
        if voice_override:
            try:
                from .. import voicebank as _vb
                _vb.apply_wav_inplace(out_path, voice_override)
            except Exception:
                pass
        if cached is not None:
            try:
                shutil.copy2(out_path, cached)
                return cached
            except Exception:
                pass
        return out_path

    def speak(self, text: str, lang: str = "zh-CN", *, block: bool = True,
              stop_event: Optional[threading.Event] = None,
              out_wav: Optional[str | Path] = None,
              on_level: Optional[Callable[[float], None]] = None,
              voice: Optional[str] = None) -> Path:
        """合成并播放；带 TTS 开始/结束事件与逐帧口型电平回调（Live2D 联动）。"""
        text_clean = clean_text(text)
        with self._play_lock:
            path = self.synthesize(text_clean, lang, out_wav, voice=voice)
            self._current_stop = threading.Event()
            stop_ev = self._current_stop
            if stop_event is not None:
                def _watch():
                    while not stop_ev.is_set():
                        if stop_event.is_set():
                            self._current_stop.set()
                            stop_playback()
                            break
                        time.sleep(0.03)
                threading.Thread(target=_watch, daemon=True).start()
            if self.on_start is not None:
                try:
                    self.on_start(text_clean, normalize_lang(lang), path)
                except Exception:
                    pass
            level_cb = on_level if on_level is not None else self.on_level
            try:
                levels = wav_levels(path) if block else None
                play_wav(path, block=block, levels=levels, on_level=level_cb if block else None,
                         stop_event=stop_ev)
            finally:
                if self.on_end is not None:
                    try:
                        self.on_end(text_clean, normalize_lang(lang), path)
                    except Exception:
                        pass
            return path

    def stop(self) -> None:
        try:
            self._current_stop.set()
        except Exception:
            pass
        stop_playback()
