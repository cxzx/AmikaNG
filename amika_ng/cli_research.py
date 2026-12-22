"""CLI 研究与元分析命令组（从 cli.py 抽出，架构优化 ADR-006 第二阶段）。

包含：独立学术 + 独立科研（cmd_research）及其 5 个纯文本/表格解析辅助函数。
仅依赖标准库、config.load_config 与 cli_util._cli_router；能力模块按需惰性导入。
cli.py 以 re-export 方式保留名称（build_parser、cmd_frontier 与既有测试无需改动）。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .cli_util import _cli_router
from .config import load_config


def cmd_research(args) -> int:
    """独立学术 + 独立科研：status / new / run / lit / paper / design / stats / analyze / write / review / show。"""
    from . import research as R
    config = load_config(args.config)
    action = args.res_action
    as_json = bool(getattr(args, "json", False))
    text = " ".join(getattr(args, "text", None) or []).strip()
    rc = dict(config.get("research") or {})
    online = not bool(getattr(args, "offline", False))

    def out_json(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))

    if action == "status":
        rows = R.list_projects(config, limit=20)
        root = str(R.research_dir(config))
        if as_json:
            out_json({"dir": root, "projects": rows})
            return 0
        print(f"【独立科研】目录: {root}  已启用={rc.get('enabled', True)}  项目数={len(rows)}")
        for r in rows:
            print(f"  - {r['id']} | {r['title']} | 文献{r['sources']} 假设{r['hypotheses']} 实验{r['experiments']} 分析{r['analyses']} | 更新 {r['updated']}")
        print("能力: 文献检索/论文精读/证据台账/假设生成/实验设计/统计分析(t/ANOVA/卡方/相关/回归/功效)/报告撰写与同行评议/自主研究循环")
        print("深化(0.12): 元分析(固定+随机效应/异质性/森林图)/多重比较校正(BH·Holm·Bonferroni)/非参数检验/蒙特卡洛功效模拟/"
              "BibTeX·RIS 文献库与引用核查/IMRaD 论文初稿+LaTeX 导出/投稿自查/审稿回复/PRISMA 筛选/GRADE 证据分级/研究议程/SVG 图表")
        return 0
    if action == "new":
        title = getattr(args, "title", None) or text or "未命名研究"
        question = getattr(args, "question", None) or title
        proj = R.create_project(config, title=title, question=question, field=getattr(args, "field", None) or "")
        print(f"已创建科研项目: {proj.id}\n  标题: {proj.title}\n  问题: {proj.question}\n  台账: {proj.path}")
        return 0
    if action == "run":
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        question = text or (getattr(args, "question", None) or "")
        try:
            res = R.run_research_cycle(config, question, title=getattr(args, "title", None), field=getattr(args, "field", None) or "",
                                       project_id=getattr(args, "project", None), router=router,
                                       max_sources=getattr(args, "max_sources", None), online=online,
                                       verbose=not as_json)
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if as_json:
            slim = {k: v for k, v in res.items() if k != "report_markdown"}
            out_json(slim)
        else:
            print(res["report_markdown"])
            print(f"\n[研究报告已保存] {res['report_path']}")
            print(f"[项目] {res['project_id']} 第 {res['round']} 轮；文献 {res['sources_total']} 篇，假设 {res['hypotheses']} 条")
        return 0
    if action == "lit":
        q = text
        if not q:
            print("错误: 请给出检索关键词")
            return 1
        res = R.search_literature(q, limit=int(getattr(args, "limit", None) or 5), online=online)
        if as_json:
            out_json(res)
            return 0
        if not res["results"]:
            print("没有检索到文献。" + ("；".join(res.get("errors") or [])))
            return 1
        for i, s in enumerate(res["results"], 1):
            print(f"[{i}] {R.format_citation(s)}")
            if s.get("abstract"):
                print(f"    摘要: {s['abstract'][:200]}")
        pid = getattr(args, "project", None)
        if pid:
            proj = R.load_project(config, pid)
            for s in res["results"]:
                R.pipeline.ingest_source(proj, s)
            proj.save()
            print(f"已把 {len(res['results'])} 篇文献入库到项目 {proj.id}（共 {len(proj.sources)} 篇）")
        return 0
    if action == "paper":
        if not text:
            print("错误: 请给出论文文件路径或论文文本")
            return 1
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        fp = _existing_file(text)
        try:
            src_text = R.pipeline.read_paper_file(text) if fp is not None else text
            an = R.analyze_paper(src_text, title=fp.name if fp is not None else "", router=router)
            pid = getattr(args, "project", None)
            if pid:
                proj = R.load_project(config, pid)
                src = R.pipeline.ingest_source(proj, {"title": an.get("title") or (fp.stem if fp is not None else "粘贴文本"), "abstract": an.get("summary", ""), "source": "paper"}, router=router, full_text=src_text)
                proj.save()
                an["source_id"] = src["id"]
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if as_json:
            out_json(an)
        else:
            print(f"【论文精读】{an.get('title') or ''}")
            print("  章节:", ", ".join(an.get("sections") or []))
            print("  摘要:", an.get("summary") or "—")
            print("  贡献:", "；".join(an.get("contributions") or []) or "—")
            print("  方法:", an.get("method") or "—")
            print("  数据集:", ", ".join(an.get("datasets") or []) or "—")
            print("  发现:", "；".join(an.get("findings") or []) or "—")
            print("  局限:", "；".join(an.get("limitations") or []) or "—")
            print("  关键词:", "、".join(an.get("keywords") or []) or "—")
        return 0
    if action == "design":
        question = text
        pid = getattr(args, "project", None)
        proj = R.load_project(config, pid) if pid else None
        if not question and proj is not None:
            question = proj.question
        if not question:
            print("错误: 请给出研究问题（--project 或文本参数）")
            return 1
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        try:
            hyp = getattr(args, "hypothesis", None) or (proj.hypotheses[0]["text"] if proj is not None and proj.hypotheses else "")
            plan = R.design_experiment(question, hyp, router=router, alpha=float(rc.get("default_alpha", 0.05)), power=float(rc.get("default_power", 0.8)))
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if proj is not None:
            proj.add_experiment(plan)
            proj.save()
        if as_json:
            out_json(plan)
        else:
            print(R.design_to_markdown(plan))
        return 0
    if action == "stats":
        test = str(getattr(args, "test", None) or "auto").lower()
        a_txt, b_txt = getattr(args, "a", None), getattr(args, "b", None)
        file_ = getattr(args, "file", None)
        res = None
        if file_:
            res = R.analyze_and_record(config, project_id=getattr(args, "project", None), data_path=file_,
                                       group_col=getattr(args, "group", None), value_col=getattr(args, "value", None),
                                       test=test, alpha=float(getattr(args, "alpha", None) or 0.05))
            if as_json:
                out_json(res)
            else:
                for ln in res.get("lines") or []:
                    print("• " + ln)
                if res.get("error"):
                    print("错误:", res["error"])
        elif test in ("power", "sample_size", "samplesize"):
            eff = float(getattr(args, "effect", None) or 0.5)
            res = R.power_analysis(eff, alpha=float(getattr(args, "alpha", None) or 0.05), power=float(getattr(args, "power", None) or 0.8))
            if as_json:
                out_json(res)
            else:
                print(f"样本量估算（{res.get('method')}）: 每组 {res.get('n_per_group')} 人，共 {res.get('n_total')} 人（d={eff}, α={res.get('alpha')}, power={res.get('power')}）")
        elif test in ("chi", "chi2", "chi_square"):
            raw = getattr(args, "table", None) or a_txt or ""
            table = [[float(x) for x in row.replace("，", ",").split(",") if x.strip() != ""] for row in raw.split(";") if row.strip()]
            res = R.stats.chi_square(table, alpha=float(getattr(args, "alpha", None) or 0.05))
            print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else R.format_result(res))
        elif test in ("corr", "pearson", "spearman"):
            x = _parse_numbers(a_txt or "")
            y = _parse_numbers(b_txt or "")
            res = R.stats.pearson(x, y) if test != "spearman" else R.stats.spearman(x, y)
            if as_json:
                out_json(res)
            else:
                print(R.format_result(res))
                if test in ("corr", "pearson"):
                    print("  Spearman:", R.format_result(R.stats.spearman(x, y)))
        elif test in ("describe", "desc"):
            vals = _parse_numbers(a_txt or "")
            res = {"test": "describe", "describe": R.stats.describe(vals)}
            print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else R.format_result(res))
        else:
            # 默认：两组数值 → Welch t 检验（含描述统计与效应量）
            x = _parse_numbers(a_txt or "")
            y = _parse_numbers(b_txt or "")
            if not x:
                print("错误: 请提供 --a 数值列表（或 --file 数据文件）")
                return 1
            res = R.stats.welch_ttest(x, y) if y else {"test": "describe", "describe": R.stats.describe(x)}
            if as_json:
                out_json(res)
            else:
                print(R.format_result(res))
                if y:
                    print("  描述统计 A:", R.stats.describe(x))
                    print("  描述统计 B:", R.stats.describe(y))
        return 0 if not (isinstance(res, dict) and res.get("error")) else 1
    if action == "analyze":
        file_ = text or getattr(args, "file", None)
        if not file_:
            print("错误: 请给出数据文件路径（CSV/JSON）")
            return 1
        res = R.analyze_and_record(config, project_id=getattr(args, "project", None), data_path=file_,
                                   group_col=getattr(args, "group", None), value_col=getattr(args, "value", None),
                                   test=str(getattr(args, "test", None) or "auto"), alpha=float(getattr(args, "alpha", None) or 0.05))
        if as_json:
            out_json(res)
        else:
            print(f"数据文件: {res.get('file')}  行数={res.get('n_rows')}  数值列={res.get('numeric_columns')}  类别列={res.get('categorical_columns')}")
            for ln in res.get("lines") or []:
                print("• " + ln)
            if res.get("error"):
                print("错误:", res["error"])
        return 0
    if action == "write":
        pid = getattr(args, "project", None)
        proj = R.load_project(config, pid or "")
        md = R.build_report(proj, include_log=True)
        review = R.peer_review(md)
        rdir = R.research_dir(config) / "reports"
        rdir.mkdir(parents=True, exist_ok=True)
        out = getattr(args, "out", None)
        rpath = Path(out) if out else rdir / f"{proj.id}-report-{time.strftime('%Y%m%d-%H%M%S')}.md"
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(md, encoding="utf-8")
        proj.add_report(str(rpath), title="学术研究报告", kind="paper_report")
        proj.save()
        if as_json:
            out_json({"path": str(rpath), "peer_review": review, "chars": len(md)})
        else:
            print(f"报告已生成: {rpath}（{len(md)} 字符）")
            print(f"同行评议自查: {review['score']}/100，{review['verdict']}")
            for it in review["issues"]:
                print("  - 待改进:", it)
        return 0
    if action == "review":
        file_ = text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出待评议的 Markdown/文本文件路径")
            return 1
        res = R.peer_review(fp.read_text(encoding="utf-8", errors="replace"))
        if as_json:
            out_json(res)
        else:
            print(f"同行评议自查: {res['score']}/100，结论：{res['verdict']}")
            print("已通过:", "、".join(res["passed"]) or "—")
            print("缺失项:", "、".join(res["missing"]) or "—")
            for it in res["issues"]:
                print("  - 建议:", it)
        return 0
    if action == "show":
        pid = getattr(args, "project", None)
        proj = R.load_project(config, pid or "")
        if as_json:
            out_json(proj.data)
        else:
            print(json.dumps(proj.summary(), ensure_ascii=False, indent=2))
            print(R.build_report(proj)[:3000])
        return 0
    if action == "meta":
        alpha = float(getattr(args, "alpha", None) or 0.05)
        labels = _split_terms(getattr(args, "labels", None))
        file_ = getattr(args, "file", None)
        eff, ses = [], []
        if file_:
            rows = _read_effect_table(file_)
            eff = [r["effect"] for r in rows]
            ses = [r["se"] for r in rows]
            if not labels:
                labels = [r.get("label") or f"Study {i + 1}" for i, r in enumerate(rows)]
        else:
            eff = _parse_numbers(getattr(args, "effects", None) or "")
            ses = _parse_numbers(getattr(args, "ses", None) or "")
        res = R.pool_effects(eff, ses, labels=labels, model=str(getattr(args, "model", None) or "auto"), alpha=alpha)
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_meta(res))
            forest = R.forest_text(res)
            if forest:
                print()
                print(forest)
        if not res.get("error"):
            pid = getattr(args, "project", None)
            if pid:
                proj = R.load_project(config, pid)
                proj.record_analysis(res, title="元分析")
                proj.save()
                if not as_json:
                    print(f"已记入项目 {proj.id} 的分析台账")
            out = getattr(args, "out", None)
            if out:
                p_svg = R.save_svg(R.svg_forest(res), out)
                if not as_json:
                    print(f"森林图 SVG 已保存: {p_svg}")
        return 0 if not res.get("error") else 1
    if action == "multiple":
        pv = _parse_numbers(getattr(args, "pvals", None) or getattr(args, "a", None) or "")
        res = R.multiple_comparisons(pv, method=str(getattr(args, "method", None) or "bh"), alpha=float(getattr(args, "alpha", None) or 0.05))
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_multiple(res))
        return 0 if not res.get("error") else 1
    if action == "nonparam":
        which = str(getattr(args, "test", None) or "mannwhitney").lower()
        alpha = float(getattr(args, "alpha", None) or 0.05)
        if which in ("kruskal", "kw", "kruskal_wallis"):
            raw = getattr(args, "table", None) or getattr(args, "a", None) or ""
            groups = [_parse_numbers(g) for g in raw.split(";") if g.strip()]
            res = R.kruskal_wallis(*groups, alpha=alpha)
        else:
            x = _parse_numbers(getattr(args, "a", None) or "")
            y = _parse_numbers(getattr(args, "b", None) or "")
            res = R.wilcoxon_signed_rank(x, y, alpha=alpha) if which.startswith("wilcox") else R.mann_whitney_u(x, y, alpha=alpha)
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_result(res))
        return 0 if not res.get("error") else 1
    if action == "simulate":
        alpha = float(getattr(args, "alpha", None) or 0.05)
        n_sim = int(getattr(args, "n_sim", None) or 1000)
        seed = int(getattr(args, "seed", None) if getattr(args, "seed", None) is not None else 42)
        rho = getattr(args, "rho", None)
        test_kind = str(getattr(args, "test", None) or "").lower()
        if rho is not None or test_kind in ("corr", "correlation", "pearson"):
            res = R.simulate_correlation(float(rho if rho is not None else 0.3), n=int(getattr(args, "n", None) or 100),
                                         alpha=alpha, n_sim=n_sim, seed=seed)
        else:
            eff = getattr(args, "effect", None)
            res = R.simulate_two_means(float(eff if eff is not None else 0.5), n_per_group=int(getattr(args, "n", None) or 64),
                                       alpha=alpha, n_sim=n_sim, seed=seed)
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_sim(res))
        return 0 if not res.get("error") else 1
    if action == "bib":
        pid = getattr(args, "project", None)
        lib = R.CitationLibrary.load(R.library_path(config))
        added = 0
        file_ = getattr(args, "file", None)
        srcs = lib.items
        if file_ and Path(file_).is_file():
            added = lib.from_text(Path(file_).read_text(encoding="utf-8", errors="replace"))
            srcs = lib.items
        elif pid:
            proj = R.load_project(config, pid)
            added = lib.from_project(proj)
            srcs = proj.sources
        lib.save()
        bib = R.to_bibtex(srcs)
        out = getattr(args, "out", None)
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text(bib, encoding="utf-8")
        if as_json:
            out_json({"library": str(R.library_path(config)), "library_items": len(lib.items), "added": added,
                      "exported": len(srcs), "out": out})
        else:
            print(f"文献库: {R.library_path(config)}（共 {len(lib.items)} 条，本次新增 {added} 条）")
            if out:
                print(f"已导出 BibTeX（{len(srcs)} 条）→ {out}")
            else:
                print(bib or "（无可导出条目）")
        return 0
    if action == "cite":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出论文稿件文件路径（--file）")
            return 1
        proj = R.load_project(config, getattr(args, "project", None) or "")
        res = R.verify_citations(fp.read_text(encoding="utf-8", errors="replace"), proj.sources)
        if as_json:
            out_json(res)
        else:
            print(R.format_verification(res))
        return 0
    if action == "draft":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        out = getattr(args, "out", None)
        try:
            if out:
                res = R.export_manuscript(proj, out, router=router)
                proj.add_report(res["files"]["markdown"], title="论文初稿（IMRaD）", kind="manuscript")
                proj.save()
                if as_json:
                    out_json(res)
                else:
                    print(f"论文初稿已导出（{res['words']} 词）：{res['dir']}")
                    for k, v in res["files"].items():
                        print(f"  - {k}: {v}")
                    chk = res["checklist"]
                    print(f"投稿自查: {chk['score']}/100，{chk['verdict']}")
                    if chk.get("missing"):
                        print("  待补充: " + "；".join(chk["missing"]))
                    print("  " + R.format_verification(res["verification"]).replace("\n", "\n  "))
            else:
                draft = R.draft_paper(proj, router=router)
                if as_json:
                    out_json({k: v for k, v in draft.items() if k != "markdown"})
                else:
                    print(draft["markdown"])
                    print("\n" + R.format_verification(draft["verification"]))
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        return 0
    if action == "latex":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出 Markdown 稿件文件路径（--file）")
            return 1
        tex = R.markdown_to_latex(fp.read_text(encoding="utf-8", errors="replace"))
        out = getattr(args, "out", None)
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text(tex, encoding="utf-8")
            print(f"LaTeX 已保存: {out}（{len(tex)} 字符）")
        else:
            print(tex)
        return 0
    if action == "rebuttal":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出审稿意见文本文件路径（--file）")
            return 1
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        try:
            md = R.rebuttal(fp.read_text(encoding="utf-8", errors="replace"),
                            notes=getattr(args, "question", None) or "", router=router)
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        out = getattr(args, "out", None)
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text(md, encoding="utf-8")
            print(f"审稿回复草稿已保存: {out}")
        else:
            print(md)
        return 0
    if action == "screen":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        res = R.screen_sources(proj.sources, include=_split_terms(getattr(args, "include", None)),
                               exclude=_split_terms(getattr(args, "exclude", None)))
        if as_json:
            out_json(res)
        else:
            print(R.format_screening(res))
        return 0
    if action == "prisma":
        ident = getattr(args, "identified", None)
        if ident is None:
            nums = _parse_numbers(text)
            ident = int(nums[0]) if nums else 0
        res = R.prisma_flow(int(ident), duplicates=int(getattr(args, "duplicates", 0) or 0),
                            excluded_title_abstract=int(getattr(args, "excluded", 0) or 0),
                            fulltext=getattr(args, "fulltext", None),
                            excluded_fulltext=int(getattr(args, "excluded_ft", 0) or 0),
                            included=getattr(args, "included", None))
        if as_json:
            out_json(res)
        else:
            print(R.prisma_markdown(res))
        return 0
    if action == "grade":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        res = R.grade_project(proj)
        if as_json:
            out_json(res)
        else:
            print(R.grade_markdown(res))
        return 0
    if action == "agenda":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        items = R.next_questions(proj, limit=int(getattr(args, "limit", None) or 6))
        if as_json:
            out_json(items)
        else:
            print(R.agenda_markdown(items))
        return 0
    if action == "plot":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出 CSV 数据文件路径（--file）")
            return 1
        cols = _read_csv_columns(fp)
        if not cols:
            print("错误: CSV 文件没有表头或为空")
            return 1
        kind = str(getattr(args, "kind", None) or ("scatter" if (getattr(args, "x", None) and getattr(args, "y", None)) else "bar")).lower()
        vcol = getattr(args, "value", None) or next((c for c in cols if c != getattr(args, "group", None)), None)
        gcol = getattr(args, "group", None) or next((c for c in cols if c != vcol), None)

        def _to_f(xs):
            out_ = []
            for v in xs:
                try:
                    out_.append(float(v))
                except (TypeError, ValueError):
                    continue
            return out_

        title = fp.stem
        if kind == "scatter":
            xc = getattr(args, "x", None) or gcol
            yc = getattr(args, "y", None) or vcol
            pairs = []
            for a_, b_ in zip(cols.get(xc, []), cols.get(yc, [])):
                try:
                    pairs.append((float(a_), float(b_)))
                except (TypeError, ValueError):
                    continue
            svg = R.svg_scatter([p[0] for p in pairs], [p[1] for p in pairs], title=title, xlabel=str(xc), ylabel=str(yc))
        elif kind == "hist":
            svg = R.svg_hist(_to_f(cols.get(vcol, [])), title=title)
        else:
            groups: dict = {}
            for g_, v_ in zip(cols.get(gcol, []), cols.get(vcol, [])):
                try:
                    groups.setdefault(str(g_ or "—"), []).append(float(v_))
                except (TypeError, ValueError):
                    continue
            if kind == "box":
                svg = R.svg_box(groups, title=title)
            else:
                labels = list(groups.keys())
                vals = [sum(v) / len(v) if v else 0.0 for v in groups.values()]
                svg = R.svg_bar(labels, vals, title=title, ylabel=f"mean({vcol})")
        out = getattr(args, "out", None)
        if out:
            p = R.save_svg(svg, out)
            print(f"图表 SVG 已保存: {p}（{len(svg)} 字符）")
        else:
            print(svg)
        return 0
    print("错误: 未知的 research 动作")
    return 1



def _split_terms(s) -> list[str]:
    import re
    return [t.strip() for t in re.split(r"[,，;；]", str(s or "")) if t.strip()]



def _read_effect_table(path) -> list[dict]:
    """读取元分析效应量表（CSV/JSON）：effect/y/yi、se/ses/std_error、label/study。"""
    p = Path(path)
    raw = p.read_text(encoding="utf-8-sig", errors="replace")
    rows: list[dict] = []
    if p.suffix.lower() == ".json":
        data = json.loads(raw)
        items = data if isinstance(data, list) else (data.get("studies") or data.get("rows") or [])
        for it in items:
            if not isinstance(it, dict):
                continue
            eff = it.get("effect", it.get("y", it.get("yi", it.get("estimate"))))
            se = it.get("se", it.get("ses", it.get("sei", it.get("std_error"))))
            if eff is None or se is None:
                continue
            try:
                rows.append({"effect": float(eff), "se": float(se), "label": str(it.get("label") or it.get("study") or it.get("name") or "")})
            except (TypeError, ValueError):
                continue
        return rows
    import csv
    for it in csv.DictReader(raw.splitlines()):
        low = {str(k).strip().lower(): str(v or "").strip() for k, v in it.items() if k is not None}
        eff = next((low[k] for k in ("effect", "y", "yi", "es", "estimate", "r") if low.get(k)), "")
        se = next((low[k] for k in ("se", "ses", "sei", "std_error", "stderr") if low.get(k)), "")
        if not eff or not se:
            continue
        try:
            rows.append({"effect": float(eff), "se": float(se), "label": next((low[k] for k in ("label", "study", "name") if low.get(k)), "")})
        except ValueError:
            continue
    return rows



def _read_csv_columns(path) -> dict:
    import csv
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    reader = csv.DictReader(raw.splitlines())
    cols: dict = {name: [] for name in (reader.fieldnames or []) if name}
    for row in reader:
        for k in cols:
            cols[k].append((row.get(k) or "").strip())
    return cols



def _parse_numbers(text: str) -> list[float]:
    out: list[float] = []
    for tok in str(text or "").replace("，", ",").replace(";", ",").replace(" ", ",").split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            out.append(float(tok))
        except ValueError:
            continue
    return out



def _existing_file(text):
    """若 text 是一个存在的文件路径则返回 Path，否则返回 None（对超长文本/非法路径安全）。"""
    s = str(text or "").strip()
    if not s or len(s) > 240 or "\n" in s:
        return None
    try:
        p = Path(s)
        return p if p.is_file() else None
    except OSError:
        return None

