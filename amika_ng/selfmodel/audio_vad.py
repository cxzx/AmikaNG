"""语音活动检测（VAD）：默认纯标准库的能量 VAD；可选 Silero ONNX（需要 numpy + onnxruntime）。

- EnergyVad 零依赖，适合离线兜底与单元测试；
- SileroOnnxVad 加载 silero_vad.onnx（约 2MB），在 CPU 跑，不占独显显存。
"""
from __future__ import annotations

import array
import math
import wave
from pathlib import Path
from typing import Optional


class VadError(Exception):
    pass


def read_wav_pcm16(path: str | Path) -> tuple[int, bytes]:
    """读取 16 位 PCM WAV，多声道自动混成单声道，返回 (采样率, pcm bytes)。"""
    with wave.open(str(path), "rb") as wav:
        channels = wav.getnchannels()
        width = wav.getsampwidth()
        rate = wav.getframerate()
        frames = wav.readframes(wav.getnframes())
    if width != 2:
        raise VadError("仅支持 16 位 PCM WAV")
    if channels > 1:
        samples = array.array("h")
        samples.frombytes(frames)
        mono = array.array("h", [0] * (len(samples) // channels))
        for i, value in enumerate(samples):
            mono[i // channels] += int(value / channels)
        frames = mono.tobytes()
    return rate, frames


class EnergyVad:
    """基于 RMS 能量的断句器：连续语音段超过静音阈值即切句，超过最大时长自动再切。"""

    def __init__(self, *, threshold: float = 0.015, frame_ms: int = 30,
                 min_silence_ms: int = 450, min_speech_ms: int = 250,
                 max_segment_s: float = 15.0, pad_ms: int = 120):
        self.threshold = float(threshold)
        self.frame_ms = int(frame_ms)
        self.min_silence_ms = int(min_silence_ms)
        self.min_speech_ms = int(min_speech_ms)
        self.max_segment_s = float(max_segment_s)
        self.pad_ms = int(pad_ms)

    def segments(self, pcm: bytes, sample_rate: int = 16000) -> list[tuple[float, float]]:
        if sample_rate <= 0:
            raise VadError("采样率必须大于 0")
        samples = array.array("h")
        samples.frombytes(pcm)
        if len(samples) == 0:
            return []
        frame_len = max(1, int(sample_rate * self.frame_ms / 1000))
        total_dur = len(samples) / float(sample_rate)
        frame_dur = frame_len / float(sample_rate)

        raw: list[tuple[float, float]] = []
        seg_start: Optional[float] = None
        last_voice_end: Optional[float] = None
        for idx in range(0, len(samples), frame_len):
            chunk = samples[idx:idx + frame_len]
            if not chunk:
                break
            rms = math.sqrt(sum(int(v) * int(v) for v in chunk) / len(chunk)) / 32768.0
            t = idx / float(sample_rate)
            if rms >= self.threshold:
                if seg_start is None:
                    seg_start = t
                last_voice_end = t + frame_dur
            elif seg_start is not None and last_voice_end is not None:
                if (t - last_voice_end) * 1000.0 >= self.min_silence_ms:
                    raw.append((seg_start, last_voice_end))
                    seg_start = None
                    last_voice_end = None
        if seg_start is not None and last_voice_end is not None:
            raw.append((seg_start, last_voice_end))

        # 过滤过短、加前后留白、拆分过长
        out: list[tuple[float, float]] = []
        min_speech = self.min_speech_ms / 1000.0
        pad = self.pad_ms / 1000.0
        for start, end in raw:
            if end - start < min_speech:
                continue
            start = max(0.0, start - pad)
            end = min(total_dur, end + pad)
            duration = end - start
            if duration <= self.max_segment_s:
                out.append((round(start, 3), round(end, 3)))
            else:
                parts = int(math.ceil(duration / self.max_segment_s))
                step = duration / parts
                for i in range(parts):
                    out.append((round(start + i * step, 3), round(start + (i + 1) * step, 3)))
        return out

    def segments_from_wav(self, wav_path: str | Path) -> list[tuple[float, float]]:
        rate, pcm = read_wav_pcm16(wav_path)
        return self.segments(pcm, rate)


class SileroOnnxVad:
    """Silero VAD（ONNX v4/v5）：通过自研 Windows ML 运行时接入（自动 NPU → DirectML GPU → CPU，约 2MB 模型）。

    ``model_path`` 默认 runtime/asr/models/silero_vad.onnx；可用 providers / preference 覆盖执行提供器顺序
    （例如 ``preference="cpu"`` 固定 CPU）。未安装 onnxruntime 或模型缺失时抛 VadError，由调用方退回 EnergyVad。
    """

    def __init__(self, model_path: str | Path, *, threshold: float = 0.5,
                 min_silence_ms: int = 450, min_speech_ms: int = 250,
                 max_segment_s: float = 15.0, providers: Optional[list[str]] = None,
                 preference: Optional[str] = None):
        try:
            import numpy as np  # type: ignore
        except Exception as exc:  # pragma: no cover - 需要额外依赖
            raise VadError("Silero VAD 需要 numpy") from exc
        from ..backends.winml import create_onnx_session, onnxruntime_available
        if not onnxruntime_available():
            raise VadError("Silero VAD 需要 Windows ML / onnxruntime：运行 amika_ng setup 自动安装 onnxruntime-directml")
        path = Path(model_path)
        if not path.is_file():
            raise VadError(f"找不到 Silero VAD 模型：{path}")
        self._np = np
        self._session = create_onnx_session(path, pref=preference, providers=providers)
        try:
            self.providers_used = list(self._session.get_providers())
        except Exception:
            self.providers_used = []
        self._input_names = {i.name for i in self._session.get_inputs()}
        self.threshold = float(threshold)
        self.min_silence_ms = int(min_silence_ms)
        self.min_speech_ms = int(min_speech_ms)
        self.max_segment_s = float(max_segment_s)

    def probabilities(self, pcm: bytes, sample_rate: int = 16000) -> list[tuple[float, float]]:
        """返回 [(chunk_start_s, chunk_end_s, prob)]（512 采样点一块，对应 32ms@16k）。"""
        np = self._np
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        if sample_rate != 16000:
            raise VadError("Silero VAD 需要 16kHz 输入")
        chunk = 512
        state = np.zeros((2, 1, 128), dtype=np.float32)
        context = np.zeros(64, dtype=np.float32)      # v5 原始 ONNX 输入 = 64 采样点上下文 + 512 采样点语音（576）
        sr = np.array(16000, dtype=np.int64)
        out: list[tuple[float, float, float]] = []
        for i in range(0, len(samples), chunk):
            piece = samples[i:i + chunk]
            if len(piece) < chunk:
                piece = np.pad(piece, (0, chunk - len(piece)))
            window = np.concatenate([context, piece.astype(np.float32)])
            feed = {"input": window.reshape(1, -1), "sr": sr}
            context = piece[-64:].astype(np.float32).copy()
            if "state" in self._input_names:
                feed["state"] = state
            outputs = self._session.run(None, feed)
            prob = float(np.asarray(outputs[0]).reshape(-1)[0])
            if len(outputs) > 1:
                state = np.asarray(outputs[1], dtype=np.float32)
            start = i / 16000.0
            end = min(len(samples), i + chunk) / 16000.0
            out.append((start, end, prob))
        return out

    def segments(self, pcm: bytes, sample_rate: int = 16000) -> list[tuple[float, float]]:
        probs = self.probabilities(pcm, sample_rate)
        total_dur = len(pcm) / 2 / float(sample_rate)
        raw: list[tuple[float, float]] = []
        seg_start: Optional[float] = None
        last_voice_end: Optional[float] = None
        for start, end, prob in probs:
            if prob >= self.threshold:
                if seg_start is None:
                    seg_start = start
                last_voice_end = end
            elif seg_start is not None and last_voice_end is not None:
                if (start - last_voice_end) * 1000.0 >= self.min_silence_ms:
                    raw.append((seg_start, last_voice_end))
                    seg_start, last_voice_end = None, None
        if seg_start is not None and last_voice_end is not None:
            raw.append((seg_start, last_voice_end))
        out: list[tuple[float, float]] = []
        for start, end in raw:
            if end - start < self.min_speech_ms / 1000.0:
                continue
            if end - start <= self.max_segment_s:
                out.append((round(start, 3), round(end, 3)))
            else:
                parts = int(math.ceil((end - start) / self.max_segment_s))
                step = (end - start) / parts
                for i in range(parts):
                    out.append((round(start + i * step, 3), round(start + (i + 1) * step, 3)))
        return out