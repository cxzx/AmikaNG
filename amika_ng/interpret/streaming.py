"""实时流式同传：StreamingVad 在线断句 + RealtimeInterpreter（识别 → 翻译 → 会议会话 → 事件）。

- StreamingVad：逐帧 RMS 能量断句，支持预卷（不吞句首）、静音收句、超长强制切分；
- RealtimeInterpreter：feed() 可由采集线程调用（只做轻量 VAD + 入队），后台 worker 线程
  顺序执行 whisper.cpp 与 LLM 翻译，通过 on_event 推送字幕事件，并实时写入 MeetingSession。
"""
from __future__ import annotations

import math
import queue
import tempfile
import threading
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from ..i18n import I18n
from ..selfmodel.memory_store import MemoryStore
from .asr import TwoPassAsr
from .highprec import domain_context, join_segment_text
from .meeting import MeetingSession
from .minutes import MinutesGenerator
from .models import InterpretError
from .pipeline import HIGH_MODES, MODES, OfflineInterpreter


@dataclass
class SegmentAudio:
    pcm: bytes
    sample_rate: int = 16000
    t_start: float = 0.0
    t_end: float = 0.0

    @property
    def duration(self) -> float:
        return max(0.0, self.t_end - self.t_start)


def write_pcm16_wav(path: str | Path, pcm: bytes, sample_rate: int = 16000, channels: int = 1) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(int(sample_rate))
        wav.writeframes(pcm)
    return out


