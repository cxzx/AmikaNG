import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from amika_ng.selfmodel.memory_store import HashingEmbedder, MemoryStore


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test.db"
        self.store = MemoryStore(self.db, HashingEmbedder(128))
        self.store._conn.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_add_get_list_search(self):
        id1 = self.store.add_memory("论文选题：文化与艺术在旅游中的作用", title="ВКР 选题", kind="doc", tags=["论文", "旅游"])
        id2 = self.store.add_memory("Мне нужно продлить ВНЖ и записаться в ФНС", title="ВНЖ", kind="preference")
        id3 = self.store.add_memory("Use keep_alive=5 to unload the model after idle time", title="llama.cpp tips", kind="code")
        self.assertGreater(id3, id2)
        mem = self.store.get_memory(id1)
        self.assertEqual(mem["title"], "ВКР 选题")
        self.assertEqual(mem["tags"], ["论文", "旅游"])

        hits = self.store.search("旅游的作用", k=5)
        self.assertTrue(hits)
        self.assertEqual(hits[0]["id"], id1)

        hits_ru = self.store.search("продлить ВНЖ", k=5)
        self.assertEqual(hits_ru[0]["id"], id2)

        hits_en = self.store.search("keep_alive unload", k=5)
        self.assertEqual(hits_en[0]["id"], id3)
        self.assertTrue(hits_en[0]["fts_match"])

        by_kind = self.store.list_memories(kind="doc")
        self.assertEqual([m["id"] for m in by_kind], [id1])

    def test_update_archive_delete(self):
        mem_id = self.store.add_memory("旧内容", title="t")
        self.assertTrue(self.store.update_memory(mem_id, content="新内容", title="t2"))
        self.assertEqual(self.store.get_memory(mem_id)["content"], "新内容")
        self.assertTrue(self.store.archive_memory(mem_id, True))
        self.assertEqual(self.store.list_memories(), [])
        self.assertEqual(len(self.store.list_memories(include_archived=True)), 1)
        # 归档后普通检索不到
        self.assertEqual(self.store.search("新内容"), [])
        self.assertTrue(self.store.archive_memory(mem_id, False))
        self.assertTrue(self.store.search("新内容"))
        self.assertTrue(self.store.delete_memory(mem_id))
        self.assertIsNone(self.store.get_memory(mem_id))
        self.assertFalse(self.store.delete_memory(mem_id))

    def test_cleanup_archived_old_only(self):
        old_id = self.store.add_memory("旧归档", title="old")
        new_id = self.store.add_memory("新归档", title="new")
        active_id = self.store.add_memory("活跃旧记忆", title="active")
        self.store.archive_memory(old_id, True)
        self.store.archive_memory(new_id, True)
        old_ts = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat(timespec="seconds")
        self.store._conn.execute("UPDATE memories SET updated_at=? WHERE id IN (?,?)", (old_ts, old_id, active_id))
        self.store._conn.commit()
        removed = self.store.cleanup(days=30)
        self.assertEqual(removed, 1)
        self.assertIsNone(self.store.get_memory(old_id))
        self.assertIsNotNone(self.store.get_memory(new_id))
        self.assertIsNotNone(self.store.get_memory(active_id))

    def test_conversations_and_glossary(self):
        self.store.add_message("user", "你好")
        self.store.add_message("assistant", "你好，有什么可以帮你？", meta={"model": "local"})
        msgs = self.store.list_messages()
        self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
        self.assertEqual(msgs[1]["meta"]["model"], "local")

        self.store.upsert_term("contract", "合同", "zh-CN")
        self.store.upsert_term("contract", "договор", "ru-RU")
        self.store.upsert_term("ВНЖ", "居留许可", "*")
        zh = self.store.list_terms("zh-CN")
        terms = {(t["term"], t["lang"]): t["translation"] for t in zh}
        self.assertEqual(terms[("contract", "zh-CN")], "合同")
        self.assertEqual(terms[("ВНЖ", "*")], "居留许可")
        self.assertNotIn(("contract", "ru-RU"), terms)
        self.assertTrue(self.store.delete_term("contract", "zh-CN"))
        ru = {(t["term"], t["lang"]): t["translation"] for t in self.store.list_terms("ru-RU")}
        self.assertEqual(ru[("contract", "ru-RU")], "договор")
        self.assertEqual(ru[("ВНЖ", "*")], "居留许可")
        self.assertNotIn(("contract", "zh-CN"), ru)

    def test_meetings_flow(self):
        mid = self.store.create_meeting("课程录音", source_lang="en-US", target_lang="zh-CN", mode="standard")
        self.store.add_segment(mid, 1, t_start=0.0, t_end=2.5, speaker="A", source_lang="en-US",
                               source_text="Hello everyone", translated_text="大家好", confidence=0.9)
        self.store.add_segment(mid, 2, t_start=2.6, t_end=5.0, speaker="B", source_lang="en-US",
                               source_text="Deadline is 2026-12-20", translated_text="截止日期是 2026-12-20")
        self.assertTrue(self.store.update_segment(mid, 1, translated_text="各位好", corrected=True))
        self.assertTrue(self.store.update_segment(mid, 2, important=True, uncertain=True))
        segs = self.store.get_meeting(mid)["segments"]
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["translated_text"], "各位好")
        self.assertTrue(segs[0]["corrected"])
        self.assertTrue(segs[1]["important"])
        self.assertTrue(segs[1]["uncertain"])
        found = self.store.search_meeting_segments("2026-12-20")
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["meeting_id"], mid)
        minutes = {"topic": "课程录音", "todos": []}
        self.assertTrue(self.store.finalize_meeting(mid, minutes))
        meeting = self.store.get_meeting(mid)
        self.assertEqual(meeting["status"], "done")
        self.assertEqual(meeting["minutes"]["topic"], "课程录音")
        rows = self.store.list_meetings()
        self.assertEqual(rows[0]["segments"], 2)

    def test_persistence_reopen(self):
        mem_id = self.store.add_memory("持久化测试内容", title="p")
        mid = self.store.create_meeting("t")
        self.store.add_segment(mid, 1, source_text="abc", translated_text="甲乙丙")
        self.store.close()
        reopened = MemoryStore(self.db, HashingEmbedder(128))
        try:
            self.assertEqual(reopened.get_memory(mem_id)["content"], "持久化测试内容")
            self.assertEqual(reopened.get_meeting(mid)["segments"][0]["translated_text"], "甲乙丙")
        finally:
            reopened.close()


if __name__ == "__main__":
    unittest.main()