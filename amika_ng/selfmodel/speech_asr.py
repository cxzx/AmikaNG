"""AmikaNG 自研多语种 ASR 原型（纯 NumPy，字符级 CTC）。

边界：这是小规模真实语料上的自研 ASR 管线原型，使用 Whisper 教师转写作为
训练标签做蒸馏；模型和推理均为自研 NumPy，不等同于 Whisper 的通用识别能力。
"""
from __future__ import annotations

import argparse
import json
import math
import time
import unicodedata
from pathlib import Path
from typing import Optional

import numpy as np

from . import speech_corpus as sc

ASR_VERSION = "0.25.0-asr-proto"
FRAME_STRIDE = 5   # 25ms/帧（40 fps）
CTX = 6            # 前后各 6 帧，约 325ms 感受野
N_MELS = 24
FRAME_DIM = N_MELS
INPUT_DIM = FRAME_DIM * (2 * CTX + 1)
HIDDEN = 192
WEIGHTS_FILE = "speech_asr.npz"
META_FILE = "speech_asr_meta.json"
VOCAB_FILE = "speech_asr_vocab.json"
NEG_INF = -1e30



def log_softmax(logits: np.ndarray) -> np.ndarray:
    m = np.max(logits, axis=1, keepdims=True)
    lse = m + np.log(np.sum(np.exp(logits - m), axis=1, keepdims=True) + 1e-30)
    return logits - lse


def softmax(logits: np.ndarray) -> np.ndarray:
    m = np.max(logits, axis=1, keepdims=True)
    e = np.exp(np.clip(logits - m, -80.0, 0.0))
    return e / (np.sum(e, axis=1, keepdims=True) + 1e-30)


_MEL_FB = None


def _mel_filterbank() -> np.ndarray:
    """129 个 STFT 幅度 bin → 24 维三角 Mel 滤波器组。"""
    global _MEL_FB
    if _MEL_FB is not None:
        return _MEL_FB
    sr = int(sc.SR)
    n_fft = int(sc.N_FFT)
    bins = n_fft // 2 + 1
    freqs = np.linspace(0.0, sr / 2.0, bins)

    def hz_to_mel(hz: float) -> float:
        return 2595.0 * math.log10(1.0 + hz / 700.0)

    def mel_to_hz(mel: float) -> float:
        return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)

    mels = np.linspace(hz_to_mel(40.0), hz_to_mel(sr / 2.0 - 200.0), N_MELS + 2)
    hz = np.array([mel_to_hz(float(m)) for m in mels])
    fb = np.zeros((N_MELS, bins), dtype=np.float64)
    for m in range(N_MELS):
        lo, ce, hi = hz[m], hz[m + 1], hz[m + 2]
        left = (freqs - lo) / max(1e-6, ce - lo)
        right = (hi - freqs) / max(1e-6, hi - ce)
        w = np.maximum(0.0, np.minimum(left, right))
        s = float(np.sum(w))
        if s > 0:
            w = w / s
        fb[m] = w
    _MEL_FB = fb
    return fb


def extract_frames(samples: np.ndarray) -> np.ndarray:
    """24 维 log-Mel 帧特征（25ms 一帧，40 fps）。"""
    x = np.asarray(samples, dtype=np.float64)
    if x.size < sc.N_FFT * 2:
        return np.zeros((1, FRAME_DIM), dtype=np.float64)
    mag = sc.stft_mag(x)
    if mag.shape[0] == 0:
        return np.zeros((1, FRAME_DIM), dtype=np.float64)
    mel = mag @ _mel_filterbank().T
    logmel = np.log(np.maximum(mel, 1e-8))
    feats = logmel[::FRAME_STRIDE]
    # 帧级均值/方差归一化，减少音量与录音设备差异
    mu = np.mean(feats, axis=0, keepdims=True)
    sd = np.std(feats, axis=0, keepdims=True) + 1e-4
    return ((feats - mu) / sd).astype(np.float64)


def context_features(frames: np.ndarray) -> np.ndarray:
    t = frames.shape[0]
    xp = np.pad(frames, ((CTX, CTX), (0, 0)), mode="edge")
    cols = [xp[i:i + t] for i in range(2 * CTX + 1)]
    return np.concatenate(cols, axis=1).astype(np.float64)


def normalize_features(frames: np.ndarray, mean: np.ndarray, std: np.ndarray) -> np.ndarray:
    return (frames - mean[None, :]) / std[None, :]


