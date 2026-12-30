# -*- coding: utf-8 -*-
"""超长文处理管线（纯标准库）：切块、检索、抽取式压缩、上下文中段重排、预算与受控自测。

边界：这是模型外的可审计长文管线与评测门禁，不把检索/压缩冒充为模型权重原生长文本能力。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
from pathlib import Path
from typing import Any

_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
_WORD_RE = re.compile(r"[a-z0-9_]+")
_HAN_RE = re.compile(r"[\u3400-\u9fff]+")


def estimate_tokens(text: str) -> int:
    """保守估算 token：中日韩字符按 1 token，其余按每 4 字符 1 token。"""
    s = str(text or "")
    if not s:
        return 0
    han = len(_HAN_RE.findall(s))
    rest = len(s) - han
    return int(han + math.ceil(rest / 4.0))


def _split_units(text: str) -> list[str]:
    out: list[str] = []
    for para in str(text or "").splitlines():
        para = para.strip()
        if not para:
            continue
        for seg in _SENT_SPLIT.split(para):
            seg = seg.strip()
            if seg:
                out.append(seg)
    return out


def chunk_text(text: str, max_chars: int = 800, overlap_chars: int = 80) -> list[dict]:
    """按段落/句子边界切块；保留重叠与精确偏移，最后一块即使不足 max_chars 也保留。"""
    raw = str(text or "")
    n = len(raw)
    if n == 0:
        return []
    max_chars = max(1, int(max_chars))
    overlap_chars = max(0, min(int(overlap_chars), max_chars // 2))
    if n <= max_chars:
        return [{"chunk_id": 1, "text": raw, "start": 0, "end": n}]
    chunks: list[dict] = []
    pos = 0
    cid = 0
    while pos < n:
        end = min(n, pos + max_chars)
        if end < n:
            window = raw[pos:end]
            cut = -1
            for sep in ("\n\n", "\n", "。", "！", "？", ".", "!", "?", "；", ";"):
                k = window.rfind(sep)
                if k >= max_chars // 3:
                    cut = k + len(sep)
                    break
            if cut > 0:
                end = pos + cut
        piece = raw[pos:end]
        if piece.strip():
            cid += 1
            chunks.append({"chunk_id": cid, "text": piece, "start": pos, "end": end})
        if end >= n:
            break
        nxt = max(pos + 1, end - overlap_chars)
        pos = nxt
    return chunks


def _tokens(text: str) -> set[str]:
    s = str(text or "").lower()
    out = set(_WORD_RE.findall(s))
    for seg in _HAN_RE.findall(s):
        if len(seg) == 1:
            out.add(seg)
        else:
            out.update(seg[i:i + 2] for i in range(len(seg) - 1))
    return out


def _sentences(text: str) -> list[str]:
    return _split_units(text) or [str(text or "")]


def extractive_compress(query: str, text: str, max_chars: int) -> str:
    """查询聚焦抽取式压缩：只删选原文句子，不改写、不编造。"""
    raw = str(text or "")
    budget = max(1, int(max_chars))
    if len(raw) <= budget:
        return raw
    q = _tokens(query)
    sents = _sentences(raw)
    scored = []
    for i, s in enumerate(sents):
        t = _tokens(s)
        hit = len(q & t) / len(q) if q else 0.0
        scored.append((hit, -i, s))
    scored.sort(reverse=True)
    picked: list[tuple[int, str]] = []
    used = 0
    for _score, neg_i, s in scored:
        if used + len(s) > budget:
            continue
        picked.append((-neg_i, s))
        used += len(s)
    if not picked:
        return raw[:budget]
    picked.sort(key=lambda x: x[0])
    out = "".join(s if s.endswith(("。", "！", "？", "\n", ".", "!", "?")) else s + "。" for _, s in picked)
    return out[:budget] if len(out) > budget else out


class LongContextStore:
    """可持久化的长文分块索引；build_context 产出带引用编号、预算受限的上下文。"""

    def __init__(self, max_chars: int = 800, overlap_chars: int = 80):
        self.max_chars = int(max_chars)
        self.overlap_chars = int(overlap_chars)
        self.docs: dict[str, dict] = {}
        self.chunks: list[dict] = []
        self._next_cid = 1

    def add_document(self, doc_id: str, text: str, title: str = "") -> dict:
        raw = str(text or "")
        did = hashlib.sha1((str(doc_id) + "|" + raw[:200]).encode("utf-8")).hexdigest()[:12]
        if did in self.docs:
            self.chunks = [c for c in self.chunks if c["doc_id"] != did]
        parts = chunk_text(raw, self.max_chars, self.overlap_chars)
        doc = {"doc_id": did, "title": str(title or ""), "chars": len(raw), "n_chunks": len(parts)}
        self.docs[did] = doc
        for p in parts:
            self.chunks.append({"chunk_id": f"c{self._next_cid:04d}", "doc_id": did,
                                "title": doc["title"], "text": p["text"],
                                "start": p["start"], "end": p["end"]})
            self._next_cid += 1
        return doc

    def search(self, query: str, top_k: int = 5) -> list[dict]:
        q = _tokens(query)
        if not q:
            return []
        scored = []
        for c in self.chunks:
            t = _tokens(c["text"] + " " + c.get("title", ""))
            inter = len(q & t)
            if inter <= 0:
                continue
            score = inter / (len(q) ** 0.5 * (len(t) ** 0.5 + 1e-6))
            scored.append((score + 0.001 * inter, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        out = []
        for score, c in scored[: max(1, int(top_k))]:
            d = dict(c)
            d["score"] = round(score, 6)
            out.append(d)
        return out

    @staticmethod
    def _middle_order(hits: list[dict]) -> list[dict]:
        """最相关放开头，第二相关放末尾，其余居中，缓解 lost-in-the-middle。"""
        if len(hits) <= 2:
            return list(hits)
        return [hits[0]] + list(reversed(hits[2:])) + [hits[1]]

    def build_context(self, query: str, max_chars: int = 1200, top_k: int = 5,
                      max_chunk_chars: int = 900) -> dict:
        budget = max(1, int(max_chars))
        hits = self.search(query, top_k=top_k)
        hits = self._middle_order(hits)
        blocks: list[str] = []
        picked: list[dict] = []
        used = 0
        for h in hits:
            body = h["text"]
            header = f"[{h['chunk_id']} | {h['doc_id']}]\n"
            remain = budget - used - len(header) - 2
            if remain <= 0:
                break
            if len(body) > min(remain, max_chunk_chars):
                body = extractive_compress(query, body, min(remain, max_chunk_chars))
            if not body:
                continue
            block = header + body
            sep = "\n\n" if blocks else ""
            if used + len(block) + len(sep) > budget:
                cut = budget - used - len(sep) - len(header) - 1
                if cut <= 20:
                    continue
                body = extractive_compress(query, body, cut)
                block = header + body
            blocks.append(block)
            used += len(block) + len(sep)
            picked.append({"chunk_id": h["chunk_id"], "doc_id": h["doc_id"], "score": h["score"]})
        text = "\n\n".join(blocks)[:budget]
        return {"context": text, "used_chars": len(text), "budget_chars": budget,
                "citations": picked, "truncated": len(hits) > len(picked)}

    def save(self, path: str | Path):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({"max_chars": self.max_chars, "overlap_chars": self.overlap_chars,
                                   "docs": self.docs, "chunks": self.chunks,
                                   "next_cid": self._next_cid}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(p)

    @classmethod
    def load(cls, path: str | Path) -> "LongContextStore":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        s = cls(d.get("max_chars", 800), d.get("overlap_chars", 80))
        s.docs = d.get("docs") or {}
        s.chunks = d.get("chunks") or []
        s._next_cid = int(d.get("next_cid") or len(s.chunks) + 1)
        return s

    def stats(self) -> dict:
        return {"docs": len(self.docs), "chunks": len(self.chunks),
                "chars": sum(d.get("chars", 0) for d in self.docs.values())}


def allocate_context_budget(model_max_seq: int = 1024, query: str = "",
                            system_chars: int = 300, reserve_answer_tokens: int = 128) -> dict:
    """按模型上下文窗口给长文片段分配字符预算。"""
    total = max(16, int(model_max_seq))
    q_tok = estimate_tokens(query)
    sys_tok = estimate_tokens("x" * max(0, int(system_chars)))
    reserve = max(1, int(reserve_answer_tokens))
    avail = max(0, total - q_tok - sys_tok - reserve)
    # 中文为主的保守字符换算：1 token ≈ 1.4 字符（中英混合留余量）
    return {"model_max_seq": total, "query_tokens": q_tok, "system_tokens": sys_tok,
            "reserve_answer_tokens": reserve, "chunk_budget_tokens": avail,
            "chunk_budget_chars": int(avail * 1.4)}


def rope_scaling_plan(base_max_seq: int = 1024, target_max_seq: int = 4096) -> dict:
    """给出位置插值 RoPE 缩放建议；配置本身不等于获得长文能力，须通过门禁。"""
    base = max(16, int(base_max_seq))
    target = max(base, int(target_max_seq))
    factor = float(target) / float(base)
    return {"method": "position_interpolation", "base_max_seq": base,
            "target_max_seq": target, "rope_factor": round(factor, 6),
            "requires_training": True,
            "note": "配置位置缩放不等于获得长文能力；需长文继续训练与 RULER/NoLiMa 级评测门禁"}


def evaluate_long_context(haystack_paras: int = 90, max_chars: int = 1400,
                          depths: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0),
                          seed: int = 20261231) -> dict:
    """受控 Needle 深度扫描自测：只验证本管线切块/检索/压缩/预算，不代表模型权重长文能力。"""
    import random
    rng = random.Random(int(seed))
    cases = []
    for depth in depths:
        store = LongContextStore(max_chars=300, overlap_chars=30)
        paras = [f"段落{i}：这是用于深海捞针测试的普通背景文本，编号{i}，不含目标事实。" for i in range(int(haystack_paras))]
        needle = f"目标事实：编号{depth}的密钥是QL-{int(depth * 1000):03d}-{rng.randint(1000, 9999)}。"
        idx = min(len(paras) - 1, max(0, int(round(depth * (len(paras) - 1)))))
        paras.insert(idx, needle)
        rng.shuffle(paras)
        store.add_document(f"doc-{depth}", "\n".join(paras), title="长文自测")
        ctx = store.build_context("编号" + str(depth) + "的密钥是什么", max_chars=int(max_chars), top_k=5)
        key = needle.split("密钥是")[1].rstrip("。")
        hit = key in ctx["context"]
        cases.append({"depth": float(depth), "hit": bool(hit), "key": key,
                      "used_chars": ctx["used_chars"], "within_budget": ctx["used_chars"] <= int(max_chars),
                      "n_chunks": len(ctx["citations"])})
    passed_n = sum(1 for c in cases if c["hit"] and c["within_budget"])
    recall = passed_n / len(cases) if cases else 0.0
    passed = bool(cases) and recall >= 0.90 and all(c["hit"] and c["within_budget"] for c in cases)
    return {"kind": "amika_long_context_self_eval", "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "boundary": "controlled_synthetic_needle_depth_scan_not_public_benchmark",
            "passed": passed, "recall": round(recall, 6), "n_cases": len(cases),
            "threshold": 0.90, "cases": cases}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-out")
    ap.add_argument("--max-chars", type=int, default=1400)
    args = ap.parse_args()
    report = evaluate_long_context(max_chars=args.max_chars)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
