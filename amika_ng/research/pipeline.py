"""自主研究循环（独立科研能力主流程）：

  锐化问题(PICO) → 文献检索 → 逐篇精读并提取证据 → 证据台账/论断 → 生成可检验假设
  → 设计实验(含样本量/统计计划/效度威胁) → 数据分析(可选) → 撰写研究报告 → 同行评议自查 → 下一轮

每一步都落盘到科研项目台账；没有大模型时也能以启发式离线完成，有 router 时用大模型补全细节。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable, Optional

from . import data as data_mod
from . import design as design_mod
from . import literature as lit_mod
from . import paper as paper_mod
from . import store as store_mod
from . import writer as writer_mod


def _extract_json(text: str) -> Optional[dict]:
    s = str(text or "")
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    a, b = s.find("{"), s.rfind("}")
    if a == -1 or b <= a:
        return None
    try:
        obj = json.loads(s[a:b + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def reports_dir(cfg=None, store_dir=None) -> Path:
    d = store_mod.research_dir(cfg, store_dir) / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------- 假设生成
def generate_hypotheses(project, *, router=None, limit: int = 3) -> list[dict]:
    """基于项目的研究问题、文献发现与冲突论断，生成可检验假设并写入台账（返回新增的假设列表）。"""
    existing = {h.get("text") for h in project.hypotheses}
    question = project.question
    kws = list((project.data.get("scope") or {}).get("keywords") or []) or paper_mod.extract_keywords(question, 5)
    kw1 = kws[0] if kws else "核心因素"
    kw2 = kws[1] if len(kws) > 1 else "目标结果"
    cands: list[dict] = []

    findings: list[str] = []
    for s in project.sources:
        findings += (s.get("analysis") or {}).get("findings") or []
    for f in findings[:2]:
        cands.append({
            "text": f"在与「{question[:30]}」相同的条件下，重复验证「{f[:70]}」这一发现仍然成立，且效应量不低于原研究报告的水平。",
            "null": "在该条件下原发现不能复现（效应量不显著或方向相反）。",
            "rationale": f"来自文献主要发现的复现性假设：{f[:120]}", "predicted": "重复实验效应方向一致且 95% CI 不跨过 0",
            "test_plan": "按原研究设计做独立重复实验，预先注册；用 Welch t 检验/等效性检验比较效应量。",
        })
    contested = [c for c in project.claims if c.get("status") == "contested"]
    for c in contested[:1]:
        cands.append({
            "text": f"证据冲突论断「{(c.get('claim') or '')[:60]}」的差异可由调节变量（样本/条件/测量方式）解释。",
            "null": "冲突无法由已记录的调节变量解释，差异来自随机误差或方法学缺陷。",
            "rationale": f"论断 {c.get('id')} 同时存在支持与反对来源。", "predicted": "按调节变量分组后，组间效应出现可预测的差异",
            "test_plan": "设计 2×2 因子实验或在回归中加入交互项检验调节效应。",
        })
    if not cands:
        cands.append({
            "text": f"在控制关键混杂因素后，{kw1} 与 {kw2} 之间存在显著且可重复的效应（方向按理论预期）。",
            "null": f"控制混杂后 {kw1} 与 {kw2} 之间不存在显著效应（效应量 = 0）。",
            "rationale": f"由研究问题「{question[:60]}」直接拆解得到的基础假设。",
            "predicted": "处理组与对照组在主要结局上差异显著，效应量达到小到中等以上（|d|≥0.3）",
            "test_plan": "两组随机对照设计，主要结局用 Welch t 检验 + Cohen's d；或相关设计用 Pearson/Spearman + 回归调整协变量。",
        })
        cands.append({
            "text": f"{kw1} 对 {kw2} 的效应在基线水平不同的群体中强度不同（存在调节效应）。",
            "null": "调节效应不显著，各亚组效应量同质。",
            "rationale": "考虑边界条件，避免把平均效应误当成对所有群体都成立。",
            "predicted": "交互项显著，简单斜率在亚组间方向/强度不同",
            "test_plan": "在回归中加入交互项；或按亚组做分层分析并做多重比较校正。",
        })
    added = []
    for i, c in enumerate(cands[:limit]):
        if c["text"] in existing:
            continue
        if router is not None:
            try:
                msgs = [
                    {"role": "system", "content": "你是科研助手。请把下面的候选假设改写成一个具体、可检验的学术假设，并给出原假设/理由/预测/检验方式。只输出 JSON：{\"text\":\"\",\"null\":\"\",\"rationale\":\"\",\"predicted\":\"\",\"test_plan\":\"\"}"},
                    {"role": "user", "content": f"研究问题：{question}\n候选假设：{c['text']}"},
                ]
                res = router.chat(msgs, max_tokens=500, temperature=0.3)
                obj = _extract_json(str(getattr(res, "content", "") or ""))
                if obj and obj.get("text"):
                    for k in ("text", "null", "rationale", "predicted", "test_plan"):
                        if obj.get(k):
                            c[k] = str(obj[k])[:600]
            except Exception:
                pass
        h = project.add_hypothesis(c["text"], null=c.get("null"), rationale=c.get("rationale"),
                                   predicted=c.get("predicted"), test_plan=c.get("test_plan"), priority=i + 1)
        added.append(h)
    return added


# ---------------------------------------------------------------------------- 文献入库
def ingest_source(project, src: dict, *, router=None, full_text: Optional[str] = None) -> dict:
    """把一条文献检索结果（可选带全文）精读后写入台账，并从主要发现自动生成证据论断。"""
    title = str(src.get("title") or "")
    text = full_text or src.get("abstract") or ""
    analysis = paper_mod.analyze_paper(text, title=title, router=router) if text else {}
    findings = analysis.get("findings") or []
    if not findings and text:
        sents = paper_mod.local_summarize(text, 1)
        findings = [s[:300] for s in sents]
    source = project.add_source(
        title, authors=src.get("authors"), year=src.get("year"), venue=src.get("venue", ""),
        url=src.get("url", ""), doi=src.get("doi", ""), abstract=src.get("abstract") or (text or "")[:4000],
        added_by=str(src.get("source") or "search"), tags=analysis.get("keywords") or [],
        key_findings=findings[:3], analysis=analysis,
    )
    for f in findings[:2]:
        project.add_claim(f[:300], support=[source["id"]], confidence=0.55, evidence_note=f"来自 {source['id']} 的精读要点")
    return source


# ---------------------------------------------------------------------------- 主循环
def run_research_cycle(cfg: Optional[dict] = None, question: str = "", *, title: Optional[str] = None,
                       field: str = "", project_id: Optional[str] = None, router=None,
                       max_sources: Optional[int] = None, online: Optional[bool] = None,
                       search_fn: Optional[Callable] = None, store_dir=None,
                       log_fn: Optional[Callable[[str], None]] = None, verbose: bool = True) -> dict:
    """跑一轮完整的自主研究：返回包含项目摘要、报告路径与 Markdown 的结果字典。"""
    rc = dict((cfg or {}).get("research") or {})
    max_sources = int(max_sources if max_sources is not None else rc.get("max_sources", 5))
    online = bool(rc.get("online_search", True)) if online is None else bool(online)

    def log(msg: str) -> None:
        if verbose:
            (log_fn or print)(msg)

    # store_dir 参数语义：科研数据的根目录（默认 data/research；projects/ 与 reports/ 都在它下面）
    research_root = Path(store_dir) if store_dir else store_mod.research_dir(cfg)
    if project_id:
        project = store_mod.load_project(cfg, project_id, store_dir=research_root)
    elif question:
        project = store_mod.create_project(cfg, title=title or question[:40], question=question, field=field, store_dir=research_root)
    else:
        raise ValueError("需要 question 或 project_id")
    if question and project.question != question:
        project.data["question"] = question.strip()
    project.data["round"] = int(project.data.get("round") or 0) + 1
    log(f"[research] 第 {project.data['round']} 轮开始：{project.question[:80]}")
    errors: list[str] = []

    # 1) 锐化问题
    scope = design_mod.sharpen_question(project.question, field=field or project.data.get("field", ""), router=router)
    project.data["scope"] = scope
    project.add_log("sharpen", scope.get("type", ""))
    log(f"[research] 问题类型：{scope.get('type_text')}")

    # 2) 文献检索 + 入库
    sources_added = 0
    query = " ".join((scope.get("keywords") or [])[:4]) or project.question
    lit = lit_mod.search_literature(query, limit=max_sources, online=online, search_fn=search_fn)
    errors += lit.get("errors") or []
    for r in lit.get("results") or []:
        s = ingest_source(project, r, router=router)
        sources_added += 1
        log(f"[research] 入库 {s['id']}：{s['title'][:60]}")
    if not lit.get("results"):
        log(f"[research] 文献检索没有结果（{'; '.join(errors[-2:]) or '无错误信息'}），将依赖已有知识与后续手动录入。")

    # 3) 假设
    if not project.hypotheses:
        generate_hypotheses(project, router=router)
    log(f"[research] 假设 {len(project.hypotheses)} 条")

    # 4) 实验设计（给最高优先级且尚无实验的假设）
    exp_id = None
    if project.hypotheses and not project.experiments:
        h0 = sorted(project.hypotheses, key=lambda h: h.get("priority", 1))[0]
        plan = design_mod.design_experiment(project.question, h0.get("text", ""), router=router,
                                            alpha=float(rc.get("default_alpha", 0.05)), power=float(rc.get("default_power", 0.8)))
        e = project.add_experiment(plan)
        exp_id = e["id"]
        log(f"[research] 已生成实验方案 {exp_id}（设计类型：{plan.get('design_type')}）")

    # 5) 报告
    md = writer_mod.build_report(project, include_log=True)
    review = writer_mod.peer_review(md)
    md += "\n## 同行评议自查（自动）\n\n" + f"- 完整性得分：{review['score']}/100，结论：{review['verdict']}\n"
    for it in review["issues"]:
        md += f"- 待改进：{it}\n"
    rdir = research_root / "reports"
    rdir.mkdir(parents=True, exist_ok=True)
    rpath = rdir / f"{project.id}-r{project.data['round']}.md"
    rpath.write_text(md, encoding="utf-8")
    project.add_report(str(rpath), title=f"第 {project.data['round']} 轮研究报告", kind="research_report")
    project.save()
    log(f"[research] 报告已保存：{rpath}")
    return {
        "project_id": project.id, "round": project.data["round"], "scope": scope,
        "sources_added": sources_added, "sources_total": len(project.sources),
        "hypotheses": len(project.hypotheses), "experiment_id": exp_id,
        "analyses": len(project.analyses), "report_path": str(rpath), "report_markdown": md,
        "peer_review": review, "errors": errors, "summary": project.summary(),
    }


def research_brief(cfg: Optional[dict] = None, question: str = "", *, router=None, online: Optional[bool] = None,
                   max_sources: int = 4, store_dir=None) -> str:
    """给对话/CLI 用的一页纸研究简报（Markdown）。"""
    res = run_research_cycle(cfg, question, router=router, max_sources=max_sources, online=online,
                             store_dir=store_dir, verbose=False)
    md = res["report_markdown"]
    # 简报只保留：摘要/研究问题、文献、假设、实验要点、下一步
    lines = md.splitlines()
    keep = []
    skip = False
    for ln in lines:
        if ln.startswith("## "):
            skip = not any(k in ln for k in ("摘要", "1 研究问题", "2 文献综述", "4 研究假设", "8 结论", "同行评议"))
        if not skip:
            keep.append(ln)
    return "\n".join(keep)[:4200]


def analyze_and_record(cfg=None, project_id: Optional[str] = None, data_path: str = "", *, group_col=None,
                       value_col=None, test: str = "auto", alpha: float = 0.05, store_dir=None,
                       router=None) -> dict:
    """对数据文件运行统计分析并记入项目台账。"""
    res = data_mod.analyze_dataset(data_path, group_col=group_col, value_col=value_col, test=test, alpha=alpha)
    if project_id is not None:
        try:
            proj = store_mod.load_project(cfg, project_id, store_dir=store_dir)
            proj.record_analysis(res, title=f"数据分析 {Path(data_path).name}", data_path=str(data_path))
            proj.save()
        except Exception as exc:
            res["project_error"] = f"{type(exc).__name__}: {exc}"
    return res


def read_paper_file(path) -> str:
    """读取论文文本：txt/md 直接读；pdf 若装了 pypdf 则抽取文本，否则给出说明。"""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"论文文件不存在: {p}")
    if p.suffix.lower() == ".pdf":
        try:
            import pypdf  # type: ignore
            reader = pypdf.PdfReader(str(p))
            return "\n".join((pg.extract_text() or "") for pg in reader.pages)
        except Exception as exc:
            raise RuntimeError(f"无法抽取 PDF 文本（可先转成 txt 再精读）：{exc}") from exc
    return p.read_text(encoding="utf-8", errors="replace")