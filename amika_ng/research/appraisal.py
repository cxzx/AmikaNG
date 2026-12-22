"""证据评价与研究规划（0.12.0）：系统综述筛选（PRISMA）、证据分级（GRADE 启发式）、下一步研究议程。

全部为可解释的规则/启发式实现（离线可用）；可选 router 参与条目筛选与议程润色，失败时自动退回规则。
"""
from __future__ import annotations

from typing import Optional


def _text_of(src: dict) -> str:
    parts = [str(src.get("title") or ""), str(src.get("abstract") or ""), str(src.get("venue") or "")]
    parts += [str(k) for k in (src.get("key_findings") or [])]
    parts += [str(t) for t in (src.get("tags") or [])]
    return " ".join(parts).lower()


def _match_terms(text: str, terms) -> list[str]:
    hits = []
    for t in terms or []:
        term = str(t).strip().lower()
        if term and term in text:
            hits.append(str(t).strip())
    return hits


def screen_sources(sources: list[dict], *, include=None, exclude=None, router=None) -> dict:
    """按纳入/排除关键词筛选文献（PRISMA 的 Screening 阶段）：返回每条的 decision/reason 与计数。"""
    include = [str(x) for x in (include or []) if str(x).strip()]
    exclude = [str(x) for x in (exclude or []) if str(x).strip()]
    rows = []
    for i, s in enumerate(sources or [], 1):
        sid = str(s.get("id") or f"S{i}")
        text = _text_of(s)
        ex_hits = _match_terms(text, exclude)
        if ex_hits:
            rows.append({"id": sid, "title": str(s.get("title") or ""), "decision": "exclude",
                         "reason": "命中排除词：" + "、".join(ex_hits)})
            continue
        if include:
            inc_hits = _match_terms(text, include)
            if not inc_hits:
                rows.append({"id": sid, "title": str(s.get("title") or ""), "decision": "exclude",
                             "reason": "未命中任何纳入词"})
                continue
            rows.append({"id": sid, "title": str(s.get("title") or ""), "decision": "include",
                         "reason": "命中纳入词：" + "、".join(inc_hits)})
        else:
            rows.append({"id": sid, "title": str(s.get("title") or ""), "decision": "include",
                         "reason": "通过标题/摘要初筛（无纳入词限制）"})
    n_inc = sum(1 for r in rows if r["decision"] == "include")
    n_exc = len(rows) - n_inc
    return {"test": "screen", "rows": rows, "total": len(rows), "included": n_inc, "excluded": n_exc,
            "include_terms": include, "exclude_terms": exclude,
            "conclusion": f"初筛 {len(rows)} 篇：纳入 {n_inc} 篇，排除 {n_exc} 篇"}


def format_screening(res: dict) -> str:
    lines = [f"文献筛选（PRISMA Screening）：{res.get('conclusion')}（纳入词={res.get('include_terms') or '—'}，排除词={res.get('exclude_terms') or '—'}）"]
    for r in res.get("rows") or []:
        flag = "✓ 纳入" if r["decision"] == "include" else "✗ 排除"
        lines.append(f"  - [{r['id']}] {r['title'][:60]} → {flag}（{r['reason']}）")
    return "\n".join(lines)


def prisma_flow(identified: int, *, duplicates: int = 0, screened: Optional[int] = None,
                excluded_title_abstract: int = 0, fulltext: Optional[int] = None,
                excluded_fulltext: int = 0, included: Optional[int] = None, reasons: Optional[dict] = None) -> dict:
    """PRISMA 2020 文献筛选流程计数：自动推导缺省环节数量并校验一致性。"""
    ident = max(0, int(identified))
    dup = max(0, int(duplicates))
    scr = int(screened) if screened is not None else ident - dup
    ex_ta = max(0, int(excluded_title_abstract))
    ft = int(fulltext) if fulltext is not None else scr - ex_ta
    ex_ft = max(0, int(excluded_fulltext))
    inc = int(included) if included is not None else ft - ex_ft
    warnings = []
    if ident - dup != scr:
        warnings.append("identified - duplicates 不等于 screened")
    if scr - ex_ta != ft:
        warnings.append("screened - excluded_title_abstract 不等于 fulltext")
    if ft - ex_ft != inc:
        warnings.append("fulltext - excluded_fulltext 不等于 included")
    if any(v < 0 for v in (scr, ft, inc)):
        warnings.append("流程数量出现负数，请检查输入")
    flow = {"identified": ident, "duplicates": dup, "screened": scr, "excluded_title_abstract": ex_ta,
            "fulltext": ft, "excluded_fulltext": ex_ft, "included": inc, "reasons": dict(reasons or {})}
    return {"test": "prisma", "flow": flow, "warnings": warnings, "ok": not warnings,
            "conclusion": f"PRISMA：识别 {ident} → 去重后 {scr} → 全文评估 {ft} → 最终纳入 {inc} 篇"}


