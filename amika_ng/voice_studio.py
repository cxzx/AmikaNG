"""语音工作室（VoiceStudio）模块（0.9.0）：接入 VoiceStudio 本地后端 + 回退 AmikaNG 自研 TTS/Whisper。

上游参考：https://github.com/debpalash/VoiceStudio （AGPL-3.0）附带 skill 已收编到技能库。
- VoiceStudio 后端默认 http://127.0.0.1:3900：OpenAI 兼容 /v1/audio/speech、/v1/audio/transcriptions，
  并可发现 /v1/audio/voices、/health、/openapi.json、/mcp。
- 不强制用户安装 VoiceStudio：后端不可达时，auto 模式自动回退到 AmikaNG 自带 TTS（Windows SAPI / Piper）
  与 whisper.cpp 识别；也可显式 backend=voicestudio / local。
- 支持本地声音档案（别名 → VoiceStudio voice id + 模型 + 描述），便于反复旁白/配音。
- 整个模块只用标准库，不依赖 Node / Electron。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Any, Optional

from .config import resolve_config_path

DEFAULT_VOICE_STUDIO_CONFIG = {
    "enabled": True,
    "base_url": "http://127.0.0.1:3900",
    "api_key": "",
    "api_key_env": "VOICESTUDIO_API_KEY",
    "timeout_s": 120,
    "default_voice": "alloy",
    "default_model": "tts-1",
    "output_dir": "data/voice_studio",
}


class VoiceStudioError(Exception):
    pass


def voice_studio_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_VOICE_STUDIO_CONFIG)
    raw = (config or {}).get("voice_studio") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def _api_key(cfg: dict) -> str:
    key = str(cfg.get("api_key") or "").strip()
    if key:
        return key
    env = str(cfg.get("api_key_env") or "").strip()
    return os.environ.get(env, "").strip() if env else ""


def output_dir(config: Optional[dict] = None, override: Optional[str | os.PathLike] = None) -> Path:
    cfg = voice_studio_cfg(config or {})
    raw = override or cfg.get("output_dir") or "data/voice_studio"
    if config:
        try:
            p = resolve_config_path(config, raw)
        except Exception:
            p = Path(str(raw)).expanduser().resolve()
    else:
        p = Path(str(raw)).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def wav_duration(path: str | os.PathLike) -> Optional[float]:
    try:
        with wave.open(str(path), "rb") as w:
            rate = w.getframerate() or 1
            return round(w.getnframes() / float(rate), 3)
    except Exception:
        return None


def _encode_multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----AmikaVoice" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for k, v in (fields or {}).items():
        if v is None:
            continue
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{str(v)}\r\n".encode("utf-8"))
    for k, (filename, content, mime) in (files or {}).items():
        chunks.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{filename}\"\r\n"
                       f"Content-Type: {mime}\r\n\r\n").encode("utf-8"))
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class VoiceStudioClient:
    """VoiceStudio 本地后端（REST / OpenAI 兼容 / MCP）客户端。"""

    def __init__(self, config: Optional[dict] = None):
        self.config = config or {}
        self.cfg = voice_studio_cfg(self.config)
        self.base_url = str(self.cfg.get("base_url") or "http://127.0.0.1:3900").rstrip("/")
        self.timeout = float(self.cfg.get("timeout_s") or 120)
        self.key = _api_key(self.cfg)

    @property
    def mcp_url(self) -> str:
        return self.base_url + "/mcp"

    def _headers(self, extra: Optional[dict] = None, json_body: bool = False) -> dict:
        h = {"User-Agent": "AmikaNG-voicestudio/1.0", "Accept": "application/json, audio/*, text/*"}
        if json_body:
            h["Content-Type"] = "application/json"
        if self.key:
            h["Authorization"] = f"Bearer {self.key}"
        if extra:
            h.update(extra)
        return h

    def _request(self, path: str, *, method: str = "GET", json_body: Optional[dict] = None,
                 body: Optional[bytes] = None, headers: Optional[dict] = None,
                 timeout: Optional[float] = None, max_bytes: int = 120_000_000) -> tuple[int, dict, bytes]:
        url = self.base_url + path
        data = None
        hdr = self._headers(headers, json_body=json_body is not None)
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        elif body is not None:
            data = body
        req = urllib.request.Request(url, data=data, method=method, headers=hdr)
        try:
            with urllib.request.urlopen(req, timeout=float(timeout or self.timeout)) as resp:
                raw = resp.read(max_bytes + 1)
                if len(raw) > max_bytes:
                    raise VoiceStudioError("VoiceStudio 响应过大")
                return resp.status, dict(resp.headers.items()), raw
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            if exc.code in (401, 403):
                raise VoiceStudioError(f"VoiceStudio 认证失败（HTTP {exc.code}）：请检查 API Key 配置") from exc
            raise VoiceStudioError(f"VoiceStudio 返回 HTTP {exc.code}：{detail or exc.reason}") from exc
        except VoiceStudioError:
            raise
        except Exception as exc:
            raise VoiceStudioError(f"无法连接 VoiceStudio（{self.base_url}）：{type(exc).__name__}: {exc}") from exc

    def _json(self, path: str, **kw) -> Any:
        status, headers, raw = self._request(path, **kw)
        try:
            return json.loads(raw.decode("utf-8", errors="replace"))
        except Exception as exc:
            raise VoiceStudioError(f"VoiceStudio 返回的不是 JSON（HTTP {status}）：{raw[:160]!r}") from exc

    def health(self) -> dict:
        return self._json("/health", timeout=min(self.timeout, 15.0))

    def voices(self) -> dict:
        obj = self._json("/v1/audio/voices", timeout=min(self.timeout, 30.0))
        return obj if isinstance(obj, dict) else {"voices": obj}

    def models(self) -> dict:
        return self._json("/v1/models", timeout=min(self.timeout, 30.0))

    def openapi(self) -> dict:
        return self._json("/openapi.json", timeout=min(self.timeout, 30.0))

    def speech_bytes(self, text: str, *, voice: Optional[str] = None, model: Optional[str] = None,
                     response_format: str = "wav", speed: Optional[float] = None) -> tuple[bytes, str]:
        t = str(text or "").strip()
        if not t:
            raise VoiceStudioError("要合成的文本为空")
        payload: dict[str, Any] = {
            "model": (model or self.cfg.get("default_model") or "tts-1"),
            "voice": (voice or self.cfg.get("default_voice") or "alloy"),
            "input": t,
            "response_format": response_format or "wav",
        }
        if speed is not None:
            payload["speed"] = float(speed)
        status, headers, raw = self._request("/v1/audio/speech", method="POST", json_body=payload)
        ctype = ""
        for k, v in headers.items():
            if k.lower() == "content-type":
                ctype = v.lower()
                break
        if "json" in ctype or "text/html" in ctype:
            raise VoiceStudioError(f"VoiceStudio 没有返回音频：{raw[:300].decode('utf-8', errors='replace')}")
        if not raw:
            raise VoiceStudioError("VoiceStudio 返回了空音频")
        return raw, ctype or "audio/wav"

    def speech(self, text: str, *, voice: Optional[str] = None, model: Optional[str] = None,
               response_format: str = "wav", speed: Optional[float] = None,
               out_path: Optional[str | os.PathLike] = None, config: Optional[dict] = None) -> dict:
        raw, ctype = self.speech_bytes(text, voice=voice, model=model, response_format=response_format, speed=speed)
        return _save_audio(raw, ctype, response_format, out_path, config or self.config,
                           backend="voicestudio", voice=voice or self.cfg.get("default_voice") or "alloy",
                           model=model or self.cfg.get("default_model") or "tts-1", text=text)

    def transcribe(self, audio_path: str | os.PathLike, *, model: str = "whisper-1",
                   response_format: str = "verbose_json", language: Optional[str] = None,
                   prompt: Optional[str] = None) -> dict:
        p = Path(audio_path)
        if not p.is_file():
            raise VoiceStudioError(f"音频文件不存在：{audio_path}")
        data = p.read_bytes()
        mime = "audio/wav"
        if p.suffix.lower() in (".mp3",):
            mime = "audio/mpeg"
        elif p.suffix.lower() in (".m4a", ".mp4"):
            mime = "audio/mp4"
        fields: dict[str, Any] = {"model": model, "response_format": response_format}
        if language:
            fields["language"] = language
        if prompt:
            fields["prompt"] = prompt
        body, boundary = _encode_multipart(fields, {"file": (p.name, data, mime)})
        status, headers, raw = self._request("/v1/audio/transcriptions", method="POST", body=body,
                                             headers={"Content-Type": boundary})
        text_raw = raw.decode("utf-8", errors="replace")
        out: dict[str, Any] = {"ok": True, "backend": "voicestudio", "audio": str(p.resolve()),
                               "format": response_format, "bytes": len(raw)}
        if response_format in ("json", "verbose_json"):
            try:
                obj = json.loads(text_raw)
            except Exception as exc:
                raise VoiceStudioError(f"转写结果不是 JSON：{text_raw[:160]!r}") from exc
            out.update({"text": obj.get("text") or "", "segments": obj.get("segments") or [],
                        "language": obj.get("language") or language or "", "raw": obj if response_format == "verbose_json" else None})
        else:
            out["text"] = text_raw
        return out


def _ext_for_audio(ctype: str, fmt: str) -> str:
    low = (ctype or "").lower()
    f = (fmt or "").lower()
    if "mpeg" in low or "mp3" in low or f == "mp3":
        return ".mp3"
    if "ogg" in low or f == "opus" or f == "ogg":
        return ".ogg"
    if "flac" in low or f == "flac":
        return ".flac"
    if "pcm" in low or f == "pcm":
        return ".pcm"
    if "aac" in low or "mp4" in low or "m4a" in low:
        return ".m4a"
    return ".wav"


def _save_audio(raw: bytes, ctype: str, fmt: str, out_path: Optional[str | os.PathLike],
                config: Optional[dict], *, backend: str, voice: str = "", model: str = "", text: str = "") -> dict:
    if out_path:
        path = Path(out_path).expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
    else:
        out = output_dir(config)
        path = out / f"{backend}_{time.strftime('%Y%m%d_%H%M%S')}{_ext_for_audio(ctype, fmt)}"
    path.write_bytes(raw)
    info = {"ok": True, "backend": backend, "audio": str(path), "bytes": len(raw),
            "format": _ext_for_audio(ctype, fmt).lstrip("."), "voice": voice, "model": model,
            "duration_s": wav_duration(path), "chars": len(text or "")}
    return info


# --------------------------------------------------------------------------- 回退到 AmikaNG 本地 TTS / ASR
def _local_synthesize(text: str, lang: str, out_path: Optional[str | os.PathLike],
                      config: Optional[dict], voice: Optional[str] = None) -> dict:
    """0.29.0：本地合成只走自研语音（SelfSpeechTts → SelfVoiceTts），不再优先 Piper/Windows 外部 TTS。"""
    t = str(text or "").strip()
    if not t:
        raise VoiceStudioError("要合成的文本为空")
    cfg = config or {}
    errors: list[str] = []
    tts = None
    try:
        from .selfmodel.speech import SelfSpeechTts
        cand = SelfSpeechTts(voice=voice, config=cfg, cache_dir=None)
        if cand.available(lang):
            tts = cand
        else:
            errors.append("SelfSpeechTts.available=False")
    except Exception as exc:
        errors.append(f"SelfSpeechTts: {type(exc).__name__}: {exc}")
    if tts is None:
        try:
            from .selfvoice import SelfVoiceTts
            tts = SelfVoiceTts(voice=voice, config=cfg, cache_dir=None)
        except Exception as exc:
            errors.append(f"SelfVoiceTts: {type(exc).__name__}: {exc}")
    if tts is None:
        raise VoiceStudioError("自研 TTS 不可用：" + "；".join(errors))
    path = tts.synthesize(t, lang, out_wav=out_path) if out_path else tts.synthesize(t, lang)
    info = {"ok": True, "backend": "self", "engine": getattr(tts, "name", type(tts).__name__),
            "audio": str(path), "bytes": Path(path).stat().st_size, "format": "wav", "lang": lang,
            "duration_s": wav_duration(path), "chars": len(t), "fallback": False}
    return info


def _local_transcribe(audio_path: str | os.PathLike, *, language: Optional[str] = None,
                      config: Optional[dict] = None) -> dict:
    """0.29.0：本地转写只走自研 ASR（AmikaSpeechPro / SelfSpeechTts 拼音对照语音模型），不回退 WhisperCpp。"""
    from .superbody import SuperMultimodal
    sb = SuperMultimodal(config=config)
    got = sb.transcribe(audio_path, language=language)
    if not got.get("ok"):
        return {"ok": False, "backend": "self", "audio": str(Path(audio_path).resolve()),
                "text": "", "segments": [], "error": got.get("error"), "fallback": False}
    return {"ok": True, "backend": "self", "engine": got.get("engine"),
            "audio": str(Path(audio_path).resolve()), "text": got.get("text") or "",
            "segments": [{"start": None, "end": None, "text": got.get("text") or ""}],
            "language": language or "auto", "fallback": False}


# --------------------------------------------------------------------------- 声音档案
def _profiles_path(config: Optional[dict]) -> Path:
    return output_dir(config) / "profiles.json"


def list_profiles(config: Optional[dict] = None) -> list[dict]:
    p = _profiles_path(config)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def add_profile(name: str, voice_id: str, *, model: str = "tts-1", description: str = "",
                config: Optional[dict] = None) -> dict:
    nm = re.sub(r"\s+", " ", str(name or "").strip())
    vid = str(voice_id or "").strip()
    if not nm or not vid:
        raise VoiceStudioError("声音档案需要 name 与 voice_id")
    rows = [r for r in list_profiles(config) if str(r.get("name", "")).lower() != nm.lower()]
    row = {"name": nm, "voice_id": vid, "model": model or "tts-1", "description": description or "",
           "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    rows.append(row)
    p = _profiles_path(config)
    p.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return row


def remove_profile(name: str, config: Optional[dict] = None) -> bool:
    rows = list_profiles(config)
    kept = [r for r in rows if str(r.get("name", "")).lower() != str(name or "").lower()]
    if len(kept) == len(rows):
        return False
    _profiles_path(config).write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    return True


def resolve_profile(name: Optional[str], config: Optional[dict] = None) -> Optional[dict]:
    if not name:
        return None
    for r in list_profiles(config):
        if str(r.get("name", "")).lower() == str(name).lower():
            return r
    return None


def profiles_text(config: Optional[dict] = None) -> str:
    rows = list_profiles(config)
    return "\n".join(f"- {r['name']} → {r['voice_id']} ({r.get('model')}) {r.get('description', '')}".rstrip()
                     for r in rows) or "（还没有声音档案）"


# --------------------------------------------------------------------------- 对外高层接口
def synthesize(text: str, *, voice: Optional[str] = None, model: Optional[str] = None,
               lang: str = "zh-CN", response_format: str = "wav", speed: Optional[float] = None,
               backend: str = "auto", out_path: Optional[str | os.PathLike] = None,
               config: Optional[dict] = None) -> dict:
    """语音合成：auto 先试 VoiceStudio（可用则用其声音克隆/设计结果），不可达回退本地 TTS。"""
    cfg = voice_studio_cfg(config or {})
    if not cfg.get("enabled", True) and backend != "local":
        backend = "local"
    be = str(backend or "auto").lower()
    prof = resolve_profile(voice, config)
    if prof:
        voice, model = prof.get("voice_id"), model or prof.get("model")
    errors: list[str] = []
    if be in ("auto", "voicestudio", "voice"):
        if cfg.get("enabled", True):
            try:
                client = VoiceStudioClient(config)
                return client.speech(text, voice=voice, model=model, response_format=response_format,
                                     speed=speed, out_path=out_path, config=config)
            except Exception as exc:
                errors.append(f"VoiceStudio: {type(exc).__name__}: {exc}")
                if be != "auto":
                    raise VoiceStudioError("；".join(errors)) from exc
        elif be != "auto":
            errors.append("VoiceStudio 已禁用")
    try:
        info = _local_synthesize(text, lang, out_path, config, voice=voice)
        info["voice"] = voice or info.get("voice") or ""
        if errors:
            info["fallback_reason"] = "；".join(errors)
        return info
    except Exception as exc:
        errors.append(f"本地 TTS: {type(exc).__name__}: {exc}")
        raise VoiceStudioError("；".join(errors)) from exc


def transcribe(audio_path: str | os.PathLike, *, model: str = "whisper-1", response_format: str = "verbose_json",
               language: Optional[str] = None, backend: str = "auto", config: Optional[dict] = None) -> dict:
    """语音转写：auto 先试 VoiceStudio，不可达回退本机 whisper.cpp。"""
    be = str(backend or "auto").lower()
    errors: list[str] = []
    if be in ("auto", "voicestudio", "voice"):
        try:
            return VoiceStudioClient(config).transcribe(audio_path, model=model, response_format=response_format,
                                                         language=language)
        except Exception as exc:
            errors.append(f"VoiceStudio: {type(exc).__name__}: {exc}")
            if be != "auto":
                raise VoiceStudioError("；".join(errors)) from exc
    try:
        info = _local_transcribe(audio_path, language=language, config=config)
        if errors:
            info["fallback_reason"] = "；".join(errors)
        return info
    except Exception as exc:
        errors.append(f"本地 ASR: {type(exc).__name__}: {exc}")
        raise VoiceStudioError("；".join(errors)) from exc


def status(config: Optional[dict] = None) -> dict:
    cfg = voice_studio_cfg(config or {})
    out: dict[str, Any] = {
        "enabled": bool(cfg.get("enabled", True)), "base_url": cfg.get("base_url"),
        "api_key_configured": bool(_api_key(cfg)), "default_voice": cfg.get("default_voice"),
        "default_model": cfg.get("default_model"), "output_dir": str(output_dir(config)),
        "mcp_url": str(cfg.get("base_url") or "").rstrip("/") + "/mcp",
        "profiles": list_profiles(config),
        "voicebank": {},
        "backend": {"reachable": False, "error": "", "voices": []},
        "local": {"tts": {}, "asr": {}},
    }
    try:
        from . import voicebank as _vb
        out["voicebank"] = _vb.voicebank_status(config)
    except Exception as exc:
        out["voicebank"] = {"ok": False, "error": str(exc)}
    try:
        client = VoiceStudioClient(config)
        h = client.health()
        out["backend"]["healthy"] = True
        out["backend"]["health"] = h
        out["backend"]["reachable"] = True
        try:
            v = client.voices()
            rows = v.get("voices") if isinstance(v, dict) else v
            if isinstance(rows, list):
                out["backend"]["voices"] = [r.get("id") or r.get("voice_id") or r.get("name") if isinstance(r, dict) else str(r)
                                            for r in rows][:50]
        except Exception as exc:
            out["backend"]["voices_error"] = str(exc)
    except Exception as exc:
        out["backend"]["error"] = f"{type(exc).__name__}: {exc}"
    try:
        from .interpret.tts_native import native_status
        out["local"]["tts"] = native_status()
    except Exception as exc:
        out["local"]["tts"] = {"available": False, "error": str(exc)}
    try:
        from .selfvoice import selfvoice_status
        out["local"]["selfvoice"] = selfvoice_status()
        out["local"]["tts_fallback"] = "amika-self-speech-neural -> amika-self-formant"
    except Exception as exc:
        out["local"]["selfvoice"] = {"ok": False, "error": str(exc)}
    try:
        from .selfmodel.speech import speech_status
        out["local"]["selfmodel_speech"] = speech_status()
    except Exception as exc:
        out["local"]["selfmodel_speech"] = {"ok": False, "error": str(exc)}
    try:
        from .selfmodel.speech_corpus import mel_speech_status
        out["local"]["selfmodel_speech_mel"] = mel_speech_status()
    except Exception as exc:
        out["local"]["selfmodel_speech_mel"] = {"ok": False, "error": str(exc)}
    except Exception as exc:
        out["local"]["selfvoice"] = {"ok": False, "error": str(exc)}
    sb = None
    try:
        from .superbody import SuperMultimodal
        sb = SuperMultimodal(config=config)
        st = sb.transcribe_status() if hasattr(sb, "transcribe_status") else sb.status().get("asr")
        out["local"]["asr"] = {"engine": "amika-self-asr", "backend": "self", **(st if isinstance(st, dict) else {})}
    except Exception as exc:
        try:
            from .selfmodel.speech_pro import AmikaSpeechPro
            pro = AmikaSpeechPro()
            out["local"]["asr"] = {"engine": pro.name, "backend": "self", "available": pro.available("zh-CN")}
        except Exception as exc2:
            out["local"]["asr"] = {"engine": "amika-self-asr", "backend": "self", "available": False,
                                   "error": f"{type(exc).__name__}: {exc}; {type(exc2).__name__}: {exc2}"}
    finally:
        if sb is not None:
            try:
                sb.close()
            except Exception:
                pass
    return out