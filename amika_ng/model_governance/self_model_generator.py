# -*- coding: utf-8 -*-
"""把自研模型（amika_self）接入自我创造引擎的 generator 钩子。

边界：
- 只调用自研 `SelfModelBackend`（纯 NumPy 内置/自训权重），不调用第三方云端模型；
- 模型输出必须结构化解析后才进入候选池；解析失败/无评估计划的候选会被 `screen_idea` 拒绝；
- 不宣称模型输出已验证；候选仍需外部评审/实验。
"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

VERSION = "0.1.0-selfmodel-generator"


def _extract_json_object(text: str) -> Optional[dict]:
    s = str(text or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.I | re.S)
    if not s:
        return None
    candidates = []
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end > start:
        candidates.append(s[start:end + 1])
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        candidates.append(m.group(0))
    for c in candidates:
        try:
            obj = json.loads(c)
            if isinstance(obj, dict):
                return obj
        except Exception:
            continue
    return None


def build_prompt(prompt: dict) -> str:
    seeds = prompt.get("seeds") or []
    lines = ["你是青龙自研模型。请根据给定知识种子提出一个可证伪的新假设。",
             "只输出一个JSON对象，字段：title,hypothesis,approach,evaluation_plan{baseline,metric,falsify_if,n},seed_ids。"]
    for s in seeds[:6]:
        lines.append(f"- {s.get('id')}: {str(s.get('text'))[:120]}")
    return "\n".join(lines)


def candidate_from_text(text: str, prompt: dict, *, structured: bool) -> Optional[dict]:
    seeds = prompt.get("seeds") or []
    by_id = {str(s.get("id")): s for s in seeds}
    raw = str(text or "").strip()
    if not raw:
        return None
    obj = _extract_json_object(raw)
    if obj is not None:
        sids = [str(x) for x in (obj.get("seed_ids") or [])]
        valid = [by_id[x] for x in sids if x in by_id]
        if not valid and seeds:
            valid = [seeds[0]]
        plan = obj.get("evaluation_plan") if isinstance(obj.get("evaluation_plan"), dict) else {}
        return {
            "title": str(obj.get("title") or raw[:40])[:200],
            "hypothesis": str(obj.get("hypothesis") or ""),
            "approach": str(obj.get("approach") or ""),
            "expected_value": str(obj.get("expected_value") or "待独立验证"),
            "evaluation_plan": plan,
            "seed_ids": [s.get("id") for s in valid],
            "sources": sorted({str(s.get("source")) for s in valid if s.get("source")}),
            "generator": "amika_self_model",
            "structured": True,
        }
    if structured:
        return None
    # 非结构化输出也保留为候选，但明确标记且不补造实验计划，后续筛选会拒绝。
    valid = [seeds[0]] if seeds else []
    return {
        "title": raw[:40],
        "hypothesis": raw[:400],
        "approach": "",
        "expected_value": "未结构化输出，未验证",
        "evaluation_plan": {},
        "seed_ids": [s.get("id") for s in valid],
        "sources": sorted({str(s.get("source")) for s in valid if s.get("source")}),
        "generator": "amika_self_model_unstructured",
        "structured": False,
    }


class SelfModelIdeaGenerator:
    """generator 钩子：用自研模型生成候选想法，返回 [{...}]。"""

    def __init__(self, backend: Any = None, *, max_new_tokens: int = 160):
        self._backend = backend
        self.max_new_tokens = int(max_new_tokens)
        self.last_meta: dict = {}

    def _get_backend(self):
        if self._backend is not None:
            return self._backend
        from ..selfmodel.backend import SelfModelBackend
        self._backend = SelfModelBackend()
        return self._backend

    def __call__(self, prompt: dict) -> list[dict]:
        try:
            backend = self._get_backend()
            st = backend.status() if hasattr(backend, "status") else {}
            if st and not st.get("available", st.get("loaded", True)):
                self.last_meta = {"ok": False, "error": st.get("last_error") or "backend_unavailable",
                                  "model_id": st.get("model_id")}
                return []
            res = backend.answer(build_prompt(prompt), max_new_tokens=self.max_new_tokens, temperature=0.35,
                                 top_k=12, top_p=0.85, repetition_penalty=1.12)
            text = str((res or {}).get("text") or "")
            cand = candidate_from_text(text, prompt, structured=False)
            self.last_meta = {"ok": cand is not None, "model_id": (res or {}).get("model") or st.get("model_id"),
                              "params": st.get("params"), "tokens": (res or {}).get("tokens"),
                              "latency_ms": (res or {}).get("latency_ms"),
                              "mean_logprob": (res or {}).get("mean_logprob"),
                              "structured": bool(cand and cand.get("structured")),
                              "raw_text": text[:1200]}
            return [cand] if cand else []
        except Exception as exc:
            self.last_meta = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            return []

    def status(self) -> dict:
        return {"version": VERSION, "max_new_tokens": self.max_new_tokens, "last": dict(self.last_meta)}
