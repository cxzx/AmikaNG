"""Amika 自研语音 阶段 7：F0 引导的谐波激励相位重建（纯 NumPy）。

阶段 6 用 Griffin-Lim 从幅度谱猜相位，输出容易发噪、谐波性低。阶段 7 在声学目标中增加
两维「F0 归一化值 + 浊音概率」，由自研声学头预测每帧基频；合成时用预测 F0 生成声门脉冲
激励，取激励相位与预测幅度谱直接 ISTFT，避免随机相位带来的噪声感。

目标：仅针对自研语音链路，不能宣称真人级；仍需真实大规模语料、强制对齐与人工盲听 MOS。

CLI：
    python -m amika_ng.selfmodel.speech_harmonic status
    python -m amika_ng.selfmodel.speech_harmonic train --corpus data\\speech_real_ru\\combined --epochs 80 --out data\\speech_real_ru\\harmonic
    python -m amika_ng.selfmodel.speech_harmonic synth --weights data\\speech_real_ru\\harmonic\\speech_harmonic.npz --text "..." --lang ru-RU --voice longnv --out data\\harm_demo.wav
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Optional

from . import speech as sp
from . import speech_corpus as sc
from . import speech_pro as sp6

np = sc.np
WEIGHTS_FILE = "speech_harmonic.npz"
META_FILE = "speech_harmonic_meta.json"
FRAME_DIM = sc.FRAME_DIM + 2  # 18 = 16 帧特征 + F0 归一化 + 浊音概率
FEAT_DIM = sp6.FEAT_DIM  # 107
ADIM = 160
VDIM = 160
BINS = sc.BINS
N_FFT = sc.N_FFT
HOP = sc.HOP
SR = sc.SR


def f0_frame_targets(samples: np.ndarray, n_frames: int) -> tuple[np.ndarray, np.ndarray]:
    """返回 (F0 归一化 0..1, 浊音概率 0/1)，帧中心与 STFT 帧对齐。"""
    x = np.asarray(samples, dtype=np.float64).reshape(-1)
    if len(x) < N_FFT:
        x = np.pad(x, (0, N_FFT - len(x)))
    win = sc._hann(N_FFT)
    xp = np.pad(x, (N_FFT // 2, N_FFT // 2))
    if len(xp) < N_FFT:
        xp = np.pad(xp, (0, N_FFT - len(xp)))
    n_avail = min(n_frames, 1 + (len(xp) - N_FFT) // HOP)
    out_f0 = np.zeros(n_frames, dtype=np.float64)
    out_v = np.zeros(n_frames, dtype=np.float64)
    if n_avail <= 0:
        return out_f0, out_v
    idx = np.arange(N_FFT)[None, :] + (np.arange(n_avail) * HOP)[:, None]
    frames = xp[idx] * win[None, :]
    frames = frames - np.mean(frames, axis=1, keepdims=True)
    nfft2 = 2 * N_FFT
    spec = np.fft.rfft(frames, n=nfft2, axis=1)
    ac = np.fft.irfft(spec * np.conj(spec), n=nfft2, axis=1)[:, :N_FFT]
    den = ac[:, 0] + 1e-9
    norm = ac / den[:, None]
    lag_lo = max(1, int(SR / 420.0))  # 最高约 420Hz
    lag_hi = min(N_FFT - 2, int(SR / 65.0))  # 最低约 65Hz
    seg = norm[:, lag_lo:lag_hi + 1]
    best = np.argmax(seg, axis=1)
    best_v = np.max(seg, axis=1)
    lags = best + lag_lo
    voiced = best_v > 0.30
    f0 = np.where(voiced, SR / np.maximum(1.0, lags), 0.0)
    # 连续浊音帧中值平滑，减少倍频跳变
    vf = f0[voiced]
    if len(vf) >= 3:
        med = float(np.median(vf))
        keep = (f0 > med * 0.55) & (f0 < med * 1.9)
    else:
        med = 120.0
        keep = voiced
    out_v[:n_avail] = keep.astype(np.float64)
    f0n = np.clip(np.log2(np.maximum(1.0, f0) / 80.0) / math.log2(400.0 / 80.0), 0.0, 1.0)
    out_f0[:n_avail] = np.where(keep, f0n, 0.0)
    return out_f0, out_v


def _paths(out_dir: Optional[str | Path] = None) -> dict[str, Path]:
    d = Path(out_dir) if out_dir else Path(__file__).resolve().parent / "builtin"
    return {"dir": d, "weights": d / WEIGHTS_FILE, "meta": d / META_FILE}


def load_arrays(corpus_dir: str | Path):
    corpus = Path(corpus_dir)
    rows = sc.scan_corpus(corpus)
    if not rows:
        raise ValueError(f"语料目录没有可用样本：{corpus}")
    used_demo = all(Path(r["audio"]).name.startswith("demo_") for r in rows)
    X, Y, Z = [], [], []
    for rec in rows:
        try:
            samples, _ = sc.read_wav_mono(rec["audio"])
        except Exception:
            continue
        if len(samples) < N_FFT:
            continue
        units = sp.text_units(rec["text"])
        if not units:
            continue
        lm = sc.logmag_from_wav(samples)
        n_frames = lm.shape[0]
        ff = sc.frame_features(samples)[:n_frames]
        if len(ff) < n_frames:
            n_frames = len(ff)
            lm = lm[:n_frames]
        f0n, vf = f0_frame_targets(samples, n_frames)
        yy = np.column_stack([ff, f0n, vf])
        align = sc._align_units_to_frames(units, n_frames)
        vc = sc.voice_condition(rec.get("voice"))
        for fi in range(n_frames):
            ui, pos = align[fi]
            X.append(sp6.pro_features(units, ui, pos, vc))
            Y.append(yy[fi])
            Z.append(lm[fi])
    if not X:
        raise ValueError("语料样本都无法解析")
    return (np.asarray(X, dtype=np.float64), np.asarray(Y, dtype=np.float64),
            np.asarray(Z, dtype=np.float64), rows, used_demo)


def train_harmonic_speech(corpus_dir: str | Path, out_dir: Optional[str | Path] = None, *,
                          epochs: int = 80, seed: int = 20261220, lr: float = 0.012,
                          verbose: bool = False) -> dict:
    rng = np.random.default_rng(seed)
    paths = _paths(out_dir)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    X, Y, Z, rows, used_demo = load_arrays(corpus_dir)
    n = len(X)
    # 类别极度不均衡：浊音帧占比低，给 F0 / 浊音两维更高损失权重，避免模型退化为全清音
    sw = np.ones(FRAME_DIM, dtype=np.float64)
    sw[16] = 5.0
    vo_count = max(1.0, float(Y[:, 17].sum()))
    sw[17] = min(30.0, max(8.0, n / (3.0 * vo_count)))
    params = {
        "W1": rng.normal(0, math.sqrt(2.0 / FEAT_DIM), (FEAT_DIM, ADIM)),
        "b1": np.zeros(ADIM),
        "W2": rng.normal(0, math.sqrt(2.0 / ADIM), (ADIM, ADIM)),
        "b2": np.zeros(ADIM),
        "W3": rng.normal(0, math.sqrt(2.0 / ADIM), (ADIM, FRAME_DIM)),
        "b3": np.array([0.0] * (FRAME_DIM - 1) + [-1.0]),
        "V1": rng.normal(0, math.sqrt(2.0 / FRAME_DIM), (FRAME_DIM, VDIM)),
        "c1": np.zeros(VDIM),
        "V2": rng.normal(0, math.sqrt(2.0 / VDIM), (VDIM, BINS)),
        "c2": np.zeros(BINS),
    }
    ms = {k: np.zeros_like(v) for k, v in params.items()}
    vs = {k: np.zeros_like(v) for k, v in params.items()}
    t = 0
    loss_a = loss_v = 0.0

    def step(name: str, grad: np.ndarray):
        nonlocal t
        t += 1
        params[name], ms[name], vs[name] = sp6._adam(params[name], grad, ms[name], vs[name], t, lr)

    for epoch in range(max(1, int(epochs))):
        h1 = np.tanh(X @ params["W1"] + params["b1"])
        h2 = np.tanh(h1 @ params["W2"] + params["b2"])
        ya = sp6._sigmoid(h2 @ params["W3"] + params["b3"])
        v1 = np.tanh(ya @ params["V1"] + params["c1"])
        zv = sp6._sigmoid(v1 @ params["V2"] + params["c2"])
        err_a = ya - Y
        err_v = zv - Z
        loss_a = float(np.mean(err_a * err_a * sw[None, :]))
        loss_v = float(np.mean(err_v * err_v))
        dz = err_v * zv * (1.0 - zv) / n
        gV2 = v1.T @ dz
        gc2 = dz.sum(axis=0)
        dhv = (dz @ params["V2"].T) * (1.0 - v1 * v1)
        gV1 = ya.T @ dhv
        gc1 = dhv.sum(axis=0)
        dya = (2.0 / n) * err_a * sw[None, :] * ya * (1.0 - ya) + dhv @ params["V1"].T
        gW3 = h2.T @ dya
        gb3 = dya.sum(axis=0)
        dh2 = (dya @ params["W3"].T) * (1.0 - h2 * h2)
        gW2 = h1.T @ dh2
        gb2 = dh2.sum(axis=0)
        dh1 = (dh2 @ params["W2"].T) * (1.0 - h1 * h1)
        gW1 = X.T @ dh1
        gb1 = dh1.sum(axis=0)
        for name, grad in (("W1", gW1), ("b1", gb1), ("W2", gW2), ("b2", gb2), ("W3", gW3), ("b3", gb3),
                           ("V1", gV1), ("c1", gc1), ("V2", gV2), ("c2", gc2)):
            step(name, grad)
        if verbose and (epoch % 10 == 0 or epoch == epochs - 1):
            print(f"[harmonic] epoch {epoch + 1}/{epochs} acoustic_loss={loss_a:.6f} vocoder_loss={loss_v:.6f}", flush=True)
    np.savez(paths["weights"], **params)
    n_params = int(sum(int(v.size) for v in params.values()))
    meta = {
        "ok": True, "version": "0.25.0-stage7", "weights": str(paths["weights"]),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seed": seed, "epochs": int(epochs),
        "corpus": str(corpus_dir), "samples": len(rows), "frames": int(n), "used_demo_corpus": bool(used_demo),
        "params": n_params, "feat_dim": FEAT_DIM, "frame_dim": FRAME_DIM, "acoustic_hidden": ADIM,
        "vocoder_hidden": VDIM, "bins": BINS, "n_fft": N_FFT, "hop": HOP, "sr": SR,
        "loss_acoustic": round(loss_a, 6), "loss_vocoder": round(loss_v, 6),
        "engine": "amika-self-speech-harmonic",
        "architecture": "context units(107) -> MLP(160,160,18 incl F0+voiced) -> vocoder(160,129) -> F0 harmonic excitation phase ISTFT",
        "boundary": ("真实语料训练的阶段7轻量原型（F0 预测 + 谐波激励相位重建），仍不是真人级；需更长时间真实语料、强制对齐与人工盲听 MOS。"
                     if not used_demo else "演示语料训练的阶段7原型，非真人级。"),
    }
    paths["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**meta, "weights": str(paths["weights"]), "meta": str(paths["meta"])}


class AmikaSpeechHarmonic:
    """阶段 7：F0 引导谐波激励相位重建的自研语音模型。"""

    name = "amika-self-speech-harmonic"

    def __init__(self, weights_path: Optional[str | Path] = None, config: Optional[dict] = None,
                 voice: Optional[str] = None, sr: int = SR):
        self.config = config or {}
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.sr = int(sr or SR)
        self.paths = _paths()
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
            need = ("W1", "b1", "W2", "b2", "W3", "b3", "V1", "c1", "V2", "c2")
            with np.load(self.paths["weights"]) as z:
                if not all(k in z for k in need):
                    return False
                if tuple(z["W1"].shape) != (FEAT_DIM, ADIM) or tuple(z["W3"].shape) != (ADIM, FRAME_DIM):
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
        return ["zh-CN", "en-US", "ru-RU", "yue", "auto"] if self.available() else []

    def _forward(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if self.weights is None:
            raise RuntimeError("阶段 7 自研模型权重未加载，请先训练：python -m amika_ng.selfmodel.speech_harmonic train --corpus <目录>")
        w = self.weights
        h1 = np.tanh(X @ w["W1"] + w["b1"])
        h2 = np.tanh(h1 @ w["W2"] + w["b2"])
        ya = sp6._sigmoid(h2 @ w["W3"] + w["b3"])
        v1 = np.tanh(ya @ w["V1"] + w["c1"])
        zv = sp6._sigmoid(v1 @ w["V2"] + w["c2"])
        return ya, zv

    @staticmethod
    def _harmonic_excitation(f0_norm: np.ndarray, voiced: np.ndarray, length: int, n_frames: int) -> np.ndarray:
        """按预测 F0 轨迹生成声门脉冲激励（带轻微气声），返回采样点波形。"""
        f0_hz = 80.0 * (2.0 ** (np.clip(f0_norm, 0.0, 1.0) * math.log2(400.0 / 80.0)))
        f0_hz = np.where(voiced >= 0.5, f0_hz, 0.0)
        # 帧中心在 fi*HOP，插值到采样点
        centers = np.arange(n_frames, dtype=np.float64) * HOP
        sample_idx = np.arange(length, dtype=np.float64)
        f0_s = np.interp(sample_idx, centers, f0_hz, left=float(f0_hz[0]) if len(f0_hz) else 0.0,
                         right=float(f0_hz[-1]) if len(f0_hz) else 0.0)
        # 平滑 F0 轨迹，避免突变
        if length > 64:
            k = np.ones(64, dtype=np.float64) / 64.0
            f0_s = np.convolve(f0_s, k, mode="same")
        phase = 2.0 * math.pi * np.cumsum(f0_s / float(SR))
        # 声门脉冲：前 8 次谐波叠加，1/k^1.25 衰减，比纯脉冲柔和
        exc = np.zeros(length, dtype=np.float64)
        for k in range(1, 9):
            exc += np.sin(k * phase) / (k ** 1.25)
        amp_v = np.clip(f0_s / 80.0, 0.0, 1.0)
        rng = np.random.default_rng(7)
        noise = rng.normal(0.0, 1.0, length)
        # 简易噪声低通
        if length > 8:
            noise = np.convolve(noise, np.ones(8, dtype=np.float64) / 8.0, mode="same")
        gate = np.interp(sample_idx, centers, (voiced >= 0.5).astype(np.float64), left=0.0, right=0.0)
        exc = exc * (amp_v ** 0.5) * gate + 0.12 * noise * (1.0 - 0.5 * gate)
        # 加淡入淡出与归一化
        fade = min(256, max(1, length // 20))
        if length > 2 * fade:
            exc[:fade] *= np.linspace(0.0, 1.0, fade)
            exc[-fade:] *= np.linspace(1.0, 0.0, fade)
        peak = float(np.max(np.abs(exc))) if exc.size else 0.0
        if peak > 1e-8:
            exc /= peak
        return exc

    @staticmethod
    def _harmonicize_magnitude(mag: np.ndarray, f0_norm: np.ndarray, voiced: np.ndarray) -> np.ndarray:
        """浊音帧：把预测幅度谱重排到预测 F0 的谐波梳上，让相位与幅度一致，减少相消噪声。"""
        out = np.array(mag, dtype=np.float64, copy=True)
        n_bins = out.shape[1]
        bin_hz = float(SR) / float(N_FFT)
        max_hz = SR / 2.0
        for fi in range(out.shape[0]):
            if voiced[fi] < 0.5 or f0_norm[fi] <= 0.0:
                continue
            f0 = 80.0 * (2.0 ** (float(np.clip(f0_norm[fi], 0.0, 1.0)) * math.log2(400.0 / 80.0)))
            if f0 < 55.0 or f0 > 450.0:
                continue
            ks = np.arange(1, int(max_hz / f0) + 1)
            hf = ks * f0
            hb = np.clip(np.round(hf / bin_hz).astype(int), 0, n_bins - 1)
            env = out[fi, hb].copy()
            # 相邻谐波之间用线性插值作平滑包络，叠加谐波梳
            grid_b = np.arange(n_bins, dtype=np.float64) * bin_hz
            smooth = np.interp(grid_b, hf, env, left=float(env[0]) if len(env) else 0.0,
                               right=float(env[-1]) if len(env) else 0.0)
            dist = np.full(n_bins, 1e9, dtype=np.float64)
            # 计算每个频点到最近谐波的距离（以 bin 计）
            for h in hb:
                dist = np.minimum(dist, np.abs(np.arange(n_bins) - h))
            comb = np.exp(-0.5 * (dist / 1.15) ** 2)
            out[fi] = smooth * (0.12 + 0.88 * comb)
        return out

    def synthesize_samples(self, text: str, lang: str = "zh-CN", *, voice: Optional[str] = None) -> np.ndarray:
        del lang
        if self.weights is None:
            raise RuntimeError("阶段 7 自研模型权重未加载")
        units = sp.text_units(text)
        if not units:
            return np.zeros(int(self.sr * 0.1), dtype=np.float64)
        X = []
        vcond = sc.voice_condition(voice if voice is not None else self.voicebank_voice, self.config or None)
        for ui, u in enumerate(units):
            nf = max(1, int(round(float(u.get("ms") or (100.0 if u.get("pause") else 90.0)) / 5.0)))
            for j in range(nf):
                pos = (j / (nf - 1)) if nf > 1 else 0.12
                X.append(sp6.pro_features(units, ui, pos, vcond))
        X = np.asarray(X, dtype=np.float64)
        Y = np.zeros((len(X), FRAME_DIM), dtype=np.float64)
        Z = np.zeros((len(X), BINS), dtype=np.float64)
        for s in range(0, len(X), 512):
            ya, zv = self._forward(X[s:s + 512])
            Y[s:s + 512] = ya
            Z[s:s + 512] = zv
        mag = sc.mag_from_logmag(Z)
        mag = self._harmonicize_magnitude(mag, Y[:, 16], Y[:, 17])
        length = max(HOP, (mag.shape[0] - 1) * HOP)
        exc = self._harmonic_excitation(Y[:, 16], Y[:, 17], length, mag.shape[0])
        es = sc.stft_complex(exc)
        n = min(es.shape[0], mag.shape[0])
        if n <= 0:
            return np.zeros(max(HOP, length), dtype=np.float64)
        phase = np.angle(es[:n])
        spec = mag[:n] * np.exp(1j * phase)
        samples = sc.istft(spec, length=length)
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        if peak > 0.9:
            samples = samples * (0.9 / peak)
        return samples

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   voice: Optional[str] = None) -> Path:
        from ..selfvoice import write_wav
        samples = self.synthesize_samples(text, lang, voice=voice)
        if out_wav is None:
            base = Path(__file__).resolve().parent / "builtin"
            out_wav = base / f"harm_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 100000}.wav"
        return write_wav(Path(out_wav), samples.tolist(), self.sr)


def harmonic_speech_status(weights_path: Optional[str | Path] = None) -> dict:
    m = AmikaSpeechHarmonic(weights_path=weights_path)
    meta = dict(m.meta or {})
    return {
        "ok": m.available(), "engine": m.name, "weights": str(m.paths["weights"]),
        "exists": m.paths["weights"].is_file(), "version": meta.get("version"),
        "params": meta.get("params"), "feat_dim": meta.get("feat_dim", FEAT_DIM),
        "frame_dim": meta.get("frame_dim", FRAME_DIM), "voice_conditioned": True,
        "loss_acoustic": meta.get("loss_acoustic"), "loss_vocoder": meta.get("loss_vocoder"),
        "used_demo_corpus": meta.get("used_demo_corpus"),
        "boundary": meta.get("boundary") or "阶段7原型，非真人级。",
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Amika 自研语音阶段7：F0 引导谐波激励相位重建")
    ap.add_argument("action", choices=["status", "train", "synth", "eval"], nargs="?", default="status")
    ap.add_argument("--corpus", default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--weights", default=None)
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--text", default="Как использовать этот подкаст?")
    ap.add_argument("--lang", default="ru-RU")
    ap.add_argument("--voice", default="longnv")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.action == "status":
        st = harmonic_speech_status(args.weights)
    elif args.action == "train":
        if not args.corpus:
            ap.error("train 需要 --corpus <语料目录>")
        st = train_harmonic_speech(args.corpus, args.out, epochs=args.epochs, verbose=not args.json)
    elif args.action == "synth":
        model = AmikaSpeechHarmonic(weights_path=args.weights, voice=args.voice)
        p = model.synthesize(args.text, args.lang, out_wav=args.out, voice=args.voice)
        st = {"ok": True, "audio": str(p), "bytes": p.stat().st_size, "voice": args.voice}
    else:
        from . import speech_eval as se
        model = AmikaSpeechHarmonic(weights_path=args.weights, voice=args.voice)
        st = se.evaluate_model(model, texts=[args.text], voice=args.voice)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())