"""实时麦克风音频增强（自研 DSP，numpy 加速；只在进程内运行，不依赖外部服务）。

处理链（16kHz 单声道 PCM 流式）：
  1. 输入增益与高通（去直流/低频轰鸣，默认 80Hz）；
  2. 流式 STFT 频谱降噪（Wiener 增益 + 噪声底跟踪 + 时频平滑，50% 重叠 OLA）；
  3. 自动增益控制 AGC（把忽大忽小的说话声拉到稳定音量，限制最大提升避免底噪爆炸）；
  4. 软限幅（防削波）与可选的轻微清晰度提升。

CLI `amika_ng mic test` 会打印增强前后的 RMS、峰值、底噪与 SNR 估算，方便本机实测。
"""
from __future__ import annotations

import math
import threading
from typing import Optional

DEFAULT_ENHANCE = {
    "enabled": True,
    "highpass_hz": 80.0,
    "noise_reduction": True,
    "nr_strength": 0.9,
    "nr_floor_db": -16.0,
    "agc": True,
    "target_rms": 0.12,
    "max_gain_db": 24.0,
    "min_gain_db": -12.0,
    "input_gain_db": 0.0,
    "limiter": 0.94,
    "presence_db": 1.5,
}


def _db_to_lin(db: float) -> float:
    return 10.0 ** (float(db) / 20.0)


def _lin_to_db(x: float) -> float:
    return 20.0 * math.log10(max(float(x), 1e-9))


def build_enhancer(config: Optional[dict], *, source: str = "mic") -> Optional["AudioEnhancer"]:
    """按配置构建增强器；默认只增强麦克风（回环音频保持原样，避免破坏会议音质）。"""
    audio = ((config or {}).get("interpret") or {}).get("audio") or {}
    ecfg = audio.get("enhance")
    if ecfg is None:
        ecfg = {"enabled": True} if source == "mic" else {"enabled": False}
    if not isinstance(ecfg, dict):
        ecfg = {"enabled": bool(ecfg)}
    if source != "mic" and "enabled" not in ecfg:
        ecfg = dict(ecfg, enabled=False)
    if not ecfg.get("enabled"):
        return None
    merged = dict(DEFAULT_ENHANCE)
    merged.update({k: v for k, v in ecfg.items() if v is not None})
    return AudioEnhancer(sample_rate=int(audio.get("sample_rate") or 16000), **{
        k: merged[k] for k in DEFAULT_ENHANCE if k in merged
    })


