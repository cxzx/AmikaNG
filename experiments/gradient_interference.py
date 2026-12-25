# -*- coding: utf-8 -*-
"""T240 梯度干扰预警机制（最小可运行实现）。

目标：在不改模型架构、不改训练主循环、默认关闭的前提下，对多任务/多批次
梯度做干扰检测，输出余弦相似度、干扰分数与预警等级，供训练侧按阈值决策。

设计要点
- 纯 NumPy 可选、但默认只依赖标准库 + torch（若已安装）。不引入新依赖。
- 所有公开函数对输入做形状与 NaN/Inf 校验，异常输入抛 ValueError。
- 干扰分数 = 1 - cosine(g1, g2) ∈ [0, 2]；越接近 2 表示两梯度越相反（干扰越强）。
- 预警等级：ok / warn / alert，阈值可配置。
- 提供 ArtifactWriter，把结果落盘到 artifacts/gradient_interference/。
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:  # torch 为可选依赖，缺失时仍可对 list 梯度做计算
    import torch  # type: ignore
    _HAS_TORCH = True
except Exception:  # pragma: no cover - 环境无 torch 时走纯 Python 分支
    torch = None  # type: ignore
    _HAS_TORCH = False


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass
class InterferenceResult:
    """单次梯度对比较结果。"""

    cosine: float
    interference: float
    level: str
    norm_a: float
    norm_b: float
    step: Optional[int] = None
    tag: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cosine": self.cosine,
            "interference": self.interference,
            "level": self.level,
            "norm_a": self.norm_a,
            "norm_b": self.norm_b,
            "step": self.step,
            "tag": self.tag,
        }


@dataclass
class Thresholds:
    """预警阈值。默认保守：余弦 < 0 才 warn，余弦 <= -0.5 才 alert。"""

    warn_cosine: float = 0.0
    alert_cosine: float = -0.5

    def classify(self, cosine: float) -> str:
        if cosine <= self.alert_cosine:
            return "alert"
        if cosine <= self.warn_cosine:
            return "warn"
        return "ok"


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _flatten(x: Any) -> List[float]:
    """把 tensor / ndarray / list 展平为 float 列表，并校验有限性。"""
    if _HAS_TORCH and torch is not None and isinstance(x, torch.Tensor):
        flat = x.detach().reshape(-1).to("cpu").tolist()
    else:
        flat = _flatten_python(x)
    out: List[float] = []
    for v in flat:
        fv = float(v)
        if not math.isfinite(fv):
            raise ValueError("梯度包含 NaN 或 Inf，无法计算干扰分数")
        out.append(fv)
    return out


def _flatten_python(x: Any) -> List[float]:
    if isinstance(x, (int, float)):
        return [float(x)]
    if isinstance(x, (list, tuple)):
        acc: List[float] = []
        for item in x:
            acc.extend(_flatten_python(item))
        return acc
    # 支持 numpy 数组但不强制依赖
    if hasattr(x, "tolist"):
        return _flatten_python(x.tolist())
    raise TypeError(f"不支持的梯度类型: {type(x)!r}")


def _validate_pair(g1: Any, g2: Any) -> Tuple[List[float], List[float]]:
    a = _flatten(g1)
    b = _flatten(g2)
    if len(a) != len(b):
        raise ValueError(f"梯度长度不一致: {len(a)} vs {len(b)}")
    if len(a) == 0:
        raise ValueError("梯度为空，无法计算余弦相似度")
    return a, b


def _norm(v: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


# ---------------------------------------------------------------------------
# 核心计算
# ---------------------------------------------------------------------------
def gradient_cosine(g1: Any, g2: Any) -> float:
    """计算两个梯度向量的余弦相似度，范围 [-1, 1]。"""
    a, b = _validate_pair(g1, g2)
    na, nb = _norm(a), _norm(b)
    if na == 0.0 or nb == 0.0:
        # 任一梯度为零向量时，余弦无定义；按正交处理，返回 0.0
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    cos = dot / (na * nb)
    # 数值误差兜底
    return max(-1.0, min(1.0, cos))


def interference_score(g1: Any, g2: Any) -> float:
    """干扰分数 = 1 - cosine，范围 [0, 2]。"""
    return 1.0 - gradient_cosine(g1, g2)


def detect_interference(
    g1: Any,
    g2: Any,
    *,
    thresholds: Optional[Thresholds] = None,
    step: Optional[int] = None,
    tag: str = "",
) -> InterferenceResult:
    """对一对梯度做干扰检测，返回结构化结果。"""
    th = thresholds or Thresholds()
    a, b = _validate_pair(g1, g2)
    cos = gradient_cosine(a, b)
    return InterferenceResult(
        cosine=cos,
        interference=1.0 - cos,
        level=th.classify(cos),
        norm_a=_norm(a),
        norm_b=_norm(b),
        step=step,
        tag=tag,
    )


def detect_many(
    pairs: Iterable[Tuple[Any, Any]],
    *,
    thresholds: Optional[Thresholds] = None,
    tag: str = "",
) -> List[InterferenceResult]:
    """批量检测多对梯度，按输入顺序返回。"""
    th = thresholds or Thresholds()
    results: List[InterferenceResult] = []
    for idx, (g1, g2) in enumerate(pairs):
        results.append(detect_interference(g1, g2, thresholds=th, step=idx, tag=tag))
    return results


def summarize(results: Sequence[InterferenceResult]) -> Dict[str, Any]:
    """汇总一批检测结果，便于日志与看板。"""
    if not results:
        return {"count": 0, "ok": 0, "warn": 0, "alert": 0, "min_cosine": None, "mean_cosine": None}
    cosines = [r.cosine for r in results]
    return {
        "count": len(results),
        "ok": sum(1 for r in results if r.level == "ok"),
        "warn": sum(1 for r in results if r.level == "warn"),
        "alert": sum(1 for r in results if r.level == "alert"),
        "min_cosine": min(cosines),
        "mean_cosine": sum(cosines) / len(cosines),
    }


# ---------------------------------------------------------------------------
# 产物落盘
# ---------------------------------------------------------------------------
@dataclass
class ArtifactWriter:
    """把干扰检测结果写入 artifacts 目录，文件名带时间戳，避免覆盖。"""

    root: str = "artifacts/gradient_interference"
    records: List[Dict[str, Any]] = field(default_factory=list)

    def add(self, result: InterferenceResult) -> None:
        self.records.append(result.to_dict())

    def flush(self, name: str = "run") -> str:
        os.makedirs(self.root, exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        path = os.path.join(self.root, f"{name}_{ts}.json")
        payload = {
            "generated_at": ts,
            "summary": summarize(
                [InterferenceResult(**r) for r in self.records]
            ) if self.records else summarize([]),
            "records": self.records,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        return path


__all__ = [
    "InterferenceResult",
    "Thresholds",
    "ArtifactWriter",
    "gradient_cosine",
    "interference_score",
    "detect_interference",
    "detect_many",
    "summarize",
]
