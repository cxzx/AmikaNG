# -*- coding: utf-8 -*-
"""永久记忆层测试：持久化、去重、冲突时间线、固化、快照迁移、完整性。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from amika_ng.model_governance.permanent_memory import (
    ARCHIVED, SUPERSEDED, PermanentMemory,
)


class PermanentMemoryTests(unittest.TestCase):
    def test_persist_reopen_and_recall(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "mem.sqlite3"
            with PermanentMemory(db) as m:
                m.remember("我在俄罗斯喀山工作", layer="identity", key="user.location", importance=0.9)
                m.remember("老板要求所有阶段成果必须通过质量门禁", layer="preference", key="policy.quality", importance=0.8)
                m.remember("青龙 80M 目标参数量是 78,536,448", layer="semantic", key="model.80m.params", importance=0.7)
                m.remember("今天先跑数据审计，再动训练", layer="episodic", key=None, importance=0.4)
            with PermanentMemory(db) as m2:
                hits = m2.recall("80M 参数量是多少", k=3)
                self.assertTrue(hits)
                self.assertIn("78,536,448", hits[0]["content"])
                hits2 = m2.recall("喀山", k=3)
                self.assertTrue(any("喀山" in h["content"] for h in hits2))
                st = m2.stats()
                self.assertEqual(st["total_records"], 4)
                self.assertEqual(st["model_version"], "")

    def test_dedup_reinforces_without_duplicate(self):
        with tempfile.TemporaryDirectory() as td:
            with PermanentMemory(Path(td) / "m.db") as m:
                r1 = m.remember("项目使用 clean-room 自研路线", layer="semantic", importance=0.5)
                r2 = m.remember("  项目使用 clean-room 自研路线  ", layer="semantic", importance=0.8)
                self.assertEqual(r1["action"], "add")
                self.assertEqual(r2["action"], "reinforced")
                self.assertEqual(r1["id"], r2["id"])
                self.assertEqual(len(m.list()), 1)
                self.assertGreaterEqual(m.get(r1["id"])["access_count"], 1)
                self.assertEqual(m.get(r1["id"])["importance"], 0.8)

    def test_conflict_supersede_timeline_and_history(self):
        with tempfile.TemporaryDirectory() as td:
            with PermanentMemory(Path(td) / "m.db") as m:
                m.remember("项目负责人是张三", layer="semantic", key="owner", now=1000.0)
                r2 = m.remember("项目负责人是李四", layer="semantic", key="owner", now=2000.0)
                self.assertEqual(r2["action"], "add")
                self.assertEqual(len(r2["superseded_ids"]), 1)
                old = m.get(r2["superseded_ids"][0])
                self.assertEqual(old["status"], SUPERSEDED)
                self.assertEqual(old["valid_to"], 2000.0)
                self.assertEqual(m.get("owner")["content"], "项目负责人是李四")
                self.assertEqual(m.get("owner", as_of=1500.0)["content"], "项目负责人是张三")
                self.assertEqual(m.get("owner", as_of=2500.0)["content"], "项目负责人是李四")
                hist = m.history("owner")
                self.assertEqual([h["content"] for h in hist],
                                 ["项目负责人是张三", "项目负责人是李四"])
                hits = m.recall("负责人是谁", k=5)
                self.assertEqual(len(hits), 1)
                self.assertIn("李四", hits[0]["content"])
                self.assertNotIn("张三", m.build_context("项目负责人"))

    def test_consolidation_promotes_and_archives(self):
        with tempfile.TemporaryDirectory() as td:
            with PermanentMemory(Path(td) / "m.db") as m:
                r = m.remember("青龙模型门禁必须检查幻觉率", layer="episodic",
                               importance=0.8, now=100.0)
                for _ in range(3):
                    m.recall("青龙模型门禁 幻觉率", k=5, now=110.0)
                m.remember("很久以前的低价值闲聊", layer="episodic",
                           importance=0.1, now=100.0)
                rep = m.consolidate(now=1000.0 + 91 * 86400)
                self.assertGreaterEqual(rep["promoted_count"], 1)
                self.assertGreaterEqual(rep["archived_count"], 1)
                sem = m.recall("青龙模型 门禁 幻觉率", layers=["semantic"], k=5)
                self.assertTrue(any("幻觉率" in h["content"] for h in sem))
                old = m.get(r["id"])
                self.assertEqual(old["status"], ARCHIVED)

    def test_context_budget_and_no_superseded(self):
        with tempfile.TemporaryDirectory() as td:
            with PermanentMemory(Path(td) / "m.db") as m:
                for i in range(20):
                    m.remember(f"记忆条目 {i} 关于青龙模型与多模态训练质量",
                               layer="semantic", key=f"k{i}", importance=0.6)
                ctx = m.build_context("青龙模型 多模态 训练质量", max_chars=300)
                self.assertTrue(ctx.startswith("【永久记忆检索】"))
                self.assertLessEqual(len(ctx), 300)

    def test_snapshot_roundtrip_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as td:
            snap = Path(td) / "snapshot.json"
            with PermanentMemory(Path(td) / "a.db") as a:
                a.set_model_version("10m-v3")
                a.remember("青龙身份是东方青龙（龙女）", layer="identity",
                           key="identity.name", importance=0.95)
                a.remember("老版本事实", layer="semantic", key="fact", now=100.0)
                a.remember("新版本事实", layer="semantic", key="fact", now=200.0)
                exp = a.export_snapshot(snap)
                self.assertEqual(exp["count"], 3)
                self.assertTrue(a.check_integrity()["ok"])
            with PermanentMemory(Path(td) / "b.db") as b:
                b.set_model_version("80m-v4")
                imp = b.import_snapshot(snap)
                self.assertEqual(imp["inserted"], 3)
                self.assertEqual(b.model_version(), "10m-v3")
                self.assertEqual(b.get("fact")["content"], "新版本事实")
                self.assertEqual(b.get("fact", as_of=150.0)["content"], "老版本事实")
                self.assertTrue(b.check_integrity()["ok"])
            data = json.loads(snap.read_text(encoding="utf-8"))
            data["records"][0]["content"] = "被篡改"
            bad = Path(td) / "bad.json"
            bad.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            with PermanentMemory(Path(td) / "c.db") as c:
                with self.assertRaises(ValueError):
                    c.import_snapshot(bad)

    def test_forget_and_integrity(self):
        with tempfile.TemporaryDirectory() as td:
            with PermanentMemory(Path(td) / "m.db") as m:
                r = m.remember("临时密码是 123456", layer="episodic", key="tmp.secret",
                               importance=0.9)
                self.assertTrue(m.forget("tmp.secret"))
                self.assertIsNone(m.get("tmp.secret"))
                self.assertTrue(m.forget(r["id"], hard=True))
                self.assertIsNone(m.get(r["id"]))
                self.assertTrue(m.check_integrity()["ok"])


if __name__ == "__main__":
    unittest.main()