class StreamingVad:
    """流式能量 VAD：与 EnergyVad 参数语义一致，但逐块喂入、实时吐句。"""

    def __init__(self, *, sample_rate: int = 16000, threshold: float = 0.015, frame_ms: int = 30,
                 min_silence_ms: int = 450, min_speech_ms: int = 250, max_segment_s: float = 15.0,
                 pad_ms: int = 120, pre_roll_ms: int = 300):
        if sample_rate <= 0:
            raise ValueError("采样率必须大于 0")
        self.sample_rate = int(sample_rate)
        self.threshold = float(threshold)
        self.frame_ms = int(frame_ms)
        self.min_silence_ms = int(min_silence_ms)
        self.min_speech_ms = int(min_speech_ms)
        self.max_segment_s = float(max_segment_s)
        self.pad_ms = int(pad_ms)
        self.pre_roll_ms = int(pre_roll_ms)

        self._frame_len = max(1, int(self.sample_rate * self.frame_ms / 1000))
        self._frame_dur = self._frame_len / float(self.sample_rate)
        self._frame_bytes = self._frame_len * 2
        self._max_frames = max(1, int(round(self.max_segment_s / self._frame_dur)))
        self._min_speech_frames = max(1, int(math.ceil(self.min_speech_ms / float(self.frame_ms))))
        self._min_silence_frames = max(1, int(math.ceil(self.min_silence_ms / float(self.frame_ms))))
        self._pad_frames = max(0, int(math.ceil(self.pad_ms / float(self.frame_ms))))
        self._pre_roll_frames = max(0, int(math.ceil(self.pre_roll_ms / float(self.frame_ms))))

        self._pending = bytearray()
        self._pre_roll: list[bytes] = []
        self._frames: list[bytes] = []
        self._voice_frames = 0
        self._trailing_silence = 0
        self._active = False
        self._seg_start_frame = 0
        self._global_frame = 0
        self.dropped_short = 0

    # ------------------------------------------------------------------ 帧处理
    @staticmethod
    def _rms(frame: bytes) -> float:
        try:
            import audioop
            return audioop.rms(frame, 2) / 32768.0
        except Exception:  # pragma: no cover - 3.13 无 audioop
            import array
            samples = array.array("h")
            samples.frombytes(frame)
            if not samples:
                return 0.0
            return math.sqrt(sum(int(v) * int(v) for v in samples) / len(samples)) / 32768.0

    def _finish(self, *, force: bool) -> Optional[SegmentAudio]:
        frames = self._frames
        if not force and self._trailing_silence > self._pad_frames:
            extra = self._trailing_silence - self._pad_frames
            if extra > 0:
                frames = frames[:-extra]
        voice = self._voice_frames
        start_frame = self._seg_start_frame
        self._active = False
        self._frames = []
        self._voice_frames = 0
        self._trailing_silence = 0
        self._pre_roll.clear()
        if not force and voice < self._min_speech_frames:
            self.dropped_short += 1
            return None
        if not frames:
            return None
        pcm = b"".join(frames)
        return SegmentAudio(
            pcm=pcm, sample_rate=self.sample_rate,
            t_start=round(start_frame * self._frame_dur, 3),
            t_end=round((start_frame + len(frames)) * self._frame_dur, 3),
        )

    def _push_frame(self, frame: bytes) -> Optional[SegmentAudio]:
        idx = self._global_frame
        self._global_frame += 1
        if self._rms(frame) >= self.threshold:
            if not self._active:
                self._active = True
                self._frames = list(self._pre_roll)
                self._seg_start_frame = max(0, idx - len(self._frames))
                self._voice_frames = 0
                self._trailing_silence = 0
            self._frames.append(frame)
            self._voice_frames += 1
            self._trailing_silence = 0
            self._pre_roll.clear()
            if len(self._frames) >= self._max_frames:
                return self._finish(force=True)
        elif self._active:
            self._frames.append(frame)
            self._trailing_silence += 1
            if self._trailing_silence >= self._min_silence_frames:
                return self._finish(force=False)
        else:
            self._pre_roll.append(frame)
            if len(self._pre_roll) > self._pre_roll_frames:
                self._pre_roll.pop(0)
        return None

    # ------------------------------------------------------------------ 对外接口
    def feed(self, pcm: bytes) -> list[SegmentAudio]:
        if pcm:
            self._pending.extend(pcm)
        out: list[SegmentAudio] = []
        while len(self._pending) >= self._frame_bytes:
            frame = bytes(self._pending[:self._frame_bytes])
            del self._pending[:self._frame_bytes]
            seg = self._push_frame(frame)
            if seg is not None:
                out.append(seg)
        return out

    def flush(self) -> list[SegmentAudio]:
        out: list[SegmentAudio] = []
        if self._active and self._pending:
            rest = bytes(self._pending)[:self._frame_bytes]
            self._pending.clear()
            if len(rest) < self._frame_bytes:
                rest = rest + b"\x00" * (self._frame_bytes - len(rest))
            seg = self._push_frame(rest)
            if seg is not None:
                out.append(seg)
        self._pending.clear()
        if self._active:
            seg = self._finish(force=False)
            if seg is not None:
                out.append(seg)
        self._pre_roll.clear()
        return out

    @property
    def active(self) -> bool:
        return self._active


