"""Amika 自研语音 阶段 6：上下文感知声学模型 + 更大神经声码器（纯 NumPy）。

相对阶段 4 的升级：
    - 输入从「当前音节单元」扩展为「前一单元 + 当前单元 + 后一单元」上下文（3×32 维），
      再加帧位置 3 维与 VoiceBank 音色条件 8 维，共 107 维；
    - 声学头升级为两层隐层 MLP（107→160→160→16），声码器升级为 16→160→129；
    - 声码器损失以 0.5 权重回传到声学头，联合优化声学特征与频谱；
    - 仍兼容真实语料目录（manifest.jsonl / wav+同名 txt）与 `speech3-auto` 的质量代理评测思路。

边界：模型规模仍属于轻量自研原型（约 8.7 万参数），不能宣称真人级；真人级需要真实大规模
多语言多说话人语料、强制对齐、更大模型与人工盲听 MOS。

CLI：
    python -m amika_ng.selfmodel.speech_pro status
    python -m amika_ng.selfmodel.speech_pro train --corpus data\\speech_real_ru\\combined --epochs 40 --out data\\speech_real_ru\\pro
    python -m amika_ng.selfmodel.speech_pro synth --weights data\\speech_real_ru\\pro\\speech_pro.npz --text "..." --out data\\pro_demo.wav
    python -m amika_ng.selfmodel.speech_pro eval --weights data\\speech_real_ru\\pro\\speech_pro.npz --text "..." 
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

np = sc.np

WEIGHTS_FILE = "speech_pro.npz"
META_FILE = "speech_pro_meta.json"
UNIT_DIM = sp.INPUT_DIM
CONTEXT_DIM = UNIT_DIM * 3
FEAT_DIM = CONTEXT_DIM + 3 + sc.VOICE_DIM  # 107
ADIM = 160
VDIM = 160
BINS = sc.BINS
N_FFT = sc.N_FFT
HOP = sc.HOP
SR = sc.SR


def _builtin_dir() -> Path:
    return Path(__file__).resolve().parent / "builtin"


def pro_features(units: list[dict], ui: int, pos: float, vcond: Optional[np.ndarray] = None) -> np.ndarray:
    """前一/当前/后一单元上下文 + 帧位置 + 音色条件。"""
    n = len(units)
    ui = max(0, min(int(ui), n - 1))

    def at(i: int) -> np.ndarray:
        return sp.unit_features(units, max(0, min(n - 1, i)))

    vc = np.zeros(sc.VOICE_DIM, dtype=np.float64) if vcond is None else np.asarray(vcond, dtype=np.float64)
    if vc.shape[0] != sc.VOICE_DIM:
        vc = np.resize(vc, sc.VOICE_DIM)
    return np.concatenate([at(ui - 1), at(ui), at(ui + 1),
                           np.array([float(pos), 1.0 - float(pos), 0.0], dtype=np.float64), vc])


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _adam(param: np.ndarray, grad: np.ndarray, m: np.ndarray, v: np.ndarray, t: int, lr: float) -> tuple:
    b1, b2, eps = 0.9, 0.999, 1e-8
    m = b1 * m + (1 - b1) * grad
    v = b2 * v + (1 - b2) * grad * grad
    return param - lr * (m / (1 - b1 ** t)) / (np.sqrt(v / (1 - b2 ** t)) + eps), m, v


def _paths(out_dir: Optional[str | Path] = None) -> dict[str, Path]:
    d = Path(out_dir) if out_dir else _builtin_dir()
    return {"dir": d, "weights": d / WEIGHTS_FILE, "meta": d / META_FILE}


def load_corpus_arrays(corpus_dir: str | Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[dict], bool]:
    corpus = Path(corpus_dir)
    rows = sc.scan_corpus(corpus)
    if not rows:
        raise ValueError(f"语料目录没有可用样本（需要 manifest.jsonl 或 wav+同名 txt）：{corpus}")
    used_demo = all(Path(r["audio"]).name.startswith("demo_") for r in rows)
    X, Y, Z = [], [], []
    for rec in rows:
        try:
            samples, _ = sc.read_wav_mono(rec["audio"])
        except Exception:
            continue
        if len(samples) < N_FFT:
            continue
        units = sp.text_units(rec["text"], rec.get("lang") or "zh")
        if not units:
            continue
        lm = sc.logmag_from_wav(samples)
        n_frames = lm.shape[0]
        ff = sc.frame_features(samples)[:n_frames]
        if len(ff) < n_frames:
            n_frames = len(ff)
            lm = lm[:n_frames]
        align = sc._align_units_to_frames(units, n_frames)
        vc = sc.voice_condition(rec.get("voice"))
        for fi in range(n_frames):
            ui, pos = align[fi]
            X.append(pro_features(units, ui, pos, vc))
            Y.append(ff[fi])
            Z.append(lm[fi])
    if not X:
        raise ValueError("语料样本都无法解析")
    return (np.asarray(X, dtype=np.float64), np.asarray(Y, dtype=np.float64),
            np.asarray(Z, dtype=np.float64), rows, used_demo)


def train_pro_speech(corpus_dir: str | Path, out_dir: Optional[str | Path] = None, *,
                     epochs: int = 60, seed: int = 20261220, lr: float = 0.012, verbose: bool = False,
                     batch_size: int = 4096) -> dict:
    """训练阶段 6 上下文声学模型 + 联合声码器，保存 speech_pro.npz。"""
    rng = np.random.default_rng(seed)
    paths = _paths(out_dir)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    X, Y, Z, rows, used_demo = load_corpus_arrays(corpus_dir)
    n = len(X)
    rng = np.random.default_rng(seed)
    params = {
        "W1": rng.normal(0, math.sqrt(2.0 / FEAT_DIM), (FEAT_DIM, ADIM)),
        "b1": np.zeros(ADIM),
        "W2": rng.normal(0, math.sqrt(2.0 / ADIM), (ADIM, ADIM)),
        "b2": np.zeros(ADIM),
        "W3": rng.normal(0, math.sqrt(2.0 / ADIM), (ADIM, sc.FRAME_DIM)),
        "b3": np.zeros(sc.FRAME_DIM),
        "V1": rng.normal(0, math.sqrt(2.0 / sc.FRAME_DIM), (sc.FRAME_DIM, VDIM)),
        "c1": np.zeros(VDIM),
        "V2": rng.normal(0, math.sqrt(2.0 / VDIM), (VDIM, BINS)),
        "c2": np.zeros(BINS),
    }
    ms = {k: np.zeros_like(v) for k, v in params.items()}
    vs = {k: np.zeros_like(v) for k, v in params.items()}
    t = 0
    loss_a = loss_v = 0.0

    def step(name: str, grad: np.ndarray, lr_use: float):
        nonlocal t
        t += 1
        params[name], ms[name], vs[name] = _adam(params[name], grad, ms[name], vs[name], t, lr_use)

    bs = max(0, int(batch_size))
    for epoch in range(max(1, int(epochs))):
        order = rng.permutation(n) if 0 < bs < n else np.arange(n)
        loss_a_sum = loss_v_sum = 0.0
        for start in range(0, n, bs if bs > 0 else n):
            idx = order[start:start + (bs if bs > 0 else n)]
            m = len(idx)
            Xb, Yb, Zb = X[idx], Y[idx], Z[idx]
            # 小批量前向，避免整库 50 万帧同时分配隐层导致内存峰值。
            h1 = np.tanh(Xb @ params["W1"] + params["b1"])
            h2 = np.tanh(h1 @ params["W2"] + params["b2"])
            ya = _sigmoid(h2 @ params["W3"] + params["b3"])
            v1 = np.tanh(ya @ params["V1"] + params["c1"])
            zv = _sigmoid(v1 @ params["V2"] + params["c2"])
            err_a = ya - Yb
            err_v = zv - Zb
            ba = float(np.mean(err_a * err_a))
            bv = float(np.mean(err_v * err_v))
            loss_a_sum += ba * m
            loss_v_sum += bv * m
            # 反向：声码器（0.5 权重）→ 声学头 → 隐层；按批大小归一。
            dz = err_v * zv * (1.0 - zv) / m
            gV2 = v1.T @ dz
            gc2 = dz.sum(axis=0)
            dhv = (dz @ params["V2"].T) * (1.0 - v1 * v1)
            gV1 = ya.T @ dhv
            gc1 = dhv.sum(axis=0)
            dya = (2.0 / m) * err_a * ya * (1.0 - ya) + dhv @ params["V1"].T
            gW3 = h2.T @ dya
            gb3 = dya.sum(axis=0)
            dh2 = (dya @ params["W3"].T) * (1.0 - h2 * h2)
            gW2 = h1.T @ dh2
            gb2 = dh2.sum(axis=0)
            dh1 = (dh2 @ params["W2"].T) * (1.0 - h1 * h1)
            gW1 = Xb.T @ dh1
            gb1 = dh1.sum(axis=0)
            for name, grad in (("W1", gW1), ("b1", gb1), ("W2", gW2), ("b2", gb2), ("W3", gW3), ("b3", gb3),
                               ("V1", gV1), ("c1", gc1), ("V2", gV2), ("c2", gc2)):
                step(name, grad, lr)
        loss_a = loss_a_sum / n
        loss_v = loss_v_sum / n
        if verbose and (epoch % 10 == 0 or epoch == epochs - 1):
            print(f"[pro] epoch {epoch + 1}/{epochs} acoustic_loss={loss_a:.6f} vocoder_loss={loss_v:.6f}", flush=True)
    np.savez(paths["weights"], **params)
    n_params = int(sum(int(v.size) for v in params.values()))
    meta = {
        "ok": True, "version": "0.25.0-stage6", "weights": str(paths["weights"]),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seed": seed, "epochs": int(epochs),
        "corpus": str(corpus_dir), "samples": len(rows), "frames": int(n), "used_demo_corpus": bool(used_demo),
        "params": n_params, "feat_dim": FEAT_DIM, "unit_dim": UNIT_DIM, "context_units": 3,
        "acoustic_hidden": ADIM, "frame_dim": sc.FRAME_DIM, "vocoder_hidden": VDIM,
        "voice_dim": sc.VOICE_DIM, "voice_conditioned": True, "bins": BINS, "n_fft": N_FFT, "hop": HOP, "sr": SR,
        "loss_acoustic": round(loss_a, 6), "loss_vocoder": round(loss_v, 6),
        "engine": "amika-self-speech-pro",
        "architecture": "prev+cur+next units(96)+pos(3)+voice(8) -> MLP(160,160,16) -> STFT-mag vocoder(160,129) -> Griffin-Lim",
        "boundary": ("演示语料仅作管线原型；真人级需要真实多语言多说话人语料、强制对齐、更大模型与人工盲听 MOS。"
                     if used_demo else
                     "真实语料训练的阶段6轻量原型（约6.9万参数、近似对齐），仍不是真人级；需更长时间语料、强制对齐与人工盲听 MOS。"),
    }
    paths["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**meta, "weights": str(paths["weights"]), "meta": str(paths["meta"])}


class AmikaSpeechPro:
    """阶段 6：上下文感知声学头 + 更大 STFT 神经声码器。"""

    name = "amika-self-speech-pro"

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
                if tuple(z["W1"].shape) != (FEAT_DIM, ADIM):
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
            raise RuntimeError("阶段 6 自研模型权重未加载，请先训练：python -m amika_ng.selfmodel.speech_pro train")
        w = self.weights
        h1 = np.tanh(X @ w["W1"] + w["b1"])
        h2 = np.tanh(h1 @ w["W2"] + w["b2"])
        ya = _sigmoid(h2 @ w["W3"] + w["b3"])
        v1 = np.tanh(ya @ w["V1"] + w["c1"])
        return _sigmoid(v1 @ w["V2"] + w["c2"])

    def synthesize_samples(self, text: str, lang: str = "zh-CN", *, voice: Optional[str] = None) -> np.ndarray:
        if self.weights is None:
            raise RuntimeError("阶段 6 自研模型权重未加载")
        units = sp.text_units(text, lang)
        if not units:
            return np.zeros(int(self.sr * 0.1), dtype=np.float64)
        X = []
        vcond = sc.voice_condition(voice if voice is not None else self.voicebank_voice, self.config or None)
        for ui, u in enumerate(units):
            if u.get("pause"):
                nf = max(1, int(round(float(u.get("ms") or 100.0) / 5.0)))
            else:
                nf = max(1, int(round(float(u.get("ms") or 90.0) / 5.0)))
            for j in range(nf):
                pos = (j / (nf - 1)) if nf > 1 else 0.12
                X.append(pro_features(units, ui, pos, vcond))
        X = np.asarray(X, dtype=np.float64)
        logmag = np.zeros((len(X), BINS), dtype=np.float64)
        for s in range(0, len(X), 512):
            logmag[s:s + 512] = self._forward(X[s:s + 512])
        mag = sc.mag_from_logmag(logmag)
        length = max(HOP, (mag.shape[0] - 1) * HOP)
        samples = sc.griffin_lim(mag, iterations=32, length=length)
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
            out_wav = base / f"pro_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 100000}.wav"
        return write_wav(Path(out_wav), samples.tolist(), self.sr)


def pro_speech_status(weights_path: Optional[str | Path] = None) -> dict:
    m = AmikaSpeechPro(weights_path=weights_path)
    meta = dict(m.meta or {})
    return {
        "ok": m.available(), "engine": m.name,
        "weights": str(m.paths["weights"]), "exists": m.paths["weights"].is_file(),
        "version": meta.get("version"), "params": meta.get("params"),
        "feat_dim": meta.get("feat_dim", FEAT_DIM), "hidden": meta.get("acoustic_hidden", ADIM),
        "voice_conditioned": meta.get("voice_conditioned", True),
        "loss_acoustic": meta.get("loss_acoustic"), "loss_vocoder": meta.get("loss_vocoder"),
        "used_demo_corpus": meta.get("used_demo_corpus"),
        "boundary": meta.get("boundary") or "阶段6原型，非真人级。",
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Amika 自研语音阶段6：上下文声学模型 + 更大声码器")
    ap.add_argument("action", choices=["status", "train", "synth", "eval"], nargs="?", default="status")
    ap.add_argument("--corpus", default=None)
    ap.add_argument("--out", default=None, help="train 输出目录 / synth 输出 WAV")
    ap.add_argument("--weights", default=None)
    ap.add_argument("--epochs", type=int, default=60)
    ap.add_argument("--text", default="Привет! Как дела?")
    ap.add_argument("--lang", default="ru-RU")
    ap.add_argument("--voice", default="longnv")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.action == "status":
        st = pro_speech_status(args.weights)
    elif args.action == "train":
        if not args.corpus:
            ap.error("train 需要 --corpus <语料目录>")
        st = train_pro_speech(args.corpus, args.out, epochs=args.epochs, verbose=not args.json)
    elif args.action == "synth":
        model = AmikaSpeechPro(weights_path=args.weights, voice=args.voice)
        p = model.synthesize(args.text, args.lang, out_wav=args.out, voice=args.voice)
        st = {"ok": True, "audio": str(p), "bytes": p.stat().st_size, "voice": args.voice}
    else:
        from . import speech_eval as se
        model = AmikaSpeechPro(weights_path=args.weights, voice=args.voice)
        st = se.evaluate_model(model, texts=[args.text], voice=args.voice)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())