def prisma_markdown(res: dict) -> str:
    f = res["flow"]
    L = [f"### PRISMA 文献筛选流程", "",
         f"- 识别（Identification）：数据库/检索记录 {f['identified']} 条；重复 {f['duplicates']} 条",
         f"- 初筛（Screening）：{f['screened']} 条；标题/摘要排除 {f['excluded_title_abstract']} 条",
         f"- 全文评估（Eligibility）：{f['fulltext']} 篇；全文排除 {f['excluded_fulltext']} 篇"]
    if f.get("reasons"):
        L.append("  - 排除原因：" + "；".join(f"{k}（{v}）" for k, v in f["reasons"].items()))
    L.append(f"- 纳入（Included）：{f['included']} 篇")
    if res.get("warnings"):
        L.append("")
        L.append("> ⚠ 流程数量不一致：" + "；".join(res["warnings"]))
    return "\n".join(L)


# ---------------------------------------------------------------------------- GRADE 式证据分级
_DESIGN_BASE = (
    (("rct", "randomized", "randomised", "随机对照", "干预实验", "experimental"), 4, "随机对照试验/实验"),
    (("cohort", "panel", "longitudinal", "quasi", "队列", "纵向", "准实验"), 3, "队列/纵向研究"),
    (("cross_sectional", "cross-sectional", "survey", "observational", "横断面", "调查", "观察性"), 2, "横断面/观察性研究"),
    (("case", "qualitative", "interview", "案例", "质性", "访谈"), 1, "案例/质性研究"),
    (("simulation", "modeling", "modelling", "模拟", "建模"), 1, "模拟/建模研究"),
)

_LEVELS = {4: ("high", "高"), 3: ("moderate", "中"), 2: ("low", "低"), 1: ("very_low", "很低"), 0: ("very_low", "很低")}


def _detect_design(src: dict) -> tuple[int, str]:
    an = src.get("analysis") if isinstance(src.get("analysis"), dict) else {}
    blob = " ".join(str(an.get(k) or "") for k in ("design", "design_type", "study_type", "method", "methods")).lower()
    blob += " " + _text_of(src)
    for keys, base, label in _DESIGN_BASE:
        if any(k in blob for k in keys):
            return base, label
    return 2, "未注明设计（按观察性研究保守估计）"


def grade_evidence(claim, sources: list[dict], *, alpha: float = 0.05) -> dict:
    """对一条论断做 GRADE 式证据 certainty 评级（start → 降级/升级 → 最终等级）。"""
    if isinstance(claim, dict):
        text = str(claim.get("claim") or claim.get("text") or "")
        support_ids = list(claim.get("support") or [])
        contradict_ids = list(claim.get("contradict") or [])
    else:
        text = str(claim or "")
        support_ids, contradict_ids = [], []
    by_id = {}
    for i, s in enumerate(sources or [], 1):
        by_id[str(s.get("id") or f"S{i}")] = s
    support = [by_id[i] for i in support_ids if i in by_id]
    contradict = [by_id[i] for i in contradict_ids if i in by_id]

    best_base, best_label = 0, "无直接证据"
    design_labels = []
    for s in support:
        b, lab = _detect_design(s)
        design_labels.append(f"{s.get('id', '')}:{lab}")
        if b > best_base:
            best_base, best_label = b, lab
    start = best_base if support else 0

    downgrades: list[str] = []
    upgrades: list[str] = []
    score = start
    if not support:
        downgrades.append("没有任何支持来源（无直接证据）")
    else:
        if len(support) == 1:
            downgrades.append("仅 1 个支持来源，存在精确性与重复性风险（-1）")
            score -= 1
        if contradict:
            downgrades.append(f"存在 {len(contradict)} 个相反证据，结果不一致（-1）")
            score -= 1
        unpublished = [s for s in support if str(s.get("venue") or "").lower() in ("arxiv", "preprint", "biorxiv", "medrxiv", "")]
        if len(unpublished) == len(support):
            downgrades.append("全部支持来源为预印本/未注明发表渠道，发表偏倚风险（-1）")
            score -= 1
        # 大效应升级
        big = 0
        for s in support:
            an = s.get("analysis") if isinstance(s.get("analysis"), dict) else {}
            for k in ("cohen_d", "effect_size", "smd", "d"):
                v = an.get(k)
                try:
                    if v is not None and abs(float(v)) >= 0.8:
                        big += 1
                except (TypeError, ValueError):
                    pass
        if big:
            upgrades.append(f"{big} 个支持来源报告大效应量（|d|≥0.8）（+1）")
            score += 1
        if len(support) >= 3 and not contradict:
            upgrades.append(f"{len(support)} 个独立来源结果一致（+1）")
            score += 1
    score = max(0, min(4, score))
    level, label = _LEVELS[score]
    rationale = (f"起始等级 {start}（最高研究设计：{best_label}）；" +
                 (f"降级：{'；'.join(downgrades)}；" if downgrades else "无降级；") +
                 (f"升级：{'；'.join(upgrades)}；" if upgrades else "无升级；") +
                 f"最终 {score}/4（{label}）。")
    return {"test": "grade", "claim": text[:200], "score": score, "max": 4, "certainty": level, "label": label,
            "start": start, "designs": design_labels, "downgrades": downgrades, "upgrades": upgrades,
            "n_support": len(support), "n_contradict": len(contradict), "rationale": rationale,
            "conclusion": f"证据确定性：{label}（{score}/4）— {rationale}"}


