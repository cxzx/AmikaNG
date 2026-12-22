"""Amika 自研阶段 3：真实语料训练管线 + 帧级神经声码器（原创 NumPy）。

与阶段 2 的关系：
    阶段 2 用「拼音特征 → 声学头 → 谐波/噪声微型声码器」直接出声；
    阶段 3 增加 40 维帧特征 + 129 维 STFT 对数幅度谱预测的帧级神经声码器，
    用 Griffin-Lim 自研相位重建生成波形，并支持从真实语音语料训练：
        <corpus>/manifest.jsonl  {"audio":"x.wav","text":"...","lang":"zh-CN"}
    或 <corpus>/*.wav + 同名 *.txt。

诚实边界：
    当前随包 speech_mel.npz 是用自研引擎生成的合成演示语料训练的原型权重；
    真正真人级音质需要用户/项目提供真实多语言多说话人语音语料后，用本管线
    重新训练（`python -m amika_ng.selfmodel.speech_corpus train --corpus <目录>`）。
    本次不伪造真实语料，也不宣称已达到真人级。
"""
from __future__ import annotations
from .. import selfwin

import json
import math
import os
import sys
import time
import wave
from pathlib import Path
from typing import Optional

from . import speech as sp

np = sp.np

SR = 16000
N_FFT = 256
WIN = 256
HOP = 80
BINS = 129
FRAME_DIM = 16
UNIT_DIM = sp.INPUT_DIM
VOICE_DIM = 8
FEAT_DIM = UNIT_DIM + 3 + VOICE_DIM
ADIM = 96
VDIM = 96
WEIGHTS_FILE = "speech_mel.npz"
META_FILE = "speech_mel_meta.json"

DEMO_TEXTS = [
    "你好，我是东方青龙小龙女。",
    "今天天气真好，我们开始学习吧。",
    "别难过，慢慢来，我会一直陪着你。",
    "中文发音和声调是自研语音的基础。",
    "平安喜乐，万事顺遂。",
    "你好世界，这是自研声码器。",
]


def builtin_paths(base_dir: Optional[str | Path] = None) -> dict[str, Path]:
    d = Path(base_dir) if base_dir else Path(__file__).resolve().parent / "builtin"
    return {"dir": d, "weights": d / WEIGHTS_FILE, "meta": d / META_FILE}


def voice_condition(voice: Optional[str] = None, config: Optional[dict] = None) -> np.ndarray:
    """从 VoiceBank 音色画像构造 8 维条件向量，供阶段4 多音色条件模型使用。"""
    out = np.zeros(VOICE_DIM, dtype=np.float64)
    out[7] = 1.0
    if not voice:
        return out
    try:
        from .. import voicebank as vb
        prof = vb.resolve_voice(str(voice), config or None)
        if not prof:
            return out
        out[0] = float(prof.get("pitch") or 0.0) / 12.0
        out[1] = float(prof.get("brightness") or 0.0)
        out[2] = float(prof.get("warmth") or 0.0)
        out[3] = float(prof.get("breath") or 0.0)
        out[4] = (float(prof.get("rate") or 1.0) - 1.0) * 5.0
        out[5] = float(prof.get("vibrato") or 0.0) * 20.0
        out[6] = (float(prof.get("gain") or 0.9) - 0.9) * 5.0
    except Exception:
        pass
    return out


# --------------------------------------------------------------------------- WAV / STFT
def read_wav_mono(path: str | Path, target_sr: int = SR) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        sr = w.getframerate()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw == 2:
        x = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 1:
        x = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    elif sw == 4:
        x = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"不支持的 WAV 位深：{sw}")
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != target_sr:
        # 线性重采样
        n = max(1, int(len(x) * target_sr / sr))
        idx = np.linspace(0, len(x) - 1, n)
        x = np.interp(idx, np.arange(len(x)), x)
        sr = target_sr
    return x.astype(np.float64), sr


def _hann(n: int = WIN) -> np.ndarray:
    if n == 1:
        return np.ones(1)
    return 0.5 - 0.5 * np.cos(2.0 * math.pi * np.arange(n) / (n - 1))


