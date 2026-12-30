# -*- coding: utf-8 -*-
"""0.43.0 主核成长闭环测试：学期账本 / 晋级门禁 / 回放红线 / 能力调度归口。"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from amika_ng import cli as cli_mod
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

    def test_continual_transfer_metrics_from_stage_task_matrix(self):
        matrix = [
            [0.8, 0.0, 0.0],
            [0.7, 0.9, 0.0],
            [0.5, 0.8, 0.95],
        ]
        m = growth.continual_metrics(matrix, baseline=[0.1, 0.1, 0.1])
        self.assertAlmostEqual(m["bwt"], -0.2)
        self.assertAlmostEqual(m["forgetting"], 0.2)
        self.assertAlmostEqual(m["fwt"], -0.1)
        with self.assertRaises(ValueError):
            growth.continual_metrics([[1.0, 0.0], [0.5, 0.7, 0.9]])
        with self.assertRaises(ValueError):
            growth.continual_metrics([[1.0, float("nan")], [0.5, 0.7]])

    def test_transfer_metrics_recorded_and_backfilled_from_meta(self):
        with tempfile.TemporaryDirectory() as td:
            res = growth.growth_record(
                {"creation": 0.1, "bwt": -0.2, "fwt": 0.05, "forgetting": 0.2},
                store_dir=td,
            )
            self.assertAlmostEqual(res["record"]["bwt"], -0.2)
            self.assertAlmostEqual(res["record"]["fwt"], 0.05)
            self.assertAlmostEqual(res["record"]["forgetting"], 0.2)
            self.assertFalse(res["record"]["passed"])

        with tempfile.TemporaryDirectory() as td:
            meta = Path(td) / "best.meta.json"
            meta.write_text(json.dumps({
                "step": 3000,
                "val_loss": 1.2,
                "evaluation_matrix": [[0.8, 0.0, 0.0], [0.7, 0.9, 0.0], [0.5, 0.8, 0.95]],
                "baseline": [0.1, 0.1, 0.1],
            }), encoding="utf-8")
            out = growth.growth_record_from_meta(meta, store_dir=td)
            rec = out["record"]
            self.assertAlmostEqual(rec["metrics"]["bwt"], -0.2)
            self.assertAlmostEqual(rec["metrics"]["forgetting"], 0.2)
            self.assertAlmostEqual(rec["metrics"]["fwt"], -0.1)
            self.assertFalse(rec["passed"])
            self.assertEqual(out["source"], str(meta))


    def test_curve_to_task_matrix_and_record_curve(self):
            curve = [
                {"step": 30, "eval_loss": 2.0, "top1": 0.50, "retention_loss": 1.2, "retention_top1": 0.80},
                {"step": 60, "eval_loss": 1.5, "top1": 0.60, "retention_loss": 1.0, "retention_top1": 0.85},
                {"step": 90, "eval_loss": 1.1, "top1": 0.40, "retention_loss": 0.9, "retention_top1": 0.90},
            ]
            conv = growth.curve_to_task_matrix(curve)
            self.assertEqual(conv["task_names"], ["eval", "retention"])
            self.assertEqual(conv["stage_steps"], [30, 90])
            self.assertEqual(conv["matrix"], [[0.50, 0.80], [0.40, 0.90]])
            self.assertEqual(conv["source_metric"], "top1")
            with tempfile.TemporaryDirectory() as td:
                out = growth.growth_record_from_curve(curve, notes="curve-test", store_dir=td, arm="A")
                rec = out["record"]
                self.assertAlmostEqual(rec["bwt"], -0.1)
                self.assertAlmostEqual(rec["forgetting"], 0.1)
                self.assertEqual(rec["evaluation_matrix"], [[0.50, 0.80], [0.40, 0.90]])
                self.assertEqual(rec["task_names"], ["eval", "retention"])
                self.assertEqual(rec["stage_steps"], [30, 90])
                self.assertIn("source=growth_curve:A", rec["notes"])
                self.assertFalse(rec["passed"])
            # 没有 top1 时把 loss 转成单调分数
            conv2 = growth.curve_to_task_matrix([
                {"step": 1, "eval_loss": 1.0, "retention_loss": 2.0},
                {"step": 2, "eval_loss": 0.5, "retention_loss": 1.0},
            ])
            self.assertEqual(conv2["source_metric"], "loss_score_1/(1+loss)")
            self.assertAlmostEqual(conv2["matrix"][0][0], 0.5)
            with self.assertRaises(ValueError):
                growth.curve_to_task_matrix([{"step": 1, "top1": 0.5}])


    def test_continual_order_report_insufficient_and_sensitive(self):
            m_a = [[0.8, 0.0, 0.0], [0.7, 0.9, 0.0], [0.5, 0.8, 0.95]]
            m_b = [[0.9, 0.0, 0.0], [0.6, 0.85, 0.0], [0.45, 0.75, 0.9]]
            orders = {"A": ["chat", "math", "code"], "B": ["code", "chat", "math"]}
            single = growth.continual_order_report({"A": m_a})
            self.assertEqual(single["status"], "insufficient")
            self.assertEqual(single["n_orders"], 1)
            with self.assertRaises(ValueError):
                growth.continual_order_report({})
            report = growth.continual_order_report({"A": m_a, "B": m_b}, orders=orders)
            self.assertEqual(report["status"], "ok")
            self.assertTrue(report["order_sensitive"])
            self.assertEqual(report["verdict"], "order_sensitive")
            self.assertEqual(report["worst_order_by_forgetting"], "B")
            self.assertEqual(report["worst_order_by_bwt"], "B")
            self.assertAlmostEqual(report["orders"]["A"]["bwt"], -0.2)
            self.assertAlmostEqual(report["orders"]["B"]["forgetting"], 0.275)
            self.assertAlmostEqual(report["spread"]["forgetting"], 0.075)
            self.assertAlmostEqual(report["orders"]["B"]["forgetting_by_task"]["code"], 0.45)
            self.assertAlmostEqual(report["orders"]["B"]["forgetting_by_task"]["chat"], 0.10)
            stable = growth.continual_order_report({"A": m_a, "A2": m_a})
            self.assertEqual(stable["verdict"], "stable_within_tol")
            self.assertFalse(stable["order_sensitive"])
            self.assertEqual(stable["spread"]["forgetting"], 0.0)
            with self.assertRaises(ValueError):
                growth.continual_order_report({"A": m_a, "B": [[1.0, 0.0], [0.5, 0.7, 0.9]]})
            with self.assertRaises(ValueError):
                growth.continual_order_report({"A": m_a, "B": m_b},
                                              orders={"A": ["chat", "math", "code"], "B": ["code", "code", "math"]})
            with self.assertRaises(ValueError):
                growth.continual_order_report({"A": m_a, "B": m_b},
                                              orders={"A": ["chat", "math", "code"], "B": ["code", "chat", "other"]})

    def test_continual_orders_persist_in_ledger_and_meta(self):
        m_a = [[0.8, 0.0, 0.0], [0.7, 0.9, 0.0], [0.5, 0.8, 0.95]]
        m_b = [[0.9, 0.0, 0.0], [0.6, 0.85, 0.0], [0.45, 0.75, 0.9]]
        orders = {"A": ["chat", "math", "code"], "B": ["code", "chat", "math"]}
        with tempfile.TemporaryDirectory() as td:
            out = growth.growth_record({}, notes="multi-order", store_dir=td,
                                       order_matrices={"A": m_a, "B": m_b}, order_names=orders)
            rec = out["record"]
            self.assertEqual(rec["continual_orders"]["status"], "ok")
            self.assertTrue(rec["continual_orders"]["order_sensitive"])
            self.assertIsNone(rec["bwt"])
        with tempfile.TemporaryDirectory() as td:
            meta = Path(td) / "orders.meta.json"
            meta.write_text(json.dumps({
                "step": 1200,
                "order_matrices": {"A": m_a, "B": m_b},
                "task_orders": orders,
            }), encoding="utf-8")
            out = growth.growth_record_from_meta(meta, store_dir=td)
            rec = out["record"]
            self.assertEqual(rec["continual_orders"]["status"], "ok")
            self.assertIsNone(rec["bwt"])
            self.assertEqual(rec["continual_orders"]["worst_order_by_forgetting"], "B")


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
        direction = (root / "docs" / "direction_qinglong_learning_loop.md").read_text(encoding="utf-8")
        self.assertIn("只仅仅是", direction)
        self.assertIn("东方青龙（龙女）", direction)
        self.assertIn("不是「虚拟学生」", direction)
        self.assertIn("不做「华智冰式虚拟学生 × 东方青龙化身」", direction)


class GrowthCliTests(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli_mod.main(argv)
        return rc, buf.getvalue()

    def test_cli_status_record_plan_json(self):
        with tempfile.TemporaryDirectory() as td:
            rc, out = self._run(["growth", "status", "--store-dir", td, "--json"])
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertEqual(data["identity"], "东方青龙（龙女）")
            self.assertEqual(data["semester_index"], 0)

            metrics = json.dumps({"creation": 0.5, "knowledge": 0.45, "retention_ratio": 1.0})
            rc, out = self._run(["growth", "record", "--store-dir", td,
                                 "--metrics", metrics, "--notes", "cli-test", "--json"])
            self.assertEqual(rc, 0)
            rec = json.loads(out)
            self.assertTrue(rec["record"]["passed"])
            self.assertEqual(rec["advanced_to"], "year1-spring")

            rc, out = self._run(["growth", "plan", "--store-dir", td, "--json"])
            self.assertEqual(rc, 0)
            plan = json.loads(out)
            self.assertEqual(plan["semester"]["id"], "year1-spring")
            self.assertTrue(plan["actions"])

    def test_cli_metrics_file_and_text_output(self):
        with tempfile.TemporaryDirectory() as td:
            mf = Path(td) / "metrics.json"
            mf.write_text(json.dumps({"creation": 0.6, "multimodal": 0.5}), encoding="utf-8")
            rc, out = self._run(["growth", "record", "--store-dir", td,
                                 "--metrics-file", str(mf), "--notes", "file"])
            self.assertEqual(rc, 0)
            self.assertIn("记录完成", out)
            rc, out = self._run(["growth", "status", "--store-dir", td])
            self.assertEqual(rc, 0)
            self.assertIn("身份: 东方青龙（龙女）", out)


if __name__ == "__main__":
    unittest.main()