class SileroStreamingVad:
    """流式 Silero VAD（ONNX，经自研 Windows ML 运行时自动选 NPU → DirectML GPU → CPU）。

    与 StreamingVad 接口一致：逐块喂入 16k 单声道 PCM，内部按 512 采样点（32ms）一块做状态化概率推理，
    连续语音超过阈值即开句、静音超过阈值收句、超长强制切分。模型缺失或 onnxruntime 不可用时由调用方退回能量 VAD。
    """

    CHUNK = 512

    def __init__(self, model_path: str, *, threshold: float = 0.5, min_silence_ms: int = 450,
                 min_speech_ms: int = 250, max_segment_s: float = 15.0, pad_ms: int = 120,
                 pre_roll_ms: int = 300, providers: Optional[list[str]] = None,
                 preference: Optional[str] = None):
        import numpy as np  # type: ignore
        from ..backends.winml import create_onnx_session
        self._np = np
        self._session = create_onnx_session(model_path, pref=preference, providers=providers)
        try:
            self.providers_used = list(self._session.get_providers())
        except Exception:
            self.providers_used = []
        self._inputs = {i.name for i in self._session.get_inputs()}
        self.sample_rate = 16000
        self.threshold = float(threshold)
        self.min_silence_ms = int(min_silence_ms)
        self.min_speech_ms = int(min_speech_ms)
        self.max_segment_s = float(max_segment_s)
        self.pad_ms = int(pad_ms)
        self.pre_roll_ms = int(pre_roll_ms)
        self._frame_len = self.CHUNK
        self._frame_dur = self.CHUNK / 16000.0
        self._frame_bytes = self.CHUNK * 2
        self._max_frames = max(1, int(round(self.max_segment_s / self._frame_dur)))
        self._min_speech_frames = max(1, int(math.ceil(self.min_speech_ms / (self._frame_dur * 1000.0))))
        self._min_silence_frames = max(1, int(math.ceil(self.min_silence_ms / (self._frame_dur * 1000.0))))
        self._pad_frames = max(0, int(math.ceil(self.pad_ms / (self._frame_dur * 1000.0))))
        self._pre_roll_frames = max(0, int(math.ceil(self.pre_roll_ms / (self._frame_dur * 1000.0))))

        self._pending = bytearray()
        self._pre_roll: list[bytes] = []
        self._frames: list[bytes] = []
        self._voice_frames = 0
        self._trailing_silence = 0
        self._active = False
        self._seg_start_frame = 0
        self._global_frame = 0
        self.dropped_short = 0
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(64, dtype=np.float32)

    def _reset_state(self) -> None:
        self._state = self._np.zeros((2, 1, 128), dtype=self._np.float32)
        self._context = self._np.zeros(64, dtype=self._np.float32)

    def _prob(self, frame: bytes) -> float:
        np = self._np
        samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32) / 32768.0
        # Silero v5 原始 ONNX 模型每步输入 576 点 @16k = 64 点上下文 + 512 点新语音（即 32ms 推理步长）
        window = np.concatenate([self._context, samples[:512]]) if samples.size >= 512 else \
            np.concatenate([self._context, np.zeros(512, dtype=np.float32)])
        feed = {"input": window.reshape(1, -1), "sr": np.array(16000, dtype=np.int64)}
        if "state" in self._inputs:
            feed["state"] = self._state
        outputs = self._session.run(None, feed)
        prob = float(np.asarray(outputs[0]).reshape(-1)[0])
        if len(outputs) > 1:
            self._state = np.asarray(outputs[1], dtype=np.float32)
        self._context = samples[-64:].astype(np.float32).copy()
        return prob

    def _finish(self, *, force: bool) -> Optional[SegmentAudio]:
        frames = self._frames
        if not force and self._trailing_silence > self._pad_frames:
            extra = self._trailing_silence - self._pad_frames
            if extra > 0:
                frames = frames[:-extra]
        voice = self._voice_frames
        start_frame = self._seg_start_frame
        self._active = False
        self._frames = []
        self._voice_frames = 0
        self._trailing_silence = 0
        self._pre_roll.clear()
        self._reset_state()
        if not force and voice < self._min_speech_frames:
            self.dropped_short += 1
            return None
        if not frames:
            return None
        return SegmentAudio(pcm=b"".join(frames), sample_rate=16000,
                            t_start=round(start_frame * self._frame_dur, 3),
                            t_end=round((start_frame + len(frames)) * self._frame_dur, 3))

    def _push_frame(self, frame: bytes) -> Optional[SegmentAudio]:
        idx = self._global_frame
        self._global_frame += 1
        if self._prob(frame) >= self.threshold:
            if not self._active:
                self._active = True
                self._frames = list(self._pre_roll)
                self._seg_start_frame = max(0, idx - len(self._frames))
                self._voice_frames = 0
                self._trailing_silence = 0
            self._frames.append(frame)
            self._voice_frames += 1
            self._trailing_silence = 0
            self._pre_roll.clear()
            if len(self._frames) >= self._max_frames:
                return self._finish(force=True)
        elif self._active:
            self._frames.append(frame)
            self._trailing_silence += 1
            if self._trailing_silence >= self._min_silence_frames:
                return self._finish(force=False)
        else:
            self._pre_roll.append(frame)
            if len(self._pre_roll) > self._pre_roll_frames:
                self._pre_roll.pop(0)
        return None

    def feed(self, pcm: bytes) -> list[SegmentAudio]:
        if pcm:
            self._pending.extend(pcm)
        out: list[SegmentAudio] = []
        while len(self._pending) >= self._frame_bytes:
            frame = bytes(self._pending[:self._frame_bytes])
            del self._pending[:self._frame_bytes]
            seg = self._push_frame(frame)
            if seg is not None:
                out.append(seg)
        return out

    def flush(self) -> list[SegmentAudio]:
        out: list[SegmentAudio] = []
        if self._active and self._pending:
            rest = bytes(self._pending)[:self._frame_bytes]
            self._pending.clear()
            if len(rest) < self._frame_bytes:
                rest = rest + b"\x00" * (self._frame_bytes - len(rest))
            seg = self._push_frame(rest)
            if seg is not None:
                out.append(seg)
        self._pending.clear()
        if self._active:
            seg = self._finish(force=False)
            if seg is not None:
                out.append(seg)
        self._pre_roll.clear()
        self._reset_state()
        return out

    @property
    def active(self) -> bool:
        return self._active


