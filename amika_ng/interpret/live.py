"""实时同传服务编排：选设备 → 采集线程 → RealtimeInterpreter → 事件回调（字幕窗 / 终端）。"""
from __future__ import annotations

import threading
from typing import Callable, Iterable, Optional

from ..config import resolve_config_path
from ..i18n import I18n
from .capture import (
    AudioDevice, CaptureError, CaptureUnavailable, capture_blocks,
    list_input_devices, list_loopback_devices, select_device,
)
from .pipeline import build_router, build_store
from .streaming import RealtimeInterpreter
from .tts import PiperTts
from .tts_native import WindowsNativeTts
from ..selfmodel.audio_enhance import build_enhancer

SOURCE_KINDS = ("mic", "loopback")


def sources_from_arg(value: str) -> tuple[str, ...]:
    if not value or value == "both":
        return SOURCE_KINDS
    if value in SOURCE_KINDS:
        return (value,)
    raise ValueError(f"未知音源：{value}")


def build_tts(config: dict):
    """0.29.0：默认只走自研 TTS（V3 → 自研声学语音 → 自研声库/共振峰）。
    仅在显式指定 engine=piper/windows 时才使用外部引擎；auto 不再回退 Piper/系统语音。
    """
    tcfg = (config.get("interpret") or {}).get("tts") or {}
    if not tcfg.get("enabled"):
        return None
    engine = str(tcfg.get("engine") or "auto").strip().lower()
    binary = resolve_config_path(config, tcfg.get("binary") or "runtime/tts/piper.exe")
    voices = {str(k): str(resolve_config_path(config, v)) for k, v in (tcfg.get("voices") or {}).items()}
    cache = tcfg.get("cache_dir")
    cache_dir = resolve_config_path(config, cache) if cache else None
    vb_voice = tcfg.get("voice") or ((config.get("voicebank") or {}).get("voice") if isinstance(config.get("voicebank"), dict) else None)
    if not vb_voice:
        try:
            from .. import voicebank as _vb
            cur = _vb.default_voice(config)
            vb_voice = cur["id"] if cur else None
        except Exception:
            vb_voice = None
    # 自研路径：auto / self / speech / mel 都优先自研
    if engine in ("auto", "self", "amika", "speech", "amika_speech", "fallback", "speech3", "speech_mel", "mel"):
        if engine in ("auto", "speech3", "speech_mel", "mel"):
            try:
                from ..selfmodel.speech_corpus import SelfSpeechTtsV3
                cand3 = SelfSpeechTtsV3(voice=vb_voice, config=config, cache_dir=cache_dir)
                if cand3.available("zh-CN"):
                    return cand3
            except Exception:
                pass
        if engine in ("auto", "speech", "amika_speech", "fallback"):
            try:
                from ..selfmodel.speech import SelfSpeechTts
                cand = SelfSpeechTts(voice=vb_voice, config=config, cache_dir=cache_dir)
                if cand.available("zh-CN"):
                    return cand
            except Exception:
                pass
        if engine in ("auto", "fallback"):
            try:
                from ..selfmodel.speech_pro import AmikaSpeechPro
                cand_pro = AmikaSpeechPro(voice=vb_voice, config=config)
                if cand_pro.available("zh-CN"):
                    return cand_pro
            except Exception:
                pass
        if engine in ("auto", "self", "amika", "speech", "amika_speech", "fallback"):
            try:
                from ..selfvoice import SelfVoiceTts
                return SelfVoiceTts(voice=vb_voice, config=config, cache_dir=cache_dir)
            except Exception:
                return None
        return None
    piper = None
    if engine in ("piper", "piper_cpp"):
        extra: list[str] = []
        for key, flag in (("noise_scale", "--noise_scale"), ("noise_w", "--noise_w"),
                          ("sentence_silence", "--sentence_silence")):
            if tcfg.get(key) is not None:
                extra += [flag, str(tcfg[key])]
        candidate = PiperTts(
            binary, voices,
            timeout_s=float(tcfg.get("timeout_s") or 120.0),
            extra_args=tuple(extra),
            cache_dir=cache_dir,
            volume=float(tcfg.get("volume", 1.0) or 1.0),
            length_scale=tcfg.get("length_scale"),
            speaker_id=tcfg.get("speaker"),
            voicebank_voice=vb_voice,
        )
        if any(candidate.available(lang) for lang in voices):
            piper = candidate
        else:
            return None
    if piper is not None:
        return piper
    if engine in ("windows", "native", "sapi", "win"):
        native = WindowsNativeTts(
            voices=tcfg.get("native_voices") or None,
            timeout_s=float(tcfg.get("timeout_s") or 45.0),
            cache_dir=cache_dir,
            rate=int(tcfg.get("rate") or 0),
            enabled=True,
            voice=vb_voice,
        )
        if native.available_languages():
            return native
    return None


