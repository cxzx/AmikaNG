"""独立学术写作：把科研项目台账（文献、证据、假设、实验、统计结果）渲染成结构化学术报告，
并做启发式同行评议（自查清单：结构、样本量、效应量与置信区间、局限、引用、证据-结论一致性）。

报告内容严格来自项目里已核实的数据（文献摘要/分析结果/统计输出），不编造数字。
"""
from __future__ import annotations

import time

from . import design as design_mod
from . import literature as lit_mod
from . import paper as paper_mod


def _fmt_num(x) -> str:
    if x is None:
        return "—"
    if isinstance(x, float):
        return f"{x:.4g}"
    return str(x)


def format_result(r: dict) -> str:
    """把 stats.* 返回的分析结果渲染成一句中文结论（含统计量、p、效应量、置信区间）。"""
    if not isinstance(r, dict):
        return str(r)
    if r.get("error"):
        return f"无法分析：{r['error']}"
    t = r.get("test")
    if t == "welch_t":
        return (f"Welch 双样本 t 检验：M1={_fmt_num(r.get('mean1'))} (SD={_fmt_num(r.get('std1'))}, n={r.get('n1')})，"
                f"M2={_fmt_num(r.get('mean2'))} (SD={_fmt_num(r.get('std2'))}, n={r.get('n2')})，"
                f"均值差={_fmt_num(r.get('mean_diff'))}，95% CI {r.get('ci95_diff')}，t({r.get('df')})={_fmt_num(r.get('t'))}，"
                f"p={_fmt_num(r.get('p'))}（{r.get('p_text')}），Cohen's d={_fmt_num(r.get('cohen_d'))}（{r.get('effect_size_text')}）。{r.get('conclusion')}")
    if t in ("one_sample_t", "paired_t"):
        return (f"{'配对' if t == 'paired_t' else '单样本'} t 检验：均值={_fmt_num(r.get('mean'))}，差值={_fmt_num(r.get('mean_diff'))}，"
                f"95% CI {r.get('ci95')}，t({r.get('df')})={_fmt_num(r.get('t'))}，p={_fmt_num(r.get('p'))}（{r.get('p_text')}），"
                f"Cohen's d={_fmt_num(r.get('cohen_d'))}。{r.get('conclusion', '')}")
    if t == "anova_oneway":
        return (f"单因素方差分析（{r.get('groups')} 组，n={r.get('n')}）：F({r.get('df_between')},{r.get('df_within')})={_fmt_num(r.get('F'))}，"
                f"p={_fmt_num(r.get('p'))}（{r.get('p_text')}），η²={_fmt_num(r.get('eta_squared'))}，各组均值={r.get('means')}。{r.get('conclusion')}")
    if t == "chi_square":
        return (f"卡方独立性检验：χ²({r.get('df')})={_fmt_num(r.get('chi2'))}，p={_fmt_num(r.get('p'))}（{r.get('p_text')}），"
                f"Cramér's V={_fmt_num(r.get('cramers_v'))}，n={r.get('n')}。{r.get('conclusion')}" + (f" ⚠ {r.get('warning')}" if r.get("warning") else ""))
    if t in ("pearson", "spearman"):
        rho = r.get("rho") if t == "spearman" else r.get("r")
        return (f"{'Spearman 等级' if t == 'spearman' else 'Pearson'}相关（n={r.get('n')}）：r={_fmt_num(rho)}，R²={_fmt_num(r.get('r_squared'))}，"
                f"p={_fmt_num(r.get('p'))}（{r.get('p_text')}）。{r.get('conclusion')}")
    if t == "ols":
        coefs = "；".join(f"{c['name']}={c['coef']} (SE={c['se']}, t={c['t']}, p={c['p']})" for c in r.get("coefficients", []))
        return f"OLS 回归（n={r.get('n')}）：R²={r.get('r_squared')}，调整 R²={r.get('adj_r_squared')}，RMSE={r.get('rmse')}；系数：{coefs}。{r.get('conclusion')}"
    if t == "bootstrap":
        return f"Bootstrap（{r.get('n_boot')} 次重抽样）估计值={r.get('estimate')}，{int(float(r.get('confidence', 0.95)) * 100)}% CI [{r.get('ci_low')}, {r.get('ci_high')}]"
    if t == "describe":
        d = r.get("describe") or {}
        return f"描述统计：n={d.get('n')}，均值={d.get('mean')}，标准差={d.get('std')}，中位数={d.get('median')}，范围 [{d.get('min')}, {d.get('max')}]"
    if t in ("mann_whitney", "wilcoxon", "kruskal", "meta", "multiple", "sim_power", "grade", "grade_project", "screen", "prisma"):
        return str(r.get("conclusion") or "")
    # 兜底：自动描述
    return "；".join(f"{k}={_fmt_num(v)}" for k, v in r.items() if not isinstance(v, (dict, list)))


