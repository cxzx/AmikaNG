"""学术论文写作（0.12.0）：从科研台账生成 IMRaD 初稿、中英双语摘要、LaTeX/BibTeX 导出、投稿前自查、审稿回复。

原则与 writer.build_report 一致：所有事实、数字、引用都只来自台账（不编造）；可选接入 router 做摘要润色/
英文摘要翻译/审稿回复草拟，无 router 时走离线模板，全流程仍可用。
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Optional

from . import writer as _writer
from .citations import source_key_map, to_bibtex, references_with_keys, verify_citations


# ---------------------------------------------------------------------------- 可选 router 调用
def _router_ask(router, prompt: str, *, max_tokens: int = 700) -> str:
    if router is None:
        return ""
    try:
        if not hasattr(router, "chat"):
            return ""
        msgs = [
            {"role": "system", "content": "你是严谨的学术写作助手。只依据用户提供的要点写作或翻译，不编造文献、数据或数字。"},
            {"role": "user", "content": prompt},
        ]
        res = router.chat(msgs, max_tokens=max_tokens)
        if isinstance(res, str):
            return res.strip()
        if isinstance(res, dict):
            for k in ("content", "text", "answer"):
                if isinstance(res.get(k), str) and res[k].strip():
                    return res[k].strip()
            ch = res.get("choices")
            if isinstance(ch, list) and ch:
                msg = ch[0].get("message") if isinstance(ch[0], dict) else None
                if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                    return msg["content"].strip()
    except Exception:
        return ""
    return ""


def _claim_counts(project) -> dict:
    c = {"supported": 0, "contested": 0, "refuted": 0, "unknown": 0}
    for cl in project.claims:
        st = str(cl.get("status") or "unknown")
        c[st] = c.get(st, 0) + 1
    return c



# ---------------------------------------------------------------------------- 双语摘要
def abstract_bilingual(project, *, router=None) -> dict:
    """生成中英双语摘要：中文由台账事实拼装；英文优先用 router 翻译，否则用离线英文模板。"""
    d = project.data
    cc = _claim_counts(project)
    top = ""
    sup = [c for c in project.claims if c.get("status") == "supported"]
    if sup:
        best = max(sup, key=lambda c: float(c.get("confidence") or 0))
        top = str(best.get("claim") or "")
    zh_parts = [
        f"目的：围绕「{project.question}」这一问题展开研究",
        f"方法：基于 {len(project.sources)} 篇文献建立证据台账（{len(project.claims)} 条论断：支持 {cc['supported']}、冲突 {cc['contested']}、反对 {cc['refuted']}、待证 {cc['unknown']}），"
        f"提出 {len(project.hypotheses)} 条可检验假设，设计 {len(project.experiments)} 套实验方案，完成 {len(project.analyses)} 项统计分析",
        "结果：" + (f"证据支持的核心论断为「{top}」" if top else "目前尚未形成获得文献一致支持的论断"),
        f"结论：当前证据整体置信度（台账综合）为 {_conservative_certainty(project)}，后续需通过针对性实验与更多独立证据进一步检验",
    ]
    zh = "。".join(zh_parts) + "。"
    en = ""
    src = "template"
    if router is not None:
        en = _router_ask(router, "Translate the following Chinese academic abstract into concise academic English. "
                                 "Output only the English abstract.\n\n" + zh, max_tokens=400)
        if en:
            src = "router"
    if not en:
        en = (f"Objective: This study addresses the research question \"{project.question}\". "
              f"Methods: Based on {len(project.sources)} literature sources, we built an evidence ledger of {len(project.claims)} claims "
              f"({cc['supported']} supported, {cc['contested']} contested, {cc['refuted']} refuted, {cc['unknown']} unverified), "
              f"proposed {len(project.hypotheses)} testable hypotheses, designed {len(project.experiments)} experiments, "
              f"and completed {len(project.analyses)} statistical analyses. "
              f"Results: " + (f"The supported core claim is \"{top}\". " if top else "No consistently supported claim has been established yet. ") +
              "Conclusion: The current synthesis should be further validated by targeted experiments and independent replication.")
    return {"zh": zh, "en": en, "source": src}


def _conservative_certainty(project) -> str:
    cc = _claim_counts(project)
    total = sum(cc.values())
    if total == 0:
        return "尚无证据"
    if cc["supported"] >= 3 and cc["contested"] == 0 and len(project.sources) >= 5:
        return "中等偏上"
    if cc["supported"] >= 1 and cc["contested"] <= cc["supported"]:
        return "中等偏低"
    return "低"


# ---------------------------------------------------------------------------- IMRaD 初稿
def _analysis_line(a: dict) -> str:
    res = a.get("result") or {}
    if isinstance(res, dict) and "runs" in res:
        lines = [f"{a.get('id')} {a.get('title')}：{res.get('summary_line') or ''}"]
        lines += [f"  - {ln}" for ln in (res.get("lines") or [])]
        return "\n".join(lines)
    if isinstance(res, dict) and isinstance(res.get("results"), list) and res.get("results") and isinstance(res["results"][0], dict) and "test" in res["results"][0]:
        lines = [f"{a.get('id')} {a.get('title')}："]
        lines += [f"  - {_writer.format_result(sub)}" for sub in res["results"]]
        return "\n".join(lines)
    return f"{a.get('id')} {a.get('title')}：{_writer.format_result(res)}"


def draft_paper(project, *, router=None, title: Optional[str] = None) -> dict:
    """从项目台账生成结构化论文初稿（IMRaD）：Introduction / Methods / Results / Discussion / Conclusion / References。"""
    d = project.data
    scope = d.get("scope") or {}
    km = source_key_map(project.sources)
    cited: list[str] = []

    def c(sids) -> str:
        if isinstance(sids, str):
            sids = [sids]
        keys = [km[s] for s in sids if s in km]
        for k in keys:
            if k not in cited:
                cited.append(k)
        return (" [@" + "; @".join(keys) + "]") if keys else ""

    the_title = str(title or project.title or "未命名研究").strip()
    cc = _claim_counts(project)
    ab = abstract_bilingual(project, router=router)

    keywords = [str(k) for k in (scope.get("keywords") or []) if str(k).strip()]
    if not keywords:
        if d.get("field"):
            keywords.append(str(d["field"]))
        for w in re.findall(r"[A-Za-z][A-Za-z\-]{2,}|[\u4e00-\u9fff]{2,}", the_title):
            if w not in keywords:
                keywords.append(w)
            if len(keywords) >= 5:
                break

    sections: dict[str, str] = {}

    # ---------------------------------------------------------------- Introduction
    intro = [f"本研究聚焦的研究问题是：{project.question}。"]
    if d.get("field"):
        intro.append(f"该问题属于「{d['field']}」领域。")
    pico = scope.get("pico") or {}
    if pico:
        intro.append("研究对象与范围（PICO）：" + "；".join(
            f"{label}{pico.get(key, '')}" for key, label in
            (("population", "对象="), ("intervention_or_exposure", "干预/暴露="), ("comparison", "对照="), ("outcome", "结局="))
            if pico.get(key)) + "。")
    if project.sources:
        lit = []
        for s in project.sources[:12]:
            au = (s.get("authors") or [""])[0]
            who = (str(au).split()[0].strip(",.;") if str(au).strip() else "相关研究")
            yr = s.get("year") or "n.d."
            kf = (s.get("key_findings") or [""])[0] if s.get("key_findings") else ""
            gist = str(kf or s.get("title") or "")[:160]
            lit.append(f"- {who}（{yr}）指出：{gist}{c(s.get('id'))}。")
        intro.append("已有研究进展如下：\n" + "\n".join(lit))
    else:
        intro.append("目前尚未录入文献来源，引言的文献综述部分有待补充。")
    gaps = []
    if cc.get("unknown"):
        gaps.append(f"{cc['unknown']} 条论断尚无证据支撑")
    if cc.get("contested"):
        gaps.append(f"{cc['contested']} 条论断存在证据冲突")
    if cc.get("refuted"):
        gaps.append(f"{cc['refuted']} 条论断被证据反对")
    if gaps:
        intro.append("综上，现有证据仍存在以下空白：" + "；".join(gaps) + "。针对这些空白，本研究提出以下假设：")
    if project.hypotheses:
        intro.append("\n".join(f"- {h.get('id')}：{h.get('text')}" for h in project.hypotheses[:8]))
    else:
        intro.append("本研究据此提出研究假设（待补充）。")
    sections["Introduction"] = "\n\n".join(intro)

    # ---------------------------------------------------------------- Methods
    methods = []
    if project.experiments:
        methods.append("研究设计：")
        for e in project.experiments:
            body = e.get("design") if isinstance(e.get("design"), dict) else {}
            dm = str(body.get("design_type") or body.get("title") or "实验")
            if body:
                bullets = [f"- {dm}（{e.get('id')}，状态 {e.get('status')}）"]
                for k in ("design_type", "sample_size", "population", "randomization", "blinding", "control", "statistical_plan", "analysis_plan", "primary_outcome"):
                    v = body.get(k)
                    if isinstance(v, (str, int, float)) and str(v).strip():
                        bullets.append(f"  - {k}: {v}")
                methods.append("\n".join(bullets) if len(bullets) > 1 else bullets[0])
            else:
                methods.append(f"- {dm}（{e.get('id')}，状态 {e.get('status')}）")
    else:
        methods.append("实验设计：本研究尚未登记实验方案（待补充）。")
    if project.analyses:
        methods.append("数据分析：")
        for a in project.analyses:
            r = a.get("result") or {}
            test = r.get("test") if isinstance(r, dict) else ""
            path = a.get("data_path") or ""
            methods.append(f"- {a.get('id')} {a.get('title')}（方法：{test or '见结果'}；数据文件：{path or '—'}）")
    else:
        methods.append("数据分析：尚未开展统计分析。")
    methods.append("分析工具：全部统计分析由 AmikaNG 独立科研引擎（纯本地实现）完成，报告效应量、置信区间与检验方法；"
                   "本研究生成的所有引用均来自项目文献台账。")
    sections["Methods"] = "\n\n".join(methods)

    # ---------------------------------------------------------------- Results
    results = []
    if project.analyses:
        results.append("统计分析结果：\n" + "\n".join("- " + _analysis_line(a) for a in project.analyses))
    else:
        results.append("统计分析结果：目前尚无统计分析结果（待补充）。")
    if project.claims:
        rows = ["| 编号 | 论断 | 证据状态 | 支持来源 | 反对来源 | 置信度 |", "|---|---|---|---|---|---|"]
        for cl in project.claims:
            sids = (cl.get("support") or []) + (cl.get("contradict") or [])
            refs = "".join(f" {c(sid)}" for sid in sids if sid in km)
            rows.append(f"| {cl.get('id')} | {cl.get('claim')} | {cl.get('status')} | "
                        f"{', '.join(cl.get('support') or []) or '—'} | {', '.join(cl.get('contradict') or []) or '—'} | {cl.get('confidence')} |")
        table = "\n".join(rows)
        # 去重引用行：在表格后注明来源
        cite_keys_here = [km[sid] for cl in project.claims for sid in (cl.get("support") or []) + (cl.get("contradict") or []) if sid in km]
        uniq = []
        for k in cite_keys_here:
            if k not in uniq:
                uniq.append(k)
        results.append("证据台账汇总：\n" + table + ("\n\n论断证据来源：[" + "; @".join("@" + k for k in uniq) + "]" if uniq else ""))
    else:
        results.append("证据台账：尚未建立论断—证据对照。")
    sections["Results"] = "\n\n".join(results)

    # ---------------------------------------------------------------- Discussion
    disc = []
    sup = [c_ for c_ in project.claims if c_.get("status") == "supported"]
    if sup:
        disc.append("本研究获得证据支持的论断包括：" + "；".join(f"「{c_.get('claim')}」（置信度 {c_.get('confidence')}）" for c_ in sup[:6]) + "。")
    ct = [c_ for c_ in project.claims if c_.get("status") == "contested"]
    if ct:
        disc.append("存在证据冲突、需要进一步研究的论断：" + "；".join(f"「{c_.get('claim')}」" for c_ in ct[:6]) + "。")
    if project.hypotheses:
        disc.append("假设检验状态：\n" + "\n".join(
            f"- {h.get('id')}（{h.get('status')}）：{h.get('text')}" + (f"；预测：{h.get('predicted')}" if h.get("predicted") else "")
            for h in project.hypotheses[:8]))
    limitations = []
    if len(project.sources) < 5:
        limitations.append(f"纳入文献数量有限（n={len(project.sources)}），可能存在检索偏倚")
    single = [c_.get("id") for c_ in sup if len(c_.get("support") or []) <= 1]
    if single:
        limitations.append(f"部分论断仅由单一来源支持（{', '.join(single[:5])}），结论稳健性有待独立重复验证")
    if not project.experiments:
        limitations.append("尚未开展实证实验，结论主要基于文献证据综合")
    if not project.analyses:
        limitations.append("尚未进行定量统计分析")
    if cc.get("contested"):
        limitations.append("纳入研究中存在结论不一致，异质性来源尚不明确")
    limitations.append("本初稿由 AmikaNG 基于项目台账自动生成，最终定稿需作者逐条核对原始文献与数据")
    disc.append("研究局限：\n" + "\n".join(f"- {x}；" for x in limitations))
    proposed = [h for h in project.hypotheses if str(h.get("status")) == "proposed"]
    if proposed:
        disc.append("未来工作：优先检验尚未验证的假设 " + "、".join(str(h.get("id")) for h in proposed[:6]) + "，并针对证据冲突之处设计对照实验。")
    sections["Discussion"] = "\n\n".join(disc)

    # ---------------------------------------------------------------- Conclusion
    concl = (f"本研究围绕「{project.question}」整合了 {len(project.sources)} 篇文献、{len(project.claims)} 条证据论断与 "
             f"{len(project.analyses)} 项统计分析。" + (f"现有证据支持「{sup[0].get('claim')}」" if sup else "现有证据尚不足以得出确定性结论") +
             f"。总体证据强度为「{_conservative_certainty(project)}」，后续需要更多高质量实验与独立重复研究加以确认。")
    sections["Conclusion"] = concl

    # ---------------------------------------------------------------- References
    sections["References"] = references_with_keys(project.sources)

    keywords_line = "、".join(keywords[:6]) if keywords else "—"
    md_parts = [
        f"# {the_title}", "",
        f"> 领域：{d.get('field') or '未指定'} ｜ 项目 `{project.id}` ｜ 第 {d.get('round', 0)} 轮 ｜ 论文初稿（IMRaD） ｜ 生成于 {time.strftime('%Y-%m-%d %H:%M')}", "",
        "## 摘要", "",
        ab["zh"], "",
        "**关键词**：" + keywords_line, "",
        "## Abstract", "",
        ab["en"], "",
        "**Keywords**: " + ", ".join(keywords[:6] if keywords else ["—"]), "",
        "## 1 Introduction", "", sections["Introduction"], "",
        "## 2 Methods", "", sections["Methods"], "",
        "## 3 Results", "", sections["Results"], "",
        "## 4 Discussion", "", sections["Discussion"], "",
        "## 5 Conclusion", "", sections["Conclusion"], "",
        "## References", "", sections["References"], "",
    ]
    md = "\n".join(md_parts)
    verification = verify_citations(md, project.sources)
    return {
        "title": the_title, "markdown": md, "sections": sections,
        "abstract_zh": ab["zh"], "abstract_en": ab["en"], "abstract_source": ab["source"],
        "keywords": keywords[:6], "citations": cited, "verification": verification,
        "words": len(re.findall(r"[\u4e00-\u9fff]|[A-Za-z]+", md)),
    }


# ---------------------------------------------------------------------------- Markdown → LaTeX
_LATEX_ESC = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
              "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\^{}"}


def _esc_tex(s: str) -> str:
    return "".join(_LATEX_ESC.get(ch, ch) for ch in str(s or ""))


_INLINE_RE = re.compile(r"(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`|\[@[^\[\]\n]+\]|\[[^\]\n]+\]\([^)\s]+\))")


def _inline_tex(text: str) -> str:
    """行内 Markdown → LaTeX：**粗体**、*斜体*、`代码`、[@key] → \\citep{key}、[文字](url)。"""
    out = []
    pos = 0
    for m in _INLINE_RE.finditer(text):
        out.append(_esc_tex(text[pos:m.start()]))
        tok = m.group(0)
        if tok.startswith("**"):
            out.append(r"\textbf{" + _esc_tex(tok[2:-2]) + "}")
        elif tok.startswith("`"):
            out.append(r"\texttt{" + _esc_tex(tok[1:-1]) + "}")
        elif tok.startswith("[@"):
            keys = [k.strip().lstrip("@") for k in re.split(r"[;,]", tok[1:-1]) if k.strip().lstrip("@")]
            out.append(r"\citep{" + ",".join(keys) + "}")
        elif tok.startswith("["):
            mm = re.match(r"\[([^\]\n]+)\]\(([^)\s]+)\)", tok)
            if mm:
                out.append(r"\href{" + mm.group(2) + "}{" + _esc_tex(mm.group(1)) + "}")
            else:
                out.append(_esc_tex(tok))
        else:
            out.append(r"\emph{" + _esc_tex(tok[1:-1]) + "}")
        pos = m.end()
    out.append(_esc_tex(text[pos:]))
    return "".join(out)


def _table_tex(rows: list[str]) -> str:
    cells_rows = []
    for r in rows:
        s = r.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        cells = [c.strip() for c in s.split("|")]
        if all(re.match(r"^:?-{2,}:?$", c or "-") for c in cells) and any(c for c in cells):
            continue
        cells_rows.append(cells)
    if not cells_rows:
        return ""
    ncol = max(len(r) for r in cells_rows)
    spec = "l" * ncol
    lines = [r"\begin{tabular}{" + spec + "}", r"\toprule"]
    for i, r in enumerate(cells_rows):
        r = r + [""] * (ncol - len(r))
        lines.append(" & ".join(_inline_tex(c.replace("**", "")) for c in r) + r" \\")
        if i == 0:
            lines.append(r"\midrule")
    lines += [r"\bottomrule", r"\end{tabular}"]
    return "\n".join(lines)


def markdown_to_latex(md: str, *, doc_class: str = "ctexart", title: str = "", author: str = "AmikaNG",
                      bib_file: Optional[str] = None, date: Optional[str] = None) -> str:
    """把 Markdown 稿件转换为可编译的 LaTeX 文稿（支持标题/小节/列表/表格/引用/粗斜体/[@key]→\\citep）。"""
    text = str(md or "").replace("\r\n", "\n")
    lines = text.split("\n")
    body: list[str] = []
    doc_title = title
    i = 0
    n = len(lines)
    env: Optional[str] = None  # itemize / enumerate / quote / abstract
    in_abstract = False

    def close_env():
        nonlocal env, in_abstract
        if env:
            body.append(r"\end{" + env + "}")
            if env == "abstract":
                in_abstract = False
            env = None

    while i < n:
        raw = lines[i]
        line = raw.rstrip()
        # 表格
        if line.strip().startswith("|") and i + 1 < n and lines[i + 1].strip().startswith("|"):
            close_env()
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            body.append(_table_tex(rows))
            body.append("")
            continue
        # 标题
        hm = re.match(r"^(#{1,4})\s+(.*)$", line)
        if hm:
            close_env()
            level = len(hm.group(1))
            htext = hm.group(2).strip()
            if level == 1 and not doc_title:
                doc_title = htext
                i += 1
                continue
            low = htext.lower()
            if level <= 2 and (low in ("摘要", "abstract", "abstract（摘要）")):
                body.append(r"\begin{abstract}")
                env = "abstract"
                i += 1
                continue
            # 去掉 "1 " 之类编号前缀（LaTeX 自动编号）
            htext_clean = re.sub(r"^\d+(?:\.\d+)*\s+", "", htext)
            cmd = {1: "section", 2: "section", 3: "subsection", 4: "subsubsection"}[level]
            body.append("\\" + cmd + "{" + _esc_tex(htext_clean) + "}")
            body.append("")
            i += 1
            continue
        # 引用块
        if line.startswith(">"):
            if env != "quote":
                close_env()
                body.append(r"\begin{quote}")
                env = "quote"
            body.append(_inline_tex(line.lstrip("> ").strip()))
            i += 1
            continue
        # 列表
        bm = re.match(r"^\s*[-*]\s+(.*)$", line)
        om = re.match(r"^\s*\d+[.)]\s+(.*)$", line)
        if bm or om:
            want = "itemize" if bm else "enumerate"
            if env != want:
                close_env()
                body.append(r"\begin{" + want + "}")
                env = want
            body.append(r"\item " + _inline_tex((bm or om).group(1)))
            i += 1
            continue
        if line.strip() in ("---", "***", "___"):
            close_env()
            body.append(r"\par\noindent\rule{\linewidth}{0.4pt}")
            i += 1
            continue
        if not line.strip():
            i += 1
            continue
        # 普通段落
        if env not in ("itemize", "enumerate", "quote"):
            close_env()
        body.append(_inline_tex(line.strip()))
        body.append("")
        i += 1
    close_env()

    has_cjk = bool(re.search(r"[\u4e00-\u9fff]", text))
    if doc_class == "ctexart":
        preamble = [r"\documentclass[UTF8]{ctexart}"]
    else:
        preamble = [r"\documentclass[11pt]{article}"]
        if has_cjk:
            preamble.append(r"\usepackage[UTF8]{ctex}")
    preamble += [
        r"\usepackage[margin=2.5cm]{geometry}",
        r"\usepackage{amsmath,amssymb}",
        r"\usepackage{graphicx}",
        r"\usepackage{booktabs}",
        r"\usepackage{array}",
        r"\usepackage[round]{natbib}",
        r"\usepackage[hidelinks]{hyperref}",
        r"\title{" + _esc_tex(doc_title or "Untitled") + "}",
        r"\author{" + _esc_tex(author) + "}",
        r"\date{" + _esc_tex(date or time.strftime("%Y-%m-%d")) + "}",
    ]
    tail = []
    if bib_file:
        stem = str(bib_file)
        if stem.lower().endswith(".bib"):
            stem = stem[:-4]
        tail += [r"\bibliographystyle{plainnat}", r"\bibliography{" + stem + "}"]
    doc = "\n".join(preamble + [r"\begin{document}", r"\maketitle", ""] + body + [""] + tail + [r"\end{document}", ""])
    return doc


# ---------------------------------------------------------------------------- 投稿前自查
def submission_checklist(project, manuscript: Optional[str] = None) -> dict:
    """投稿前自查清单：结构、摘要、关键词、引用、统计报告规范、声明与局限性等。"""
    md = manuscript if manuscript is not None else draft_paper(project)["markdown"]
    low = md.lower()
    items: list[dict] = []

    def add(item: str, ok: bool, detail: str = "", optional: bool = False):
        items.append({"item": item, "ok": bool(ok), "detail": detail, "optional": optional})

    title = project.title or ""
    add("标题长度适中（5–120 字符）", 5 <= len(title) <= 120, f"当前 {len(title)} 字符")
    add("研究问题明确", len(str(project.question or "").strip()) >= 10, f"当前 {len(str(project.question or '').strip())} 字符")
    add("摘要完整（≥120 字符）", len(str(_section_text(md, "摘要") or _section_text(md, "Abstract"))) >= 120)
    add("关键词 3–6 个", 3 <= len([k for k in re.split(r"[、,，;；]\s*", _keywords_line(md)) if k.strip() and k.strip() != "—"]) <= 6)
    add("IMRaD 结构齐全（引言/方法/结果/讨论）", all(k in low for k in ("introduction", "methods", "results", "discussion")))
    add("文献来源 ≥5 篇", len(project.sources) >= 5, f"当前 {len(project.sources)} 篇")
    ver = verify_citations(md, project.sources)
    add("正文引用均能在文献表中找到（无幽灵引用）", ver["ok"], f"缺失 {len(ver['missing'])} 个：{', '.join(ver['missing'][:5])}")
    add("参考文献含作者与年份", len(project.sources) >= 1 and any(s.get("authors") for s in project.sources) and any(s.get("year") for s in project.sources))
    add("统计分析报告了 p 值", ("p=" in low) or ("p<" in low) or ("p>=" in low) or bool(project.analyses))
    add("报告效应量与置信区间", ("效应量" in md) or ("cohen" in low) or ("ci" in low) or ("置信区间" in md))
    add("说明样本量或统计功效", ("样本量" in md) or ("功效" in md) or ("sample size" in low) or ("power" in low))
    add("讨论研究局限", ("局限" in md) or ("limitation" in low))
    add("数据/代码可用性声明", ("数据可用" in md) or ("data availability" in low) or ("代码可用" in md))
    add("利益冲突声明", ("利益冲突" in md) or ("conflict of interest" in low))
    add("伦理合规声明（涉及人类/动物受试者时必填）", ("伦理" in md) or ("ethics" in low), "如不涉及可声明“不适用”", optional=True)
    add("预注册/研究方案登记（如有）", ("预注册" in md) or ("prereg" in low) or ("注册" in md), "观察性/探索性研究可选", optional=True)

    scored = [it for it in items if not it["optional"]]
    passed = sum(1 for it in scored if it["ok"])
    total = len(scored)
    score = round(passed / total * 100) if total else 0
    missing = [it["item"] for it in scored if not it["ok"]]
    verdict = "可投稿（需再通读润色）" if not missing else f"尚缺 {len(missing)} 项，需要补充后再投稿"
    return {"items": items, "passed": passed, "total": total, "score": score, "missing": missing, "verdict": verdict}


def _section_text(md: str, name: str) -> str:
    m = re.search(r"^#{1,3}\s*" + re.escape(name) + r"\s*$(.*?)(?=^#{1,3}\s|\Z)", str(md), re.M | re.S | re.I)
    return m.group(1).strip() if m else ""


def _keywords_line(md: str) -> str:
    m = re.search(r"\*\*(?:关键词|Keywords)\*\*[：:]\s*(.+)", str(md), re.I)
    return m.group(1).strip() if m else ""


def checklist_markdown(res: dict) -> str:
    lines = [f"# 投稿前自查清单（{res['score']}/100）", "", f"结论：{res['verdict']}", "", "| 检查项 | 结果 | 说明 |", "|---|---|---|"]
    for it in res["items"]:
        flag = "✓" if it["ok"] else ("○（可选）" if it["optional"] else "✗")
        lines.append(f"| {it['item']} | {flag} | {it.get('detail') or ''} |")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------- 审稿意见回复
def rebuttal(review_text: str, *, notes: str = "", router=None) -> str:
    """把审稿意见拆成逐条评论，生成 Response to Reviewers 草稿（有 router 时逐条起草作者回复）。"""
    text = str(review_text or "").strip()
    comments: list[str] = []
    if text:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        numbered = []
        for p in paras:
            m = re.match(r"^(?:Comment|意见|审稿意见)?\s*(\d+)\s*[.)、:：]\s*(.+)$", p, re.S)
            if m:
                numbered.append(m.group(2).strip())
        if numbered:
            comments = numbered
        else:
            for p in paras:
                m = re.match(r"^[-*]\s+(.+)$", p)
                comments.append(m.group(1).strip() if m else p)
    if not comments:
        comments = ["（请在此粘贴审稿意见）"]

    lines = ["# 审稿意见逐条回复（Response to Reviewers）", "",
             "感谢审稿人提出的宝贵意见。我们已逐条回复并在修订稿中作出相应修改，修改处在正文中以标记标出。", ""]
    for i, cm in enumerate(comments, 1):
        resp = ""
        if router is not None:
            resp = _router_ask(router, "请以论文作者的口吻，针对以下审稿意见写一段严谨、礼貌的逐条回复（中文，先致谢，再说明将如何修改或澄清，"
                                      "不要编造数据；若无法直接满足，说明理由与替代方案）。\n\n审稿意见：" + cm, max_tokens=350)
        if not resp:
            resp = "感谢审稿人的意见。我们已认真考虑并在修订稿中作出相应补充与澄清（请填写具体修改内容与新位置）。"
        lines += [f"## Comment {i}", "", f"**审稿意见**：{cm}", "", f"**作者回复**：{resp}", ""]
        if notes:
            lines += [f"**修改说明**：{notes}", ""]
        lines += ["**修改位置**：修订稿第 ___ 页第 ___ 段（待填写）", ""]
    lines += ["再次感谢审稿人与编辑部的宝贵时间。", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------- 导出稿件包
def export_manuscript(project, out_dir, *, router=None) -> dict:
    """导出一套稿件包：manuscript.md、manuscript.tex、references.bib、submission_checklist.md。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    draft = draft_paper(project, router=router)
    checklist = submission_checklist(project, draft["markdown"])
    md_path = out / "manuscript.md"
    md_path.write_text(draft["markdown"], encoding="utf-8")
    bib_path = out / "references.bib"
    bib_path.write_text(to_bibtex(project.sources), encoding="utf-8")
    # LaTeX：去掉 Markdown 中的 References 列表，交给 BibTeX 渲染
    md_tex_src = re.sub(r"\n##\s*(?:References|参考文献)\s*\n[\s\S]*$", "\n", draft["markdown"])
    tex = markdown_to_latex(md_tex_src, doc_class="ctexart", title=draft["title"], bib_file="references.bib")
    tex_path = out / "manuscript.tex"
    tex_path.write_text(tex, encoding="utf-8")
    chk_path = out / "submission_checklist.md"
    chk_path.write_text(checklist_markdown(checklist), encoding="utf-8")
    files = {"markdown": str(md_path), "latex": str(tex_path), "bibtex": str(bib_path), "checklist": str(chk_path)}
    return {"dir": str(out), "files": files, "checklist": checklist, "verification": draft["verification"],
            "title": draft["title"], "words": draft["words"], "citations": draft["citations"]}
