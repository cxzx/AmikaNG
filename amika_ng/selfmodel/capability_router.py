"""能力路由器（clean-room 自研，纯 NumPy）：把 165 项能力注册表加入模型训练。

核心思想：能力注册表只是工具清单；本模块把每个能力的名称/分类/说明转成
用户意图→能力的训练样本，训练一个字符 n-gram 哈希特征的浅层神经网络分类器，
使模型能根据自然语言请求选择能力，并输出 capability/module/category/risk。
不复制第三方代码；不执行工具，仅做路由预测。
"""
from __future__ import annotations

import ast
import json
import re
import zlib
from pathlib import Path
from typing import Any, Iterable, Optional

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CAPABILITIES_PATH = ROOT / "amika_ng" / "selfmodel" / "capabilities.py"
DEFAULT_FEATURE_DIM = 2048

TRAIN_TEMPLATES = (
    "请{desc}",
    "帮我{desc}",
    "我需要{desc}",
    "执行任务：{desc}",
    "调用合适能力来{desc}",
    "现在请{desc}",
)
EVAL_TEMPLATES = (
    "能不能{desc}？",
    "如果要{desc}，应该用哪个能力？",
    "我想{desc}，请选择对应工具。",
    "用户需求：{desc}",
)

_WORD_RE = re.compile(r"[a-z0-9_.+#-]+")


def load_capabilities(path: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """用 AST 读取 capabilities.py 里的能力字典，不执行模块（避免导入副作用）。"""
    p = Path(path) if path else DEFAULT_CAPABILITIES_PATH
    tree = ast.parse(p.read_text(encoding="utf-8"))
    out: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        d: dict[str, Any] = {}
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant):
                d[k.value] = v.value
        if "name" in d and "category" in d:
            out.append(d)
    seen, uniq = set(), []
    for d in sorted(out, key=lambda x: str(x.get("name"))):
        if d["name"] not in seen:
            seen.add(d["name"])
            uniq.append(d)
    return uniq