def _source_line(s: dict) -> str:
    a = s.get("analysis") or {}
    parts = [f"- **[{s.get('id')}] {s.get('title')}**（{s.get('year') or 'n.d.'}，{s.get('venue') or '未知来源'}）"]
    if a.get("summary"):
        parts.append(f"  - 摘要：{a['summary']}")
    if a.get("contributions"):
        parts.append("  - 贡献：" + "；".join(a["contributions"][:3]))
    if a.get("method"):
        parts.append(f"  - 方法：{a['method']}")
    if a.get("findings"):
        parts.append("  - 主要发现：" + "；".join(a["findings"][:4]))
    if a.get("limitations"):
        parts.append("  - 局限：" + "；".join(a["limitations"][:3]))
    if s.get("key_findings") and not a.get("findings"):
        parts.append("  - 要点：" + "；".join(str(k) for k in s["key_findings"][:4]))
    return "\n".join(parts)


def _group_by_theme(sources: list[dict]) -> list[tuple[str, list[str]]]:
    """按关键词重合度把文献分成主题簇（简单贪心）。"""
    clusters: list[dict] = []
    for s in sources:
        kws = set((s.get("analysis") or {}).get("keywords") or []) | set(s.get("tags") or [])
        placed = False
        for c in clusters:
            if kws & c["kws"]:
                c["ids"].append(s.get("id", ""))
                c["kws"] |= kws
                placed = True
                break
        if not placed:
            clusters.append({"ids": [s.get("id", "")], "kws": set(kws)})
    out = []
    for c in clusters:
        theme = "、".join(list(c["kws"])[:4]) or "未分类主题"
        out.append((theme, c["ids"]))
    return out