class RealtimeInterpreter:
    """实时同传会话：feed() → 断句 → whisper.cpp → LLM 翻译 → 会议记录 + 字幕事件。

    事件（on_event 回调，可在任意线程被调用）：
      {"type": "segment", "seq", "t_start", "t_end", "speaker", "source_text",
       "translated_text", "source_lang", "target_lang", "uncertain", "confidence"}
      {"type": "processing", "speaker", "t_start", "t_end"}
      {"type": "status" | "warning" | "error", "message": "..."}
      {"type": "done", "meeting_id", "segments", "exports"}
    """

    def __init__(self, config: dict, *, store: MemoryStore, router=None, i18n: Optional[I18n] = None,
                 source_lang: Optional[str] = None, target_lang: Optional[str] = None,
                 mode: Optional[str] = None, title: Optional[str] = None,
                 on_event: Optional[Callable[[dict], None]] = None,
                 generate_minutes: bool = True, export: bool = True,
                 formats: tuple[str, ...] = ("md",), write_memory: Optional[bool] = None,
                 tts=None):
        self.config = config
        self.cfg = config.get("interpret") or {}
        mode = mode or self.cfg.get("mode") or "standard"
        if mode not in MODES:
            raise InterpretError(f"未知模式：{mode}（可选：{', '.join(MODES)}）")
        self.mode = mode
        self.i18n = i18n or I18n((config.get("ui") or {}).get("locale", "auto"))
        self.store = store
        self.router = router
        self.on_event = on_event
        self.helper = OfflineInterpreter(config, store=store, router=router, i18n=self.i18n)

        self.source_lang = source_lang or self.cfg.get("source_lang") or "auto"
        self.target_lang = target_lang or self.cfg.get("target_lang") or "zh-CN"
        self.title = title or f"{self.i18n.t('interpret.title')} {datetime.now():%Y-%m-%d %H:%M}"

        self.asr = self.helper.asr_for_mode(mode)
        # 高精度 / 混合模式：第一遍用标准模型快速出字幕，句末用高精度大模型对同一段音频复校
        self.accurate_asr = self.asr.accurate if isinstance(self.asr, TwoPassAsr) else None
        self.notes: list[str] = list(self.helper.notes)
        translator = self.helper.build_translator(
            store, mode=mode, source_lang=self.source_lang, target_lang=self.target_lang
        ) if router is not None else None
        if translator is None:
            self.notes.append(self.i18n.t("interpret.no_model"))

        meeting_cfg = self.cfg.get("meeting") or {}
        self.generate_minutes = bool(generate_minutes)
        minutes_gen = MinutesGenerator(
            router, model=self.cfg.get("llm_model"),
            max_tokens=int(meeting_cfg.get("minutes_max_tokens") or 1500),
        ) if (self.generate_minutes and router is not None) else None
        context_provider = None
        if mode in HIGH_MODES and bool(self.cfg.get("domain_memory", True)) \
                and bool((config.get("memory") or {}).get("enabled", True)):
            context_provider = lambda text: domain_context(store, text, self.target_lang)
        self.session = MeetingSession(
            store, title=self.title, source_lang=self.source_lang, target_lang=self.target_lang,
            mode=mode, translator=translator, minutes_generator=minutes_gen,
            export_dir=self.helper._export_dir(), i18n=self.i18n,
            context_provider=context_provider,
        )
        self.export = bool(export)
        self.formats = tuple(formats or ("md",))
        self.write_memory = bool(meeting_cfg.get("write_memory", True)) if write_memory is None else bool(write_memory)
        self.tts = tts
        self._stop_tts = threading.Event()

        self._vads: dict = {}
        self._rs_states: dict[str, object] = {}
        self._lock = threading.RLock()
        self._queue: queue.Queue = queue.Queue(maxsize=int(self.cfg.get("queue_max") or 64))
        self._worker: Optional[threading.Thread] = None
        self._started = False
        self._finished = False
        self._errors: list[str] = []
        self._dropped = 0
        self._result: Optional[dict] = None

    # ------------------------------------------------------------------ 事件 / 队列
    def _emit(self, event: dict) -> None:
        cb = self.on_event
        if cb is None:
            return
        try:
            cb(event)
        except Exception:
            pass

    def _vad_for(self, speaker: str):
        vad = self._vads.get(speaker)
        if vad is None:
            vcfg = self.cfg.get("vad") or {}
            engine = str(vcfg.get("engine") or "auto").lower()
            if engine in ("silero", "onnx", "auto"):
                raw = str(vcfg.get("model") or "runtime/asr/models/silero_vad.onnx").strip()
                model = Path(raw)
                if not model.is_absolute():
                    cfg_path = self.config.get("_config_path")
                    base = Path(cfg_path).resolve().parent if cfg_path else Path.cwd()
                    model = base / model
                if model.is_file():
                    try:
                        thr = vcfg.get("threshold_silero")
                        if thr is None:
                            thr = vcfg.get("threshold") if (vcfg.get("threshold") or 0) > 0.1 else 0.5
                        vad = SileroStreamingVad(
                            str(model), threshold=float(thr),
                            min_silence_ms=int(vcfg.get("min_silence_ms") or 450),
                            min_speech_ms=int(vcfg.get("min_speech_ms") or 250),
                            max_segment_s=float(vcfg.get("max_segment_s") or 15.0),
                            pad_ms=int(vcfg.get("pad_ms") or 120),
                            pre_roll_ms=int(vcfg.get("pre_roll_ms") or 300),
                        )
                        self._emit({"type": "status", "message": "VAD：Silero ONNX（Windows ML · "
                                    + ("、".join(vad.providers_used) or "CPU") + "）"})
                    except Exception as exc:
                        self._emit({"type": "warning",
                                    "message": f"Silero VAD 不可用（{type(exc).__name__}: {exc}），已退回能量 VAD"})
                elif engine in ("silero", "onnx"):
                    self._emit({"type": "warning", "message": f"找不到 Silero VAD 模型：{model}，已退回能量 VAD"})
            if vad is None:
                vad = StreamingVad(
                    sample_rate=16000,
                    threshold=float(vcfg.get("threshold") or 0.015),
                    min_silence_ms=int(vcfg.get("min_silence_ms") or 450),
                    min_speech_ms=int(vcfg.get("min_speech_ms") or 250),
                    max_segment_s=float(vcfg.get("max_segment_s") or 15.0),
                    pad_ms=int(vcfg.get("pad_ms") or 120),
                    pre_roll_ms=int(vcfg.get("pre_roll_ms") or 300),
                )
            self._vads[speaker] = vad
        return vad

    def _enqueue(self, speaker: str, seg: SegmentAudio) -> None:
        try:
            self._queue.put_nowait((speaker, seg))
        except queue.Full:
            self._dropped += 1
            self._emit({"type": "warning", "message": self.i18n.t("live.queue_full", count=self._dropped)})

    def _to_16k(self, pcm: bytes, sample_rate: int, speaker: str) -> bytes:
        if sample_rate == 16000:
            return pcm
        try:
            import audioop
            state = self._rs_states.get(speaker)
            converted, state = audioop.ratecv(pcm, 2, 1, int(sample_rate), 16000, state)
            self._rs_states[speaker] = state
            return converted
        except Exception as exc:
            raise InterpretError(f"无法重采样 {sample_rate}Hz → 16000Hz：{exc}") from exc

    # ------------------------------------------------------------------ 对外接口
    def feed(self, pcm: bytes, *, sample_rate: int = 16000, speaker: str = "") -> list[SegmentAudio]:
        """喂入一块单声道 16 位 PCM（采集线程调用）；返回本次切出的完整句子。"""
        if self._finished:
            raise InterpretError("实时同传会话已结束")
        if not pcm:
            return []
        pcm16 = self._to_16k(bytes(pcm), int(sample_rate or 16000), speaker)
        with self._lock:
            vad = self._vad_for(speaker)
            segments = vad.feed(pcm16)
        for seg in segments:
            self._enqueue(speaker, seg)
        return segments

    def end_source(self, speaker: str = "") -> list[SegmentAudio]:
        """某个音源结束（或用户停止）：冲掉该音源未收尾的句子并入队。"""
        out: list[SegmentAudio] = []
        with self._lock:
            items = [(speaker, self._vads[speaker])] if (speaker and speaker in self._vads) \
                else ([] if speaker else list(self._vads.items()))
            for spk, vad in items:
                for seg in vad.flush():
                    out.append(seg)
                    self._enqueue(spk, seg)
        return out

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._worker = threading.Thread(target=self._run, name="amika-rt-worker", daemon=True)
            self._worker.start()
        self._emit({"type": "status", "message": self.i18n.t("live.listening")})

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                speaker, seg = item
                self._process(speaker, seg)
            except Exception as exc:
                msg = f"{type(exc).__name__}: {exc}"
                self._errors.append(msg)
                self._emit({"type": "error", "message": msg})
            finally:
                self._queue.task_done()

    def _process(self, speaker: str, seg: SegmentAudio) -> None:
        self._emit({"type": "processing", "speaker": speaker, "t_start": seg.t_start, "t_end": seg.t_end})
        with tempfile.TemporaryDirectory(prefix="amika_ng_rt_") as tmp:
            wav = write_pcm16_wav(Path(tmp) / "seg.wav", seg.pcm, seg.sample_rate)
            lang = None if self.source_lang == "auto" else self.source_lang
            # 第一遍：标准小模型（快速出字幕）
            first_asr = self.asr.fast if isinstance(self.asr, TwoPassAsr) else self.asr
            detected, asr_segments = first_asr.transcribe(wav, language=lang)
            # 第二遍（高精度 / 混合模式）：句末用高精度大模型对同一段音频重识别校正
            if self.accurate_asr is not None:
                try:
                    ref_detected, ref_segments = self.accurate_asr.transcribe(wav, language=lang)
                    if join_segment_text(ref_segments):
                        asr_segments = ref_segments
                        detected = ref_detected or detected
                except Exception as exc:  # noqa: BLE001 - 复校失败保留第一遍结果
                    self._emit({"type": "warning", "message":
                                f"高精度复校失败，保留第一遍结果：{type(exc).__name__}: {exc}"})
        detected = detected or ("" if self.source_lang == "auto" else self.source_lang)
        try:
            from ..lingua_boost import enhance_transcript
        except Exception:
            enhance_transcript = None
        for item in asr_segments:
            text = (item.text or "").strip()
            if not text:
                continue
            enh = None
            if enhance_transcript is not None:
                try:
                    enh = enhance_transcript(text, detected_lang=detected or self.source_lang,
                                             config=getattr(self, "config", None))
                    text = str(enh.get("text") or text).strip() or text
                except Exception:
                    enh = None
            seg_obj = self.session.add_segment(
                text, t_start=round(seg.t_start + float(item.t_start or 0.0), 2),
                t_end=round(seg.t_start + float(item.t_end or 0.0), 2),
                speaker=speaker, source_lang=detected or self.source_lang,
                confidence=float(getattr(item, "confidence", 1.0) or 1.0),
            )
            self._emit({
                "type": "segment", "seq": seg_obj.seq, "t_start": seg_obj.t_start,
                "t_end": seg_obj.t_end, "speaker": seg_obj.speaker,
                "source_text": seg_obj.source_text, "translated_text": seg_obj.translated_text,
                "source_lang": detected or self.source_lang, "target_lang": self.target_lang,
                "uncertain": seg_obj.uncertain, "confidence": seg_obj.confidence,
                "dialect": (enh or {}).get("dialect", ""),
                "dialect_name": (enh or {}).get("dialect_name", ""),
            })
            if self.tts is not None and seg_obj.translated_text:
                try:
                    self._emit({"type": "tts_start", "seq": seg_obj.seq,
                                "text": seg_obj.translated_text, "lang": self.target_lang,
                                "speaker": seg_obj.speaker})
                    tts_kwargs = {}
                    if hasattr(self, "_tts_on_level"):
                        tts_kwargs["on_level"] = self._tts_on_level
                    if hasattr(self, "_stop_tts") and self._stop_tts is not None:
                        tts_kwargs["stop_event"] = self._stop_tts
                    try:
                        self.tts.speak(seg_obj.translated_text, self.target_lang, **tts_kwargs)
                    except TypeError:
                        self.tts.speak(seg_obj.translated_text, self.target_lang)
                    self._emit({"type": "tts_end", "seq": seg_obj.seq,
                                "text": seg_obj.translated_text, "lang": self.target_lang})
                except Exception as exc:
                    self._emit({"type": "tts_end", "seq": seg_obj.seq, "error": str(exc)})
                    self._emit({"type": "warning", "message": str(exc)})

    def stop(self, *, finalize: bool = True, generate_minutes: Optional[bool] = None,
             export: Optional[bool] = None, formats: Optional[tuple[str, ...]] = None,
             write_memory: Optional[bool] = None) -> dict:
        """冲刷所有未收尾的句子，等待 worker 处理完，然后生成纪要/导出/写记忆。"""
        self._stop_tts.set()
        try:
            if self.tts is not None and hasattr(self.tts, "stop"):
                self.tts.stop()
        except Exception:
            pass
        if self._finished:
            return self._result or {}
        # 1) 把各音源残留句子入队（保留各自的说话人标签）
        with self._lock:
            for spk, vad in list(self._vads.items()):
                for seg in vad.flush():
                    self._enqueue(spk, seg)
        # 2) 结束 worker
        worker = self._worker
        if worker is not None and worker.is_alive():
            self._queue.put(None)
            worker.join()
        self._finished = True
        if not self._started:
            # 从未 start 过也要能收尾
            pass

        if not finalize:
            result = {
                "meeting_id": self.session.meeting_id, "title": self.session.title,
                "mode": self.mode, "segments": [s.to_dict() for s in self.session.segments],
                "minutes": None, "exports": [], "export_errors": [], "memory_id": None,
                "translation_errors": list(self.session.last_errors),
                "notes": self.notes + list(self.session.last_errors) + self._errors,
                "dropped_segments": self._dropped,
            }
            self._result = result
            return result

        use_minutes = self.generate_minutes if generate_minutes is None else bool(generate_minutes)
        use_export = self.export if export is None else bool(export)
        use_formats = tuple(formats or self.formats)
        use_memory = self.write_memory if write_memory is None else bool(write_memory)
        if use_minutes or use_export or use_memory:
            # 只有确实要做纪要/导出/写记忆时才提示，避免纯实时字幕场景出现误导性状态
            self._emit({"type": "status", "message": self.i18n.t("live.finalizing")})
        result = self.session.finalize(
            title=None, generate_minutes=use_minutes, export=use_export,
            formats=use_formats, write_memory=bool(use_memory) and use_minutes,
        )
        result["notes"] = self.notes + list(result.get("translation_errors") or []) + self._errors
        result["dropped_segments"] = self._dropped
        self._result = result
        self._emit({
            "type": "done", "meeting_id": result.get("meeting_id"),
            "segments": len(result.get("segments") or []), "exports": result.get("exports") or [],
        })
        return result