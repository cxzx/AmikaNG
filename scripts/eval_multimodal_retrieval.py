"""多模态图文检索评测（recall@k）：把"图像条件到底进没进模型"变成可测数字。

方法来源：《多模态大模型：从理论到实践》提到跨模态检索常用 recall@k / mAP 作为指标。
**只采用指标思想，不采用书中任何代码**：这里的图像编码、文本编码、对比损失、检索排序
全部用本仓库自研的纯 NumPy 实现（`amika_ng.selfmodel.multimodal_alignment`），
数据也是自己合成的（颜色 × 形状），不依赖任何外部框架或数据集。

用法：
  python scripts/eval_multimodal_retrieval.py --steps 600
  python scripts/eval_multimodal_retrieval.py --steps 0      # 只跑未训练基线（应接近随机）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.multimodal_alignment import ImageTextAligner, train_contrastive_aligner  # noqa: E402

SIZE = 8
COLORS = [(0.85, 0.10, 0.10), (0.10, 0.75, 0.20), (0.15, 0.25, 0.85), (0.95, 0.85, 0.15),
          (0.85, 0.20, 0.80), (0.15, 0.85, 0.85), (0.95, 0.55, 0.10), (0.55, 0.55, 0.60)]
SHAPES = 4  # 0 实心方块 / 1 方框 / 2 横条 / 3 斜线
PAD_ID = 0
VOCAB = 1 + len(COLORS) + SHAPES


def shape_mask(shape: int) -> np.ndarray:
    m = np.zeros((SIZE, SIZE), dtype=np.float64)
    if shape == 0:
        m[1:SIZE - 1, 1:SIZE - 1] = 1.0
    elif shape == 1:
        m[1, 1:SIZE - 1] = m[SIZE - 2, 1:SIZE - 1] = 1.0
        m[1:SIZE - 1, 1] = m[1:SIZE - 1, SIZE - 2] = 1.0
    elif shape == 2:
        m[SIZE // 2 - 1:SIZE // 2 + 1, 1:SIZE - 1] = 1.0
    else:
        for i in range(1, SIZE - 1):
            m[i, i] = 1.0
    return m


def make_dataset() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    imgs, texts, labels = [], [], []
    for c, color in enumerate(COLORS):
        for s in range(SHAPES):
            mask = shape_mask(s)[..., None]
            img = 0.10 + mask * (np.asarray(color, dtype=np.float64) - 0.10)
            seq = np.full((4,), PAD_ID, dtype=np.int64)
            seq[0], seq[1] = 1 + c, 1 + len(COLORS) + s
            imgs.append(img)
            texts.append(seq)
            labels.append(f"颜色{c}-形状{s}")
    return np.stack(imgs), np.stack(texts), np.asarray(labels)


def recall_at_k(sim: np.ndarray, ks=(1, 5)) -> dict:
    """sim: (n_img, n_text)，对角线是正样本。同时算图查文、文查图两个方向。"""
    n = sim.shape[0]
    out = {}
    order_text = np.argsort(-sim, axis=1)                  # 每张图找文本
    order_img = np.argsort(-sim, axis=0)                   # 每条文本找图像
    gold = np.arange(n)
    for k in ks:
        out[f"i2t_recall@{k}"] = round(float(np.mean([gold[i] in order_text[i, :k] for i in range(n)])), 4)
        out[f"t2i_recall@{k}"] = round(float(np.mean([gold[j] in order_img[:k, j] for j in range(n)])), 4)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--lr", type=float, default=0.05)
    ap.add_argument("--d-model", type=int, default=16)
    ap.add_argument("--embed-dim", type=int, default=8)
    ap.add_argument("--out", default="eval/reports/multimodal_retrieval.json")
    a = ap.parse_args()

    imgs, texts, labels = make_dataset()
    n = len(labels)
    mask = np.ones_like(texts, dtype=np.float64)

    model = ImageTextAligner(vocab_size=VOCAB, d_model=a.d_model, num_layers=1, num_heads=2,
                             ffn_dim=a.d_model * 2, max_seq=texts.shape[1], image_channels=3,
                             embed_dim=a.embed_dim, init_temperature=0.2,
                             rng=np.random.default_rng(7))

    def score(tag: str, dt: float) -> dict:
        sim = model.similarity(texts, image=imgs, text_mask=mask)
        rec = recall_at_k(sim)
        return {"tag": tag, "seconds": round(dt, 1), **rec}

    t0 = time.time()
    before = score("未训练", 0.0)
    trained = None
    if a.steps > 0:
        batches = [{"text_ids": texts, "image": imgs, "text_mask": mask}]
        hist = train_contrastive_aligner(model, batches, steps=a.steps, lr=a.lr,
                                        weight_decay=0.0, grad_clip=5.0)
        trained = score(f"训练 {a.steps} 步", time.time() - t0)
        trained["loss_first"] = round(float(hist["losses"][0]), 4)
        trained["loss_last"] = round(float(hist["losses"][-1]), 4)

    rand_base = {"i2t_recall@1": round(1 / n, 4), "t2i_recall@1": round(1 / n, 4),
                 "i2t_recall@5": round(5 / n, 4), "t2i_recall@5": round(5 / n, 4)}
    report = {"items": n, "vocab": VOCAB, "params": model.num_parameters(),
              "random_baseline": rand_base, "before": before, "trained": trained,
              "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    print(json.dumps(report, ensure_ascii=False, indent=2))

    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[mm-eval] 报告 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())