def build_report(project, *, include_log: bool = False) -> str:
    """把项目台账渲染成 Markdown 研究报告（纯本地、可复现、不编造）。"""
    d = project.data
    now = time.strftime("%Y-%m-%d %H:%M")
    L: list[str] = []
    L.append(f"# {project.title}")
    L.append("")
    L.append(f"> 领域：{d.get('field') or '未指定'} ｜ 项目 `{project.id}` ｜ 第 {d.get('round', 0)} 轮 ｜ 生成于 {now}")
    L.append("")
    L.append(f"**研究问题**：{project.question}")
    L.append("")
    scope = d.get("scope") or {}
    if scope.get("pico") or scope.get("sub_questions"):
        L.append("## 摘要")
        pico = scope.get("pico") or {}
        L.append("")
        L.append(f"本文围绕「{project.question}」展开，类型为 {scope.get('type_text') or scope.get('type') or '探索型'}。"
                 f"共纳入 {len(project.sources)} 篇文献，建立 {len(project.claims)} 条证据台账、{len(project.hypotheses)} 条可检验假设、"
                 f"{len(project.experiments)} 套实验方案、{len(project.analyses)} 项统计分析。")
        if scope.get("sub_questions"):
            L.append("")
            L.append("子问题：" + "；".join(str(x) for x in scope["sub_questions"][:5]))
        L.append("")
    if scope.get("pico"):
        pico = scope["pico"]
        L.append("## 1 研究问题与范围")
        L.append(f"- 类型：{scope.get('type_text') or scope.get('type', '')}")
        L.append(f"- P（对象）：{pico.get('population', '')}")
        L.append(f"- I/E（干预或暴露）：{pico.get('intervention_or_exposure', '')}")
        L.append(f"- C（对照）：{pico.get('comparison', '')}")
        L.append(f"- O（结局）：{pico.get('outcome', '')}")
        if scope.get("keywords"):
            L.append(f"- 关键词：{'、'.join(scope['keywords'])}")
        if scope.get("scope"):
            L.append(f"- 边界：{scope['scope']}")
        L.append("")
    else:
        L.append("## 1 研究问题与范围")
        L.append(f"- 研究问题：{project.question}")
        if d.get("field"):
            L.append(f"- 领域：{d['field']}")
        L.append("")

    L.append("## 2 文献综述")
    if project.sources:
        for s in project.sources:
            L.append(_source_line(s))
        L.append("")
        L.append("### 2.1 文献对比")
        L.append(paper_mod.compare_sources(project.sources))
        L.append("")
        clusters = _group_by_theme(project.sources)
        if clusters:
            L.append("### 2.2 主题归纳")
            for theme, ids in clusters:
                L.append(f"- **{theme}**：涉及 {', '.join(f'[{i}]' for i in ids)}")
            L.append("")
    else:
        L.append("（尚未检索/录入文献。）")
        L.append("")

    L.append("## 3 证据台账（论断—证据对照）")
    if project.claims:
        L.append("| 编号 | 论断 | 状态 | 支持来源 | 反对来源 | 置信度 |")
        L.append("|---|---|---|---|---|---|")
        for c in project.claims:
            L.append(f"| {c.get('id')} | {c.get('claim')} | {c.get('status')} | {', '.join(c.get('support') or []) or '—'} | {', '.join(c.get('contradict') or []) or '—'} | {c.get('confidence')} |")
        L.append("")
        L.append("> 状态：supported=有文献支持；contested=证据冲突；refuted=被反对；unknown=尚无证据。")
        L.append("")
    else:
        L.append("（尚未建立证据台账：可对文献执行精读后自动生成，或手动 `research claim` 录入。）")
        L.append("")

    L.append("## 4 研究假设")
    if project.hypotheses:
        for h in project.hypotheses:
            L.append(f"- **{h.get('id')}**（优先级 {h.get('priority', 1)}，状态 {h.get('status')}）：{h.get('text')}")
            if h.get("null"):
                L.append(f"  - 原假设：{h['null']}")
            if h.get("rationale"):
                L.append(f"  - 依据：{h['rationale']}")
            if h.get("predicted"):
                L.append(f"  - 可观测预测：{h['predicted']}")
            if h.get("test_plan"):
                L.append(f"  - 检验方式：{h['test_plan']}")
        L.append("")
    else:
        L.append("（尚未提出假设。）")
        L.append("")

    L.append("## 5 实验设计")
    if project.experiments:
        for e in project.experiments:
            L.append(design_mod.design_to_markdown(e.get("design") or {}))
            L.append("")
    else:
        L.append("（尚未设计实验。）")
        L.append("")

    L.append("## 6 数据分析结果")
    if project.analyses:
        for a in project.analyses:
            res = a.get("result") or {}
            if isinstance(res, dict) and "runs" in res:  # research.analyze 的复合结果
                L.append(f"- **{a.get('id')} {a.get('title')}**：{res.get('summary_line') or ''}")
                for line in res.get("lines") or []:
                    L.append(f"  - {line}")
            elif isinstance(res, dict) and isinstance(res.get("results"), list) and res.get("results") and isinstance(res["results"][0], dict) and "test" in res["results"][0]:
                L.append(f"- **{a.get('id')} {a.get('title')}**")
                for sub in res["results"]:
                    L.append(f"  - {format_result(sub)}")
            else:
                L.append(f"- **{a.get('id')} {a.get('title')}**：{format_result(res)}")
        L.append("")
    else:
        L.append("（尚无统计分析：可用 `research stats` / `research analyze <数据文件>` 对数据进行 Welch t、ANOVA、卡方、相关、回归等检验。）")
        L.append("")

    L.append("## 7 讨论与局限")
    unsupported = [c for c in project.claims if c.get("status") == "unknown"]
    contested = [c for c in project.claims if c.get("status") == "contested"]
    if contested:
        L.append("- **证据冲突**：" + "；".join(f"{c.get('id')}「{c.get('claim')}」" for c in contested) + " —— 需进一步实验或更大样本澄清。")
    if unsupported:
        L.append("- **证据缺口**：" + "；".join(f"{c.get('id')}「{c.get('claim')}」" for c in unsupported) + " —— 目前没有支持/反对来源。")
    lims = []
    for s in project.sources:
        for lm in (s.get("analysis") or {}).get("limitations") or []:
            if lm not in lims:
                lims.append(lm)
    if lims:
        L.append("- **文献自述局限**：" + "；".join(l[:120] for l in lims[:5]))
    if not contested and not unsupported and not lims:
        L.append("- 目前证据与局限记录较少，结论需谨慎。")
    if any(c.get("status") in ("supported", "contested") for c in project.claims):
        L.append("- **因果性提醒**：相关性证据不能直接推断因果，因果结论需随机对照实验或准实验设计支持。")
    L.append("")

    L.append("## 8 结论与下一步")
    nexts = []
    if not project.sources:
        nexts.append("检索并精读相关文献（`research lit <关键词>` / `research paper <文件或文本>`）。")
    tested = any(e.get("status") == "done" for e in project.experiments)
    if project.hypotheses and not project.experiments:
        nexts.append("为最高优先级假设设计实验（`research design`）。")
    if not project.analyses:
        nexts.append("收集数据后运行统计分析（`research analyze <csv>`）并报告效应量与置信区间。")
    if project.hypotheses and project.experiments and not tested:
        nexts.append("按实验方案采集数据并执行预注册的统计分析。")
    for c in contested:
        nexts.append(f"针对冲突论断 {c.get('id')} 补充关键实验或更大样本研究。")
    nexts.append("将本轮结论与新的研究日志合并后开启下一轮研究（`research run`）。")
    for i, n in enumerate(nexts, 1):
        L.append(f"{i}. {n}")
    L.append("")

    L.append("## 9 参考文献")
    L.append(lit_mod.references_markdown(project.sources))
    L.append("")
    if include_log and d.get("log"):
        L.append("## 附录：研究日志")
        for lg in d["log"][-30:]:
            L.append(f"- [{time.strftime('%m-%d %H:%M', time.localtime(lg.get('ts', 0)))}] {lg.get('action')}: {lg.get('detail', '')}")
        L.append("")
    return "\n".join(L)


