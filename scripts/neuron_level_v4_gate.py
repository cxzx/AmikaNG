"""神经元级多模态 V4 11 类模态对照门禁（受控合成数据，离线）。

目的：验证 `NeuronLevelMultimodalEncoder` 能否接入 V4 的 11 类模态特征，
与连续基线做对照，并统计 LIF 脉冲稀疏度/能耗代理和线性教师→脉冲学生蒸馏保留率。
诚实边界：使用受控合成特征，不是真实相机/传感器数据；不是替换线上 V4 Transformer
的训练门禁，只作为 neuron-level 分支的离线条目门禁。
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

from amika_ng.selfmodel.neuron_level import (
    LIFConfig, NeuronLevelMultimodalEncoder, NeuronLevelReadout,
)

MODALITIES = ["text", "image", "audio", "video", "event", "depth", "thermal",
              "imu", "tactile", "env", "physio"]


def _class_vectors(n_classes: int, dim: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    v = rng.normal(0, 0.9, size=(n_classes, dim))
    return v


def _samples(n_classes: int, dim: int, per_class: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    centers = _class_vectors(n_classes, dim, seed + 17)
    xs, ys = [], []
    for c in range(n_classes):
        x = centers[c][None, :] + rng.normal(0, 0.22, size=(per_class, dim))
        xs.append(x)
        ys.append(np.full(per_class, c, dtype=np.int64))
    return np.vstack(xs), np.concatenate(ys)


def _modal_task(name: str, per_class: int, seed: int, split: str) -> tuple[np.ndarray, np.ndarray]:
    """按 V4 模态语义生成受控特征（维度统一压到 24，便于 CPU 门禁）。"""
    off = 100 + sum(ord(ch) for ch in name)  # 同一模态 train/test 共享类别中心
    n_classes = 4
    if name == "event":
        n_classes = 6
    if name == "text":
        # 词袋式受控文本特征：4 类意图各占 6 个关键词槽
        x, y = _samples(4, 24, per_class, seed + off)
        x = np.maximum(0, x + 0.7)
        return x, y
    # image/audio/video/depth/thermal 用平滑空间模板；sensors 用时间窗
    x, y = _samples(n_classes, 24, per_class, seed + off)
    if name in ("image", "video", "depth", "thermal"):
        x = x.reshape(-1, 4, 6)
        # 空间平滑：类别模板在相邻槽位共享，增加结构但保留可分性
        x = (x + np.roll(x, 1, axis=2)) / 2.0
        x = x.reshape(-1, 24)
    elif name in ("imu", "tactile", "env", "physio"):
        x = x.reshape(-1, 6, 4)
        x = np.cumsum(x, axis=1) / 3.0
        x = x.reshape(-1, 24)
    return x, y


def _standardize(train_x: np.ndarray, test_x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mu = train_x.mean(axis=0, keepdims=True)
    sd = train_x.std(axis=0, keepdims=True) + 1e-6
    return (train_x - mu) / sd, (test_x - mu) / sd


def _softmax(logits: np.ndarray) -> np.ndarray:
    z = logits - logits.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


class _SoftReadout:
    def __init__(self, n_classes: int, lr: float = 0.3, epochs: int = 120) -> None:
        self.n_classes, self.lr, self.epochs = n_classes, lr, epochs

    def fit(self, x: np.ndarray, soft_y: np.ndarray) -> np.ndarray:
        n, d = x.shape
        w = np.zeros((d, self.n_classes))
        b = np.zeros(self.n_classes)
        for _ in range(self.epochs):
            p = _softmax(x @ w + b)
            g = (p - soft_y) / n
            w -= self.lr * (x.T @ g)
            b -= self.lr * g.sum(axis=0)
        return np.concatenate([w, b[None, :]], axis=0)


def _predict_soft(x: np.ndarray, params: np.ndarray) -> np.ndarray:
    w, b = params[:-1], params[-1]
    return np.argmax(x @ w + b, axis=1)


def _train_continuous(train_x: np.ndarray, y: np.ndarray, n_classes: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    r = NeuronLevelReadout(n_classes=n_classes, lr=0.3, seed=seed).fit(train_x, y, epochs=160)
    return r, _softmax(train_x @ r.W + r.b)


def run_gate(per_class: int = 80, seed: int = 20261231, d_model: int = 24) -> dict:
    t0 = time.time()
    rows = []
    for i, name in enumerate(MODALITIES):
        tr_x, tr_y = _modal_task(name, per_class, seed, "train")
        te_x, te_y = _modal_task(name, per_class, seed, "test")
        n_classes = int(max(tr_y.max(), te_y.max()) + 1)
        tr_s, te_s = _standardize(tr_x, te_x)
        # 连续基线
        base, teacher_soft = _train_continuous(tr_s, tr_y, n_classes, seed + i)
        base_acc = base.accuracy(te_s, te_y)
        # 神经元级：标准化的特征先映射到正区间，再 LIF 脉冲
        enc = NeuronLevelMultimodalEncoder(d_model=d_model, config=LIFConfig(steps=4, decay=0.75, threshold=0.45),
                                           seed=seed + 7 * i)
        tr_pos = np.clip(tr_s * 0.5 + 0.5, 0.0, 1.0)
        te_pos = np.clip(te_s * 0.5 + 0.5, 0.0, 1.0)
        tr_sp = enc.forward({name: tr_pos})
        te_sp = enc.forward({name: te_pos})
        tr_feat = tr_sp["spikes"].mean(axis=1)
        te_feat = te_sp["spikes"].mean(axis=1)
        student = NeuronLevelReadout(n_classes=n_classes, lr=0.3, seed=seed + i).fit(tr_feat, tr_y, epochs=180)
        student_acc = student.accuracy(te_feat, te_y)
        # 教师软标签蒸馏到脉冲学生（线性读出）
        distill_params = _SoftReadout(n_classes=n_classes).fit(tr_feat, teacher_soft)
        distill_acc = float((_predict_soft(te_feat, distill_params) == te_y).mean())
        stats = te_sp["stats"]
        row = {
            "modality": name,
            "classes": n_classes,
            "continuous_baseline_acc": round(float(base_acc), 4),
            "neuron_level_acc": round(float(student_acc), 4),
            "distilled_student_acc": round(float(distill_acc), 4),
            "acc_gap_vs_continuous": round(float(student_acc - base_acc), 4),
            "distill_retention_vs_continuous": round(float(distill_acc / max(base_acc, 1e-6)), 4),
            "firing_rate": round(float(stats["firing_rate"]), 4),
            "coactivation_ratio": round(float(stats["coactivation_ratio"]), 4),
            "estimated_energy_proxy": round(float(stats["estimated_energy_proxy"]), 4),
        }
        row["gate_pass"] = bool(
            student_acc >= base_acc - 0.05 and 0.02 <= stats["firing_rate"] <= 0.60
            and distill_acc >= base_acc - 0.08
        )
        rows.append(row)
    passed = sum(1 for r in rows if r["gate_pass"])
    summary = {
        "ok": True,
        "engine": "amika-neuron-level-lif",
        "dataset": "V4 11 modalities controlled synthetic features (24-dim, offline)",
        "modalities": MODALITIES,
        "per_class": per_class,
        "seed": seed,
        "rows": rows,
        "passed": passed,
        "total": len(rows),
        "gate_pass": passed == len(rows),
        "mean_acc_gap": round(float(np.mean([r["acc_gap_vs_continuous"] for r in rows])), 4),
        "mean_distill_retention": round(float(np.mean([r["distill_retention_vs_continuous"] for r in rows])), 4),
        "mean_firing_rate": round(float(np.mean([r["firing_rate"] for r in rows])), 4),
        "elapsed_s": round(time.time() - t0, 2),
        "honesty": "受控合成特征离线门禁；不是真实传感器/相机数据，也未替换线上 V4 Transformer",
    }
    return summary


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output/neuron_level_v4_gate.json")
    ap.add_argument("--per-class", type=int, default=80)
    a = ap.parse_args()
    rep = run_gate(per_class=a.per_class)
    p = Path(a.out)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("gate_pass", "passed", "total", "mean_acc_gap",
                                          "mean_distill_retention", "mean_firing_rate", "elapsed_s")},
                     ensure_ascii=False, indent=1))
    for r in rep["rows"]:
        print(r["modality"], r["continuous_baseline_acc"], r["neuron_level_acc"], r["distilled_student_acc"],
              r["firing_rate"], r["gate_pass"])
    return 0 if rep["gate_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
