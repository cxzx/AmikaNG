"""写作自然度与设计审美工具箱（0.41.0）回归测试。"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import numpy as np

from amika_ng.selfmodel import capabilities as caps
from amika_ng.selfmodel import design_taste_toolbox as dt
from amika_ng.selfmodel import humanize_toolbox as hc
from amika_ng.selfmodel import toolbox

ROOT = Path(__file__).resolve().parents[1]


class HumanizeCoreTests(unittest.TestCase):
    def setUp(self):
        self.bad = ("在当今这个高速发展的时代，众所周知，某公司深度赋能行业，打造全方位闭环生态。"
                    "首先，我们需要多维度思考；其次，助力企业高质量发展；最后，综上所述，未来可期。")
        self.good = ("上周我们把结算页的加载时间从 3.2 秒压到 1.1 秒。做法很朴素：删掉两张用不上的轮播图，"
                     "把银行接口改成异步[1]。订单号 A-1024 的测试样本显示，转化率从 11% 升到 14%。"
                     "这个改动对海外区不适用，因为当地支付网关不支持批量请求。")

    def test_registered_as_core_and_capabilities(self):
        reg = toolbox.discover_modules()
        self.assertEqual(reg["amika_ng.selfmodel.humanize_toolbox"]["lane"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.selfmodel.humanize_toolbox"]["category"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.selfmodel.design_taste_toolbox"]["lane"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.selfmodel.design_taste_toolbox"]["category"], "selfmodel_core")
        names = {s["name"] for s in caps.CAPABILITY_SPECS}
        for name in ("write.scan", "write.score", "write.rewrite", "write.plain", "write.academic",
                     "write.style_distill", "write.style_audit", "write.prompt_enhance", "write.workflow",
                     "design.brief", "design.tokens", "design.palette", "design.smell", "design.audit"):
            self.assertIn(name, names)
        from amika_ng import humanize_toolbox as legacy_hc, design_taste_toolbox as legacy_dt
        self.assertIs(legacy_hc, hc)
        self.assertIs(legacy_dt, dt)
        d = caps.CapabilityDispatcher({}, auto_bind=False)
        res = d.invoke("write.score", {"text": self.bad})
        self.assertTrue(res["ok"])
        self.assertEqual(res["result"]["level"], "template")
        mat = caps.capability_matrix()
        self.assertEqual(mat.shape[0], len(caps.CAPABILITY_SPECS))

    def test_score_separates_template_from_natural(self):
        bad = hc.ai_flavor_score(self.bad)
        good = hc.ai_flavor_score(self.good)
        self.assertEqual(bad["level"], "template")
        self.assertEqual(good["level"], "natural")
        self.assertGreater(bad["score"], good["score"] + 30)
        self.assertGreaterEqual(bad["hit_count"], 6)
        self.assertIsInstance(np.asarray(list(good["dimensions"].values())), np.ndarray)
        hit = hc.scan_patterns(self.bad)
        self.assertTrue(any(h["category"] == "套话黑话" for h in hit))

    def test_rewrite_preserves_facts_and_lowers_score(self):
        src = self.bad + " 数据为 3.2 秒、12.5%，见[1] 与 https://example.com/a，公式 $x^2$，引用 (Smith, 2020)。"
        res = hc.rewrite_natural(src)
        self.assertTrue(res["ok"])
        self.assertTrue(res["preserved"]["ok"], res["preserved"])
        for token in ("3.2", "12.5%", "[1]", "https://example.com/a", "$x^2$", "(Smith, 2020)"):
            self.assertIn(token, res["text"])
        self.assertLess(res["score_after"], res["score_before"])
        self.assertNotIn("在当今这个高速发展的时代", res["text"])
        self.assertNotIn("深度赋能", res["text"])
        # 指定术语原样保护
        res2 = hc.rewrite_natural(self.bad, preserve_terms=["深度赋能"])
        self.assertIn("深度赋能", res2["text"])
        # 英文保守改写
        en = "In today's fast-paced world, it is important to note that we leverage robust tools to delve into 15% more data [2]."
        er = hc.rewrite_natural(en, lang="en")
        self.assertTrue(er["preserved"]["ok"])
        self.assertNotIn("In today's fast-paced world", er["text"])
        self.assertIn("15%", er["text"])
        self.assertIn("[2]", er["text"])

    def test_plain_language_change_log(self):
        text = "我们需要对现有流程进行多维度梳理，并且在此基础上进行优化，以便于提升整体效率。"
        res = hc.plain_language(text)
        self.assertTrue(res["ok"])
        self.assertTrue(res["changed"])
        self.assertGreaterEqual(len(res["changes"]), 2)
        self.assertTrue(res["preserved"]["ok"])
        self.assertIn("多个方面", res["text"])

    def test_academic_polish_protects_citations_and_math(self):
        text = "这个结果非常非常重要，show 了 12.5% 的提升 [1]，见 $x^2$ 与 https://doi.org/10.1/abc。"
        res = hc.polish_academic(text)
        self.assertTrue(res["preserved"]["ok"], res["preserved"])
        for token in ("12.5%", "[1]", "$x^2$", "https://doi.org/10.1/abc"):
            self.assertIn(token, res["text"])
        self.assertNotIn("非常", res["text"])

    def test_style_distill_and_audit(self):
        ref = "我一般先看数据。上周测了三次，每次都不一样。其实用户不关心技术名词，他们只想知道什么时候能到账。你呢？"
        prof = hc.distill_style_profile([ref, ref], name="data-notes")
        self.assertTrue(prof["ok"])
        self.assertEqual(prof["lang"], "zh")
        self.assertAlmostEqual(float(np.linalg.norm(np.asarray(prof["tone_vector"]))), 1.0, places=3)
        self.assertIn("prompt_block", prof)
        self.assertGreater(prof["metrics"]["question_ratio"], 0)
        audit = hc.style_audit(ref, prof)
        other = hc.style_audit("本研究通过系统性方法对多维指标体系进行综合评估，以期为相关领域提供理论支撑。", prof)
        self.assertGreaterEqual(audit["similarity"], other["similarity"])
        self.assertTrue(audit["suggestions"])
        with self.assertRaises(ValueError):
            hc.distill_style_profile("   ")

    def test_prompt_enhance_and_workflow(self):
        res = hc.enhance_prompt("写一篇关于远程协作的文章", audience="小团队负责人", tone="直接",
                                must_keep=["留存率 42%"])
        self.assertTrue(res["ok"])
        self.assertIn("留存率 42%", res["enhanced"])
        self.assertIn("不要机械使用", res["enhanced"])
        wf = hc.writing_workflow("小团队如何做用户访谈", audience="创业团队", target_chars=900)
        self.assertEqual([s["role"] for s in wf["stages"]], ["planner", "drafter", "critic", "reviser"])
        self.assertEqual(len(wf["outline"]), 4)
        self.assertEqual(sum(o["chars"] for o in wf["outline"]), 900)
        called = []

        def fake_gen(prompt, ctx):
            called.append(ctx.get("role", "first"))
            return f"文稿-{len(called)}"

        out = hc.run_writing_workflow("远程协作", fake_gen, target_chars=600)
        self.assertTrue(out["executed"])
        self.assertEqual(len(out["outputs"]), 4)
        self.assertEqual(out["final"], "文稿-4")
        self.assertIn("final_audit", out)
        plan_only = hc.run_writing_workflow("远程协作")
        self.assertFalse(plan_only["executed"])
        self.assertTrue(hc.status()["ok"])

    def test_no_external_project_names_in_core(self):
        forbidden = ["humanizer", "nuwa", "stop-slop", "stop slop", "shuorenhua", "ai-flavor-remover",
                     "de-ai-prompt", "writing-agent", "easywrite", "yotta", "frontend-design",
                     "awesome-design-md", "impeccable", "taste-skill", "hallmark"]
        for name in ("humanize_toolbox.py", "design_taste_toolbox.py"):
            text = (ROOT / "amika_ng" / "selfmodel" / name).read_text(encoding="utf-8").lower()
            for word in forbidden:
                self.assertNotIn(word, text, f"{name} 不应引用外部项目名 {word}")


class DesignTasteCoreTests(unittest.TestCase):
    def test_palette_contrast_and_scale_grid(self):
        for mode in ("light", "dark"):
            pal = dt.palette_from_seed("#1f4d46", mode=mode)
            self.assertGreaterEqual(pal["contrast"]["text_on_bg"], 4.5)
            self.assertGreaterEqual(pal["contrast"]["muted_on_bg"], 4.5)
            self.assertGreaterEqual(pal["contrast"]["accent_on_bg"], 4.5)
        scale = dt.type_scale(16, 1.25, 6)
        px = [x["px"] for x in scale]
        self.assertEqual(px, sorted(px))
        self.assertGreaterEqual(len(set(round(x, 2) for x in px)), 7)
        grid = dt.layout_grid(1440, 12, 24, 96)
        calc = 2 * 96 + 12 * grid["column_width"] + 11 * 24
        self.assertAlmostEqual(calc, 1440, places=1)
        with self.assertRaises(ValueError):
            dt.contrast_ratio("zzzzzz", "#ffffff")

    def test_aesthetic_brief_matches_direction_and_tokens(self):
        brief = dt.aesthetic_brief("web", mood="冷静 专业 研究 清晰", brand_words="报告", audience="研究员")
        self.assertEqual(brief["direction"], "editorial_swiss")
        self.assertTrue(brief["principles"])
        self.assertTrue(brief["checklist"])
        css = dt.design_tokens_css(brief)
        for var in ("--color-bg", "--font-display", "--radius", "--space-4", "--content-max"):
            self.assertIn(var, css)
        tech = dt.aesthetic_brief("app", mood="技术 开发 终端 文档")
        self.assertEqual(tech["direction"], "technical_mono")
        tokens2 = dt.design_tokens_css("warm_organic")
        self.assertIn("direction=warm_organic", tokens2)
        self.assertTrue(dt.status()["ok"])

    def test_template_smell_detection(self):
        bad = (
            '<div style="background: linear-gradient(135deg,#7c3aed,#3b82f6);min-height:100vh;text-align:center">'
            '<h1>一键解锁无限可能</h1><p>无缝连接 革新体验</p>'
            '<div class="card" style="border-radius:999px"></div>'
            '<div class="card" style="border-radius:24px"></div>'
            '<div class="card" style="border-radius:28px"></div>'
            '<div class="card" style="border-radius:32px;backdrop-filter:blur(20px)"></div>'
            '<div class="card" style="backdrop-filter:blur(16px)"></div></div>'
        )
        res = dt.detect_template_smell(bad)
        ids = {f["id"] for f in res["flags"]}
        self.assertGreaterEqual(res["score"], 50)
        self.assertEqual(res["level"], "template")
        self.assertIn("purple_blue_gradient", ids)
        self.assertIn("card_grid", ids)
        self.assertIn("hype_copy", ids)
        self.assertIn("generic_centered_hero", ids)
        self.assertIn("glassmorphism", ids)
        good = (
            '<main style="background:#f7f5ef;color:#191b1f;max-width:1180px;margin:0 auto">'
            '<h1 style="font-size:48px;line-height:1.1">把结算页从 3.2 秒压到 1.1 秒</h1>'
            '<p style="font-size:17px;line-height:1.6">删掉两张轮播图，银行接口改异步。</p>'
            '<a href="#detail" style="color:#1f4d46;border-bottom:1px solid">看测试数据</a></main>'
        )
        ok = dt.detect_template_smell(good)
        self.assertLess(ok["score"], 25)
        self.assertEqual(ok["level"], "distinct")
        self.assertEqual(ok["metrics"]["purple_blue_gradients"], 0)
        self.assertEqual(json.loads(json.dumps(ok))["level"], "distinct")

    def test_audit_design_with_brief(self):
        brief = dt.aesthetic_brief("web", mood="冷静 编辑 报告 研究")
        page = (
            '<html><body style="background:linear-gradient(90deg,#7c3aed,#2563eb)">'
            '<h1 style="font-family:Inter;border-radius:28px">一键解锁无限可能</h1>'
            + "".join(f'<div class="card" style="border-radius:26px"></div>' for _ in range(4))
            + "</body></html>"
        )
        audit = dt.audit_design(page, brief)
        self.assertIn(audit["level"], ("borderline", "template"))
        ids = {f["id"] for f in audit["flags"]}
        self.assertTrue({"purple_blue_gradient", "card_grid"} & ids)
        cleaner = '<main><h1>测试报告</h1><p>上周样本 42 份，结论如下。</p></main>'
        res = dt.audit_design(cleaner, brief)
        self.assertLess(res["score"], audit["score"])


if __name__ == "__main__":
    unittest.main()