# 兼容别名
def write_research_report(project, *, include_log: bool = True) -> str:
    return build_report(project, include_log=include_log)


def peer_review(text: str) -> dict:
    """启发式同行评议：按科研写作检查清单打分并列出问题。"""
    s = str(text or "")
    checks = [
        ("摘要", bool(_has_heading(s, ("摘要", "abstract")))),
        ("引言/研究问题", bool(_has_heading(s, ("研究问题", "引言", "introduction"))) or "研究问题" in s),
        ("文献综述", "文献综述" in s or "related work" in s.lower()),
        ("方法/实验设计", any(k in s for k in ("实验设计", "方法", "method"))),
        ("结果与统计分析", any(k in s for k in ("结果", "results")) and any(k in s for k in ("p=", "p =", "p<", "p <"))),
        ("效应量/置信区间", any(k in s.lower() for k in ("cohen", "效应量", "ci", "置信区间", "r²", "r2", "eta", "η²", "cramér"))),
        ("样本量报告", any(k in s for k in ("n=", "n =", "样本量", "N="))),
        ("局限", "局限" in s or "limitation" in s.lower()),
        ("参考文献", "参考文献" in s or "references" in s.lower()),
        ("可复现/下一步", any(k in s for k in ("下一步", "可复现", "预注册"))),
    ]
    passed = [name for name, ok in checks if ok]
    missing = [name for name, ok in checks if not ok]
    score = int(round(100 * len(passed) / len(checks)))
    issues = []
    if not _has_heading(s, ("摘要", "abstract")):
        issues.append("缺少摘要：用 3-5 句话写清问题、方法、主要结果与结论。")
    if any(k in s for k in ("显著",)) and "p=" not in s and "p =" not in s:
        issues.append("声称显著但未给出统计量与精确 p 值。")
    if "p<0.05" in s.replace(" ", "") and not any(k in s.lower() for k in ("cohen", "效应量", "ci", "置信区间")):
        issues.append("只报 p<0.05 不够：请补充效应量与置信区间。")
    if not _has_heading(s, ("局限", "limitation")):
        issues.append("缺少局限讨论：说明设计、样本、测量与外部效度威胁。")
    if not ("参考文献" in s or "references" in s.lower()):
        issues.append("缺少参考文献。")
    verdict = "大修" if score < 60 else ("小修" if score < 85 else ("接收（格式层面）" if score < 100 else "完整"))
    return {"score": score, "passed": passed, "missing": missing, "issues": issues, "verdict": verdict,
            "checklist": [{"item": n, "ok": ok} for n, ok in checks]}


def _has_heading(text: str, names: tuple) -> bool:
    low = text.lower()
    return any(f"# {n}" in low or f"## {n}" in low or f"\n{n}" in low or f"**{n}**" in low for n in names)


def outline_paper(question: str = "") -> list[dict]:
    """学术论文写作大纲（IMRaD）。"""
    q = f"围绕「{question}」" if question else ""
    return [
        {"section": "Title", "hint": "一句话点出研究问题与主要结论（≤20 字）"},
        {"section": "Abstract", "hint": f"{q}：背景一句→问题一句→方法两句→主要结果（含统计量）→结论一句"},
        {"section": "1 Introduction", "hint": "研究背景 → 已有工作与缺口（引用）→ 本文问题与贡献（3 点）"},
        {"section": "2 Related Work", "hint": "按主题而非按时间综述；比较异同并指出空白"},
        {"section": "3 Method", "hint": "设计类型、变量、参与者、材料/仪器、流程、预注册信息"},
        {"section": "4 Results", "hint": "先描述统计，再推断统计（效应量 + 95%CI + 精确 p）；报告所有结局（含阴性结果）"},
        {"section": "5 Discussion", "hint": "解释结果、与文献比较、机制推测需标明推测"},
        {"section": "6 Limitations", "hint": "设计、样本、测量、外部效度、统计效度"},
        {"section": "7 Conclusion", "hint": "两句话：做了什么，发现了什么（不夸大）"},
        {"section": "References", "hint": "统一 APA/GB 格式，可用 research bib 自动生成"},
    ]