def examples_for(capabilities: Iterable[dict[str, Any]], templates: Iterable[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for cap in capabilities:
        desc = str(cap.get("desc") or cap.get("name") or "").strip()
        for t in templates:
            rows.append({
                "prompt": t.format(desc=desc),
                "capability": cap["name"],
                "category": cap.get("category", ""),
                "module": cap.get("module", ""),
                "risk": cap.get("risk", "low"),
                "desc": desc,
            })
    return rows


def _tokens(text: str) -> list[str]:
    s = str(text or "").lower().strip()
    out = ["w:" + w for w in _WORD_RE.findall(s)]
    # 中文连续片段切 1~3 字 n-gram，兼顾短查询和长描述。
    for seg in re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]+", s):
        for n in (1, 2, 3):
            for i in range(0, max(0, len(seg) - n + 1)):
                out.append(f"c{n}:" + seg[i:i + n])
    return out


def featurize(text: str, dim: int = DEFAULT_FEATURE_DIM) -> np.ndarray:
    """有符号哈希特征 + L2 归一化（确定性 crc32，跨进程稳定）。"""
    vec = np.zeros(int(dim), dtype=np.float32)
    for tok in _tokens(text):
        h = zlib.crc32(tok.encode("utf-8"))
        idx = h % dim
        sign = 1.0 if ((h >> 16) & 1) == 0 else -1.0
        vec[idx] += sign
        if tok.startswith("c2:") or tok.startswith("c3:"):
            vec[idx] += 0.5 * sign
    norm = float(np.linalg.norm(vec))
    if norm > 0:
        vec /= norm
    return vec


class CapabilityRouter:
    """一层隐藏层的 softmax 能力分类器（纯 NumPy，可保存/加载）。"""

    def __init__(self, labels: list[str], dim: int = DEFAULT_FEATURE_DIM, hidden: int = 128,
                 seed: int = 42):
        self.labels = list(labels)
        self.dim = int(dim)
        self.hidden = int(hidden)
        rng = np.random.default_rng(int(seed))
        self.W1 = (rng.standard_normal((self.dim, self.hidden)) * np.sqrt(2.0 / self.dim)).astype(np.float32)
        self.b1 = np.zeros(self.hidden, dtype=np.float32)
        self.W2 = (rng.standard_normal((self.hidden, len(self.labels))) * np.sqrt(1.0 / self.hidden)).astype(np.float32)
        self.b2 = np.zeros(len(self.labels), dtype=np.float32)

    def forward(self, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        h_pre = X @ self.W1 + self.b1
        h = np.maximum(h_pre, 0.0)
        logits = h @ self.W2 + self.b2
        logits = logits - logits.max(axis=1, keepdims=True)
        exp = np.exp(logits)
        probs = exp / exp.sum(axis=1, keepdims=True)
        return probs, h

    def predict_proba(self, texts: Iterable[str]) -> np.ndarray:
        X = np.stack([featurize(t, self.dim) for t in texts])
        return self.forward(X)[0]

    def predict_topk(self, text: str, k: int = 3) -> list[dict[str, Any]]:
        p = self.predict_proba([text])[0]
        idx = np.argsort(-p)[:max(1, int(k))]
        return [{"capability": self.labels[int(i)], "score": round(float(p[int(i)]), 4)} for i in idx]

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        np.savez(p, W1=self.W1, b1=self.b1, W2=self.W2, b2=self.b2,
                 labels=np.asarray(self.labels, dtype=object), dim=self.dim, hidden=self.hidden)

    @classmethod
    def load(cls, path: str | Path) -> "CapabilityRouter":
        z = np.load(path, allow_pickle=True)
        obj = cls([str(x) for x in z["labels"].tolist()], int(z["dim"]), int(z["hidden"]))
        obj.W1, obj.b1, obj.W2, obj.b2 = z["W1"], z["b1"], z["W2"], z["b2"]
        return obj


def train_router(examples: Iterable[dict[str, Any]], *, dim: int = DEFAULT_FEATURE_DIM,
                 hidden: int = 128, epochs: int = 220, lr: float = 2e-3,
                 l2: float = 1e-4, seed: int = 42, verbose: bool = False) -> tuple[CapabilityRouter, dict[str, Any]]:
    rows = list(examples)
    if not rows:
        raise ValueError("训练样本为空")
    caps = sorted({r["capability"] for r in rows})
    label_to_idx = {c: i for i, c in enumerate(caps)}
    X = np.stack([featurize(r["prompt"], dim) for r in rows])
    y = np.asarray([label_to_idx[r["capability"]] for r in rows], dtype=np.int64)
    router = CapabilityRouter(caps, dim=dim, hidden=hidden, seed=seed)
    mW1 = np.zeros_like(router.W1); vW1 = np.zeros_like(router.W1)
    mb1 = np.zeros_like(router.b1); vb1 = np.zeros_like(router.b1)
    mW2 = np.zeros_like(router.W2); vW2 = np.zeros_like(router.W2)
    mb2 = np.zeros_like(router.b2); vb2 = np.zeros_like(router.b2)
    beta1, beta2, eps = 0.9, 0.999, 1e-8
    n = len(rows)
    history = []
    for epoch in range(1, int(epochs) + 1):
        probs, h = router.forward(X)
        loss = float(-np.log(np.clip(probs[np.arange(n), y], 1e-9, 1.0)).mean())
        # softmax 梯度
        # probs 下一行会被原地改写成梯度，这里先留一份用于统计 train_acc
        train_acc = float((probs.argmax(axis=1) == y).mean())
        dlogits = probs.copy()
        dlogits[np.arange(n), y] -= 1.0
        dlogits /= n
        dW2 = h.T @ dlogits + l2 * router.W2
        db2 = dlogits.sum(axis=0)
        dh = dlogits @ router.W2.T
        dh[h <= 0] = 0.0
        dW1 = X.T @ dh + l2 * router.W1
        db1 = dh.sum(axis=0)
        t = epoch
        for param, grad, m, v, name in (
            (router.W1, dW1, mW1, vW1, "mW1"),
            (router.b1, db1, mb1, vb1, "mb1"),
            (router.W2, dW2, mW2, vW2, "mW2"),
            (router.b2, db2, mb2, vb2, "mb2"),
        ):
            m = beta1 * m + (1 - beta1) * grad
            v = beta2 * v + (1 - beta2) * (grad * grad)
            mhat = m / (1 - beta1 ** t)
            vhat = v / (1 - beta2 ** t)
            param -= lr * mhat / (np.sqrt(vhat) + eps)
            if name == "mW1": mW1, vW1 = m, v
            elif name == "mb1": mb1, vb1 = m, v
            elif name == "mW2": mW2, vW2 = m, v
            else: mb2, vb2 = m, v
        if epoch % 40 == 0 or epoch == 1 or epoch == epochs:
            acc = train_acc
            history.append({"epoch": epoch, "loss": round(loss, 4), "train_acc": round(acc, 4)})
            if verbose:
                print(f"[router] epoch={epoch} loss={loss:.4f} train_acc={acc:.4f}", flush=True)
    return router, {"epochs": int(epochs), "loss": history[-1]["loss"],
                    "train_acc": history[-1]["train_acc"], "history": history}


def evaluate_router(router: CapabilityRouter, examples: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(examples)
    if not rows:
        return {"ok": True, "n": 0, "top1": 0.0, "top3": 0.0}
    X = np.stack([featurize(r["prompt"], router.dim) for r in rows])
    probs = router.forward(X)[0]
    y = np.asarray([router.labels.index(r["capability"]) if r["capability"] in router.labels else -1
                    for r in rows], dtype=np.int64)
    top1 = probs.argmax(axis=1)
    top3 = np.argsort(-probs, axis=1)[:, :3]
    cat_hit = {}
    details = []
    for i, r in enumerate(rows):
        ok1 = bool(y[i] >= 0 and top1[i] == y[i])
        ok3 = bool(y[i] >= 0 and y[i] in top3[i])
        c = str(r.get("category") or "unknown")
        cat_hit.setdefault(c, [0, 0])
        cat_hit[c][1] += 1
        cat_hit[c][0] += int(ok1)
        details.append({"prompt": r["prompt"], "gold": r["capability"],
                        "pred": router.labels[int(top1[i])], "top1": ok1,
                        "top3": ok3, "score": round(float(probs[i, top1[i]]), 4)})
    return {
        "ok": True,
        "n": len(rows),
        "top1": round(float(np.mean([d["top1"] for d in details])), 4),
        "top3": round(float(np.mean([d["top3"] for d in details])), 4),
        "by_category": {c: {"n": v[1], "top1": round(v[0] / v[1], 4)} for c, v in sorted(cat_hit.items())},
        "details": details,
    }


__all__ = ["TRAIN_TEMPLATES", "EVAL_TEMPLATES", "load_capabilities", "examples_for",
           "featurize", "CapabilityRouter", "train_router", "evaluate_router"]


