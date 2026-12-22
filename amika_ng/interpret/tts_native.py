"""自研 Windows 原生 TTS（零第三方依赖，直接驱动系统内置 SAPI 语音）。

不下载 Piper 也能朗读：使用 Windows 自带的 System.Speech 语音（本机通常已包含
Microsoft Huihui zh-CN / Zira en-US / Irina ru-RU 等）。实现要点：
  * 常驻 PowerShell 工作进程（仅调用 Windows 自带 .NET 组件，避免每条文本重启解释器）；
  * 自动按目标语言挑选已安装语音，支持语速、缓存、WinMM 播放与口型电平回调；
  * 与 PiperTts 同一接口（available/synthesize/speak/stop/status），实时同传可无缝切换。
"""
from __future__ import annotations

import base64
import hashlib
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from .models import InterpretError
from .tts import clean_text, normalize_lang, play_wav, wav_levels

_WORKER_SCRIPT = r'''
$ErrorActionPreference = "Stop"
try {
  Add-Type -AssemblyName System.Speech
  $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
} catch {
  [Console]::Out.WriteLine("ERR:" + $_.Exception.Message)
  exit 1
}
[Console]::Out.WriteLine("READY")
[Console]::Out.Flush()
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($null -eq $line) { break }
  if ($line -eq "QUIT") { break }
  try {
    if ($line -eq "LIST") {
      foreach ($v in $synth.GetInstalledVoices()) {
        if ($v.Enabled) {
          [Console]::Out.WriteLine("VOICE|" + $v.VoiceInfo.Name + "|" + $v.VoiceInfo.Culture.Name)
        }
      }
      [Console]::Out.WriteLine("OK")
    } elseif ($line.StartsWith("SYNTH|")) {
      $parts = $line.Split("|")
      $text = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($parts[1]))
      $voice = $parts[2]
      $rate = [int]$parts[3]
      $out = $parts[4]
      $synth.SelectVoice($voice)
      $synth.Rate = [Math]::Max(-10, [Math]::Min(10, $rate))
      $synth.SetOutputToWaveFile($out)
      $synth.Speak($text)
      $synth.SetOutputToNull()
      [Console]::Out.WriteLine("OK")
    } else {
      [Console]::Out.WriteLine("ERR:unknown command")
    }
  } catch {
    try { $synth.SetOutputToNull() } catch {}
    [Console]::Out.WriteLine("ERR:" + $_.Exception.Message)
  }
  [Console]::Out.Flush()
}
'''


class NativeTtsError(InterpretError):
    pass


class NativeTtsUnavailable(NativeTtsError):
    pass


def _powershell() -> str:
    for name in ("powershell.exe", "powershell"):
        p = shutil.which(name)
        if p:
            return p
    root = os.environ.get("SystemRoot", r"C:\Windows")
    cand = Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(cand) if cand.is_file() else ""


