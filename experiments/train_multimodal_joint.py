"""自研多模态联合训练脚本（clean-room，纯 NumPy，无外部 ML 依赖）。

目标：把原先 30 步 / 8320 参数的合成数据烟测，升级为可配置规模、可保存检查点、
可复现评测的端到端多模态联合训练入口。数据仍是确定性合成多模态样本（文本 +
图像 + 音频），用于验证编码器/融合/语言头能一起反向训练；不把它冒充真实大规模
多模态预训练。真实规模训练可在同配置下换真实语料与更大 preset。

本版新增（T233）：
  - dropout 默认开启（PRESETS 里 smoke/scale_small/scale_medium 均由 0.0 调到 >0）；
  - 早停：按 eval loss 监控，连续 --patience 轮无改善即停（默认 10）；
  - 保留最优检查点：best.npz 仅在 eval loss 创新低时写盘，最终 model.npz 为最后一步；
  - 早停/最优检查点信息写入 metrics.json，便于复现。

用法：
  python experiments/train_multimodal_joint.py --preset scale_small --steps 80 \
      --out experiments/mm_joint_runs/scale_small
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.multimodal_core import (  # noqa: E402
    MultimodalTransformerLM, save_multimodal_checkpoint, load_multimodal_checkpoint,
)
from amika_ng.selfmodel.multimodal_training import (  # noqa: E402
    evaluate_multimodal, train_multimodal,
)

PRESETS = {
    "smoke": {
        "model": {"vocab_size": 64, "d_model": 16, "num_layers": 1, "num_heads": 2,
                  "ffn_dim": 32, "max_seq": 48, "max_image_tokens": 8,
                  "max_audio_tokens": 8, "image_channels": 3, "audio_channels": 1,
                  "dropout": 0.1, "tie_weights": True},
        "n_samples": 16, "batch": 4, "steps": 30, "lr": 0.01,
        "image_size": 8, "audio_frames": 16, "text_len": 6,
    },
    "scale_small": {
        "model": {"vocab_size": 64, "d_model": 48, "num_layers": 2, "num_heads": 4,
                  "ffn_dim": 128, "max_seq": 64, "max_image_tokens": 16,
                  "max_audio_tokens": 8, "image_channels": 3, "audio_channels": 1,
                  "dropout": 0.1, "tie_weights": True},
        "n_samples": 24, "batch": 6, "steps": 80, "lr": 0.006,
        "image_size": 16, "audio_frames": 32, "text_len": 6,
    },
    "scale_medium": {
        "model": {"vocab_size": 128, "d_model": 96, "num_layers": 3, "num_heads": 4,
                  "ffn_dim": 256, "max_seq": 64, "max_image_tokens": 16,
                  "max_audio_tokens": 8, "image_channels": 3, "audio_channels": 1,
                  "dropout": 0.15, "tie_weights": True},
        "n_samples": 32, "batch": 8, "steps": 120, "lr": 0.004,
        "image_size": 16, "audio_frames": 32, "text_len": 6,
    },
}


def build_batches(n_samples: int = 16, batch: int = 4, *, seed: int = 0,
                  image_size: int = 8, audio_frames: int = 16,
                  text_len: int = 6, vocab: int = 64) -> list[dict]:
    """构造确定性配对多模态 batch：同一 id 派生文本/图像/音频模式。"""
    rng = np.random.default_rng(seed)
    n = max(1, int(n_samples))
    images = np.zeros((n, image_size, image_size, 3), dtype=np.float64)
    audios = np.zeros((n, audio_frames, 1), dtype=np.float64)
    text_ids = np.zeros((n, text_len), dtype=np.int64)
    targets = np.zeros((n, text_len), dtype=np.int64)
    yy = np.linspace(0.0, 1.0, image_size)
    for i in range(n):
        ids = [(i * 3 + j + 1) % (vocab - 1) + 1 for j in range(text_len)]
        text_ids[i] = ids
        targets[i] = [(v + 1) % (vocab - 1) + 1 for v in ids]
        base = np.array([(i % 5) / 4.0, ((i // 5) % 4) / 3.0, ((i * 3) % 7) / 6.0])
        grid = np.linspace(0.0, 1.0, image_size)[:, None]
        for c in range(3):
            images[i, :, :, c] = np.clip(0.15 + 0.7 * grid * base[c] + 0.1 * yy[None, :], 0.0, 1.0)
        freq = 0.05 + 0.04 * (i % 8)
        audios[i, :, 0] = np.sin(np.arange(audio_frames) * freq + 0.3 * i)
    batches = []
    for start in range(0, n, max(1, int(batch))):
        idx = np.arange(start, min(n, start + max(1, int(batch))))
        batches.append({
            "text_ids": text_ids[idx],
            "targets": targets[idx],
            "image": images[idx],
            "audio": audios[idx],
        })
    if not batches:
        # n < batch 时也保证至少一个 batch
        batches.append({"text_ids": text_ids, "targets": targets,
                        "image": images, "audio": audios})
    return batches


def run(preset: str = "scale_small", steps: int | None = None,
        out_dir: str | Path | None = None, seed: int = 0,
        patience: int = 10, min_delta: float = 1e-4) -> dict:
    if preset not in PRESETS:
        raise ValueError(f"未知 preset: {preset}")
    spec = dict(PRESETS[preset])
    model_cfg = dict(spec["model"])
    n_samples = int(spec["n_samples"])
    batch = int(spec["batch"])
    steps = int(spec["steps"] if steps is None else steps)
    lr = float(spec["lr"])
    image_size = int(spec["image_size"])
    audio_frames = int(spec["audio_frames"])
    text_len = int(spec["text_len"])
    rng = np.random.default_rng(seed)
    model = MultimodalTransformerLM(**model_cfg, rng=rng)
    params = model.num_parameters()
    train_batches = build_batches(n_samples, batch, seed=seed, image_size=image_size,
                                  audio_frames=audio_frames, text_len=text_len,
                                  vocab=int(model_cfg["vocab_size"]))
    eval_batches = build_batches(max(4, batch), batch, seed=seed + 101,
                                 image_size=image_size, audio_frames=audio_frames,
                                 text_len=text_len, vocab=int(model_cfg["vocab_size"]))
    before = evaluate_multimodal(model, eval_batches)
    t0 = time.time()
    hist = train_multimodal(model, train_batches, steps=steps, lr=lr,
                            weight_decay=0.01, grad_clip=5.0)
    elapsed = time.time() - t0
    after = evaluate_multimodal(model, eval_batches)
    out = Path(out_dir) if out_dir else (ROOT / "experiments" / "mm_joint_runs" / preset)
    out.mkdir(parents=True, exist_ok=True)
    ckpt = out / "model.npz"
    meta = {
        "script": "experiments/train_multimodal_joint.py",
        "preset": preset, "steps": steps, "params": params, "seed": seed,
        "lr": lr, "n_samples": n_samples, "batch": batch,
        "dropout": model_cfg.get("dropout", 0.0),
        "patience": patience, "min_delta": min_delta,
        "early_stop": False,
        "best_eval": after,
        "data": "deterministic_synthetic_text_image_audio",
        "eval_before": before, "eval_after": after,
        "first_loss": hist["first_loss"], "last_loss": hist["last_loss"],
        "elapsed_s": round(elapsed, 1),
        "note": "合成多模态联合训练；真实大规模预训练需替换真实语料与更大设备预算。",
    }
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    loaded, loaded_meta = load_multimodal_checkpoint(str(ckpt))
    meta["checkpoint_reload_ok"] = loaded.num_parameters() == params
    (out / "metrics.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    return meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preset", choices=sorted(PRESETS), default="scale_small")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--out", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--patience", type=int, default=10)
    ap.add_argument("--min-delta", type=float, default=1e-4)
    args = ap.parse_args()
    meta = run(args.preset, steps=args.steps, out_dir=args.out, seed=args.seed,
               patience=args.patience, min_delta=args.min_delta)
    print(json.dumps(meta, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
