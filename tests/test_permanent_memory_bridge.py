# -*- coding: utf-8 -*-
"""永久记忆桥接层测试：scope 隔离、对话回写、reactive、使用反馈、网关导入。"""
from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from amika_ng.model_governance.memory_bridge import PermanentChatMemory


def _mk(base: Path, **chat) -> PermanentChatMemory:
    cfg = {"enabled": True, "permanent_db_path": str(base / "chat_memory.sqlite3"),
           "chat": {"enabled": True, "min_user_chars": 2, "min_score": 0.0,
                    "top_k": 5, "max_chars": 500, **chat}}
    return PermanentChatMemory(cfg, base)


class BridgeTests(unittest.TestCase):
    def test_scope_isolation_and_persistence(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            m = _mk(base)
            m.add("AmikaNG 的线上模型是 10M v3", kind="fact", scope="amika")
            m.add("别的项目喜欢蓝色", kind="fact", scope="other")
            block = m.recall_block("AmikaNG 线上模型是什么", scope="amika")
            self.assertIn("10M v3", block)
            self.assertNotIn("蓝色", block)
            self.assertEqual(m.recall_block("蓝色", scope="amika"), "")
            m.close()
            m2 = _mk(base)
            self.assertIn("10M v3", m2.recall_block("AmikaNG 线上模型", scope="amika"))
            self.assertTrue(m2.stats()["total_records"] >= 2)
            m2.close()

    def test_remember_turn_and_preference(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            m = _mk(base)
            i1 = m.remember_turn("今天先检查数据审计", "好的", channel="gateway", scope="amika")
            i2 = m.remember_turn("记住以后都必须先过质量门禁", "明白", channel="gateway", scope="amika")
            self.assertTrue(i1 and i2)
            rec1 = m.search("检查数据审计", k=3, scope="amika")[0]
            self.assertEqual(rec1["layer"], "episodic")
            rec2 = [h for h in m.search("质量门禁", k=5, scope="amika") if h["layer"] == "preference"]
            self.assertTrue(rec2)
            m.close()

    def test_reactive_mode_and_disabled(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            m = _mk(base, recall_mode="reactive")
            m.add("老板喜欢不加糖的美式咖啡", kind="fact", scope="amika")
            self.assertEqual(m.recall_block("喜欢什么咖啡", scope="amika"), "")
            self.assertIn("美式咖啡", m.recall_on_demand("喜欢什么咖啡", scope="amika"))
            self.assertEqual(m.stats()["recall_stats"]["auto_calls"], 0)
            self.assertEqual(m.stats()["recall_stats"]["explicit_hits"], 1)
            m.close()
            off = PermanentChatMemory({"enabled": False, "permanent_db_path": str(base / "x.db")}, base)
            self.assertEqual(off.recall_block("任何查询"), "")
            off.close()

    def test_usage_feedback_reranks_and_persists(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            uf = {"enabled": True, "weight": 0.15, "path": str(base / "usage.json")}
            m = _mk(base, usage_feedback=uf)
            stale = m.add("语音链路探针超时处理：先看 8091 槽位是否在跑", kind="fact", scope="amika")
            fresh = m.add("语音链路探针超时处理：看 8091 槽位进程是否存活", kind="fact", scope="amika")
            for _ in range(5):
                m.mark_used(stale, flush=True)
            self.assertAlmostEqual(m.usage_boost(stale), 0.15, places=6)
            self.assertEqual(m.usage_boost(fresh), 0.0)
            hits = m.search("语音链路探针超时", k=5, scope="amika")
            ranked = m.rank("语音链路探针超时", hits)
            self.assertEqual(ranked[0]["id"], stale)
            self.assertGreater(m.recall_stats["usage_boosts"], 0)
            m.close()
            m2 = _mk(base, usage_feedback=uf)
            self.assertGreater(m2.usage_boost(stale), 0)
            m2.close()

    def test_forget_and_time_decay_helpers(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            m = _mk(base, time_decay={"enabled": True, "half_life_days": 7, "weight": 0.4})
            mid = m.add("临时记忆", kind="note", scope="amika")
            self.assertTrue(m.forget(mid))
            self.assertEqual(m.list(scope="amika"), [])
            self.assertTrue(m._parse_ts("2026-12-20") is not None)
            self.assertIsNone(m._parse_ts("bad"))
            self.assertGreater(m._score({"alpha", "beta", "gamma"},
                                        {"content": "alpha beta gamma",
                                         "created_at": "2026-12-30"}), 0.4)
            m.close()

    def test_gateway_imports_with_fallback(self):
        import amika_ng.gateway as gw
        self.assertTrue(hasattr(gw, "last_user_text"))
        self.assertEqual(gw.last_user_text([{"role": "user", "content": "你好"}]), "你好")


if __name__ == "__main__":
    unittest.main()
