"""开放集能力路由（clean-room 自研，纯 Python/NumPy，无第三方模型）。

为什么需要它
------------
`capability_router.CapabilityRouter` 是**闭集分类器**：输出空间被冻结成训练时见过的
标签集合。留能力法（L3）把 33 项能力整项抽走之后，模型在数学上就不可能输出这些标签，
L3 = 0% 是结构决定的结果，不是训练不够。

真实产品里每天都在发生"用户新增一项能力"：装个插件、接个新接口、加一条工作流。
正确做法不是重训分类器，而是把**能力注册表本身**当成可检索的知识源：
用能力描述建索引，请求来了做语义近邻检索；超过阈值就用检索结果路由，
低于阈值就拒识并要求用户确认（而不是硬猜）。

本模块提供：
  - OpenSetRouter：IDF 加权的字符/词 n-gram 余弦检索（只依赖能力描述，不需要训练）
  - HybridRouter：闭集分类器置信度高时用它，否则退回开放集检索（两者可并存）
不复制任何第三方实现。
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable, Optional

from .capability_router import _tokens, load_capabilities

# 请求模板里的通用词，检索前先剔掉，避免所有能力被同一批高频词拉平
_TEMPLATE_NOISE = (
    "能不能", "如果要", "应该用哪个能力", "请选择对应工具", "用户需求",
    "执行任务", "调用合适能力来", "现在请", "我需要", "帮我", "请", "我想",
    "合适能力", "对应工具", "哪个能力", "可以", "一下",
)


def _clean(text: str) -> str:
    s = str(text or "").lower()
    for w in _TEMPLATE_NOISE:
        s = s.replace(w, " ")
    return s


def _toks(text: str) -> list[str]:
    return [t for t in _tokens(_clean(text)) if len(t) > 2]


class OpenSetRouter:
    """基于能力描述的可扩展路由器：新增能力只要写进注册表即可路由，无需训练。"""

    def __init__(self, capabilities: Optional[Iterable[dict[str, Any]]] = None,
                 name_boost: float = 0.18):
        self.caps = [dict(c) for c in (capabilities if capabilities is not None else load_capabilities())]
        self.name_boost = float(name_boost)
        self.idf: dict[str, float] = {}
        self.docs: list[dict[str, float]] = []
        self.norms: list[float] = []
        self._build()

    # ---------- 索引 ----------
    def _build(self) -> None:
        tokenized = []
        df: dict[str, int] = {}
        for cap in self.caps:
            tk = _toks(self._doc_text(cap))
            tokenized.append(tk)
            for t in set(tk):
                df[t] = df.get(t, 0) + 1
        n = max(1, len(self.caps))
        self.idf = {t: math.log((1.0 + n) / (1.0 + c)) + 1.0 for t, c in df.items()}
        self.docs, self.norms = [], []
        for tk in tokenized:
            vec: dict[str, float] = {}
            for t in tk:
                vec[t] = vec.get(t, 0.0) + self.idf.get(t, 1.0)
            self.docs.append(vec)
            self.norms.append(math.sqrt(sum(v * v for v in vec.values())) or 1.0)

    @staticmethod
    def _doc_text(cap: dict[str, Any]) -> str:
        parts = [str(cap.get("name") or ""), str(cap.get("desc") or ""),
                 str(cap.get("category") or ""), str(cap.get("module") or "")]
        return " ".join(p for p in parts if p)

    # ---------- 检索 ----------
    def _query_vec(self, text: str) -> tuple[dict[str, float], float]:
        vec: dict[str, float] = {}
        for t in _toks(text):
            vec[t] = vec.get(t, 0.0) + self.idf.get(t, 1.0)
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return vec, norm

    def route(self, text: str, k: int = 3, threshold: float = 0.0) -> dict[str, Any]:
        qv, qn = self._query_vec(text)
        qtext = _clean(text)
        scored = []
        for i, cap in enumerate(self.caps):
            dv = self.docs[i]
            if len(dv) > len(qv):
                shared = sum(w * qv.get(t, 0.0) for t, w in dv.items() if t in qv)
            else:
                shared = sum(w * dv.get(t, 0.0) for t, w in qv.items() if t in dv)
            cos = shared / (qn * self.norms[i])
            name = str(cap.get("name") or "")
            bonus = self.name_boost if (name and name in qtext) else 0.0
            scored.append((cos + bonus, cos, cap))
        scored.sort(key=lambda x: -x[0])
        top = [{"capability": c.get("name"), "category": c.get("category"),
                "score": round(float(s), 4), "cosine": round(float(cs), 4)}
               for s, cs, c in scored[:max(1, int(k))]]
        best = top[0] if top else {"capability": "", "score": 0.0}
        return {"capability": best["capability"], "score": best["score"],
                "abstain": bool(best["score"] < float(threshold)), "top": top}


class HybridRouter:
    """闭集分类器 + 开放集检索：分类器有把握就用它，没把握（或明显不符）就检索。"""

    def __init__(self, closed_router, open_router: OpenSetRouter, *, closed_conf: float = 0.55,
                 open_floor: float = 0.12):
        self.closed = closed_router
        self.open = open_router
        self.closed_conf = float(closed_conf)
        self.open_floor = float(open_floor)

    def route(self, text: str) -> dict[str, Any]:
        probs = self.closed.predict_proba([text])[0]
        idx = int(probs.argmax())
        conf = float(probs[idx])
        label = self.closed.labels[idx]
        open_res = self.open.route(text)
        if conf >= self.closed_conf and open_res["score"] < 1.0:
            # 分类器熟这条路，且检索也没有给出更强的匹配
            return {"capability": label, "score": round(conf, 4), "source": "closed",
                    "open_top": open_res["top"][0]}
        if open_res["score"] >= self.open_floor:
            return {"capability": open_res["capability"], "score": open_res["score"],
                    "source": "open", "open_top": open_res["top"][0]}
        return {"capability": label, "score": round(conf, 4), "source": "closed_lowconf",
                "abstain": True, "open_top": open_res["top"][0]}


__all__ = ["OpenSetRouter", "HybridRouter"]