def init_params(vocab_size: int, seed: int = 20261221) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    return {
        "W1": rng.normal(0, math.sqrt(2.0 / INPUT_DIM), (INPUT_DIM, HIDDEN)).astype(np.float64),
        "b1": np.zeros(HIDDEN, dtype=np.float64),
        "W2": rng.normal(0, math.sqrt(2.0 / HIDDEN), (HIDDEN, HIDDEN)).astype(np.float64),
        "b2": np.zeros(HIDDEN, dtype=np.float64),
        "W3": rng.normal(0, math.sqrt(1.0 / HIDDEN), (HIDDEN, vocab_size)).astype(np.float64),
        "b3": np.zeros(vocab_size, dtype=np.float64),
    }


def forward_logits(params: dict[str, np.ndarray], x: np.ndarray) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    h1p = x @ params["W1"] + params["b1"]
    h1 = np.tanh(h1p)
    h2p = h1 @ params["W2"] + params["b2"]
    h2 = np.tanh(h2p)
    logits = h2 @ params["W3"] + params["b3"]
    return logits, {"x": x, "h1": h1, "h1p": h1p, "h2": h2, "h2p": h2p}


def ctc_loss_grad(logits: np.ndarray, labels: np.ndarray, blank: int = 0) -> tuple[float, np.ndarray]:
    """精确 CTC 前向/反向，返回 (-logP, dL/dlogits)。"""
    T, V = logits.shape
    labels = np.asarray(labels, dtype=np.int64)
    U = int(labels.shape[0])
    logp = log_softmax(logits)
    S = 2 * U + 1
    ext = np.zeros(S, dtype=np.int64)
    ext[1::2] = labels
    ext[0::2] = blank
    nz = np.where(ext > 0, ext, 0)
    rows = np.arange(T)

    alpha = np.full((T, S), NEG_INF, dtype=np.float64)
    alpha[0, 0] = logp[0, blank]
    if S > 1:
        alpha[0, 1] = logp[0, ext[1]]
    for t in range(1, T):
        prev = alpha[t - 1]
        cur = prev.copy()
        cur[1:] = np.logaddexp(cur[1:], prev[:-1])
        if S > 2:
            mask = (ext[2:] != blank) & (ext[2:] != ext[:-2])
            cur[2:] = np.where(mask, np.logaddexp(cur[2:], prev[:-2]), cur[2:])
        alpha[t] = cur + logp[t, nz]
    if S > 1:
        logZ = float(np.logaddexp(alpha[T - 1, S - 1], alpha[T - 1, S - 2]))
    else:
        logZ = float(alpha[T - 1, 0])
    if not np.isfinite(logZ) or logZ < -1e20:
        return 100.0, np.zeros_like(logits)

    # beta_noemit[t,s]：从状态 s 在 t 时刻之后到结束的对数概率（不含 t 时刻发射）
    beta = np.full((T, S), NEG_INF, dtype=np.float64)
    beta[T - 1, S - 1] = 0.0
    if S > 1:
        beta[T - 1, S - 2] = 0.0
    for t in range(T - 2, -1, -1):
        nxt = beta[t + 1] + logp[t + 1, nz]
        cur = nxt.copy()
        cur[:-1] = np.logaddexp(cur[:-1], nxt[1:])
        if S > 2:
            mask = (ext[2:] != blank) & (ext[2:] != ext[:-2])
            cur[:-2] = np.where(mask, np.logaddexp(cur[:-2], nxt[2:]), cur[:-2])
        beta[t] = cur

    gamma = np.exp(np.clip(alpha + beta - logZ, -80.0, 0.0))
    # 每个时刻所有状态后验和应为 1（只做极小截断保护，不再二次除以 T）
    p = softmax(logits)
    label_post = np.zeros_like(p)
    # 所有 blank 状态汇总到 blank 类
    blank_mask = (ext == blank)
    label_post[:, blank] = np.sum(gamma[:, blank_mask], axis=1)
    for k in np.unique(labels):
        m = (ext == k)
        label_post[:, int(k)] = np.sum(gamma[:, m], axis=1)
    grad = p - label_post
    # 防止数值爆炸
    grad = np.clip(grad, -5.0, 5.0)
    return float(-logZ), grad


