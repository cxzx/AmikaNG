# -*- coding: utf-8 -*-
"""0.43.0 主核成长闭环测试：学期账本 / 晋级门禁 / 回放红线 / 能力调度归口。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from amika_ng.selfmodel import growth
from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS, CapabilityDispatcher


class GrowthLedgerTests(unittest.TestCase):
    def test_semesters_are_ordered_and_self_contained(self):
        stages = growth.list_semesters()
        self.assertEqual(len(stages), 6)
        self.assertEqual(stages[0]["id"], "year1-fall")
        self.assertEqual(stages[-1]["id"], "year4")
        self.assertEqual(len({s["id"] for s in stages}), len(stages))
        self.assertEqual(growth.growth_status.__module__, "amika_ng.selfmodel.growth")

    def test_empty_record_does_not_advance(self):
        with tempfile.TemporaryDirectory() as td:
            res = growth.growth_record({}, notes="baseline", store_dir=td)
            self.assertTrue(res["ok"])
            self.assertFalse(res["record"]["passed"])
            self.assertEqual(res["semester_index"], 0)
            self.assertIsNone(res["advanced_to"])

    def test_passing_metrics_advance_and_persist(self):
        with tempfile.TemporaryDirectory() as td:
            res = growth.growth_record(
                {"creation": 0.5, "knowledge": 0.45, "retention_ratio": 1.05},
                notes="入学评测", store_dir=td,
            )
            self.assertTrue(res["record"]["passed"])
            self.assertEqual(res["semester_index"], 1)
            self.assertEqual(res["advanced_to"], "year1-spring")
            self.assertTrue((Path(td) / "growth_ledger.json").is_file())

            st = growth.growth_status(store_dir=td)
            self.assertEqual(st["semester"]["id"], "year1-spring")
            self.assertEqual(st["identity"], "东方青龙（龙女）")
            self.assertEqual(len(st["history"]), 1)
            self.assertGreater(st["average_score"], 0.0)

    def test_retention_redline_blocks_advance(self):
        with tempfile.TemporaryDirectory() as td:
            res = growth.growth_record(
                {"creation": 0.9, "knowledge": 0.9, "retention_ratio": 1.3},
                store_dir=td,
            )
            self.assertFalse(res["record"]["retention_ok"])
            self.assertFalse(res["record"]["passed"])
            self.assertEqual(res["semester_index"], 0)

    def test_plan_returns_actions_and_curriculum_hint(self):
        with tempfile.TemporaryDirectory() as td:
            growth.growth_record(
                {"creation": 0.5, "knowledge": 0.45, "retention_ratio": 1.0},
                store_dir=td,
            )
            plan = growth.growth_plan(store_dir=td)
            self.assertTrue(plan["ok"])
            self.assertEqual(plan["semester"]["id"], "year1-spring")
            self.assertTrue(plan["actions"])
            self.assertGreaterEqual(plan["curriculum_hint"]["stages"], 2)
            self.assertLessEqual(plan["curriculum_hint"]["replay_ratio"], 0.25)
            self.assertEqual(plan["identity"], "东方青龙（龙女）")

    def test_graduation_on_last_semester(self):
        with tempfile.TemporaryDirectory() as td:
            ledger = growth.GrowthLedger(td)
            ledger.state["semester_index"] = len(growth.SEMESTERS) - 1
            res = ledger.record({"emotion": 0.9, "reasoning": 0.9, "creation": 0.9})
            self.assertTrue(res["record"]["passed"])
            self.assertTrue(res["graduated"])
            self.assertEqual(res["semester_index"], len(growth.SEMESTERS) - 1)


class GrowthCapabilityTests(unittest.TestCase):
    def test_capabilities_registered_and_module_available(self):
        names = {s["name"] for s in CAPABILITY_SPECS}
        for name in ("growth.status", "growth.record", "growth.plan"):
            self.assertIn(name, names)
        hub = CapabilityDispatcher({}, auto_bind=False)
        self.assertTrue(hub.module_available("selfmodel/growth"))
        with tempfile.TemporaryDirectory() as td:
            out = hub.invoke("growth.status", {"store_dir": td})
            self.assertTrue(out["ok"])
            self.assertEqual(out["result"]["identity"], "东方青龙（龙女）")

    def test_direction_docs_keep_qinglong_identity(self):
        root = Path(__file__).resolve().parents[1]
        direction = (root / "docs" / "direction_virtual_student_qinglong.md").read_text(encoding="utf-8")
        self.assertIn("只仅仅是", direction)
        self.assertIn("东方青龙（龙女）", direction)
        self.assertIn("不是「虚拟学生」", direction)
        self.assertIn("不做「华智冰式虚拟学生 × 东方青龙化身」", direction)


if __name__ == "__main__":
    unittest.main()