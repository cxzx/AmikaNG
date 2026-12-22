"""Amika 自研语音质量评测 + 自动迭代训练（阶段 5，纯 NumPy）。

作用：
    1) evaluate_audio / evaluate_model：计算时长、峰值、RMS、削波、静音比、频谱质心/带宽/
       平坦度、低中高频占比、F0 中位数/波动、谐波性等可量化指标，并给出 1~5 分「质量代理分」；
    2) auto_train：按轮次逐步增加训练轮数，每轮用代理分评估合成结果，保留最佳权重，达到目标分
       或连续无提升时停止；
    3) 如实标注：代理分不是真人主观 MOS，也不等价于「真人级」。演示语料(自研合成)训练出的
       模型永远标记 human_level_claimed=False；只有真实多语言多说话人语料 + 外部盲听 MOS
       才能讨论真人级。

CLI：
    python -m amika_ng.selfmodel.speech_eval status
    python -m amika_ng.selfmodel.speech_eval eval
    python -m amika_ng.selfmodel.speech_eval auto --corpus <语料目录> --max-rounds 4 --target-score 4.0
"""
from __future__ import annotations

import json
import math
import shutil
import time
from pathlib import Path
from typing import Optional

from . import speech_corpus as sc

np = sc.np

EVAL_TEXTS = [
    "你好，我是东方青龙小龙女。",
    "今天天气真好，我们开始学习吧。",
    "别难过，慢慢来，我会一直陪着你。",
    "中文发音和声调是自研语音的基础。",
]


def _f0_autocorr(x: np.ndarray, sr: int) -> tuple[float, float, float]:
    """返回 (F0 中位数, F0 标准差, 有声帧比例)，纯自相关估计。"""
    n_fft = 512
    hop = 256
    if len(x) < n_fft:
        return 0.0, 0.0, 0.0
    frames = []
    for s in range(0, len(x) - n_fft + 1, hop):
        fr = x[s:s + n_fft]
        fr = fr - np.mean(fr)
        e = float(np.sum(fr * fr))
        if e > 1e-4:
            frames.append(fr)
    if not frames:
        return 0.0, 0.0, 0.0
    lag_lo = max(1, int(sr / 500.0))
    lag_hi = min(n_fft - 1, int(sr / 60.0))
    f0s = []
    for fr in frames:
        den = float(np.sum(fr * fr) + 1e-9)
        best_lag, best_v = 0, 0.0
        for lag in range(lag_lo, lag_hi + 1):
            v = float(np.sum(fr[:-lag] * fr[lag:]) / den)
            if v > best_v:
                best_v, best_lag = v, lag
        if best_lag and best_v > 0.25:
            f0s.append(sr / best_lag)
    if not f0s:
        return 0.0, 0.0, 0.0
    arr = np.asarray(f0s, dtype=np.float64)
    # 剔除极端离群
    med = float(np.median(arr))
    keep = arr[(arr > med * 0.4) & (arr < med * 2.5)]
    if len(keep) == 0:
        keep = arr
    return float(np.median(keep)), float(np.std(keep)), float(len(f0s) / max(1, len(frames)))