def stft_complex(samples: np.ndarray, n_fft: int = N_FFT, hop: int = HOP) -> np.ndarray:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim != 1:
        x = x.reshape(-1)
    pad = n_fft // 2
    x = np.pad(x, (pad, pad))
    if len(x) < n_fft:
        x = np.pad(x, (0, n_fft - len(x)))
    win = _hann(n_fft)
    n_frames = 1 + (len(x) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + (np.arange(n_frames) * hop)[:, None]
    frames = x[idx] * win[None, :]
    return np.fft.rfft(frames, n=n_fft, axis=1)


def stft_mag(samples: np.ndarray) -> np.ndarray:
    return np.abs(stft_complex(samples))


def istft(spec: np.ndarray, length: Optional[int] = None, n_fft: int = N_FFT, hop: int = HOP) -> np.ndarray:
    spec = np.asarray(spec, dtype=np.complex128)
    if spec.ndim != 2 or spec.shape[0] == 0:
        out = np.zeros(max(1, int(length or hop)))
        return out
    win = _hann(n_fft)
    frames = np.fft.irfft(spec, n=n_fft, axis=1) * win[None, :]
    total = (frames.shape[0] - 1) * hop + n_fft
    y = np.zeros(total, dtype=np.float64)
    norm = np.zeros(total, dtype=np.float64)
    w2 = win * win
    for i in range(frames.shape[0]):
        s = i * hop
        y[s:s + n_fft] += frames[i]
        norm[s:s + n_fft] += w2
    y /= np.maximum(norm, 1e-8)
    pad = n_fft // 2
    y = y[pad:total - pad]
    if length is not None:
        length = int(length)
        if len(y) < length:
            y = np.pad(y, (0, length - len(y)))
        else:
            y = y[:length]
    return y


def griffin_lim(mag: np.ndarray, *, iterations: int = 40, length: Optional[int] = None,
                seed: int = 20261220) -> np.ndarray:
    mag = np.asarray(mag, dtype=np.float64)
    if mag.ndim != 2 or mag.shape[0] == 0:
        return np.zeros(max(1, int(length or HOP)))
    if length is None:
        length = max(1, (mag.shape[0] - 1) * HOP)
    rng = np.random.default_rng(seed)
    phase = rng.uniform(-math.pi, math.pi, mag.shape)
    spec = mag * np.exp(1j * phase)
    for _ in range(max(1, int(iterations))):
        wav = istft(spec, length=length)
        cur = stft_complex(wav)
        n = min(cur.shape[0], mag.shape[0])
        if n == 0:
            break
        spec = mag[:n] * np.exp(1j * np.angle(cur[:n]))
    return istft(spec, length=length)


def logmag_from_wav(samples: np.ndarray) -> np.ndarray:
    mag = stft_mag(samples)
    return np.clip(np.log1p(mag * 50.0) / 7.0, 0.0, 1.0)


def mag_from_logmag(z: np.ndarray) -> np.ndarray:
    z = np.clip(np.asarray(z, dtype=np.float64), 0.0, 1.0)
    return np.expm1(z * 7.0) / 50.0


# --------------------------------------------------------------------------- 帧特征
def frame_features(samples: np.ndarray, mag: Optional[np.ndarray] = None, stride: int = 1) -> np.ndarray:
    """从音频提取 16 维归一化帧特征（默认逐帧；stride 可等间隔抽帧，供 ASR 降采样）。"""
    x = np.asarray(samples, dtype=np.float64)
    stride = max(1, int(stride))
    if mag is None:
        mag = stft_mag(x)
    win = _hann(N_FFT)
    xp = np.pad(x, (N_FFT // 2, N_FFT // 2))
    if len(xp) < N_FFT:
        xp = np.pad(xp, (0, N_FFT - len(xp)))
    full_n = 1 + (len(xp) - N_FFT) // HOP
    flux_strided = None
    if stride > 1:
        # 频谱通量在原始 5ms 帧上计算后再按 stride 取，保持与逐帧特征完全一致
        full_f = min(mag.shape[0], full_n)
        flux_all = np.zeros(full_f, dtype=np.float64)
        if full_f > 1:
            flux_all[1:] = np.sqrt(np.sum(np.diff(mag[:full_f], axis=0) ** 2, axis=1)) / 100.0
        flux_strided = flux_all[::stride]
        mag = mag[::stride]
        n_frames = min(mag.shape[0], 1 + max(0, full_n - 1) // stride)
        if n_frames < mag.shape[0]:
            mag = mag[:n_frames]
    else:
        n_frames = min(mag.shape[0], full_n)
        if n_frames < mag.shape[0]:
            mag = mag[:n_frames]
    f = n_frames
    idx = np.arange(N_FFT)[None, :] + (np.arange(f) * HOP * stride)[:, None]
    frames = xp[idx] * win[None, :]
    eps = 1e-9
    freqs = np.linspace(0.0, SR / 2.0, BINS)
    energy = np.sum(mag * mag, axis=1) + eps
    total = np.sum(mag, axis=1) + eps
    out = np.zeros((f, FRAME_DIM), dtype=np.float64)
    rms = np.sqrt(np.mean(frames * frames, axis=1) + eps)
    out[:, 0] = np.clip(np.log1p(rms * 50.0) / 5.0, 0.0, 1.0)
    centroid = np.sum(mag * freqs[None, :], axis=1) / total / 8000.0
    out[:, 1] = np.clip(centroid, 0.0, 1.0)
    bw = np.sqrt(np.sum(mag * (freqs[None, :] - (centroid * 8000.0)[:, None]) ** 2, axis=1) / total) / 8000.0
    out[:, 2] = np.clip(bw, 0.0, 1.0)
    cum = np.cumsum(energy[:, None] * 0 + mag * mag, axis=1)
    roll = np.argmax(cum >= 0.85 * cum[:, -1:], axis=1) / max(1, BINS - 1)
    out[:, 3] = np.clip(roll, 0.0, 1.0)
    flat = np.exp(np.mean(np.log(mag + eps), axis=1)) / (np.mean(mag, axis=1) + eps)
    out[:, 4] = np.clip(flat, 0.0, 1.0)
    signs = np.sign(frames)
    zcr = np.mean(np.abs(np.diff(signs, axis=1)) > 0, axis=1)
    out[:, 5] = np.clip(zcr, 0.0, 1.0)
    lo = np.sum(mag[:, freqs < 1000.0] ** 2, axis=1)
    mid = np.sum(mag[:, (freqs >= 1000.0) & (freqs < 3000.0)] ** 2, axis=1)
    hi = np.sum(mag[:, freqs >= 3000.0] ** 2, axis=1)
    e2 = lo + mid + hi + eps
    out[:, 6] = np.clip(lo / e2, 0.0, 1.0)
    out[:, 7] = np.clip(mid / e2, 0.0, 1.0)
    out[:, 8] = np.clip(hi / e2, 0.0, 1.0)
    flux = np.zeros(f)
    if flux_strided is not None:
        nfl = min(f, len(flux_strided))
        flux[:nfl] = flux_strided[:nfl]
    elif f > 1:
        flux[1:] = np.sqrt(np.sum(np.diff(mag, axis=0) ** 2, axis=1)) / 100.0
    out[:, 9] = np.clip(flux, 0.0, 1.0)
    peak_bin = np.argmax(mag, axis=1) / max(1, BINS - 1)
    out[:, 10] = np.clip(peak_bin, 0.0, 1.0)
    out[:, 11] = np.clip(np.max(mag, axis=1) / (np.mean(mag, axis=1) + eps) / 20.0, 0.0, 1.0)
    out[:, 12] = np.clip(np.std(mag, axis=1) / (np.mean(mag, axis=1) + eps) / 5.0, 0.0, 1.0)
    peak = np.max(np.abs(frames), axis=1) + eps
    out[:, 13] = np.clip(peak / (rms + eps) / 8.0, 0.0, 1.0)
    low_b = np.mean(mag[:, :max(1, BINS // 8)], axis=1)
    high_b = np.mean(mag[:, -max(1, BINS // 8):], axis=1)
    out[:, 14] = np.clip(low_b / (high_b + eps) / 10.0, 0.0, 1.0)
    # 15：自相关谐波性（近似）
    ac = np.zeros(f)
    for i in range(f):
        fr = frames[i] - np.mean(frames[i])
        den = float(np.sum(fr * fr) + eps)
        if den > 1e-8:
            # 80..500 Hz 对应的滞后 32..200 采样
            lo_l, hi_l = 32, min(200, len(fr) - 1)
            if hi_l > lo_l:
                ac[i] = float(np.max([np.sum(fr[:len(fr) - lag] * fr[lag:]) / den for lag in range(lo_l, hi_l + 1, 4)]))
    out[:, 15] = np.clip(ac, 0.0, 1.0)
    return out


# --------------------------------------------------------------------------- 语料扫描 / 演示语料
def scan_corpus(root: str | Path) -> list[dict]:
    """扫描语料目录：优先 manifest.jsonl，其次 *.wav + 同名 *.txt。"""
    r = Path(root)
    if not r.is_dir():
        return []
    rows: list[dict] = []
    manifest = r / "manifest.jsonl"
    if manifest.is_file():
        for line in manifest.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            audio = rec.get("audio") or rec.get("wav")
            if not audio:
                continue
            p = Path(audio)
            if not p.is_absolute():
                p = r / p
            if not p.is_file():
                continue
            text = rec.get("text") or rec.get("transcript") or ""
            txt = p.with_suffix(".txt")
            if not text and txt.is_file():
                text = txt.read_text(encoding="utf-8", errors="ignore").strip()
            if not text:
                continue
            rows.append({"audio": p, "text": str(text), "lang": rec.get("lang") or "auto",
                         "speaker": rec.get("speaker") or "default",
                         "voice": rec.get("voice") or rec.get("speaker") or None})
        return rows
    for p in sorted(r.glob("*.wav")):
        txt = p.with_suffix(".txt")
        if txt.is_file():
            text = txt.read_text(encoding="utf-8", errors="ignore").strip()
            if text:
                rows.append({"audio": p, "text": text, "lang": "auto", "speaker": "default", "voice": None})
    return rows


def build_demo_corpus(root: str | Path, *, n_texts: int = 6,
                      voices: Optional[list[str]] = None) -> dict:
    """用自研引擎生成多音色合成演示语料（不是真人录音，仅供多音色条件管线自测）。"""
    from ..selfvoice import synthesize_samples, write_wav
    from .. import voicebank as vb
    r = Path(root)
    r.mkdir(parents=True, exist_ok=True)
    texts = DEMO_TEXTS[:max(1, n_texts)]
    voice_ids = list(voices or ["longnv", "mengwa", "bogao", "qingnian_nan"])
    made = []
    manifest_lines = []
    for i, text in enumerate(texts):
        for vid in voice_ids:
            prof = vb.resolve_voice(vid) or vb.resolve_voice("longnv")
            pitch = float(prof.get("pitch") or 0.0) if prof else 0.0
            base_f0 = 125.0 * (2.0 ** (pitch / 12.0))
            wav = synthesize_samples(text, base_f0=base_f0, voice_pitch=0.0)
            if prof:
                try:
                    wav = vb.process_samples(list(wav), SR, prof)
                except Exception:
                    pass
            name = f"demo_{i:02d}_{vid}.wav"
            write_wav(r / name, wav, SR)
            (r / f"demo_{i:02d}_{vid}.txt").write_text(text, encoding="utf-8")
            manifest_lines.append(json.dumps({"audio": name, "text": text, "lang": "zh-CN",
                                              "speaker": vid, "voice": vid}, ensure_ascii=False))
            made.append(name)
    (r / "manifest.jsonl").write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")
    return {"ok": True, "dir": str(r), "files": len(made), "voices": voice_ids,
            "note": "自研合成多音色演示语料，不是真人录音"}


# --------------------------------------------------------------------------- 训练
def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _adam(param: np.ndarray, grad: np.ndarray, m: np.ndarray, v: np.ndarray, t: int, lr: float) -> tuple:
    b1, b2, eps = 0.9, 0.999, 1e-8
    m = b1 * m + (1 - b1) * grad
    v = b2 * v + (1 - b2) * grad * grad
    return param - lr * (m / (1 - b1 ** t)) / (np.sqrt(v / (1 - b2 ** t)) + eps), m, v


def _align_units_to_frames(units: list[dict], n_frames: int) -> list[tuple[int, float]]:
    """把文本单元按预估时长比例对齐到音频帧（真实语料没有强制对齐器时的轻量近似）。"""
    if not units:
        return [(0, 0.0)] * n_frames
    durs = np.array([max(1.0, float(u.get("ms") or 90.0)) for u in units], dtype=np.float64)
    counts = np.maximum(1, np.round(durs / durs.sum() * n_frames).astype(int))
    # 修正总数到 n_frames
    while counts.sum() > n_frames:
        j = int(np.argmax(counts))
        counts[j] -= 1
    while counts.sum() < n_frames:
        counts[int(np.argmax(durs))] += 1
    out: list[tuple[int, float]] = []
    for ui, c in enumerate(counts):
        for j in range(int(c)):
            pos = (j / (c - 1)) if c > 1 else 0.12
            out.append((ui, float(pos)))
    return out[:n_frames]


def _frame_input(units: list[dict], ui: int, pos: float, vcond: Optional[np.ndarray] = None) -> np.ndarray:
    base = sp.unit_features(units, min(ui, len(units) - 1))
    vc = np.zeros(VOICE_DIM, dtype=np.float64) if vcond is None else np.asarray(vcond, dtype=np.float64)
    if vc.shape[0] != VOICE_DIM:
        vc = np.resize(vc, VOICE_DIM)
    return np.concatenate([base, np.array([pos, 1.0 - pos, 0.0], dtype=np.float64), vc])


def train_mel_speech(corpus_dir: Optional[str | Path] = None, out_dir: Optional[str | Path] = None, *,
                     epochs: int = 120, seed: int = 20261220, lr: float = 0.02,
                     verbose: bool = False, demo_if_empty: bool = True) -> dict:
    """从语料训练阶段 3 帧级声学模型 + STFT 神经声码器，保存 speech_mel.npz。"""
    rng = np.random.default_rng(seed)
    paths = builtin_paths(out_dir)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    corpus = Path(corpus_dir) if corpus_dir else paths["dir"].parent.parent.parent / "data" / "speech_corpus_demo"
    rows = scan_corpus(corpus)
    used_demo = False
    if not rows and demo_if_empty:
        build_demo_corpus(corpus, n_texts=6)
        rows = scan_corpus(corpus)
        used_demo = True
    if rows and all(Path(r["audio"]).name.startswith("demo_") for r in rows):
        used_demo = True
    if not rows:
        raise ValueError(f"语料目录没有可用样本（需要 manifest.jsonl 或 wav+同名txt）：{corpus}")
    X, Y, Z = [], [], []
    n_chars = 0
    for rec in rows:
        try:
            samples, _ = read_wav_mono(rec["audio"])
        except Exception:
            continue
        if len(samples) < N_FFT:
            continue
        units = sp.text_units(rec["text"], rec.get("lang") or "zh")
        if not units:
            continue
        n_chars += sum(1 for u in units if not u.get("pause"))
        lm = logmag_from_wav(samples)
        n_frames = lm.shape[0]
        ff = frame_features(samples)[:n_frames]
        if len(ff) < n_frames:
            n_frames = len(ff)
            lm = lm[:n_frames]
        align = _align_units_to_frames(units, n_frames)
        vc = voice_condition(rec.get("voice"))
        for fi in range(n_frames):
            ui, pos = align[fi]
            X.append(_frame_input(units, ui, pos, vc))
            Y.append(ff[fi])
            Z.append(lm[fi])
    if not X:
        raise ValueError("语料样本都无法解析")
    X = np.asarray(X, dtype=np.float64)
    Y = np.asarray(Y, dtype=np.float64)
    Z = np.asarray(Z, dtype=np.float64)
    n = len(X)
    # 声学头：FEAT_DIM -> ADIM -> FRAME_DIM
    Wa1 = rng.normal(0, math.sqrt(2.0 / FEAT_DIM), (FEAT_DIM, ADIM))
    ba1 = np.zeros(ADIM)
    Wa2 = rng.normal(0, math.sqrt(2.0 / ADIM), (ADIM, FRAME_DIM))
    ba2 = np.zeros(FRAME_DIM)
    # 声码器：FRAME_DIM -> VDIM -> BINS
    Wv1 = rng.normal(0, math.sqrt(2.0 / FRAME_DIM), (FRAME_DIM, VDIM))
    bv1 = np.zeros(VDIM)
    Wv2 = rng.normal(0, math.sqrt(2.0 / VDIM), (VDIM, BINS))
    bv2 = np.zeros(BINS)
    params = {k: v for k, v in locals().items() if k in ("Wa1", "ba1", "Wa2", "ba2", "Wv1", "bv1", "Wv2", "bv2")}
    # locals 里无法直接取，上面显式建 dict
    params = {"Wa1": Wa1, "ba1": ba1, "Wa2": Wa2, "ba2": ba2, "Wv1": Wv1, "bv1": bv1, "Wv2": Wv2, "bv2": bv2}
    ms = {k: np.zeros_like(v) for k, v in params.items()}
    vs = {k: np.zeros_like(v) for k, v in params.items()}
    t = 0
    loss_a = loss_v = 0.0
    pred_y = Y

    def step(name: str, grad: np.ndarray, lr_use: float):
        nonlocal t
        t += 1
        params[name], ms[name], vs[name] = _adam(params[name], grad, ms[name], vs[name], t, lr_use)

    for epoch in range(max(1, int(epochs))):
        # 声学头，全批量梯度
        ha = np.tanh(X @ params["Wa1"] + params["ba1"])
        ya = _sigmoid(ha @ params["Wa2"] + params["ba2"])
        d2 = (ya - Y) * ya * (1.0 - ya) / n
        gWa2 = ha.T @ d2
        gba2 = d2.sum(axis=0)
        dh = (d2 @ params["Wa2"].T) * (1.0 - ha * ha)
        gWa1 = X.T @ dh
        gba1 = dh.sum(axis=0)
        loss_a = float(np.mean((ya - Y) ** 2))
        step("Wa1", gWa1, lr); step("ba1", gba1, lr); step("Wa2", gWa2, lr); step("ba2", gba2, lr)
        pred_y = ya
        # 声码器：用声学头当前预测（与推理一致）预测对数幅度谱
        hv = np.tanh(pred_y @ params["Wv1"] + params["bv1"])
        yv = _sigmoid(hv @ params["Wv2"] + params["bv2"])
        dv = (yv - Z) * yv * (1.0 - yv) / n
        gWv2 = hv.T @ dv
        gbv2 = dv.sum(axis=0)
        dhv = (dv @ params["Wv2"].T) * (1.0 - hv * hv)
        gWv1 = pred_y.T @ dhv
        gbv1 = dhv.sum(axis=0)
        loss_v = float(np.mean((yv - Z) ** 2))
        step("Wv1", gWv1, lr); step("bv1", gbv1, lr); step("Wv2", gWv2, lr); step("bv2", gbv2, lr)
        if verbose and (epoch % 30 == 0 or epoch == epochs - 1):
            print(f"epoch {epoch + 1}/{epochs} acoustic_loss={loss_a:.6f} vocoder_loss={loss_v:.6f}", flush=True)
    np.savez(paths["weights"], **params)
    n_params = int(sum(int(v.size) for v in params.values()))
    meta = {
        "ok": True, "version": "0.25.0-stage4", "weights": str(paths["weights"]),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seed": seed, "epochs": int(epochs),
        "corpus": str(corpus), "samples": len(rows), "frames": n, "chars": n_chars,
        "used_demo_corpus": bool(used_demo),
        "params": n_params, "feat_dim": FEAT_DIM, "acoustic_hidden": ADIM, "frame_dim": FRAME_DIM,
        "vocoder_hidden": VDIM, "voice_dim": VOICE_DIM, "voice_conditioned": True, "bins": BINS, "n_fft": N_FFT, "hop": HOP, "sr": SR,
        "loss_acoustic": round(loss_a, 6), "loss_vocoder": round(loss_v, 6),
        "engine": "amika-self-speech-mel",
        "architecture": "G2P units+framepos+voice condition(8) -> Acoustic MLP(96) -> 16-d frame features -> STFT-mag neural vocoder(96, 129 bins) -> Griffin-Lim waveform",
        "boundary": ("演示语料为自研合成语音，权重仅作管线原型；真人级需要真实多语言多说话人语料重新训练。"
                     if used_demo else "已使用提供的语料训练；音质取决于语料规模与质量，不宣称真人级。"),
    }
    paths["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


# --------------------------------------------------------------------------- 推理
class AmikaSpeechMel:
    """阶段 3：帧级神经声学模型 + STFT 幅度谱神经声码器 + Griffin-Lim 重建。"""

    name = "amika-self-speech-mel"

    def __init__(self, weights_path: Optional[str | Path] = None, config: Optional[dict] = None,
                 voice: Optional[str] = None, sr: int = SR):
        self.config = config or {}
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.sr = int(sr or SR)
        self.paths = builtin_paths()
        if weights_path:
            p = Path(weights_path)
            self.paths = {"dir": p.parent, "weights": p, "meta": p.with_name(META_FILE)}
        self.weights: Optional[dict[str, np.ndarray]] = None
        self.meta: dict = {}
        self._load()

    def _load(self) -> bool:
        try:
            if not self.paths["weights"].is_file():
                return False
            with np.load(self.paths["weights"]) as z:
                need = ("Wa1", "ba1", "Wa2", "ba2", "Wv1", "bv1", "Wv2", "bv2")
                if not all(k in z for k in need):
                    return False
                if tuple(z["Wa1"].shape) != (FEAT_DIM, ADIM):
                    return False
                self.weights = {k: np.asarray(z[k], dtype=np.float64) for k in need}
            mp = self.paths["meta"]
            self.meta = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
            return True
        except Exception:
            self.weights = None
            return False

    def available(self, lang: str = "zh-CN") -> bool:
        del lang
        return self.weights is not None

    def available_languages(self) -> list[str]:
        return ["zh-CN", "en-US", "ja-JP", "de-DE", "es-ES", "fr-FR", "ru-RU", "ko-KR", "yue", "auto"] if self.available() else []

    def _forward(self, X: np.ndarray) -> np.ndarray:
        if self.weights is None:
            raise RuntimeError("阶段 3 自研声学模型权重未加载，请先训练：python -m amika_ng.selfmodel.speech_corpus train")
        w = self.weights
        ha = np.tanh(X @ w["Wa1"] + w["ba1"])
        ya = _sigmoid(ha @ w["Wa2"] + w["ba2"])
        hv = np.tanh(ya @ w["Wv1"] + w["bv1"])
        yv = _sigmoid(hv @ w["Wv2"] + w["bv2"])
        return yv

    def synthesize_samples(self, text: str, lang: str = "zh-CN", *, voice: Optional[str] = None) -> np.ndarray:
        if self.weights is None:
            raise RuntimeError("阶段 3 自研声学模型权重未加载")
        units = sp.text_units(text, lang)
        if not units:
            return np.zeros(int(self.sr * 0.1), dtype=np.float64)
        X = []
        total_frames = 0
        vcond = voice_condition(voice if voice is not None else self.voicebank_voice, self.config or None)
        for ui, u in enumerate(units):
            if u.get("pause"):
                nf = max(1, int(round(float(u.get("ms") or 100.0) / 5.0)))
            else:
                nf = max(1, int(round(float(u.get("ms") or 90.0) / 5.0)))
            total_frames += nf
            for j in range(nf):
                pos = (j / (nf - 1)) if nf > 1 else 0.12
                X.append(_frame_input(units, ui, pos, vcond))
        X = np.asarray(X, dtype=np.float64)
        logmag = np.zeros((len(X), BINS), dtype=np.float64)
        # 分块前向，避免长文本一次性占用过多内存
        for s in range(0, len(X), 512):
            logmag[s:s + 512] = self._forward(X[s:s + 512])
        mag = mag_from_logmag(logmag)
        length = max(HOP, (mag.shape[0] - 1) * HOP)
        # 0.41.3：Griffin-Lim 迭代 24→80，降低相位重建噪声、增强浊音周期性（实测浊音强度 +8%）。
        samples = griffin_lim(mag, iterations=80, length=length)
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        if peak > 0.9:
            samples = samples * (0.9 / peak)
        vb_voice = self.voicebank_voice if voice is None else str(voice or "").strip()
        # 阶段4 权重已把音色条件送入模型本身；仅当权重非音色条件训练时才做 VoiceBank 后处理
        voice_conditioned = bool((self.meta or {}).get("voice_conditioned", False))
        if vb_voice and not voice_conditioned:
            tmp = Path(os.environ.get("TEMP") or "/tmp") / f"amika_mel_vb_{os.getpid()}.wav"
            from ..selfvoice import write_wav
            write_wav(tmp, samples.tolist(), self.sr)
            try:
                from .. import voicebank as _vb
                _vb.apply_wav_inplace(tmp, vb_voice, config=self.config or None)
                wav, _ = _vb._read_wav(tmp)
                samples = np.asarray(wav, dtype=np.float64)
            except Exception:
                pass
            finally:
                try:
                    tmp.unlink()
                except Exception:
                    pass
        return samples

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   voice: Optional[str] = None) -> Path:
        from ..selfvoice import write_wav
        samples = self.synthesize_samples(text, lang, voice=voice)
        if out_wav is None:
            base = Path(os.environ.get("TEMP") or "/tmp") / "amika_speech"
            base.mkdir(parents=True, exist_ok=True)
            out_wav = base / f"mel_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}.wav"
        return write_wav(Path(out_wav), samples.tolist(), self.sr)


class SelfSpeechTtsV3:
    """与 PiperTts / WindowsNativeTts 兼容的阶段 3 自研声学模型包装。"""

    name = "amika-self-speech-mel"

    def __init__(self, *, voice: Optional[str] = None, config: Optional[dict] = None,
                 cache_dir: Optional[str | Path] = None, weights_path: Optional[str | Path] = None):
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.config = config or {}
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.model = AmikaSpeechMel(weights_path=weights_path, config=self.config, voice=voice)

    def available(self, lang: str = "zh-CN") -> bool:
        return self.model.available(lang)

    def available_languages(self) -> list[str]:
        return self.model.available_languages()

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   voice: Optional[str] = None, **_kw) -> Path:
        t = str(text or "").strip()
        if not t:
            raise ValueError("要合成的文本为空")
        if out_wav is None and self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            key = __import__("hashlib").sha256(f"mel|{lang}|{t}|{voice or self.voicebank_voice}".encode("utf-8")).hexdigest()[:20]
            out_wav = self.cache_dir / f"mel_{key}.wav"
        return self.model.synthesize(t, lang, out_wav=out_wav, voice=voice)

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


def mel_speech_status(weights_path: Optional[str | Path] = None) -> dict:
    model = AmikaSpeechMel(weights_path=weights_path)
    meta = dict(model.meta or {})
    return {
        "ok": model.available(), "engine": model.name,
        "weights": str(model.paths["weights"]), "weights_present": model.paths["weights"].is_file(),
        "params": meta.get("params"), "frames": meta.get("frames"), "samples": meta.get("samples"),
        "version": meta.get("version"), "voice_conditioned": meta.get("voice_conditioned"),
        "voice_dim": meta.get("voice_dim"), "feat_dim": meta.get("feat_dim"),
        "used_demo_corpus": meta.get("used_demo_corpus"), "corpus": meta.get("corpus"),
        "loss_acoustic": meta.get("loss_acoustic"), "loss_vocoder": meta.get("loss_vocoder"),
        "architecture": meta.get("architecture"),
        "boundary": meta.get("boundary") or "阶段3原型：帧级神经声码器，支持真实语料训练；不宣称真人级。",
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Amika 阶段3 自研帧级声学模型：train/status/demo-corpus/say")
    ap.add_argument("action", choices=["train", "status", "demo-corpus", "say"], nargs="?", default="status")
    ap.add_argument("--corpus", default=None, help="真实语料目录（manifest.jsonl 或 wav+同名txt）")
    ap.add_argument("--out-dir", default=None, help="权重输出目录（默认随包 builtin）")
    ap.add_argument("--epochs", type=int, default=120)
    ap.add_argument("--text", default="你好，这是 Amika 阶段三自研声码器。")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.action == "train":
        meta = train_mel_speech(args.corpus, args.out_dir, epochs=args.epochs, verbose=True)
        print(json.dumps(meta, ensure_ascii=False, indent=2))
    elif args.action == "demo-corpus":
        print(json.dumps(build_demo_corpus(args.corpus or "data/speech_corpus_demo"), ensure_ascii=False, indent=2))
    elif args.action == "say":
        m = AmikaSpeechMel()
        p = m.synthesize(args.text, out_wav=args.out)
        print(json.dumps({"ok": True, "audio": str(p), "bytes": Path(p).stat().st_size}, ensure_ascii=False))
    else:
        print(json.dumps(mel_speech_status(), ensure_ascii=False, indent=2))