class WindowsNativeTts:
    """Windows 内置语音合成引擎（与 PiperTts 同接口）。"""

    def __init__(self, *, voices: Optional[dict[str, str]] = None, timeout_s: float = 45.0,
                 cache_dir: Optional[str | Path] = None, rate: int = 0,
                 enabled: bool = True, voice: Optional[str] = None):
        self.voice_prefs = {normalize_lang(k): str(v) for k, v in (voices or {}).items()}
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.timeout_s = float(timeout_s)
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.rate = int(rate) if rate is not None else 0
        self.enabled = enabled
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None
        self._q: "queue.Queue[str]" = queue.Queue()
        self._voices: dict[str, str] = {}       # locale -> voice name
        self._voice_by_name: dict[str, str] = {}
        self._listed = False
        self._play_lock = threading.RLock()
        self._current_stop = threading.Event()
        self.on_start: Optional[Callable[[str, str, Path], None]] = None
        self.on_end: Optional[Callable[[str, str, Path], None]] = None
        self.on_level: Optional[Callable[[float], None]] = None

    # ------------------------------------------------------------------ 工作进程
    def _start_worker(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        if not sys.platform.startswith("win"):
            raise NativeTtsUnavailable("Windows 原生语音仅支持 Windows")
        exe = _powershell()
        if not exe or not Path(exe).is_file():
            raise NativeTtsUnavailable("找不到 PowerShell（Windows 内置语音的工作宿主）")
        script = Path(tempfile.gettempdir()) / "amika_ng_sapi_worker.ps1"
        try:
            script.write_text(_WORKER_SCRIPT, encoding="utf-8-sig")
        except Exception as exc:
            raise NativeTtsUnavailable(f"无法写入语音工作脚本：{exc}") from exc
        kwargs: dict = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        self._proc = subprocess.Popen(
            [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1, **kwargs)
        self._q = queue.Queue()

        def _reader(proc=self._proc, q=self._q):
            try:
                for line in proc.stdout:  # type: ignore[union-attr]
                    q.put(line.rstrip("\r\n"))
            except Exception:
                pass
            q.put("__EOF__")

        threading.Thread(target=_reader, name="amika-sapi-reader", daemon=True).start()
        try:
            first = self._q.get(timeout=20.0)
        except queue.Empty as exc:
            self.close()
            raise NativeTtsUnavailable("Windows 语音服务启动超时") from exc
        if first != "READY":
            self.close()
            raise NativeTtsUnavailable(f"Windows 语音服务启动失败：{first}")

    def _read_until_ok(self, timeout: float) -> list[str]:
        end = time.monotonic() + timeout
        lines: list[str] = []
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise NativeTtsError("Windows 语音合成超时")
            try:
                line = self._q.get(timeout=left)
            except queue.Empty as exc:
                raise NativeTtsError("Windows 语音合成超时") from exc
            if line == "__EOF__":
                raise NativeTtsUnavailable("Windows 语音工作进程意外退出")
            if line == "OK":
                return lines
            if line.startswith("ERR:"):
                raise NativeTtsError(line[4:].strip() or "Windows 语音合成失败")
            lines.append(line)

    def _request(self, line: str, timeout: Optional[float] = None) -> list[str]:
        with self._lock:
            self._start_worker()
            assert self._proc is not None and self._proc.stdin is not None
            try:
                self._proc.stdin.write(line + "\n")
                self._proc.stdin.flush()
            except Exception as exc:
                self.close()
                raise NativeTtsUnavailable(f"无法向语音工作进程发送命令：{exc}") from exc
            return self._read_until_ok(float(timeout or self.timeout_s))

    def list_voices(self, refresh: bool = False) -> dict[str, str]:
        with self._lock:
            if self._listed and not refresh:
                return dict(self._voices)
            lines = self._request("LIST", timeout=15.0)
            voices: dict[str, str] = {}
            by_name: dict[str, str] = {}
            for line in lines:
                if not line.startswith("VOICE|"):
                    continue
                _, name, locale = (line.split("|", 2) + ["", ""])[:3]
                if not name:
                    continue
                code = normalize_lang(locale.replace("_", "-"))
                voices.setdefault(code, name)
                by_name[name] = locale
            self._voices = voices
            self._voice_by_name = by_name
            self._listed = True
            return dict(voices)

    def available_languages(self) -> list[str]:
        if not self.enabled:
            return []
        try:
            return sorted(self.list_voices().keys())
        except Exception:
            return []

    def available(self, lang: str) -> bool:
        if not self.enabled:
            return False
        code = normalize_lang(lang)
        try:
            voices = self.list_voices()
        except Exception:
            return False
        base = code.split("-")[0]
        return code in voices or any(k.split("-")[0] == base for k in voices) or base in voices

    def _voice_for(self, lang: str) -> str:
        code = normalize_lang(lang)
        voices = self.list_voices()
        # 用户显式配置的偏好（语音名或语言映射）
        pref = self.voice_prefs.get(code)
        if pref and pref in self._voice_by_name:
            return pref
        if code in voices:
            return voices[code]
        base = code.split("-")[0]
        for k, name in voices.items():
            if k.split("-")[0] == base:
                return name
        raise NativeTtsUnavailable(
            f"Windows 未安装 {lang} 语音；已安装：{', '.join(f'{k}={v}' for k, v in voices.items()) or '无'}")

    def status(self) -> dict:
        voices: dict[str, str] = {}
        error = None
        try:
            voices = self.list_voices()
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        return {"engine": "windows", "available": bool(voices) and self.enabled,
                "languages": sorted(voices), "voices": voices, "error": error,
                "cache_dir": str(self.cache_dir) if self.cache_dir else ""}

    # ------------------------------------------------------------------ 合成与播放
    def _cache_key(self, text: str, lang: str, rate: int, voice: str = "") -> str:
        return hashlib.sha256(
            f"native|{normalize_lang(lang)}|{text}|{rate}|vb:{voice or self.voicebank_voice}".encode("utf-8")
        ).hexdigest()[:24]

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   use_cache: bool = True, rate: Optional[int] = None,
                   voice: Optional[str] = None) -> Path:
        text = clean_text(text)
        if not text:
            raise NativeTtsError("要合成的文本为空")
        rate_val = self.rate if rate is None else int(rate)
        voice_name = self.voicebank_voice if voice is None else str(voice or "").strip()
        cached: Optional[Path] = None
        if use_cache and self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cached = self.cache_dir / f"{self._cache_key(text, lang, rate_val, voice_name)}.wav"
            if cached.is_file() and cached.stat().st_size > 44:
                if out_wav and Path(out_wav) != cached:
                    Path(out_wav).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(cached, out_wav)
                    return Path(out_wav)
                return cached
        if out_wav is None:
            out_wav = Path(tempfile.mkdtemp(prefix="amika_ng_tts_native_")) / "speech.wav"
        out_path = Path(out_wav)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        voice = self._voice_for(lang)
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        try:
            self._request(f"SYNTH|{b64}|{voice}|{rate_val}|{out_path}")
        except NativeTtsError:
            raise
        except Exception as exc:
            raise NativeTtsError(f"Windows 原生语音合成失败：{exc}") from exc
        if not out_path.is_file() or out_path.stat().st_size <= 44:
            raise NativeTtsError("Windows 原生语音没有生成有效音频")
        if voice_name:
            try:
                from .. import voicebank as _vb
                _vb.apply_wav_inplace(out_path, voice_name)
            except Exception:
                # 音色后处理失败不应阻断朗读，保留原声即可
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
              rate: Optional[int] = None, voice: Optional[str] = None) -> Path:
        text_clean = clean_text(text)
        with self._play_lock:
            path = self.synthesize(text_clean, lang, out_wav, rate=rate, voice=voice)
            self._current_stop = threading.Event()
            stop_ev = self._current_stop
            if stop_event is not None:
                def _watch():
                    while not stop_ev.is_set():
                        if stop_event.is_set():
                            self._current_stop.set()
                            from .tts import stop_playback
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
        try:
            from .tts import stop_playback
            stop_playback()
        except Exception:
            pass

    def close(self) -> None:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._listed = False
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.write("QUIT\n")
                    proc.stdin.flush()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def native_status() -> dict:
    """不启动常驻进程的快速能力探测（供 doctor / 设置界面）。"""
    if not sys.platform.startswith("win"):
        return {"available": False, "engine": "windows", "languages": [], "error": "仅 Windows 可用"}
    tts = WindowsNativeTts()
    try:
        return tts.status()
    finally:
        try:
            tts.close()
        except Exception:
            pass