def audio_metrics(samples: np.ndarray, sr: int = sc.SR) -> dict:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim > 1:
        x = x.reshape(-1)
    if x.size == 0:
        return {"duration_s": 0.0, "peak": 0.0, "rms": 0.0, "clipping": 1.0, "silence": 1.0,
                "centroid_hz": 0.0, "bandwidth_hz": 0.0, "flatness": 0.0,
                "low_ratio": 0.0, "mid_ratio": 0.0, "high_ratio": 0.0,
                "f0_median": 0.0, "f0_std": 0.0, "voiced_ratio": 0.0, "harmonicity": 0.0,
                "dynamic_db": 0.0, "finite": True}
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(x * x) + 1e-12))
    clipping = float(np.mean(np.abs(x) >= 0.995))
    # 静音比：分帧 RMS 低于峰值 2% 视为静音
    frame = 320
    nfr = max(1, len(x) // frame)
    fr = x[:nfr * frame].reshape(nfr, frame)
    frms = np.sqrt(np.mean(fr * fr, axis=1) + 1e-12)
    silence = float(np.mean(frms < max(1e-4, peak * 0.02)))
    mag = sc.stft_mag(x) if len(x) >= sc.N_FFT else np.abs(np.fft.rfft(np.pad(x, (0, max(0, sc.N_FFT - len(x))))))[None, :]
    bins = mag.shape[1]
    freqs = np.linspace(0.0, sr / 2.0, bins)
    total = np.sum(mag, axis=1) + 1e-9
    energy = np.sum(mag * mag, axis=1) + 1e-9
    centroids = np.sum(mag * freqs[None, :], axis=1) / total
    centroid = float(np.mean(centroids))
    bw = float(np.mean(np.sqrt(np.sum(mag * (freqs[None, :] - centroids[:, None]) ** 2, axis=1) / total)))
    flat = float(np.mean(np.exp(np.mean(np.log(mag + 1e-9), axis=1)) / (np.mean(mag, axis=1) + 1e-9)))
    lo = float(np.sum(mag[:, freqs < 1000.0] ** 2) / np.sum(energy))
    mid = float(np.sum(mag[:, (freqs >= 1000.0) & (freqs < 3000.0)] ** 2) / np.sum(energy))
    hi = float(np.sum(mag[:, freqs >= 3000.0] ** 2) / np.sum(energy))
    f0_med, f0_std, voiced = _f0_autocorr(x, sr)
    # 谐波性：有声帧自相关峰均值近似（用 F0 估计的 voiced 比例和帧周期能量）
    harmonicity = float(np.clip(voiced * (1.0 - min(1.0, f0_std / max(1.0, f0_med * 0.6))), 0.0, 1.0))
    dyn = 0.0
    if np.max(frms) > 1e-8:
        dyn = float(20.0 * math.log10(max(1e-8, np.max(frms)) / max(1e-8, np.percentile(frms, 20) + 1e-8)))
    return {
        "duration_s": round(len(x) / float(sr), 3), "peak": round(peak, 4), "rms": round(rms, 4),
        "clipping": round(clipping, 5), "silence": round(silence, 4),
        "centroid_hz": round(centroid, 1), "bandwidth_hz": round(bw, 1), "flatness": round(flat, 4),
        "low_ratio": round(lo, 4), "mid_ratio": round(mid, 4), "high_ratio": round(hi, 4),
        "f0_median": round(f0_med, 1), "f0_std": round(f0_std, 1), "voiced_ratio": round(voiced, 4),
        "harmonicity": round(harmonicity, 4), "dynamic_db": round(dyn, 1),
        "finite": bool(np.all(np.isfinite(x))),
    }


def quality_proxy_score(m: dict) -> float:
    """1~5 分质量代理分（启发式，不是真人 MOS；仅用于自动迭代相对比较）。"""
    if not m.get("finite", True) or m.get("duration_s", 0) <= 0:
        return 1.0
    score = 1.5
    # 削波惩罚
    score -= min(1.5, float(m.get("clipping", 0.0)) * 80.0)
    # 静音比：太高/太低都不好
    sil = float(m.get("silence", 0.0))
    score += 0.4 * max(0.0, 1.0 - abs(sil - 0.18) / 0.35)
    # 谐波性 / 有声比例（机器人声通常谐波性偏低）
    score += 1.2 * float(m.get("harmonicity", 0.0)) + 0.3 * float(m.get("voiced_ratio", 0.0))
    # 频谱平衡：低中高频都应有能量，不能全挤在低频或全噪声
    lo, mid, hi = float(m.get("low_ratio", 0)), float(m.get("mid_ratio", 0)), float(m.get("high_ratio", 0))
    balance = 1.0 - (abs(lo - 0.45) + abs(mid - 0.35) + abs(hi - 0.20)) / 2.0
    score += 1.2 * max(0.0, balance)
    # 平坦度：太高像噪声
    score -= 1.0 * max(0.0, float(m.get("flatness", 0.0)) - 0.25)
    # 动态范围
    dyn = float(m.get("dynamic_db", 0.0))
    score += 0.3 * max(0.0, min(1.0, dyn / 35.0))
    # F0 稳定（不是完全平直，但也不能乱跳）
    f0 = float(m.get("f0_median", 0.0))
    if 70.0 <= f0 <= 360.0:
        score += 0.3
    return round(float(max(1.0, min(5.0, score))), 3)


def evaluate_audio(samples: np.ndarray, sr: int = sc.SR) -> dict:
    m = audio_metrics(samples, sr)
    m["proxy_score"] = quality_proxy_score(m)
    m["is_human_mos"] = False
    return m


def evaluate_model(model = None, texts: Optional[list[str]] = None, *, voice: Optional[str] = None,
                   lang: str = "zh-CN") -> dict:
    """合成测试句并计算代理分；不调用任何外部模型。lang 需与测试句/权重语料一致。"""
    model = model or sc.AmikaSpeechMel()
    texts = texts or EVAL_TEXTS
    rows = []
    for t in texts:
        try:
            wav = model.synthesize_samples(t, lang, voice=voice)
            m = evaluate_audio(wav)
            m["text"] = t
            rows.append(m)
        except Exception as exc:
            rows.append({"text": t, "error": f"{type(exc).__name__}: {exc}", "proxy_score": 1.0})
    scores = [float(r.get("proxy_score", 1.0)) for r in rows]
    mean = sum(scores) / max(1, len(scores))
    return {
        "ok": True, "engine": getattr(model, "name", "unknown"),
        "mean_proxy_score": round(mean, 3), "min_proxy_score": round(min(scores), 3),
        "max_proxy_score": round(max(scores), 3), "items": rows,
        "is_human_mos": False, "human_level_claimed": False,
        "boundary": "代理分仅用于自动迭代相对比较，不是真人主观 MOS，不等价于真人级。",
    }


def auto_train(corpus_dir: Optional[str | Path] = None, out_dir: Optional[str | Path] = None, *,
               target_score: float = 4.0, max_rounds: int = 4, epochs_first: int = 30,
               epochs_step: int = 20, voice: Optional[str] = None, deploy_builtin: bool = False,
               eval_texts: Optional[list[str]] = None, verbose: bool = False) -> dict:
    """自动迭代训练：逐轮增加训练轮数，按代理分保留最佳权重，达标或连续无提升停止。

    eval_texts 默认从语料 manifest 中抽取最多 4 条不同文本，确保评测语言与训练语料一致。
    """
    corpus = Path(corpus_dir) if corpus_dir else Path("data/speech_corpus_demo")
    if not eval_texts:
        try:
            rows = sc.scan_corpus(corpus)
            seen: list[str] = []
            for r in rows:
                t = (r.get("text") or "").strip()
                if t and t not in seen and len(t) >= 4:
                    seen.append(t)
                if len(seen) >= 4:
                    break
            eval_texts = seen or list(EVAL_TEXTS)
        except Exception:
            eval_texts = list(EVAL_TEXTS)
    out = Path(out_dir) if out_dir else Path("data/speech_autotrain_best")
    out.mkdir(parents=True, exist_ok=True)
    rounds: list[dict] = []
    best_score = -1.0
    best_weights: Optional[Path] = None
    best_meta: dict = {}
    no_improve = 0
    round_root = out / "rounds"
    round_root.mkdir(parents=True, exist_ok=True)
    for r in range(max(1, int(max_rounds))):
        epochs = int(epochs_first) + r * int(epochs_step)
        rd = round_root / f"round_{r + 1:02d}"
        rd.mkdir(parents=True, exist_ok=True)
        try:
            meta = sc.train_mel_speech(corpus, rd, epochs=epochs, seed=20261220 + r, verbose=verbose)
        except Exception as exc:
            rounds.append({"round": r + 1, "epochs": epochs, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            break
        model = sc.AmikaSpeechMel(weights_path=rd / sc.WEIGHTS_FILE)
        ev = evaluate_model(model, texts=eval_texts, voice=voice)
        score = float(ev["mean_proxy_score"])
        improved = score > best_score + 1e-4
        rounds.append({
            "round": r + 1, "epochs": epochs, "ok": True, "score": score,
            "improved": improved, "weights": str(rd / sc.WEIGHTS_FILE),
            "loss_acoustic": meta.get("loss_acoustic"), "loss_vocoder": meta.get("loss_vocoder"),
            "used_demo_corpus": meta.get("used_demo_corpus"),
        })
        if verbose:
            print(f"[auto round {r + 1}] epochs={epochs} score={score} best={best_score}", flush=True)
        if improved:
            best_score = score
            best_weights = rd / sc.WEIGHTS_FILE
            best_meta = meta
            no_improve = 0
        else:
            no_improve += 1
        if best_score >= float(target_score):
            break
        if no_improve >= 2:
            break
    reached = bool(best_score >= float(target_score))
    final_weights = out / sc.WEIGHTS_FILE
    final_meta = out / sc.META_FILE
    if best_weights and best_weights.is_file():
        shutil.copy2(best_weights, final_weights)
        src_meta = best_weights.with_name(sc.META_FILE)
        if src_meta.is_file():
            shutil.copy2(src_meta, final_meta)
        if deploy_builtin:
            bp = sc.builtin_paths()
            shutil.copy2(best_weights, bp["weights"])
            if src_meta.is_file():
                shutil.copy2(src_meta, bp["meta"])
    used_demo = bool(best_meta.get("used_demo_corpus", True))
    report = {
        "ok": bool(best_weights is not None),
        "corpus": str(corpus), "out_dir": str(out), "weights": str(final_weights),
        "target_score": float(target_score), "best_score": round(best_score, 3) if best_score >= 0 else 0.0,
        "eval_texts": list(eval_texts),
        "reached_target": reached, "rounds": rounds,
        "used_demo_corpus": used_demo, "deployed_builtin": bool(deploy_builtin),
        "human_level_claimed": False,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "boundary": ("代理分达标也不等于真人级：需要真实多语言多说话人语料、更大模型与人工盲听 MOS 才能评估真人级。"
                     if not used_demo else
                     "当前语料为自研合成演示语料，无论代理分多少都不可能达到真人级；请提供真实录音语料后重跑。"),
    }
    (out / "autotrain_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Amika 自研语音评测 / 自动迭代训练（阶段5）")
    ap.add_argument("action", choices=["status", "eval", "auto"], nargs="?", default="status")
    ap.add_argument("--corpus", default=None)
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--target-score", type=float, default=4.0)
    ap.add_argument("--max-rounds", type=int, default=4)
    ap.add_argument("--epochs-first", type=int, default=30)
    ap.add_argument("--epochs-step", type=int, default=20)
    ap.add_argument("--voice", default=None)
    ap.add_argument("--deploy-builtin", action="store_true")
    args = ap.parse_args()
    if args.action == "eval":
        ev = evaluate_model(voice=args.voice)
        print(json.dumps(ev, ensure_ascii=False, indent=2))
    elif args.action == "auto":
        rep = auto_train(args.corpus, args.out_dir, target_score=args.target_score,
                         max_rounds=args.max_rounds, epochs_first=args.epochs_first,
                         epochs_step=args.epochs_step, voice=args.voice,
                         deploy_builtin=args.deploy_builtin, verbose=True)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        st = sc.mel_speech_status()
        ev = evaluate_model()
        print(json.dumps({"stage3": st, "eval": ev}, ensure_ascii=False, indent=2))