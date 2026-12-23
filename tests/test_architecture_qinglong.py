# -*- coding: utf-8 -*-
"""青龙 AI 助理 × 自研多模态超模统一架构契约测试。

锁定：身份仅东方青龙（龙女）、分层文档存在、助理入口与多模态核心挂点存在。
"""
from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class QinglongArchitectureContractTests(unittest.TestCase):
    def test_unified_architecture_doc_identity_locked(self):
        doc = (ROOT / "docs" / "architecture_qinglong_assistant_multimodal.md").read_text(encoding="utf-8")
        for phrase in (
            "只仅仅是东方青龙（龙女）",
            "不是华智冰",
            "不做「华智冰式虚拟学生 × 东方青龙化身」",
            "L0 身份/安全",
            "L2 青龙助理编排层",
            "L3 自研多模态超模核心",
            "L5 数据-训练-评测-成长飞轮",
        ):
            self.assertIn(phrase, doc)
        # 防止把华智冰写成产品身份（出现时必须带否定/对照语境由上面短语覆盖）
        self.assertNotIn("产品是华智冰", doc)
        self.assertNotIn("东方青龙是华智冰", doc)

    def test_assistant_orchestration_contract_methods_exist(self):
        from amika_ng.superbody import SuperMultimodal
        for name in ("chat", "perceive", "recall", "remember", "resolve_brain",
                     "invoke_capability", "status", "close"):
            self.assertTrue(callable(getattr(SuperMultimodal, name, None)), name)
        # chat 必须仍接受 perception 与 image_path（多模态入口）
        sig = inspect.signature(SuperMultimodal.chat)
        self.assertIn("perception", sig.parameters)
        self.assertIn("image_path", sig.parameters)

    def test_multimodal_core_and_growth_modules_exist(self):
        import importlib
        for mod in (
            "amika_ng.selfmodel.multimodal_io",
            "amika_ng.selfmodel.multimodal_core",
            "amika_ng.selfmodel.mm_lite",
            "amika_ng.selfmodel.multimodal_alignment",
            "amika_ng.selfmodel.growth",
            "amika_ng.selfmodel.prompt_eval",
        ):
            m = importlib.import_module(mod)
            self.assertIsNotNone(m, mod)

    def test_adr015_present(self):
        review = (ROOT / "docs" / "architecture_review_2026-12.md").read_text(encoding="utf-8")
        self.assertIn("ADR-015", review)
        self.assertIn("只仅仅是东方青龙（龙女）", review)
        self.assertIn("不是华智冰", review)


if __name__ == "__main__":
    unittest.main()