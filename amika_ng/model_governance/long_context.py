# -*- coding: utf-8 -*-
"""青龙模型超长文能力层（切块索引、查询聚焦压缩、预算上下文、长文自测）。

设计口径（2026-12-31 长上下文文献调研后落地，clean-room 自研）：
- 不把“外挂检索/压缩”冒充模型权重原生长上下文能力；本模块提供可审计的
  长文处理管线与门禁评测，同时给出 80M 骨干 RoPE 位置插值的配置建议；
- 切块：按段落/句子边界 + 重叠窗口，保留 chunk_id 与起止偏移，回答必须带引用；
- 检索：中文二元组 + 英文词项词法打分，可接入永久记忆/向量检索；
- 防 lost-in-the-middle：按相关度选片后，把最相关片段放在开头和结尾，其余按
  文档顺序排在中间（保留上下文块顺序可读性）；
- 预算：按字符/估算 token 分配，超预算先抽取式压缩句子再截断；
- 自测：受控 Needle-in-a-Haystack 风格深度扫描，报告各深度召回与预算遵守，
  明确标注不是 RULER/NoLiMa 等公开基准成绩。
"""
from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Iterable

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_ASCII_RE = re.compile(r"[a-z0-9_]+")
_SENT_RE = re.compile(r"[^。！？!?\n.]+[。！？!?\n.]?")


def _tokens(text: str) -> set[str]:
    s = str(text or "").lower()
    out = set(_ASCII_RE.findall(s))
    for seg in re.findall(r"[\u3400-\u9fff]+", s):
        if len(seg) == 1:
            out.add(seg)
        else:
            out.update(seg[i:i + 2] for i in range(len(seg) - 1))
    return out


def estimate_tokens(text: str) -> int:
    """保守估算 token 数：CJK 每字 1 token，英文/数字每段约 1 token，标点少量。"""
    s = str(text or "")
    cjk = len(_CJK_RE.findall(s))
    ascii_words = len(_ASCII_RE.findall(s))
    other = max(0, len(re.findall(r"[^\w\s]", s)))
    return int(cjk + ascii_words + math.ceil(other / 2))