def grade_project(project) -> dict:
    """对项目全部论断逐条评级并汇总。"""
    rows = []
    for cl in project.claims:
        rows.append(grade_evidence(cl, project.sources))
    dist: dict[str, int] = {}
    for r in rows:
        dist[r["label"]] = dist.get(r["label"], 0) + 1
    avg = sum(r["score"] for r in rows) / len(rows) if rows else 0.0
    return {"test": "grade_project", "rows": rows, "distribution": dist, "mean_score": avg,
            "conclusion": f"共评级 {len(rows)} 条论断，平均证据确定性 {avg:.2f}/4；分布：{dist or '—'}"}


def grade_markdown(res: dict) -> str:
    L = [f"### 证据分级（GRADE 式）", "", f"{res['conclusion']}", ""]
    if res.get("rows"):
        L += ["| 论断 | 确定性 | 分数 | 依据 |", "|---|---|---|---|"]
        for r in res["rows"]:
            L.append(f"| {r['claim'][:60]} | {r['label']} | {r['score']}/4 | {r['rationale']} |")
        L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------------------- 研究议程
def next_questions(project, *, limit: int = 6, router=None) -> list[dict]:
    """根据台账缺口生成下一步研究议程：[{question, rationale, priority, kind}]。"""
    items: list[dict] = []
    seen: set = set()

    def add(q: str, why: str, prio: int, kind: str):
        q = q.strip()
        if not q or q in seen:
            return
        seen.add(q)
        items.append({"question": q, "rationale": why, "priority": int(prio), "kind": kind})

    for cl in project.claims:
        st = str(cl.get("status") or "unknown")
        text = str(cl.get("claim") or "")[:120]
        if st == "unknown":
            add(f"能否通过实验或系统检索验证：「{text}」？", "论断尚无任何证据支持（status=unknown）", 1, "verify_claim")
        elif st == "contested":
            add(f"哪些调节变量或方法差异可以解释「{text}」上的证据冲突？", "论断存在相反证据（status=contested）", 1, "resolve_conflict")
        elif st == "refuted":
            add(f"能否用新的独立研究检验被反对的论断「{text}」？", "论断被现有证据反对（status=refuted），需要确认证据强度", 2, "resolve_conflict")
        elif st == "supported" and len(cl.get("support") or []) <= 1:
            add(f"能否在独立样本中重复「{text}」的发现？", "仅由单一来源支持，需要独立重复", 2, "replicate")
    exp_hyp_ids: set = set()
    for e in project.experiments:
        for hid in (e.get("hypothesis_ids") or e.get("hypotheses") or []):
            exp_hyp_ids.add(str(hid))
        d = e.get("design") if isinstance(e.get("design"), dict) else {}
        if d.get("hypothesis_id"):
            exp_hyp_ids.add(str(d["hypothesis_id"]))
    for h in project.hypotheses:
        st = str(h.get("status") or "proposed")
        if st == "proposed" and str(h.get("id")) not in exp_hyp_ids:
            add(h.get("test_plan") or f"设计并实施检验假设 {h.get('id')} 的实验：{h.get('text')}",
                f"假设 {h.get('id')} 尚未有对应实验方案", 1, "test_hypothesis")
    if project.analyses and project.experiments:
        tested = str(project.question or "")[:60]
        add(f"将「{tested}」的现有结果推广到更大样本/更多场景时结论是否稳健？", "提升外部效度", 3, "generalize")
    if not project.sources:
        add(f"系统检索「{project.question}」相关文献并建立证据台账", "当前没有文献来源", 1, "literature")
    if not items:
        add(f"为「{project.question}」设计新的验证性实验并登记结果", "台账暂无待解决的证据缺口，转向增量验证", 3, "extend")
    items.sort(key=lambda x: (x["priority"], x["kind"]))
    return items[: max(1, int(limit))]


def agenda_markdown(items: list[dict]) -> str:
    if not items:
        return "（暂无研究议程）"
    lines = ["### 下一步研究议程", ""]
    for i, it in enumerate(items, 1):
        lines.append(f"{i}. [{it['kind']}] {it['question']}（优先级 {it['priority']}；依据：{it['rationale']}）")
    return "\n".join(lines)