class LiveService:
    """可启停的实时同传服务（tray 与 live 命令共用）。"""

    def __init__(self, config: dict, *, store=None, router=None, i18n: Optional[I18n] = None,
                 sources: Iterable[str] = SOURCE_KINDS, source_lang: Optional[str] = None,
                 target_lang: Optional[str] = None, mode: Optional[str] = None, title: Optional[str] = None,
                 mic_key: Optional[str] = None, loopback_key: Optional[str] = None,
                 on_event: Optional[Callable[[dict], None]] = None,
                 generate_minutes: bool = True, export: bool = True,
                 formats: tuple[str, ...] = ("md",), write_memory: Optional[bool] = None,
                 tts=None, companion=None):
        self.config = config
        self.cfg = config.get("interpret") or {}
        self.acfg = self.cfg.get("audio") or {}
        self.i18n = i18n or I18n((config.get("ui") or {}).get("locale", "auto"))
        self._owns_store = store is None
        self._owns_router = router is None
        self.store = store if store is not None else build_store(config)
        self.router = router if router is not None else build_router(config)
        self.sources = tuple(s for s in sources if s in SOURCE_KINDS)
        self.source_lang = source_lang
        self.target_lang = target_lang
        self.mode = mode
        self.title = title
        self.mic_key = mic_key if mic_key is not None else (self.acfg.get("mic") or "auto")
        self.loopback_key = loopback_key if loopback_key is not None else (self.acfg.get("loopback") or "auto")
        self.audio_backend = self.acfg.get("backend") or "auto"
        self.on_event = on_event
        self.options = {
            "generate_minutes": bool(generate_minutes), "export": bool(export),
            "formats": tuple(formats or ("md",)), "write_memory": write_memory,
        }
        self.tts = tts if tts is not None else build_tts(config)
        self.companion = companion
        if self.companion is not None and self.tts is not None:
            try:
                self.tts.on_level = self.companion.set_level
            except Exception:
                pass

        self.interpreter: Optional[RealtimeInterpreter] = None
        self.last_result: Optional[dict] = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._devices: dict[str, AudioDevice] = {}
        self._lock = threading.RLock()
        self._closed = False
        self.block_ms = int(self.acfg.get("block_ms") or 100)

    # ------------------------------------------------------------------ 工具
    def _emit(self, event: dict) -> None:
        if self.companion is not None:
            try:
                self.companion.handle_event(event)
            except Exception:
                pass
        cb = self.on_event
        if cb is None:
            return
        try:
            cb(event)
        except Exception:
            pass

    def speaker_label(self, kind: str) -> str:
        return self.i18n.t("live.speaker_mic" if kind == "mic" else "live.speaker_loopback")

    @property
    def running(self) -> bool:
        return self.interpreter is not None

    @property
    def devices(self) -> dict[str, AudioDevice]:
        return dict(self._devices)

    # ------------------------------------------------------------------ 设备解析
    def _resolve_devices(self) -> tuple[dict[str, AudioDevice], list[str]]:
        devices: dict[str, AudioDevice] = {}
        errors: list[str] = []
        if "mic" in self.sources:
            try:
                dev = select_device(list_input_devices(self.audio_backend), self.mic_key, "input")
                if dev is None:
                    if str(self.mic_key).strip().lower() in ("", "auto"):
                        errors.append(self.i18n.t("live.no_input"))
                    else:
                        errors.append(self.i18n.t("live.device_missing", name=str(self.mic_key)))
                else:
                    devices["mic"] = dev
            except CaptureUnavailable as exc:
                errors.append(str(exc))
            except CaptureError as exc:
                errors.append(str(exc))
        if "loopback" in self.sources:
            try:
                dev = select_device(list_loopback_devices(self.audio_backend), self.loopback_key, "loopback")
                if dev is None:
                    if str(self.loopback_key).strip().lower() in ("", "auto"):
                        errors.append(self.i18n.t("live.no_loopback"))
                    else:
                        errors.append(self.i18n.t("live.device_missing", name=str(self.loopback_key)))
                else:
                    devices["loopback"] = dev
            except CaptureUnavailable as exc:
                errors.append(str(exc))
            except CaptureError as exc:
                errors.append(str(exc))
        return devices, errors

    # ------------------------------------------------------------------ 启停
    def start(self) -> dict:
        with self._lock:
            if self._closed:
                raise CaptureError("服务已关闭")
            if self.interpreter is not None:
                return {"started": True, "devices": {k: v.to_dict() for k, v in self._devices.items()}}
            if not self.sources:
                raise CaptureError(self.i18n.t("live.no_sources"))
            devices, errors = self._resolve_devices()
            if not devices:
                raise CaptureError("; ".join(errors) or self.i18n.t("live.no_audio_device"))
            for message in errors:
                self._emit({"type": "warning", "message": message})

            interp = RealtimeInterpreter(
                self.config, store=self.store, router=self.router, i18n=self.i18n,
                source_lang=self.source_lang, target_lang=self.target_lang, mode=self.mode,
                title=self.title, on_event=self._emit, tts=self.tts, **self.options,
            )
            self._stop = threading.Event()
            self._devices = devices
            if self.companion is not None:
                interp._tts_on_level = self.companion.set_level
            interp._stop_tts = self._stop
            self.interpreter = interp
            interp.start()
            self._threads = []
            for kind, dev in devices.items():
                speaker = self.speaker_label(kind)
                thread = threading.Thread(target=self._capture_loop, args=(kind, dev, speaker),
                                          name=f"amika-capture-{kind}", daemon=True)
                thread.start()
                self._threads.append(thread)
            names = " + ".join(self.speaker_label(k) for k in devices)
            self._emit({"type": "status", "message": self.i18n.t("live.started", sources=names),
                        "state": "running"})
            return {"started": True, "devices": {k: v.to_dict() for k, v in devices.items()}}

    def _capture_loop(self, kind: str, dev: AudioDevice, speaker: str) -> None:
        try:
            enhancer = build_enhancer(self.config, source=kind)
            for pcm in capture_blocks(dev, self._stop, block_ms=self.block_ms):
                interp = self.interpreter
                if interp is None or self._stop.is_set():
                    break
                if pcm:
                    if enhancer is not None:
                        pcm = enhancer.process(pcm)
                    if pcm:
                        interp.feed(pcm, speaker=speaker)
        except Exception as exc:
            if not self._stop.is_set():
                self._emit({"type": "error", "message": str(exc)})

    def stop(self, *, finalize: bool = True, **overrides) -> dict:
        with self._lock:
            interp = self.interpreter
            if interp is None:
                return self.last_result or {}
            self.interpreter = None
            threads = list(self._threads)
            self._threads = []
            self._stop.set()
        for thread in threads:
            thread.join(timeout=3.0)
        options = dict(self.options)
        for key, value in overrides.items():
            if key in options and value is not None:
                options[key] = value
        result = interp.stop(finalize=finalize, **options)
        try:
            if self.tts is not None and hasattr(self.tts, "stop"):
                self.tts.stop()
            if self.tts is not None and hasattr(self.tts, "close"):
                self.tts.close()
        except Exception:
            pass
        self.last_result = result
        return result

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            if self.interpreter is not None:
                self.stop(finalize=False)
        except Exception:
            pass
        try:
            if self._owns_router and self.router is not None and hasattr(self.router, "close"):
                self.router.close()
        except Exception:
            pass
        try:
            if self._owns_store and self.store is not None:
                self.store.close()
        except Exception:
            pass