class AudioEnhancer:
    def __init__(self, *, sample_rate: int = 16000, enabled: bool = True,
                 highpass_hz: float = 80.0, noise_reduction: bool = True,
                 nr_strength: float = 0.9, nr_floor_db: float = -16.0,
                 agc: bool = True, target_rms: float = 0.12,
                 max_gain_db: float = 24.0, min_gain_db: float = -12.0,
                 input_gain_db: float = 0.0, limiter: float = 0.94,
                 presence_db: float = 1.5, frame_size: int = 512, hop_size: int = 256):
        self.sample_rate = max(8000, int(sample_rate))
        self.enabled = bool(enabled)
        self.highpass_hz = max(20.0, float(highpass_hz))
        self.noise_reduction = bool(noise_reduction)
        self.nr_strength = max(0.0, float(nr_strength))
        self.nr_floor = _db_to_lin(float(nr_floor_db))
        self.agc = bool(agc)
        self.target_rms = max(0.005, float(target_rms))
        self.max_gain = _db_to_lin(float(max_gain_db))
        self.min_gain = _db_to_lin(float(min_gain_db))
        self.input_gain = _db_to_lin(float(input_gain_db))
        self.limiter = max(0.1, min(1.0, float(limiter)))
        self.presence_gain = _db_to_lin(float(presence_db or 0.0))
        self.frame_size = 256 if int(frame_size) < 256 else int(frame_size)
        self.hop_size = self.frame_size // 2
        self._n = int(self.frame_size)
        self._hop = self.hop_size
        self._lock = threading.RLock()
        try:
            import numpy as np
            self._np = np
        except Exception:
            self._np = None
        self.reset()

    def reset(self) -> None:
        np = self._np
        self._inbuf = np.zeros(0, dtype=np.float32) if np is not None else []
        self._outbuf = np.zeros(self._n, dtype=np.float32) if np is not None else []
        self._prev_gain = None
        self._noise_mag = None
        self._frames = 0
        self._rms_env = 0.03
        self._agc_gain = 1.0
        self._stats = {"blocks": 0, "in_rms": 0.0, "out_rms": 0.0, "noise_db": -90.0,
                       "agc_gain_db": 0.0, "peak_in": 0.0, "peak_out": 0.0, "clipped": 0}
        self._window = None
        self._freqs = None
        if np is not None:
            n = self._n
            self._window = np.sqrt(np.hanning(n + 1)[:n]).astype(np.float32)
            self._freqs = np.fft.rfftfreq(n, 1.0 / self.sample_rate).astype(np.float32)

    # ------------------------------------------------------------------ 公共 API
    def process(self, pcm: bytes) -> bytes:
        """输入/输出：16kHz 单声道 int16 PCM bytes。"""
        if not pcm or not self.enabled:
            return pcm
        np = self._np
        if np is None:
            return self._process_fallback(pcm)
        arr = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        if arr.size == 0:
            return pcm
        with self._lock:
            peak_in = float(np.max(np.abs(arr)))
            self._stats["peak_in"] = max(self._stats["peak_in"], peak_in)
            arr = arr * self.input_gain
            self._inbuf = np.concatenate([self._inbuf, arr.astype(np.float32)])
            out_chunks: list = []
            n, hop = self._n, self._hop
            while self._inbuf.size >= n:
                frame = self._inbuf[:n]
                self._inbuf = self._inbuf[hop:]
                out_frame = self._process_frame(frame)
                self._outbuf = self._outbuf + out_frame
                out_chunks.append(self._outbuf[:hop].copy())
                self._outbuf = np.concatenate([self._outbuf[hop:], np.zeros(hop, dtype=np.float32)])
            if not out_chunks:
                return b""
            y = np.concatenate(out_chunks)
            y = self._apply_agc_and_limiter(y)
            # 统计
            self._stats["blocks"] += 1
            in_rms = float(np.sqrt(np.mean(arr * arr)))
            out_rms = float(np.sqrt(np.mean(y * y)))
            old_in = self._stats["in_rms"]
            old_out = self._stats["out_rms"]
            self._stats["in_rms"] = in_rms if old_in == 0 else old_in * 0.9 + in_rms * 0.1
            self._stats["out_rms"] = out_rms if old_out == 0 else old_out * 0.9 + out_rms * 0.1
            self._stats["peak_out"] = max(self._stats["peak_out"], float(np.max(np.abs(y))))
            noise_rms = self._noise_rms()
            self._stats["noise_db"] = _lin_to_db(noise_rms)
            self._stats["agc_gain_db"] = _lin_to_db(self._agc_gain)
            clipped = int(np.sum(np.abs(y) >= self.limiter - 1e-4))
            self._stats["clipped"] += clipped
            pcm_out = (np.clip(y, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            return pcm_out

    def process_int16(self, samples) -> list[int]:
        """测试/嵌入用：int16 列表或数组 → int16 列表。"""
        import array
        arr = array.array("h", list(samples))
        out = self.process(arr.tobytes())
        res = array.array("h")
        res.frombytes(out)
        return list(res)

    def flush(self, tail: bool = True) -> bytes:
        """结束流时把 OLA 尾部输出（可选），不到 1 帧的残留忽略。"""
        if not self.enabled or self._np is None:
            return b""
        with self._lock:
            np = self._np
            if self._inbuf.size > 0:
                pad = np.zeros(self._n - self._inbuf.size, dtype=np.float32)
                frame = np.concatenate([self._inbuf, pad])
                self._inbuf = np.zeros(0, dtype=np.float32)
                of = self._process_frame(frame)
                self._outbuf = self._outbuf + of
            padded = np.concatenate([self._outbuf, np.zeros(self._n, dtype=np.float32)])
            y = padded[:self._n]
            y = self._apply_agc_and_limiter(y)
            self._outbuf = np.zeros(self._n, dtype=np.float32)
            return (np.clip(y, -1.0, 1.0) * 32767.0).astype("<i2").tobytes() if tail else b""

    def stats(self) -> dict:
        with self._lock:
            s = dict(self._stats)
            s["input_db"] = _lin_to_db(s["in_rms"])
            s["output_db"] = _lin_to_db(s["out_rms"])
            s["noise_db"] = s["noise_db"]
            s["snr_in_db"] = _lin_to_db(s["in_rms"]) - s["noise_db"]
            s["snr_out_db"] = _lin_to_db(s["out_rms"]) - s["noise_db"]
            s["enabled"] = self.enabled
            s["sample_rate"] = self.sample_rate
            return s

    # ------------------------------------------------------------------ 内部 DSP
    def _process_frame(self, frame):
        np = self._np
        n = self._n
        win = self._window
        spec = np.fft.rfft(frame * win)
        mag = np.abs(spec).astype(np.float32)
        power = mag * mag
        freqs = self._freqs

        # 高通/去直流（频域斜坡，避免额外 IIR 状态）
        if self.highpass_hz > 0:
            hp_gain = np.clip((freqs - self.highpass_hz * 0.5) / max(self.highpass_hz, 1.0), 0.0, 1.0)
            spec = spec * hp_gain
            mag = mag * hp_gain
            power = power * hp_gain * hp_gain

        # 噪声底跟踪
        if self._noise_mag is None:
            noise = mag.copy()
        else:
            noise = self._noise_mag
        energy = float(np.mean(power)) + 1e-12
        noise_energy = float(np.mean(noise * noise)) + 1e-12
        speech_prob = float(np.clip((energy - noise_energy * 1.6) / (noise_energy * 4.0 + 1e-12), 0.0, 1.0))
        if self._frames < 8:
            alpha = 0.25
        elif speech_prob > 0.65:
            alpha = 0.002  # 说话期间几乎不抬高噪声底
        else:
            alpha = 0.08 * (1.0 - speech_prob) + 0.003
        noise = (1.0 - alpha) * noise + alpha * mag
        # 防止噪声底在瞬态上暴涨
        noise = np.minimum(noise, np.maximum(mag * 1.2, noise * 0.9 + 1e-9))
        self._noise_mag = noise.astype(np.float32)

        # Wiener 增益
        if self.noise_reduction and self.nr_strength > 0:
            ratio = (self.nr_strength * noise) / (mag + 1e-9)
            g = np.sqrt(np.maximum(0.0, 1.0 - ratio * ratio))
            g = np.clip(g, self.nr_floor, 1.0)
            if self._prev_gain is not None and self._prev_gain.shape == g.shape:
                g = 0.55 * self._prev_gain + 0.45 * g
            # 频率 3 点平滑
            if g.size > 3:
                g[1:-1] = 0.25 * g[:-2] + 0.5 * g[1:-1] + 0.25 * g[2:]
            self._prev_gain = g.astype(np.float32)
            spec = spec * g

        # 轻微 presence 提亮（1.5k–4k）
        if self.presence_gain > 1.01:
            band = (freqs >= 1500.0) & (freqs <= 4000.0)
            spec[band] = spec[band] * (1.0 + (self.presence_gain - 1.0) * 0.6)

        frame_out = np.fft.irfft(spec, n=n).astype(np.float32) * win
        self._frames += 1
        return frame_out

    def _apply_agc_and_limiter(self, y):
        np = self._np
        if y.size == 0:
            return y
        if self.agc:
            rms = float(np.sqrt(np.mean(y * y))) + 1e-9
            self._rms_env = 0.85 * self._rms_env + 0.15 * rms
            env = max(self._rms_env, 1e-4)
            desired = self.target_rms / env
            desired = float(np.clip(desired, self.min_gain, self.max_gain))
            # 提升快、回落慢，避免呼吸感
            if desired > self._agc_gain:
                self._agc_gain = 0.75 * self._agc_gain + 0.25 * desired
            else:
                self._agc_gain = 0.97 * self._agc_gain + 0.03 * desired
            y = y * self._agc_gain
        # 软膝限幅
        lim = self.limiter
        knee = lim * 0.82
        mag = np.abs(y)
        over = mag > knee
        if bool(np.any(over)):
            span = max(1e-6, lim - knee)
            comp = knee + span * np.tanh((mag[over] - knee) / span)
            y = y.copy()
            y[over] = np.sign(y[over]) * comp
        return np.clip(y, -lim, lim).astype(np.float32)

    def _noise_rms(self) -> float:
        np = self._np
        if self._noise_mag is None:
            return 0.0
        # Parseval：单边幅度谱 → 时域 RMS 近似（除以 sqrt(N*N/2) 等比例）
        n = self._n
        try:
            mean_power = float(np.mean(self._noise_mag ** 2)) * 2.0 / (n * n)
            return math.sqrt(max(0.0, mean_power))
        except Exception:
            return 0.0

    def _process_fallback(self, pcm: bytes) -> bytes:
        """没有 numpy 时的保守兜底：仅做输入增益与软限幅。"""
        import array
        a = array.array("h")
        a.frombytes(pcm)
        out = []
        for v in a:
            x = (v / 32768.0) * self.input_gain
            x = max(-self.limiter, min(self.limiter, x))
            out.append(int(round(x * 32767.0)))
        return array.array("h", out).tobytes()


def analyze_pcm(pcm: bytes) -> dict:
    """对一段 PCM 给出质量指标：RMS、峰值、底噪（10% 分位块 RMS）、SNR、削波比例、直流偏移。"""
    try:
        import numpy as np
    except Exception:
        return {}
    if not pcm:
        return {"rms_db": -90.0, "peak_db": -90.0, "noise_db": -90.0,
                "snr_db": 0.0, "clipping": 0.0, "dc": 0.0}
    a = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    if a.size == 0:
        return {"rms_db": -90.0, "peak_db": -90.0, "noise_db": -90.0,
                "snr_db": 0.0, "clipping": 0.0, "dc": 0.0}
    rms = float(np.sqrt(np.mean(a * a)))
    peak = float(np.max(np.abs(a)))
    clip = float(np.mean(np.abs(a) > 0.985))
    block = max(160, int(0.02 * 16000))
    nblocks = max(1, a.size // block)
    block_rms = np.array([float(np.sqrt(np.mean(a[i * block:(i + 1) * block] ** 2)))
                          for i in range(nblocks)]) if nblocks <= 500 else None
    if block_rms is not None and block_rms.size:
        noise = float(np.percentile(block_rms, 10))
        speech = float(np.percentile(block_rms, 95))
    else:
        # 大文件抽样
        step = max(1, a.size // (block * 200))
        chunks = a[::step]
        noise = float(np.percentile(np.abs(chunks), 20)) * 0.5
        speech = float(np.percentile(np.abs(chunks), 95))
    return {
        "rms_db": round(_lin_to_db(rms), 2), "peak_db": round(_lin_to_db(peak), 2),
        "noise_db": round(_lin_to_db(noise), 2),
        "snr_db": round(max(0.0, _lin_to_db(speech) - _lin_to_db(noise)), 2),
        "clipping": round(clip, 5), "dc": round(float(np.mean(a)), 6),
    }

def float_frames_to_pcm16(frames, channels: int = 1) -> bytes:
    """把 [-1, 1] 浮点帧（ndarray 或 buffer）转为单声道 int16 PCM bytes。"""
    import numpy as _np
    if isinstance(frames, _np.ndarray):
        arr = frames.astype(_np.float32, copy=False)
    else:
        arr = _np.frombuffer(frames, dtype=_np.float32)
    if int(channels) > 1:
        flat = arr.reshape(-1)
        usable = (flat.size // int(channels)) * int(channels)
        arr = flat[:usable].reshape(-1, int(channels)).mean(axis=1)
    else:
        arr = arr.reshape(-1)
    return (_np.clip(arr, -1.0, 1.0) * 32767.0).astype(_np.int16).tobytes()