def backward(params: dict[str, np.ndarray], cache: dict[str, np.ndarray],
             grad_logits: np.ndarray) -> dict[str, np.ndarray]:
    x, h1, h1p, h2, h2p = cache["x"], cache["h1"], cache["h1p"], cache["h2"], cache["h2p"]
    gW3 = h2.T @ grad_logits
    gb3 = np.sum(grad_logits, axis=0)
    gh2 = grad_logits @ params["W3"].T
    gh2p = gh2 * (1.0 - h2 * h2)
    gW2 = h1.T @ gh2p
    gb2 = np.sum(gh2p, axis=0)
    gh1 = gh2p @ params["W2"].T
    gh1p = gh1 * (1.0 - h1 * h1)
    gW1 = x.T @ gh1p
    gb1 = np.sum(gh1p, axis=0)
    return {"W1": gW1, "b1": gb1, "W2": gW2, "b2": gb2, "W3": gW3, "b3": gb3}


def greedy_decode(logits: np.ndarray, vocab: list[str], blank: int = 0) -> str:
    ids = np.argmax(logits, axis=1)
    out: list[str] = []
    prev = blank
    for i in ids:
        i = int(i)
        if i != blank and i != prev:
            if 0 <= i < len(vocab):
                out.append(vocab[i])
        prev = i
    return "".join(out)


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def cer(ref: str, hyp: str) -> float:
    ref = normalize_asr_text(ref)
    hyp = normalize_asr_text(hyp)
    return edit_distance(ref, hyp) / max(1, len(ref))


def load_manifest(corpus_dir: str | Path) -> list[dict]:
    root = Path(corpus_dir)
    rows = sc.scan_corpus(root)
    out = []
    for r in rows:
        text = (r.get("text") or "").strip()
        if not text:
            continue
        out.append(r)
    return out


def normalize_asr_text(text: str) -> str:
    """去掉空白与标点、统一小写，保留各语种字母/汉字/假名/谚文/数字。"""
    out = []
    for ch in str(text or "").strip().lower():
        if ch.isspace():
            continue
        cat = unicodedata.category(ch)
        if cat.startswith("P") or cat.startswith("S"):
            continue
        out.append(ch)
    return "".join(out)


def build_vocab(rows: list[dict], min_freq: int = 3) -> list[str]:
    """保留高频字符（覆盖约 95% 字符），小语料下避免 CTC 输出层过稀疏。"""
    freq: dict[str, int] = {}
    for r in rows:
        for ch in normalize_asr_text(r.get("text") or ""):
            freq[ch] = freq.get(ch, 0) + 1
    # 按频次降序，blank 固定在下标 0
    chars = [c for c, n in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0])) if n >= int(min_freq)]
    return ["<blank>"] + chars


def encode_text(text: str, vocab: list[str]) -> list[int]:
    idx = {c: i for i, c in enumerate(vocab[1:], 1)}
    return [idx[ch] for ch in normalize_asr_text(text) if ch in idx]


def _split_rows(rows: list[dict], eval_every: int = 10) -> tuple[list[dict], list[dict]]:
    train, ev = [], []
    counters: dict[str, int] = {}
    for r in rows:
        lang = str(r.get("lang") or "unk")
        counters[lang] = counters.get(lang, 0) + 1
        if counters[lang] % eval_every == 0:
            ev.append(r)
        else:
            train.append(r)
    return train, ev


