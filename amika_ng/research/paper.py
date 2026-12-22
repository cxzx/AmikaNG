"""论文精读：切分章节、提取关键词、提炼贡献 / 方法 / 数据集 / 主要发现 / 局限，并做多文献对比。

离线（没有大模型）时用启发式句子打分 + 线索词规则；有 router 时再让大模型按 JSON 结构补全（与本地结果合并）。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from typing import Optional

_HEADING_MAP = [
    (r"abstract|summary|摘\s*要|内容提要", "abstract"),
    (r"introduction|引\s*言|导\s*言|前\s*言|背景", "introduction"),
    (r"related\s+work|literature\s+review|backg(round)?|相关工作|文献综述|研究现状", "related_work"),
    (r"method(s|ology)?|approach|approach|model|framework|方\s*法|模\s*型|方\s*案|实验设计", "method"),
    (r"experiment(s)?|evaluation|results?|experimental\s+setup|实\s*验|评\s*估|结\s*果", "results"),
    (r"discussion|讨\s*论|分\s*析", "discussion"),
    (r"conclusion(s)?|concluding|结\s*论|总\s*结", "conclusion"),
    (r"limitation(s)?|future\s+work|局\s*限|不\s*足|展望", "limitations"),
    (r"reference(s)?|bibliography|参考文献", "references"),
]
_HEADING_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*|[IVX]+\.\s*)?([^\n]{1,60})$")
_CUE_CONTRIB = re.compile(r"\b(we\s+(?:propose|present|introduce|develop|design|show)|this\s+(?:paper|work|study)\s+(?:proposes|presents|introduces))\b|本文(?:提出|提出了|介绍)|我们(?:提出|设计|开发|构建)|贡献", re.I)
_CUE_LIMIT = re.compile(r"\b(limitations?|future\s+work|however,?\s+.*(?:not|cannot|fail)|small\s+sample|generaliz)\b|局限|不足|未来工作|有待", re.I)
_CUE_FINDING = re.compile(r"\b(results?|improve[sd]?|outperform|achiev\w+|accuracy|f1|auc|increase[sd]?|decrease[sd]?|significant)\b|结果(?:表明|显示)|提升|提高|降低|准确率|显著", re.I)
_CUE_METHOD = re.compile(r"\b(we\s+(?:use|used|employ|propose|adopt|train)|using|based\s+on)\b|采用|使用|基于|提出", re.I)
_STOP = set("the a an and or of to in on for with by from as at is are was were be been this that these those we our it its their they them i you he she not no can may will would could should than then so such using used based also into over under between among more most less least very well paper propose proposed present presents method results show shows study work".split())


def _split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[。！？!?；;])|(?<=[.!?])\s+(?=[A-Z0-9])|\n+", str(text or ""))
    return [p.strip() for p in parts if p and p.strip()]


def split_sections(text: str) -> dict:
    """按常见章节标题把论文/摘要文本切成 {章节类型: 正文}（未识别章节归入 body）。"""
    s = str(text or "").replace("\r\n", "\n")
    lines = s.split("\n")
    sections: dict[str, list[str]] = {}
    current = "body"
    for ln in lines:
        stripped = ln.strip()
        if stripped and len(stripped) <= 80:
            cand = re.sub(r"^[\dIVXivx]+(\.\d+)*[.、):：]?\s*", "", stripped).strip("*# ").strip()
            matched = None
            for pat, key in _HEADING_MAP:
                if re.fullmatch(rf"(?:{pat})(?:\s*[:：].*)?", cand, re.I) or (len(cand) <= 30 and re.match(rf"^(?:{pat})\b", cand, re.I) and not cand.endswith(".")):
                    matched = key
                    break
            if matched:
                current = matched
                sections.setdefault(current, [])
                continue
        sections.setdefault(current, []).append(ln)
    return {k: "\n".join(v).strip() for k, v in sections.items() if "\n".join(v).strip()}


def extract_keywords(text: str, k: int = 12) -> list[str]:
    """中英混合关键词抽取：英文单词（去停用词）+ 中文 2~4 字高频片段。"""
    s = str(text or "")
    words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", s) if w.lower() not in _STOP and len(w) > 2]
    cnt = Counter(words)
    cjk = re.findall(r"[\u4e00-\u9fff]{2,}", s)
    grams: Counter = Counter()
    for seg in cjk:
        if len(seg) <= 4:
            grams[seg] += 1
        for n in (2, 3, 4):
            for i in range(0, len(seg) - n + 1):
                g = seg[i:i + n]
                if g not in ("我们", "一个", "这个", "以及", "可以", "进行", "通过", "用于", "其中", "基于", "本文", "研究", "方法", "结果"):
                    grams[g] += 1
    for g, c in grams.most_common(k):
        if c >= 2 and len(g) >= 2:
            cnt[g] += c
    return [w for w, _ in cnt.most_common(k)]


def local_summarize(text: str, max_sentences: int = 5) -> list[str]:
    """抽取式摘要：按关键词覆盖度 + 位置加权给句子打分。"""
    sents = _split_sentences(text)
    if len(sents) <= max_sentences:
        return sents
    kws = set(extract_keywords(text, 15))
    scored = []
    for i, sent in enumerate(sents):
        low = sent.lower()
        score = sum(1.0 for kw in kws if kw.lower() in low)
        score += 0.6 if i == 0 else (0.3 if i < 3 else 0.0)
        score -= 0.02 * len(sent) / 20.0
        if 20 <= len(sent) <= 400:
            scored.append((score, i, sent))
    top = sorted(sorted(scored, key=lambda x: -x[0])[:max_sentences], key=lambda x: x[1])
    return [t[2] for t in top]


def _pick(sents: list[str], regex, limit: int = 4) -> list[str]:
    out = []
    for s in sents:
        if regex.search(s) and s not in out:
            out.append(s[:400])
        if len(out) >= limit:
            break
    return out


_LLM_SCHEMA_PROMPT = """你是严谨的科研助手。请阅读下面论文文本，只输出一个 JSON 对象（不要其他文字），字段：
{"contributions": ["本文的主要贡献（1-3 条，尽量原文依据）"], "method": "核心方法一句话", "datasets": ["数据集/样本"], "findings": ["主要发现/量化结果（1-4 条）"], "limitations": ["局限或未来工作（1-3 条）"], "keywords": ["3-8 个关键词"], "summary": "80 字以内摘要"}"""


def _llm_analyze(text: str, router, title: str = "", max_tokens: int = 900) -> Optional[dict]:
    try:
        body = text[:6000]
        msgs = [{"role": "system", "content": _LLM_SCHEMA_PROMPT},
                {"role": "user", "content": f"标题：{title}\n\n论文文本：\n{body}"}]
        res = router.chat(msgs, max_tokens=max_tokens, temperature=0.2)
        content = str(getattr(res, "content", res) or "")
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.S)
        if m:
            content = m.group(1)
        a, b = content.find("{"), content.rfind("}")
        if a == -1 or b <= a:
            return None
        obj = json.loads(content[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def analyze_paper(text: str, *, title: str = "", router=None, use_llm: bool = True) -> dict:
    """结构化精读一篇论文文本，返回 {title, sections, keywords, contributions, method, datasets, findings, limitations, summary, source}。"""
    raw = str(text or "").strip()
    sections = split_sections(raw)
    abstract = sections.get("abstract") or sections.get("body") or raw[:1500]
    all_sents = _split_sentences(raw)
    focus_sents = _split_sentences("\n".join(sections.get(k, "") for k in ("abstract", "introduction", "conclusion")) or abstract)
    result_sents = _split_sentences(sections.get("results", "") + "\n" + sections.get("discussion", "")) or all_sents

    contributions = _pick(focus_sents, _CUE_CONTRIB, 3)
    findings = [s[:400] for s in result_sents if _CUE_FINDING.search(s) and re.search(r"\d", s)][:4] or _pick(result_sents, _CUE_FINDING, 3)
    limitations = _pick(all_sents, _CUE_LIMIT, 3)
    method = ""
    for s in _split_sentences(sections.get("method", "")):
        if _CUE_METHOD.search(s) and len(s) > 15:
            method = s[:300]
            break
    if not method and all_sents:
        cands = _pick(focus_sents or all_sents, _CUE_METHOD, 1)
        method = cands[0][:300] if cands else ""
    datasets = sorted({m for m in re.findall(r"(?:dataset|datasets|数据集|语料库|corpus)\s*(?:of|:)?\s*([A-Z][A-Za-z0-9\-]{2,}|[\u4e00-\u9fff]{2,8})", raw)[:6]})
    keywords = extract_keywords(raw, 10)
    summary_sents = local_summarize(abstract if len(abstract) > 80 else raw, 2)
    out = {
        "title": title, "sections": list(sections.keys()), "word_count": len(raw), "keywords": keywords,
        "contributions": contributions, "method": method, "datasets": datasets, "findings": findings,
        "limitations": limitations, "summary": " ".join(summary_sents)[:600], "source": "local",
    }
    if use_llm and router is not None:
        llm = _llm_analyze(raw, router, title=title)
        if llm:
            for key in ("contributions", "findings", "limitations", "datasets", "keywords"):
                val = llm.get(key)
                if isinstance(val, list) and val:
                    out[key] = [str(v)[:400] for v in val][:6]
            for key in ("method", "summary"):
                if isinstance(llm.get(key), str) and llm[key].strip():
                    out[key] = llm[key].strip()[:600]
            out["source"] = "llm+local"
    return out


def compare_sources(sources: list[dict]) -> str:
    """把多篇文献的精读结果汇总成 Markdown 对比表。"""
    rows = ["| 编号 | 年份 | 标题 | 方法 | 数据集 | 主要发现 | 局限 |", "|---|---|---|---|---|---|---|"]
    for s in sources:
        a = s.get("analysis") or {}
        title = str(s.get("title") or "").replace("|", "/")[:60]
        rows.append("| {} | {} | {} | {} | {} | {} | {} |".format(
            s.get("id", ""), s.get("year") or "", title,
            str(a.get("method") or "—").replace("|", "/").replace("\n", " ")[:50],
            ", ".join(a.get("datasets") or [])[:40] or "—",
            "；".join(a.get("findings") or [])[:120].replace("|", "/") or "—",
            "；".join(a.get("limitations") or [])[:80].replace("|", "/") or "—",
        ))
    return "\n".join(rows) if len(rows) > 2 else "（暂无可对比的文献）"