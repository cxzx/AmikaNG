# -*- coding: utf-8 -*-
"""ChatMemory recall_mode（proactive/reactive）双模式测试。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from amika_ng.chat_memory import ChatMemory


def _memory(tmp: Path, mode: str) -> ChatMemory:
    cfg = {
        "enabled": True,
        "db_path": "mem.db",
        "chat": {"enabled": True, "recall_mode": mode, "min_user_chars": 2, "min_score": 0.1},
    }
    return ChatMemory(cfg, tmp)


class RecallModeTests(unittest.TestCase):
    def test_proactive_injects_by_default(self):
        with tempfile.TemporaryDirectory() as d:
            mem = _memory(Path(d), "proactive")
            mem.add("老板喜欢喝不加糖的美式咖啡", kind="fact", source="proj")
            block = mem.recall_block("老板喜欢喝什么咖啡", scope="proj")
            self.assertIn("美式咖啡", block)
            stats = mem.stats()
            self.assertEqual(stats["recall_mode"], "proactive")
            self.assertEqual(stats["recall_stats"]["auto_hits"], 1)
            self.assertEqual(stats["recall_stats"]["auto_calls"], 1)
            mem.store().close()

    def test_reactive_skips_auto_but_allows_explicit(self):
        with tempfile.TemporaryDirectory() as d:
            mem = _memory(Path(d), "reactive")
            mem.add("老板喜欢喝不加糖的美式咖啡", kind="fact", source="proj")
            self.assertEqual(mem.recall_block("老板喜欢喝什么咖啡", scope="proj"), "")
            block = mem.recall_on_demand("老板喜欢喝什么咖啡", scope="proj")
            self.assertIn("美式咖啡", block)
            stats = mem.stats()["recall_stats"]
            self.assertEqual(stats["auto_calls"], 0)
            self.assertEqual(stats["explicit_hits"], 1)
            mem.store().close()

    def test_default_mode_and_invalid_mode_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"enabled": True, "db_path": "m.db", "chat": {"enabled": True}}
            self.assertEqual(ChatMemory(cfg, Path(d)).recall_mode, "proactive")
            bad = {"enabled": True, "db_path": "b.db", "chat": {"enabled": True, "recall_mode": "always"}}
            self.assertEqual(ChatMemory(bad, Path(d)).recall_mode, "proactive")

    def test_disabled_memory_never_recalls(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = {"enabled": False, "db_path": "x.db", "chat": {"enabled": True}}
            mem = ChatMemory(cfg, Path(d))
            self.assertEqual(mem.recall_block("老板喜欢喝什么咖啡"), "")
            self.assertEqual(mem.recall_on_demand("老板喜欢喝什么咖啡"), "")


if __name__ == "__main__":
    unittest.main()