def _prep(rows: list[dict], vocab: list[str], mean: Optional[np.ndarray] = None,
          std: Optional[np.ndarray] = None) -> tuple[list[tuple[np.ndarray, np.ndarray]], np.ndarray, np.ndarray]:
    raw = []
    all_frames = []
    for r in rows:
        try:
            x, _ = sc.read_wav_mono(r["audio"])
        except Exception:
            continue
        if len(x) < sc.N_FFT * 2:
            continue
        frames = extract_frames(x)
        labels = encode_text(r.get("text") or "", vocab)
        if len(labels) == 0 or frames.shape[0] <= len(labels):
            continue
        raw.append((frames, np.asarray(labels, dtype=np.int64)))
        all_frames.append(frames)
    if not all_frames:
        raise ValueError("ASR 语料为空或无法解析")
    if mean is None or std is None:
        sample = all_frames[::max(1, len(all_frames) // 60)]
        cat = np.concatenate(sample, axis=0)
        mean = cat.mean(axis=0)
        std = cat.std(axis=0) + 1e-4
    data = []
    for frames, labels in raw:
        fn = normalize_features(frames, mean, std)
        data.append((context_features(fn), labels))
    return data, mean, std


def train_asr(corpus_dir: str | Path, out_dir: str | Path, *, epochs: int = 12,
              lr: float = 0.008, seed: int = 20261221, batch_size: int = 8,
              max_rows: Optional[int] = None, verbose: bool = True) -> dict:
    rows = load_manifest(corpus_dir)
    if max_rows:
        rows = rows[:max_rows]
    vocab = build_vocab(rows)
    train_rows, eval_rows = _split_rows(rows)
    train_data, mean, std = _prep(train_rows, vocab)
    eval_data, _, _ = _prep(eval_rows, vocab, mean, std) if eval_rows else ([], mean, std)
    params = init_params(len(vocab), seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    mvals = {k: np.zeros_like(v) for k, v in params.items()}
    vvals = {k: np.zeros_like(v) for k, v in params.items()}
    t0 = time.time()
    step = 0
    rng = np.random.default_rng(seed)
    history = []
    for ep in range(1, int(epochs) + 1):
        order = rng.permutation(len(train_data))
        ep_loss = 0.0
        nb = 0
        for s in range(0, len(order), batch_size):
            idxs = order[s:s + batch_size]
            grads = {k: np.zeros_like(v) for k, v in params.items()}
            tot_loss = 0.0
            tot_frames = 0
            for j in idxs:
                X, y = train_data[int(j)]
                logits, cache = forward_logits(params, X)
                loss, gl = ctc_loss_grad(logits, y)
                bwd = backward(params, cache, gl)
                for k in grads:
                    grads[k] += bwd[k]
                tot_loss += loss
                tot_frames += X.shape[0]
            for k in grads:
                grads[k] /= max(1, len(idxs))
            # 梯度裁剪
            norm = math.sqrt(sum(float(np.sum(g * g)) for g in grads.values()))
            if norm > 5.0:
                for k in grads:
                    grads[k] *= 5.0 / norm
            step += 1
            for k in params:
                mvals[k] = 0.9 * mvals[k] + 0.1 * grads[k]
                vvals[k] = 0.999 * vvals[k] + 0.001 * grads[k] * grads[k]
                mh = mvals[k] / (1.0 - 0.9 ** step)
                vh = vvals[k] / (1.0 - 0.999 ** step)
                params[k] -= lr * mh / (np.sqrt(vh) + 1e-8)
            ep_loss += tot_loss
            nb += 1
        avg_loss = ep_loss / max(1, nb)
        history.append({"epoch": ep, "loss": round(avg_loss, 4), "elapsed_s": round(time.time() - t0, 1)})
        if verbose and (ep == 1 or ep % 2 == 0 or ep == epochs):
            print(f"[asr] epoch {ep}/{epochs} ctc_loss={avg_loss:.4f} elapsed={time.time()-t0:.1f}s", flush=True)

    # 评测
    ev_items = []
    for X, y in eval_data:
        logits, _ = forward_logits(params, X)
        hyp = greedy_decode(logits, vocab)
        ref = "".join(vocab[int(i)] for i in y)
        ev_items.append({"ref": ref, "hyp": hyp, "cer": round(cer(ref, hyp), 4)})
    mean_cer = round(sum(x["cer"] for x in ev_items) / max(1, len(ev_items)), 4) if ev_items else None

    np.savez(out / WEIGHTS_FILE, **params, feat_mean=mean, feat_std=std)
    (out / VOCAB_FILE).write_text(json.dumps(vocab, ensure_ascii=False, indent=2), encoding="utf-8")
    meta = {
        "version": ASR_VERSION, "engine": "amika-self-asr-ctc-proto",
        "corpus": str(corpus_dir), "rows_total": len(rows),
        "rows_train": len(train_data), "rows_eval": len(eval_data),
        "params": int(sum(v.size for v in params.values())),
        "vocab_size": len(vocab), "frame_dim": FRAME_DIM, "input_dim": INPUT_DIM,
        "hidden": HIDDEN, "frame_stride": FRAME_STRIDE, "context": CTX,
        "epochs": epochs, "loss": round(ep_loss / max(1, nb), 4),
        "eval_cer": mean_cer, "history": history,
        "elapsed_s": round(time.time() - t0, 1),
        "label_source": "Whisper teacher bootstrap; small-language labels need manual proofreading",
        "boundary": "自研 NumPy 字符级 CTC ASR 原型；小语料蒸馏原型，准确率远未达到 Whisper 通用识别，不等同于真人级/全语言可用。",
        "is_human_level": False,
    }
    (out / META_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {**meta, "weights": str(out / WEIGHTS_FILE), "vocab": str(out / VOCAB_FILE), "eval_items": ev_items[:8]}


class AmikaSpeechAsr:
    def __init__(self, model_dir: str | Path):
        d = Path(model_dir)
        self.dir = d
        z = np.load(d / WEIGHTS_FILE)
        self.params = {k: z[k].astype(np.float64) for k in ("W1", "b1", "W2", "b2", "W3", "b3")}
        self.mean = z["feat_mean"].astype(np.float64)
        self.std = z["feat_std"].astype(np.float64)
        self.vocab = json.loads((d / VOCAB_FILE).read_text(encoding="utf-8"))
        self.meta = json.loads((d / META_FILE).read_text(encoding="utf-8"))
        self.lm = None
        try:
            from .asr_decode import CharNgramLM, LM_FILE
            lm_path = d / LM_FILE
            if lm_path.is_file():
                self.lm = CharNgramLM.from_file(lm_path)
        except Exception:
            self.lm = None

    def transcribe_samples(self, samples: np.ndarray, *, use_lm: bool = True,
                           beam_size: int = 8, lm_weight: float = 0.25) -> str:
        frames = extract_frames(samples)
        fn = normalize_features(frames, self.mean, self.std)
        X = context_features(fn)
        logits, _ = forward_logits(self.params, X)
        if use_lm and self.lm is not None:
            try:
                from .asr_decode import ctc_prefix_beam_search
                text, _ = ctc_prefix_beam_search(log_softmax(logits), self.vocab, lm=self.lm,
                                                 beam_size=beam_size, lm_weight=lm_weight)
                if text:
                    return text
            except Exception:
                pass
        return greedy_decode(logits, self.vocab)

    def transcribe_wav(self, wav_path: str | Path, *, use_lm: bool = True) -> str:
        samples, _ = sc.read_wav_mono(wav_path)
        return self.transcribe_samples(samples, use_lm=use_lm)


def asr_status(weights_dir: Optional[str | Path] = None) -> dict:
    d = Path(weights_dir) if weights_dir else Path("data/speech_multi/pro_asr")
    meta_p = d / META_FILE
    if not meta_p.is_file():
        return {"ok": False, "engine": "amika-self-asr-ctc-proto", "dir": str(d), "boundary": "未训练"}
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    return {"ok": True, "engine": meta.get("engine"), "dir": str(d), "params": meta.get("params"),
            "vocab_size": meta.get("vocab_size"), "eval_cer": meta.get("eval_cer"),
            "boundary": meta.get("boundary")}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Amika 自研多语种 ASR 原型（字符级 CTC）")
    ap.add_argument("action", choices=["status", "train", "train-lm", "transcribe", "eval"])
    ap.add_argument("--corpus", default="data/speech_multi/corpus_all")
    ap.add_argument("--out", default="data/speech_multi/pro_asr")
    ap.add_argument("--wav", default=None)
    ap.add_argument("--text", default=None)
    ap.add_argument("--epochs", type=int, default=12)
    ap.add_argument("--max-rows", type=int, default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    if args.action == "status":
        st = asr_status(args.out)
        try:
            from .asr_decode import lm_status
            st["lm"] = lm_status(args.out)
        except Exception as exc:
            st["lm"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    elif args.action == "train":
        st = train_asr(args.corpus, args.out, epochs=args.epochs, max_rows=args.max_rows, verbose=not args.json)
    elif args.action == "train-lm":
        from .asr_decode import train_lm_file
        st = train_lm_file(args.corpus, Path(args.out) / "asr_lm.json")
    elif args.action == "transcribe":
        if not args.wav:
            ap.error("transcribe 需要 --wav <wav>")
        m = AmikaSpeechAsr(args.out)
        hyp = m.transcribe_wav(args.wav)
        st = {"ok": True, "engine": m.meta.get("engine"), "wav": args.wav, "text": hyp}
    else:
        m = AmikaSpeechAsr(args.out)
        if args.wav and args.text:
            hyp = m.transcribe_wav(args.wav)
            st = {"ok": True, "wav": args.wav, "ref": args.text, "hyp": hyp, "cer": round(cer(args.text, hyp), 4)}
        else:
            st = asr_status(args.out)
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
