"""全球行业专家主核回归测试。"""
from __future__ import annotations

import unittest

import numpy as np

from amika_ng.selfmodel import capabilities as caps
from amika_ng.selfmodel import industry_experts as ie
from amika_ng.selfmodel import toolbox


class IndustryExpertTests(unittest.TestCase):
    def test_registered_core_and_capability(self):
        reg = toolbox.discover_modules()
        self.assertEqual(reg["amika_ng.selfmodel.industry_experts"]["lane"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.selfmodel.industry_experts"]["category"], "selfmodel_core")
        names = {s["name"] for s in caps.CAPABILITY_SPECS}
        for name in ("expert.route", "expert.brief", "expert.panel", "expert.list"):
            self.assertIn(name, names)
        from amika_ng import industry_experts as legacy_ie
        self.assertIs(legacy_ie, ie)
        d = caps.CapabilityDispatcher({}, auto_bind=False)
        res = d.invoke("expert.route", {"query": "光伏储能 度电成本 LCOE"})
        self.assertTrue(res["ok"])
        self.assertEqual(res["result"][0]["id"], "renewables")

    def test_taxonomy_size_and_matrix(self):
        st = ie.status()
        self.assertTrue(st["ok"])
        self.assertGreaterEqual(st["industries"], 30)
        self.assertIn("制造与能源", st["categories"])
        mat = ie.industry_matrix()
        self.assertIsInstance(mat, np.ndarray)
        self.assertEqual(mat.shape[0], st["industries"])
        norms = np.linalg.norm(mat, axis=1)
        self.assertTrue(np.allclose(norms, 1.0, atol=1e-4))
        self.assertEqual(len(ie.list_industries("科技与通信")), 5)

    def test_routing_multilingual_and_region(self):
        cases = [
            ("我们的 SaaS 订阅续费率和净留存下降，CAC 回收期变长", "software_cloud"),
            ("新能源汽车动力电池成本和充电网络", "automotive"),
            ("Hospital NPL ratio and net interest margin under pressure", "banking"),
            ("логистика склад доставка таможня", "logistics"),
            ("光伏电站 LCOE 与储能配比、弃风弃光", "renewables"),
            ("芯片晶圆代工封装良率与出口管制", "semiconductor"),
        ]
        for query, expected in cases:
            ranked = ie.rank_industries(query, top_k=3)
            self.assertTrue(ranked, query)
            self.assertEqual(ranked[0]["id"], expected, (query, ranked))
        ranked_cn = ie.rank_industries("新能源车 补贴 关税 本地建厂", top_k=3, country="俄罗斯")
        self.assertTrue(ranked_cn)
        self.assertEqual(ie.detect_region("Казахстан"), "CIS")
        self.assertEqual(ie.detect_region("德国"), "EU")
        self.assertEqual(ie.detect_region(""), "GLOBAL")
        self.assertEqual(ie.rank_industries(""), [])

    def test_expert_brief_and_panel(self):
        brief = ie.expert_brief("我们在俄罗斯做工业自动化产线改造，关注设备运维与回本周期",
                                country="俄罗斯", depth="deep")
        self.assertTrue(brief["ok"])
        self.assertEqual(brief["lead_expert"]["id"], "industrial_equipment")
        self.assertEqual(brief["region"]["region"], "RU")
        self.assertIn("本地语言与经销网络", brief["region"]["focus"])
        self.assertGreaterEqual(len(brief["analysis_steps"]), 10)
        self.assertGreaterEqual(len(brief["key_questions"]), 5)
        self.assertIn("不得虚构", brief["honesty_rule"])
        self.assertIn("工业制造与自动化", brief["system_prompt"])
        panel = ie.expert_panel("医院采购医疗器械的医保支付与诊疗效率", top_k=3)
        self.assertTrue(panel["ok"])
        self.assertGreaterEqual(len(panel["panel"]), 2)
        self.assertEqual(panel["panel"][0]["role"], "主专家")
        self.assertTrue(panel["chair"])
        with self.assertRaises(ValueError):
            ie.expert_brief("   ")
        with self.assertRaises(KeyError):
            ie.industry_profile("not-a-sector")


if __name__ == "__main__":
    unittest.main()