def chunk_text(text: str, *, max_chars: int = 1200, overlap_chars: int = 160,
               min_chars: int = 60) -> list[dict]:
    """按段落/句子边界切块；块间保留 overlap_chars 字符重叠。"""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not raw:
        return []
    max_chars = max(40, int(max_chars))
    overlap_chars = max(0, min(int(overlap_chars), max_chars // 2))
    chunks: list[dict] = []
    start = 0
    n = len(raw)
    idx = 0
    while start < n:
        end = min(n, start + max_chars)
        if end < n:
            # 优先在段落/句号/换行处断开，避免切碎句子
            window = raw[start:end]
            cut = -1
            for sep in ("\n\n", "\n", "。", "！", "？", ".", "；", ";"):
                pos = window.rfind(sep)
                if pos >= max_chars // 2:
                    cut = pos + len(sep)
                    break
            if cut > 0:
                end = start + cut
        piece = raw[start:end].strip()
        if len(piece) >= min_chars or not chunks or end >= n:
            chunks.append({
                "id": f"c{idx:04d}", "index": idx, "text": piece,
                "start": start, "end": end,
                "tokens_est": estimate_tokens(piece),
            })
            idx += 1
        if end >= n:
            break
        next_start = max(start + 1, end - overlap_chars)
        # 对齐到最近的换行，避免重叠从词中间开始
        if next_start > 0:
            nl = raw.find("\n", next_start, min(n, next_start + 80))
            if nl >= 0:
                next_start = nl + 1
        start = next_start
    return chunks


def extractive_compress(query: str, text: str, max_chars: int) -> str:
    """查询聚焦抽取式压缩：按词项覆盖打分，保持原句顺序，不编造内容。"""
    text = str(text or "").strip()
    max_chars = max(16, int(max_chars))
    if len(text) <= max_chars:
        return text
    q = _tokens(query)
    sents = [s.strip() for s in _SENT_RE.findall(text) if s.strip()]
    if not sents:
        return text[:max_chars]
    scored = []
    for i, s in enumerate(sents):
        st = _tokens(s)
        overlap = len(q & st) / max(1, len(q | st)) if q else 0.0
        # 位置轻微加权：段首/段尾略重要
        pos_bonus = 0.02 if i in (0, len(sents) - 1) else 0.0
        scored.append((overlap + pos_bonus, i, s))
    ranked = sorted(scored, key=lambda x: x[0], reverse=True)
    picked: set[int] = set()
    used = 0
    for score, i, s in ranked:
        if score <= 0 and picked:
            break
        if used + len(s) + 1 > max_chars:
            if not picked:
                picked.add(i)
                used += len(s)
            continue
        picked.add(i)
        used += len(s) + 1
    out = "".join(sents[i] for i in sorted(picked))
    if len(out) > max_chars:
        out = out[:max_chars - 1] + "…"
    return out


class LongContextStore:
    """长文切块与检索上下文构建器（纯标准库，可保存/加载 JSON）。"""

    def __init__(self, *, max_chars: int = 1200, overlap_chars: int = 160):
        self.max_chars = int(max_chars)
        self.overlap_chars = int(overlap_chars)
        self.documents: dict[str, dict] = {}
        self.chunks: list[dict] = []
        self._by_id: dict[str, dict] = {}

    def add_document(self, doc_id: str, text: str, *, title: str = "") -> list[dict]:
        doc_id = str(doc_id)
        pieces = chunk_text(text, max_chars=self.max_chars, overlap_chars=self.overlap_chars)
        for c in pieces:
            c = dict(c)
            c["doc_id"] = doc_id
            c["title"] = str(title or doc_id)
            c["tokens"] = _tokens(c["text"] + " " + c["title"])
            self.chunks.append(c)
            self._by_id[c["id"]] = c
        self.documents[doc_id] = {"doc_id": doc_id, "title": title or doc_id,
                                  "chars": len(str(text or "")), "chunk_count": len(pieces)}
        return pieces

    def _score(self, q_tokens: set[str], chunk: dict) -> float:
        ct = chunk.get("tokens") or _tokens(chunk.get("text", ""))
        if not q_tokens or not ct:
            return 0.0
        inter = len(q_tokens & ct)
        if inter == 0:
            return 0.0
        coverage = inter / math.sqrt(max(1, len(q_tokens)) * max(1, len(ct)))
        phrase = chunk.get("text", "").lower()
        q_low = " ".join(sorted(q_tokens))
        if q_low and q_low in phrase:
            coverage += 0.1
        return float(coverage)

    def search(self, query: str, k: int = 6) -> list[dict]:
        q = _tokens(query)
        if not q:
            return []
        scored = []
        for c in self.chunks:
            s = self._score(q, c)
            if s > 0:
                d = dict(c)
                d["score"] = round(s, 6)
                scored.append((s, d))
        scored.sort(key=lambda x: (x[0], -x[1]["index"]), reverse=True)
        return [d for _, d in scored[:max(1, int(k))]]

    @staticmethod
    def _middle_order(hits: list[dict]) -> list[dict]:
        """把最相关的放开头和结尾（第2相关放末尾），降低 lost-in-the-middle 影响。"""
        if len(hits) <= 2:
            return list(hits)
        return [hits[0]] + list(hits[2:]) + [hits[1]]

    def build_context(self, query: str, *, max_chars: int = 1800, k: int = 6,
                      citation: bool = True) -> dict:
        """返回 {context, selected:[{id,score,doc_id}], chars, truncated}。"""
        max_chars = max(64, int(max_chars))
        header = ("【超长文检索上下文】仅依据下列片段作答；引用片段编号（如 c0001）；"
                  "片段中找不到依据时明确说“长文证据不足”，不要编造。\n")
        hits = self.search(query, k=k)
        if not hits:
            return {"context": "", "selected": [], "chars": 0, "truncated": False}
        ordered = self._middle_order(hits)
        budget = max_chars - len(header)
        used = 0
        parts: list[str] = []
        selected: list[dict] = []
        truncated = False
        for h in ordered:
            prefix = f"[{h['id']} | {h.get('doc_id', '')}] " if citation else \
                f"[{h['id']}] "
            room = budget - used - len(prefix) - 2
            if room <= 24:
                truncated = True
                break
            body = h["text"]
            if len(body) > room:
                body = extractive_compress(query, body, room)
                truncated = True
            line = f"{prefix}{body}\n"
            if len(line) > budget - used:
                truncated = True
                break
            parts.append(line)
            used += len(line)
            selected.append({"id": h["id"], "doc_id": h.get("doc_id"),
                             "score": h.get("score", 0.0)})
        ctx = header + "".join(parts) if parts else ""
        return {"context": ctx, "selected": selected, "chars": len(ctx),
                "truncated": truncated, "candidates": len(hits)}

    def save(self, path: str | Path) -> dict:
        data = {"kind": "amika_long_context_store", "schema": 1,
                "max_chars": self.max_chars, "overlap_chars": self.overlap_chars,
                "documents": self.documents,
                "chunks": [{k: v for k, v in c.items() if k != "tokens"} for c in self.chunks]}
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True, "path": str(p), "documents": len(self.documents),
                "chunks": len(self.chunks)}

    @classmethod
    def load(cls, path: str | Path) -> "LongContextStore":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("kind") != "amika_long_context_store":
            raise ValueError("not a long context store")
        st = cls(max_chars=int(data.get("max_chars", 1200)),
                 overlap_chars=int(data.get("overlap_chars", 160)))
        st.documents = data.get("documents") or {}
        for c in data.get("chunks") or []:
            c = dict(c)
            c["tokens"] = _tokens(c.get("text", "") + " " + c.get("title", ""))
            st.chunks.append(c)
            st._by_id[c["id"]] = c
        return st

    def stats(self) -> dict:
        return {"documents": len(self.documents), "chunks": len(self.chunks),
                "total_chars": sum(len(c["text"]) for c in self.chunks),
                "max_chars_per_chunk": self.max_chars,
                "overlap_chars": self.overlap_chars}


def allocate_context_budget(*, model_max_seq: int = 1024, query: str = "",
                            system_chars: int = 120, reserve_answer_tokens: int = 128,
                            margin_tokens: int = 32) -> dict:
    """给定模型窗口，计算可给长文片段的 token 预算；80M 默认 max_seq=1024。"""
    max_seq = max(64, int(model_max_seq))
    q_tokens = estimate_tokens(query)
    sys_tokens = estimate_tokens("x" * max(0, int(system_chars)))
    fixed = q_tokens + sys_tokens + max(8, int(reserve_answer_tokens)) + max(0, int(margin_tokens))
    chunk_tokens = max(0, max_seq - fixed)
    # 保守 1 token ≈ 1.5 中文字符（含标点/英文词），留出格式化开销
    chunk_chars = int(chunk_tokens * 1.4)
    return {"model_max_seq": max_seq, "query_tokens": q_tokens,
            "system_tokens_est": sys_tokens, "reserve_answer_tokens": int(reserve_answer_tokens),
            "margin_tokens": int(margin_tokens), "chunk_budget_tokens": chunk_tokens,
            "chunk_budget_chars": chunk_chars,
            "fits": chunk_tokens > 0}


def rope_scaling_plan(base_max_seq: int, target_max_seq: int) -> dict:
    """位置插值（PI）建议：不重训权重时先扩窗口，仍须用长文探针门禁验收。"""
    base = max(1, int(base_max_seq))
    target = max(base, int(target_max_seq))
    factor = target / base
    return {
        "method": "position_interpolation" if factor > 1.0 else "none",
        "base_max_seq": base, "target_max_seq": target,
        "rope_factor": round(factor, 4),
        "note": "仅配置位置缩放不等于获得长文能力；必须用长文门禁（深度扫描召回）验收，禁止用外挂检索冒充权重能力。",
        "references": ["YARN (ICLR 2024)", "LongRoPE (ICML 2024)", "CoPE (arXiv:2602.05258)"],
    }


def evaluate_long_context(*, haystack_paras: int = 90, max_chars: int = 1400,
                          depths: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0),
                          seed: int = 20261231) -> dict:
    """受控长文自测：在不同深度放唯一事实，验证检索上下文是否稳定命中。"""
    import random
    rng = random.Random(int(seed))
    fillers = [
        "第{i}条巡检记录：日志归档正常，无异常告警。",
        "第{i}条值班记录：通道健康检查通过，延迟稳定。",
        "第{i}条工单记录：常规数据清洗完成，未发现冲突。",
        "第{i}条会议记录：任务按计划推进，等待下一轮复核。",
    ]
    cases = []
    for idx, depth in enumerate(depths):
        needle_code = f"QL-{7391 + idx}"
        needle_name = f"审批人{chr(0x6797 + idx)}{chr(0x9752 + idx)}"
        paras = [rng.choice(fillers).format(i=j) for j in range(haystack_paras)]
        pos = int(round(depth * (len(paras) - 1)))
        paras[pos] = f"关键记录：编号 {needle_code} 的审批人是{needle_name}。"
        text = "\n".join(paras)
        st = LongContextStore(max_chars=300, overlap_chars=40)
        st.add_document(f"doc{idx}", text, title=f"长文测试{idx}")
        budget = allocate_context_budget(model_max_seq=1024, query=f"{needle_code} 审批人是谁",
                                         reserve_answer_tokens=128)
        ctx_chars = min(max_chars, max(200, budget["chunk_budget_chars"]))
        res = st.build_context(f"{needle_code} 审批人是谁", max_chars=ctx_chars, k=4)
        hit = needle_name in res["context"]
        cases.append({"depth": depth, "needle": needle_code, "hit": bool(hit),
                      "context_chars": res["chars"], "budget_chars": ctx_chars,
                      "within_budget": res["chars"] <= ctx_chars,
                      "selected": [s["id"] for s in res["selected"]]})
    passed_n = sum(1 for c in cases if c["hit"] and c["within_budget"])
    recall = passed_n / len(cases) if cases else 0.0
    return {
        "kind": "amika_long_context_self_eval",
        "scope": "controlled_synthetic_needle_depth_scan_not_public_benchmark",
        "passed": bool(recall >= 0.90 and all(c["hit"] for c in cases)),
        "recall": round(recall, 4),
        "n_cases": len(cases),
        "depths": [c["depth"] for c in cases],
        "cases": cases,
        "budget_tokens_1024": allocate_context_budget(model_max_seq=1024),
        "boundary": "受控合成长文检索自测，验证切块/检索/预算/防中段丢失管线；不冒充 80M 权重长文成绩或 RULER/NoLiMa 公开基准。",
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="青龙超长文能力自测与预算")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args(argv)
    rep = evaluate_long_context()
    if args.json_out:
        p = Path(args.json_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in rep.items() if k != "cases"}, ensure_ascii=False, indent=2))
    return 0 if rep["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
