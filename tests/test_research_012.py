"""0.12.0：独立学术 + 独立科研深化 —— 元分析 / 多重比较 / 非参数 / 功效模拟 / 引用库 / 论文初稿+LaTeX /
投稿自查 / 审稿回复 / PRISMA 筛选 / GRADE 证据分级 / 研究议程 / SVG 可视化 / CLI 与助手指令 自检。"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from amika_ng import research as R


def _make_project(tmp, sub="res") -> "R.ResearchProject":
    proj = R.create_project(None, title="EEG 去噪方法研究", question="深度学习方法能否提升 EEG 信号去噪效果？",
                            field="神经工程", store_dir=Path(tmp) / sub)
    s1 = proj.add_source("Deep Denoising of EEG", authors=["Smith, John", "Lee, Anna"], year=2020,
                         venue="J Neural Eng", doi="10.1/abc", key_findings=["CNN 去噪提升 SNR 3dB"])
    s2 = proj.add_source("Survey of EEG methods", authors=["Wang Wei"], year=2021, venue="NeurIPS",
                         url="https://example.org/x", abstract="randomized controlled trial, large sample")
    s3 = proj.add_source("Replication of EEG denoising", authors=["Chen Li"], year=2022, venue="IEEE TBME",
                         abstract="randomized trial replication with large effect", key_findings=["效应量 d=1.1"])
    proj.add_claim("深度学习显著提升 EEG 去噪质量", support=[s1["id"], s2["id"], s3["id"]], confidence=0.85)
    proj.add_claim("方法在小样本下依然稳健", contradict=[s1["id"]], confidence=0.4)
    proj.add_claim("跨被试泛化能力尚不明确")
    proj.add_hypothesis("所提方法优于传统滤波", predicted="SNR 提升>2dB", test_plan="在公开数据集上进行配对实验")
    proj.add_experiment({"design_type": "randomized controlled trial", "sample_size": 60, "hypothesis_id": "H1",
                         "randomization": "被试内随机", "blinding": "双盲"})
    proj.record_analysis({"test": "welch_t", "mean1": 3.1, "mean2": 0.2, "p": 0.003, "n1": 30, "n2": 30,
                          "conclusion": "显著"}, title="去噪提升", data_path="x.csv")
    proj.save()
    return proj


class _NullCompanion:
    def set_state(self, s):
        pass

    def do_action(self, a, d=None):
        return True

    def say(self, t, duration=5.0):
        pass

    def set_level(self, v):
        pass


class _FakeRouter:
    def __init__(self, reply="Fake academic English abstract."):
        self.reply = reply
        self.calls = []

    def chat(self, messages, max_tokens=512, **kw):
        self.calls.append(messages)
        return {"content": self.reply}

    def close(self):
        pass


# ============================================================================ 高级统计
class MetaTests(unittest.TestCase):
    def test_chi2_sf(self):
        self.assertAlmostEqual(R.chi2_sf(3.8415, 1), 0.05, places=3)
        self.assertAlmostEqual(R.chi2_sf(5.9915, 2), 0.05, places=3)
        self.assertEqual(R.chi2_sf(0.0, 3), 1.0)

    def test_pool_effects_fixed_and_heterogeneity(self):
        res = R.pool_effects([0.2, 0.5, 0.35, 0.1], [0.1, 0.12, 0.2, 0.08], labels=["A", "B", "C", "D"])
        self.assertEqual(res["test"], "meta")
        self.assertEqual(res["k"], 4)
        self.assertEqual(res["model"], "random")          # I²≈63% → auto 选随机效应
        self.assertGreater(res["i2"], 50)
        self.assertGreater(res["tau2"], 0)
        self.assertAlmostEqual(res["fixed"]["estimate"], 0.2255, places=3)
        self.assertAlmostEqual(res["random"]["estimate"], 0.2647, places=3)
        self.assertTrue(res["fixed"]["ci"][0] < res["fixed"]["estimate"] < res["fixed"]["ci"][1])
        self.assertEqual(len(res["prediction_interval"]), 2)
        self.assertEqual(len(res["studies"]), 4)
        self.assertAlmostEqual(sum(s["weight_random"] for s in res["studies"]), 1.0, places=6)

    def test_pool_effects_homogeneous_prefers_fixed(self):
        res = R.pool_effects([0.50, 0.51, 0.49, 0.50], [0.1, 0.1, 0.1, 0.1])
        self.assertEqual(res["model"], "fixed")
        self.assertLess(res["i2"], 5)
        self.assertAlmostEqual(res["fixed"]["estimate"], 0.50, places=3)
        pi = res["prediction_interval"]
        self.assertLess(pi[0], res["random"]["estimate"])
        self.assertGreater(pi[1], res["random"]["estimate"])
        self.assertIsNone(R.pool_effects([0.5, 0.52], [0.1, 0.1])["prediction_interval"])  # k<3 不报预测区间

    def test_pool_effects_measures_and_errors(self):
        r1 = R.pool_effects([0.3, 0.4], [0.1, 0.1], measure="correlation", model="fixed")
        self.assertLess(r1["estimate"], 0.4)  # tanh 反变换
        self.assertGreater(r1["estimate"], 0.25)
        r2 = R.pool_effects([0.5, 0.6], [0.1, 0.1], measure="odds_ratio", model="fixed")
        self.assertGreater(r2["estimate"], 1.0)
        self.assertIn("error", R.pool_effects([0.1], [0.1, 0.2]))
        self.assertIn("error", R.pool_effects([0.1], [0.0]))
        self.assertIn("error", R.pool_effects([], []))

    def test_format_and_forest_text(self):
        res = R.pool_effects([0.2, 0.5, 0.35], [0.1, 0.12, 0.2], labels=["StudyA", "StudyB", "StudyC"])
        txt = R.format_meta(res)
        self.assertIn("元分析", txt)
        self.assertIn("I²", txt)
        self.assertIn("预测区间", txt)
        forest = R.forest_text(res)
        self.assertIn("StudyA", forest)
        self.assertIn("合并效应", forest)
        self.assertEqual(R.format_meta({"error": "x"}), "元分析失败：x")

    def test_multiple_comparisons(self):
        bh = R.multiple_comparisons([0.01, 0.04, 0.03, 0.2], method="bh")
        self.assertEqual(bh["m"], 4)
        self.assertAlmostEqual(max(bh["adjusted"]), 0.2, places=6)
        self.assertTrue(bh["rejected"][0])
        self.assertFalse(bh["rejected"][1])
        bonf = R.multiple_comparisons([0.01, 0.04, 0.03, 0.2], method="bonferroni")
        self.assertAlmostEqual(bonf["adjusted"][0], 0.04, places=6)
        self.assertAlmostEqual(bonf["adjusted"][3], 0.8, places=6)
        holm = R.multiple_comparisons([0.01, 0.04, 0.03, 0.2], method="holm")
        self.assertAlmostEqual(holm["adjusted"][1], 0.09, places=6)
        self.assertEqual(holm["adjusted"][0], bonf["adjusted"][0])
        self.assertIn("error", R.multiple_comparisons([1.5]))
        self.assertIn("error", R.multiple_comparisons([0.5], method="nope"))
        self.assertIn("error", R.multiple_comparisons([]))
        self.assertIn("BH", R.format_multiple(bh))

    def test_mann_whitney(self):
        sep = R.mann_whitney_u([1, 2, 3, 4, 5, 6], [7, 8, 9, 10, 11, 12])
        self.assertEqual(sep["test"], "mann_whitney")
        self.assertLess(sep["p"], 0.05)
        self.assertEqual(sep["U"], 0.0)
        same = R.mann_whitney_u([1, 2, 3, 4, 5, 6], [1, 2, 3, 4, 5, 6])
        self.assertGreater(same["p"], 0.9)
        self.assertIn("error", R.mann_whitney_u([1], [2, 3]))
        self.assertIn("Mann–Whitney", R.format_result(sep))

    def test_wilcoxon_and_kruskal(self):
        w = R.wilcoxon_signed_rank([1, 2, 3, 4, 5, 6, 7], [2, 2, 4, 5, 6, 8, 9])
        self.assertEqual(w["test"], "wilcoxon")
        self.assertLess(w["p"], 0.05)
        self.assertIn("error", R.wilcoxon_signed_rank([1, 2], [1, 2]))
        self.assertIn("error", R.wilcoxon_signed_rank([1, 2, 3], [1, 2]))
        k = R.kruskal_wallis([1, 2, 3], [4, 5, 6], [7, 8, 9])
        self.assertEqual(k["test"], "kruskal")
        self.assertAlmostEqual(k["H"], 7.2, places=2)
        self.assertLess(k["p"], 0.05)
        self.assertIn("error", R.kruskal_wallis([1, 2, 3]))

    def test_simulate_power(self):
        res = R.simulate_two_means(0.5, 64, 0.05, 300, 42)
        self.assertEqual(res["test"], "sim_power")
        self.assertEqual(res["n_sim"], 300)
        self.assertGreater(res["power"], 0.70)
        self.assertLess(res["power"], 0.95)
        self.assertEqual(res["key_result"], "power")
        # 同一随机种子结果可复现
        self.assertEqual(res["power"], R.simulate_two_means(0.5, 64, 0.05, 300, 42)["power"])
        # 零效应 → 经验 I 类错误率
        t1 = R.simulate_two_means(0.0, 30, 0.05, 300, 7)
        self.assertEqual(t1["key_result"], "type1_error")
        self.assertLess(t1["power"], 0.15)
        rc = R.simulate_correlation(0.3, 100, 0.05, 300, 7)
        self.assertEqual(rc["design"], "correlation")
        self.assertGreater(rc["power"], 0.6)
        self.assertIn("error", R.simulate_two_means(0.5, 2))
        self.assertIn("蒙特卡洛", R.format_sim(res))


# ============================================================================ 引用库与引用核查
class CitationTests(unittest.TestCase):
    BIB = """@article{smith2020deep,
  title = {Deep Learning for {EEG} Denoising},
  author = {Smith, John and Lee, Anna},
  year = {2020},
  journal = {Journal of Neural Engineering},
  doi = {10.1/abc},
  abstract = {We show that ...}
}
@inproceedings{wang2021survey,
  title = "A Survey of Methods",
  author = {Wang, Wei},
  booktitle = {NeurIPS},
  year = 2021,
  url = {https://example.org/x}
}
"""

    def test_parse_bibtex(self):
        rows = R.parse_bibtex(self.BIB)
        self.assertEqual([r["key"] for r in rows], ["smith2020deep", "wang2021survey"])
        self.assertEqual(rows[0]["authors"], ["John Smith", "Anna Lee"])
        self.assertEqual(rows[0]["title"], "Deep Learning for {EEG} Denoising")
        self.assertEqual(rows[0]["year"], 2020)
        self.assertEqual(rows[1]["venue"], "NeurIPS")
        self.assertEqual(rows[1]["year"], 2021)
        self.assertEqual(rows[1]["type"], "inproceedings")

    def test_to_bibtex_and_roundtrip(self):
        rows = R.parse_bibtex(self.BIB)
        out = R.to_bibtex(rows)
        self.assertIn("@article{smith2020deep", out)
        self.assertIn("author = {Smith, John and Lee, Anna}", out)
        again = R.parse_bibtex(out)
        self.assertEqual(len(again), 2)
        self.assertEqual(again[0]["doi"], "10.1/abc")

    def test_ris_roundtrip(self):
        rows = R.parse_bibtex(self.BIB)
        ris = R.to_ris(rows)
        self.assertIn("TY  - JOUR", ris)
        self.assertIn("ER  - ", ris)
        back = R.parse_ris(ris)
        self.assertEqual(len(back), 2)
        self.assertEqual(back[0]["title"], "Deep Learning for {EEG} Denoising")
        self.assertEqual(back[0]["year"], 2020)
        self.assertEqual(back[0]["doi"], "10.1/abc")

    def test_library_dedupe_search_save(self):
        lib = R.CitationLibrary()
        self.assertEqual(lib.from_text(self.BIB), 2)
        self.assertEqual(lib.from_text(self.BIB), 0)  # 去重
        self.assertEqual(lib.from_text(R.to_ris(lib.items)), 0)
        self.assertEqual(len(lib.items), 2)
        self.assertEqual([x["key"] for x in lib.search("eeg")], ["smith2020deep"])
        self.assertEqual(lib.get("wang2021survey")["year"], 2021)
        with tempfile.TemporaryDirectory() as tmp:
            p = lib.save(Path(tmp) / "library.json")
            self.assertTrue(p.is_file())
            lib2 = R.CitationLibrary.load(p)
            self.assertEqual(len(lib2.items), 2)
            self.assertEqual(sorted(lib2.keys()), ["smith2020deep", "wang2021survey"])

    def test_extract_cite_keys(self):
        text = "A [@k1] B [@k2; @k3] C [k4, k5] D [12] E [see figure] F [@k1]"
        self.assertEqual(R.extract_cite_keys(text), ["k1", "k2", "k3", "k4", "k5"])

    def test_verify_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            km = R.source_key_map(proj.sources)
            k1 = km["S1"]
            ok = R.verify_citations(f"Text [@{k1}].", proj.sources)
            self.assertTrue(ok["ok"])
            self.assertEqual(len(ok["unused"]), 2)
            bad = R.verify_citations(f"Text [@{k1}] and [@ghost2099].", proj.sources)
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["missing"], ["ghost2099"])
            self.assertIn("幽灵引用", R.format_verification(bad))
            # 支持项目内来源 id 形式
            by_id = R.verify_citations("See [S1] and [S2].", proj.sources)
            self.assertTrue(by_id["ok"])

    def test_references_with_keys_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            refs = R.references_with_keys(proj.sources)
            self.assertIn("[@", refs)
            p = R.write_bibtex_file(proj.sources, Path(tmp) / "refs.bib")
            self.assertTrue(p.is_file())
            self.assertEqual(len(R.parse_bibtex(p.read_text(encoding="utf-8"))), 3)


# ============================================================================ 论文初稿 / LaTeX / 自查 / 审稿
class DraftTests(unittest.TestCase):
    def test_draft_paper_structure_and_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            d = R.draft_paper(proj)
            self.assertEqual(list(d["sections"].keys()), ["Introduction", "Methods", "Results", "Discussion", "Conclusion", "References"])
            for head in ("## 摘要", "## Abstract", "## 1 Introduction", "## 2 Methods", "## 3 Results", "## 4 Discussion", "## 5 Conclusion", "## References"):
                self.assertIn(head, d["markdown"])
            self.assertTrue(d["verification"]["ok"], d["verification"])
            self.assertEqual(d["verification"]["missing"], [])
            self.assertEqual(d["verification"]["unused"], [])
            self.assertEqual(len(d["citations"]), 3)
            self.assertIn("EEG", d["abstract_zh"])
            self.assertIn("Objective", d["abstract_en"])
            self.assertEqual(d["abstract_source"], "template")
            self.assertTrue(3 <= len(d["keywords"]) <= 6)
            self.assertIn("H1", d["sections"]["Discussion"])
            self.assertIn("局限", d["sections"]["Discussion"])
            self.assertIn("Welch", d["sections"]["Results"])
            self.assertGreater(d["words"], 200)

    def test_draft_empty_project_is_graceful(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = R.create_project(None, title="空项目", question="这是一个尚无任何资料的问题？", store_dir=Path(tmp) / "res")
            d = R.draft_paper(proj)
            self.assertIn("尚未", d["markdown"])
            self.assertTrue(d["verification"]["ok"])
            self.assertIn("目的：", d["abstract_zh"])

    def test_abstract_with_router(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            rt = _FakeRouter("This study shows that deep learning improves EEG denoising.")
            ab = R.abstract_bilingual(proj, router=rt)
            self.assertEqual(ab["source"], "router")
            self.assertEqual(ab["en"], "This study shows that deep learning improves EEG denoising.")
            self.assertEqual(len(rt.calls), 1)

    def test_markdown_to_latex(self):
        md = ("# 我的论文\n\n> 元信息\n\n## 摘要\n\n这是**摘要**文本，含 50% 与 a_b。\n\n"
              "## 1 Introduction\n\n如文献 [@smith2020deep; @wang2021survey] 所述，见[链接](https://example.org)。\n\n"
              "- 要点一\n- 要点二 `code`\n\n1. 第一步\n2. 第二步\n\n"
              "| 编号 | 论断 |\n|---|---|\n| C1 | 支持 |\n\n### 小节\n\n## References\n\n- ref\n")
        tex = R.markdown_to_latex(md, bib_file="references.bib")
        for needle in (r"\documentclass[UTF8]{ctexart}", r"\begin{document}", r"\maketitle", r"\begin{abstract}",
                       r"\end{abstract}", r"\section{Introduction}", r"\subsection{小节}", r"\textbf{摘要}",
                       r"\citep{smith2020deep,wang2021survey}", r"\begin{itemize}", r"\item 要点一",
                       r"\begin{enumerate}", r"\begin{tabular}", r"\toprule", r"50\%", r"a\_b",
                       r"\href{https://example.org}", r"\bibliography{references}", r"\end{document}"):
            self.assertIn(needle, tex, needle)
        self.assertNotIn("##", tex)
        self.assertNotIn("**", tex)
        # 英文文档不加载 ctex
        tex_en = R.markdown_to_latex("# Hello\n\n## Intro\n\nSome text.\n", doc_class="article")
        self.assertIn(r"\documentclass[11pt]{article}", tex_en)
        self.assertNotIn("ctexart", tex_en)

    def test_submission_checklist(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            md = R.draft_paper(proj)["markdown"]
            md += "\n数据可用性声明：数据可向作者索取。利益冲突声明：无。样本量 60，功效 0.8。\n"
            chk = R.submission_checklist(proj, md)
            self.assertGreaterEqual(chk["score"], 80)
            self.assertNotIn("利益冲突声明", chk["missing"])
            self.assertTrue(any(it["optional"] for it in chk["items"]))
            txt = R.checklist_markdown(chk)
            self.assertIn("投稿前自查清单", txt)
            # 空项目应挂多项
            empty = R.create_project(None, title="x", question="?", store_dir=Path(tmp) / "res2")
            chk2 = R.submission_checklist(empty)
            self.assertTrue(chk2["missing"])
            self.assertLess(chk2["score"], 50)

    def test_rebuttal(self):
        rb = R.rebuttal("1. The sample size is too small.\n\n2. Please clarify the statistical test used.", notes="已补充")
        self.assertIn("## Comment 1", rb)
        self.assertIn("## Comment 2", rb)
        self.assertIn("The sample size is too small.", rb)
        self.assertIn("已补充", rb)
        self.assertIn("作者回复", rb)
        # 无编号 → 按段落处理；空文本给占位
        self.assertIn("Comment 1", R.rebuttal("意见一\n\n意见二"))
        self.assertIn("请在此粘贴", R.rebuttal(""))
        rt = _FakeRouter("感谢意见，我们已修订。")
        rb2 = R.rebuttal("1. Clarify method.", router=rt)
        self.assertIn("感谢意见，我们已修订。", rb2)
        self.assertEqual(len(rt.calls), 1)

    def test_export_manuscript(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            out = Path(tmp) / "out"
            res = R.export_manuscript(proj, out)
            for k in ("markdown", "latex", "bibtex", "checklist"):
                self.assertTrue(Path(res["files"][k]).is_file(), k)
            tex = Path(res["files"]["latex"]).read_text(encoding="utf-8")
            self.assertIn(r"\bibliography{references}", tex)
            self.assertIn(r"\citep{", tex)
            self.assertNotIn("参考文献", tex)  # 交给 BibTeX 渲染
            self.assertIn("@", Path(res["files"]["bibtex"]).read_text(encoding="utf-8"))
            self.assertIn("# 投稿前自查清单", Path(res["files"]["checklist"]).read_text(encoding="utf-8"))
            self.assertEqual(res["title"], proj.title)


# ============================================================================ 证据评价与研究议程
class AppraisalTests(unittest.TestCase):
    def test_screen_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            res = R.screen_sources(proj.sources, include=["EEG"], exclude=["Survey of"])
            self.assertEqual(res["total"], 3)
            self.assertEqual(res["excluded"], 1)
            self.assertEqual(res["included"], 2)
            row = {r["id"]: r for r in res["rows"]}
            self.assertEqual(row["S2"]["decision"], "exclude")
            self.assertEqual(row["S1"]["decision"], "include")
            self.assertIn("初筛", R.format_screening(res))
            res2 = R.screen_sources(proj.sources, include=["quantum mechanics"])
            self.assertEqual(res2["included"], 0)
            res3 = R.screen_sources(proj.sources)
            self.assertEqual(res3["included"], 3)

    def test_prisma_flow(self):
        flow = R.prisma_flow(10, duplicates=2, excluded_title_abstract=3, excluded_fulltext=1, reasons={"review": 1})
        f = flow["flow"]
        self.assertEqual((f["identified"], f["screened"], f["fulltext"], f["included"]), (10, 8, 5, 4))
        self.assertTrue(flow["ok"])
        md = R.prisma_markdown(flow)
        self.assertIn("PRISMA", md)
        self.assertIn("纳入", md)
        bad = R.prisma_flow(10, duplicates=2, screened=9, excluded_title_abstract=1, fulltext=5, excluded_fulltext=1, included=3)
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["warnings"])

    def test_grade_evidence(self):
        rct_sources = [
            {"id": "S1", "title": "Randomized controlled trial of X", "venue": "Nature", "analysis": {"cohen_d": 1.2}},
            {"id": "S2", "title": "Another randomized trial", "venue": "Lancet", "analysis": {"effect_size": 0.9}},
            {"id": "S3", "title": "RCT replication", "venue": "BMJ"},
        ]
        hi = R.grade_evidence({"claim": "X 有效", "support": ["S1", "S2", "S3"]}, rct_sources)
        self.assertEqual(hi["certainty"], "high")
        self.assertEqual(hi["score"], 4)
        self.assertTrue(any("大效应" in x for x in hi["upgrades"]))
        self.assertTrue(any("一致" in x for x in hi["upgrades"]))
        low = R.grade_evidence({"claim": "Y 有效", "support": ["S9"]},
                               [{"id": "S9", "title": "A case study", "venue": "arxiv"}])
        self.assertLessEqual(low["score"], 1)
        self.assertEqual(low["certainty"], "very_low")
        none = R.grade_evidence("无证据论断", [])
        self.assertEqual(none["score"], 0)
        contested = R.grade_evidence({"claim": "Z", "support": ["S1"], "contradict": ["S2"]},
                                     [{"id": "S1", "title": "cohort study", "venue": "J"},
                                      {"id": "S2", "title": "cohort study", "venue": "J"}])
        self.assertTrue(any("不一致" in x for x in contested["downgrades"]))

    def test_grade_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            res = R.grade_project(proj)
            self.assertEqual(len(res["rows"]), 3)
            self.assertGreater(res["mean_score"], 0)
            self.assertTrue(res["distribution"])
            self.assertIn("证据分级", R.grade_markdown(res))

    def test_next_questions_agenda(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = _make_project(tmp)
            proj.add_claim("单来源论断需要独立重复", support=["S1"], confidence=0.5)
            items = R.next_questions(proj)
            kinds = {it["kind"] for it in items}
            self.assertIn("verify_claim", kinds)       # unknown claim
            self.assertIn("resolve_conflict", kinds)   # contested/refuted
            self.assertIn("replicate", kinds)          # only one support
            for it in items:
                self.assertIn("question", it)
                self.assertIn("priority", it)
            md = R.agenda_markdown(items)
            self.assertIn("下一步研究议程", md)
            # 所有假设都已安排实验 → 不再生成 test_hypothesis；空项目 → 给出文献检索建议
            proj2 = proj.add_hypothesis("新的未检验假设 H2", test_plan="")
            self.assertTrue(any(it["kind"] == "test_hypothesis" for it in R.next_questions(proj)))
            empty = R.create_project(None, title="空", question="问题？", store_dir=Path(tmp) / "res3")
            self.assertEqual(R.next_questions(empty)[0]["kind"], "literature")


# ============================================================================ 可视化
class VizTests(unittest.TestCase):
    def test_svg_charts(self):
        bar = R.svg_bar(["甲", "乙"], [1.5, 2.5], title="柱状图")
        sc = R.svg_scatter([1, 2, 3], [2, 1, 4], xlabel="x", ylabel="y", title="散点")
        box = R.svg_box({"g1": [1, 2, 3, 4], "g2": [3, 4, 5, 6, 9]}, title="箱线")
        hist = R.svg_hist([1, 2, 2, 3, 3, 3, 4], bins=5, title="直方")
        for s in (bar, sc, box, hist):
            self.assertTrue(s.startswith("<svg"))
            self.assertIn("</svg>", s)
        self.assertIn("柱状图", bar)
        self.assertIn("甲", bar)
        self.assertIn("<circle", sc)
        self.assertIn("<rect", box)
        self.assertIn("频数", hist)
        self.assertEqual(R.svg_bar([], []).count("<svg"), 1)

    def test_svg_forest_and_save(self):
        res = R.pool_effects([0.2, 0.5, 0.35], [0.1, 0.12, 0.2], labels=["A", "B", "C"])
        svg = R.svg_forest(res)
        self.assertIn("<svg", svg)
        self.assertIn("<polygon", svg)
        self.assertIn("I²=", svg)
        self.assertIn("B", svg)
        with tempfile.TemporaryDirectory() as tmp:
            p = R.save_svg(svg, Path(tmp) / "forest.svg")
            self.assertTrue(Path(p).is_file())
            self.assertIn("<svg", Path(p).read_text(encoding="utf-8"))


# ============================================================================ CLI / 助手接线
class Cli012Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.cfg = Path(self.tmp) / "config.json"
        self.cfg.write_text(json.dumps({"_config_path": str(self.cfg),
                                        "research": {"store_dir": str(Path(self.tmp) / "rs"), "online_search": False}}),
                            encoding="utf-8")
        self.proj = _make_project(self.tmp, sub="rs")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        from amika_ng import cli as cli_mod
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli_mod.main(argv + ["--config", str(self.cfg)])
        return rc, buf.getvalue()

    def test_parser_choices(self):
        from amika_ng import cli as cli_mod
        parser = cli_mod.build_parser()
        for act in ("meta", "multiple", "nonparam", "simulate", "bib", "cite", "draft", "latex", "rebuttal",
                    "screen", "prisma", "grade", "agenda", "plot"):
            a = parser.parse_args(["research", act])
            self.assertEqual(a.res_action, act)
        a = parser.parse_args(["research", "meta", "--effects", "0.2,0.5", "--ses", "0.1,0.1", "--model", "fixed"])
        self.assertEqual(a.model, "fixed")
        with self.assertRaises(SystemExit):
            parser.parse_args(["research", "nope"])

    def test_cli_meta_multiple_nonparam_simulate(self):
        rc, out = self._run(["research", "meta", "--effects", "0.2,0.5,0.35", "--ses", "0.1,0.12,0.2",
                             "--labels", "A,B,C", "--project", self.proj.id, "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(data["test"], "meta")
        rc, out = self._run(["research", "meta", "--effects", "0.2,0.5", "--ses", "0.1,0.12"])
        self.assertEqual(rc, 0)
        self.assertIn("元分析", out)
        self.assertIn("合并效应", out)
        rc, out = self._run(["research", "multiple", "--pvals", "0.01,0.04,0.2", "--method", "holm"])
        self.assertEqual(rc, 0)
        self.assertIn("HOLM", out)
        rc, out = self._run(["research", "nonparam", "--test", "mannwhitney", "--a", "1,2,3,4,5", "--b", "7,8,9,10,11"])
        self.assertEqual(rc, 0)
        self.assertIn("Mann–Whitney", out)
        rc, out = self._run(["research", "nonparam", "--test", "kruskal", "--table", "1,2,3;4,5,6;7,8,9"])
        self.assertEqual(rc, 0)
        self.assertIn("Kruskal", out)
        rc, out = self._run(["research", "simulate", "--effect", "0.5", "--n", "64", "--n-sim", "200", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["n_sim"], 200)
        rc, out = self._run(["research", "simulate", "--rho", "0.3", "--n", "80", "--n-sim", "200"])
        self.assertEqual(rc, 0)
        self.assertIn("correlation", out)

    def test_cli_bib_cite_draft_latex(self):
        rc, out = self._run(["research", "bib", "--project", self.proj.id, "--out", str(Path(self.tmp) / "refs.bib")])
        self.assertEqual(rc, 0)
        self.assertIn("已导出 BibTeX", out)
        self.assertTrue((Path(self.tmp) / "refs.bib").is_file())
        self.assertTrue((Path(self.tmp) / "rs" / "library.json").is_file())

        out_dir = Path(self.tmp) / "out"
        rc, out = self._run(["research", "draft", "--project", self.proj.id, "--out", str(out_dir)])
        self.assertEqual(rc, 0)
        self.assertIn("论文初稿已导出", out)
        self.assertTrue((out_dir / "manuscript.md").is_file())
        self.assertTrue((out_dir / "manuscript.tex").is_file())
        self.assertTrue((out_dir / "references.bib").is_file())
        self.assertTrue((out_dir / "submission_checklist.md").is_file())

        rc, out = self._run(["research", "cite", "--project", self.proj.id, "--file", str(out_dir / "manuscript.md")])
        self.assertEqual(rc, 0)
        self.assertIn("引用核查", out)

        tex_path = Path(self.tmp) / "single.tex"
        rc, out = self._run(["research", "latex", "--file", str(out_dir / "manuscript.md"), "--out", str(tex_path)])
        self.assertEqual(rc, 0)
        self.assertTrue(tex_path.is_file())
        self.assertIn(r"\section{", tex_path.read_text(encoding="utf-8"))

        rc, out = self._run(["research", "draft", "--project", self.proj.id])
        self.assertEqual(rc, 0)
        self.assertIn("## 摘要", out)

    def test_cli_rebuttal_screen_prisma_grade_agenda_plot(self):
        rv = Path(self.tmp) / "review.txt"
        rv.write_text("1. Sample size too small.\n\n2. Clarify the test.", encoding="utf-8")
        rc, out = self._run(["research", "rebuttal", "--file", str(rv), "--out", str(Path(self.tmp) / "resp.md")])
        self.assertEqual(rc, 0)
        self.assertTrue((Path(self.tmp) / "resp.md").is_file())
        self.assertIn("Comment 2", (Path(self.tmp) / "resp.md").read_text(encoding="utf-8"))

        rc, out = self._run(["research", "screen", "--project", self.proj.id, "--include", "EEG", "--exclude", "Survey of"])
        self.assertEqual(rc, 0)
        self.assertIn("纳入 2 篇", out)

        rc, out = self._run(["research", "prisma", "--identified", "10", "--duplicates", "2",
                             "--excluded", "3", "--excluded-ft", "1"])
        self.assertEqual(rc, 0)
        self.assertIn("PRISMA", out)

        rc, out = self._run(["research", "grade", "--project", self.proj.id])
        self.assertEqual(rc, 0)
        self.assertIn("证据分级", out)

        rc, out = self._run(["research", "agenda", "--project", self.proj.id, "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out))

        csv_path = Path(self.tmp) / "data.csv"
        csv_path.write_text("group,score\nA,1\nA,2\nA,3\nB,4\nB,5\nB,6\n", encoding="utf-8")
        for kind in ("bar", "box", "hist"):
            out_svg = Path(self.tmp) / f"{kind}.svg"
            rc, out = self._run(["research", "plot", "--file", str(csv_path), "--group", "group", "--value", "score",
                                 "--kind", kind, "--out", str(out_svg)])
            self.assertEqual(rc, 0, out)
            self.assertTrue(out_svg.is_file())
            self.assertIn("<svg", out_svg.read_text(encoding="utf-8"))
        sc_svg = Path(self.tmp) / "scatter.svg"
        rc, out = self._run(["research", "plot", "--file", str(csv_path), "--x", "score", "--y", "score",
                             "--kind", "scatter", "--out", str(sc_svg)])
        self.assertEqual(rc, 0, out)
        self.assertIn("<circle", sc_svg.read_text(encoding="utf-8"))

    def test_cli_meta_file_and_svg(self):
        csv_path = Path(self.tmp) / "effects.csv"
        csv_path.write_text("study,effect,se\nA,0.2,0.1\nB,0.5,0.12\nC,0.35,0.2\n", encoding="utf-8")
        svg_path = Path(self.tmp) / "forest.svg"
        rc, out = self._run(["research", "meta", "--file", str(csv_path), "--out", str(svg_path)])
        self.assertEqual(rc, 0, out)
        self.assertIn("元分析", out)
        self.assertTrue(svg_path.is_file())
        self.assertIn("<polygon", svg_path.read_text(encoding="utf-8"))

    def test_assistant_draft_and_agenda_commands(self):
        from amika_ng.pet_assistant import PetAssistant
        from amika_ng import config as cfg_mod
        cfg = cfg_mod.load_config(str(self.cfg))
        cfg["selfmodel"] = {"enabled": False}
        pa = PetAssistant(cfg, companion=_NullCompanion(), router=None, auto_speak=False)
        res = pa.handle(f"/draft {self.proj.id}")
        self.assertTrue(res.get("ok"))
        self.assertEqual(res.get("kind"), "draft")
        self.assertIn("论文初稿", res["text"])
        res2 = pa.handle(f"/agenda {self.proj.id}")
        self.assertTrue(res2.get("ok"))
        self.assertEqual(res2.get("kind"), "agenda")
        self.assertIn("研究议程", res2["text"])
        res3 = pa.handle("/初稿 nosuchproject")
        self.assertEqual(res3.get("kind"), "draft")
        self.assertIn("失败", res3["text"])


if __name__ == "__main__":
    unittest.main()