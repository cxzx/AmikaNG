import tempfile
import unittest
from pathlib import Path

from amika_ng.i18n import I18n
from amika_ng.interpret.meeting import MeetingSession
from amika_ng.interpret.models import AsrSegment, TranslationResult
from amika_ng.interpret.translator import TranslationError
from amika_ng.selfmodel.memory_store import MemoryStore


class FakeTranslator:
    def translate(self, text, *, target_lang=None, source_lang=None, context=None):
        if "FAIL" in text:
            return TranslationResult(text="", confidence=0.2, uncertain=True, notes=["fake_uncertain"])
        return TranslationResult(text=f"[译]{text}", confidence=0.9)


class ExplodingTranslator:
    def translate(self, text, **kwargs):
        raise TranslationError("router down")


class MeetingSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = MemoryStore(self.root / "mem.db")
        self.session = MeetingSession(
            self.store, title="项目周会", source_lang="en-US", target_lang="zh-CN",
            mode="standard", translator=FakeTranslator(),
            export_dir=self.root / "out", i18n=I18n("zh-CN"),
        )

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_add_segments_and_translate(self):
        seg = self.session.add_segment("Hello team", t_start=0.0, t_end=1.5, speaker="Alice", source_lang="en-US")
        self.assertEqual(seg.translated_text, "[译]Hello team")
        self.assertFalse(seg.uncertain)
        self.assertEqual(seg.seq, 1)

        more = self.session.add_asr_segments([
            AsrSegment(2.0, 4.0, "We need to finish the report before Friday"),
            AsrSegment(5.0, 6.0, "   "),
        ], source_lang="en-US", speaker="Bob")
        self.assertEqual(len(more), 1)
        self.assertEqual(more[0].seq, 2)
        self.assertEqual(len(self.session.segments), 2)

    def test_correct_important_glossary(self):
        self.session.add_segment("Hello team", speaker="Alice")
        self.session.add_segment("Second line", speaker="Bob")
        seg = self.session.correct_segment(
            1, translated_text="大家好，各位同事", add_glossary=True
        )
        self.assertTrue(seg.corrected)
        self.assertEqual(seg.confidence, 1.0)
        self.assertFalse(seg.uncertain)
        terms = self.store.list_terms("zh-CN")
        self.assertEqual(terms[0]["term"], "Hello team")
        self.assertEqual(terms[0]["translation"], "大家好，各位同事")
        self.assertTrue(self.session.mark_important(2))
        stored = self.store.get_meeting(self.session.meeting_id)["segments"]
        self.assertTrue(stored[0]["corrected"])
        self.assertTrue(stored[1]["important"])
        with self.assertRaises(KeyError):
            self.session.correct_segment(99, translated_text="x")
        with self.assertRaises(ValueError):
            self.session.correct_segment(1)

    def test_finalize_heuristic_minutes_export_and_memory(self):
        self.session.add_segment("We need to finish the report before Friday", t_start=0.0, t_end=3.0, speaker="Alice")
        self.session.add_segment("Let us meet tomorrow", t_start=3.2, t_end=5.0, speaker="Bob")
        result = self.session.finalize(generate_minutes=True, export=True, formats=("md",),
                                       write_memory=True)
        self.assertEqual(result["meeting_id"], self.session.meeting_id)
        minutes = result["minutes"]
        self.assertIn("topic", minutes)
        self.assertIn("todos", minutes)
        self.assertEqual(minutes["_generated_by"], "heuristic")
        self.assertEqual(len(result["exports"]), 1)
        md_path = Path(result["exports"][0])
        self.assertTrue(md_path.is_file())
        text = md_path.read_text(encoding="utf-8")
        self.assertIn("# 项目周会", text)
        self.assertIn("We need to finish the report before Friday", text)
        self.assertIn("[译]", text)
        self.assertIsNotNone(result["memory_id"])
        meeting_mem = self.store.get_memory(result["memory_id"])
        self.assertEqual(meeting_mem["kind"], "meeting")
        self.assertIn("meeting:", meeting_mem["source"])
        meeting = self.store.get_meeting(self.session.meeting_id)
        self.assertEqual(meeting["status"], "done")
        self.assertIsNotNone(meeting["minutes"])
        # 会后问答检索
        hits = self.session.ask("Friday")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["source_text"], "We need to finish the report before Friday")

    def test_translation_error_degrades_gracefully(self):
        session = MeetingSession(
            self.store, title="t", source_lang="en-US", target_lang="zh-CN",
            translator=ExplodingTranslator(), export_dir=self.root / "out2",
        )
        seg = session.add_segment("hello")
        self.assertEqual(seg.translated_text, "")
        self.assertTrue(seg.uncertain)
        self.assertLessEqual(seg.confidence, 0.3)
        self.assertTrue(session.last_errors)

    def test_same_language_skips_translation(self):
        session = MeetingSession(
            self.store, title="t", source_lang="zh-CN", target_lang="zh-CN",
            translator=ExplodingTranslator(), export_dir=self.root / "out3",
        )
        seg = session.add_segment("你好", source_lang="zh-CN")
        self.assertEqual(seg.translated_text, "你好")
        self.assertFalse(seg.uncertain)

    def test_uncertain_flag_from_translator(self):
        seg = self.session.add_segment("This will FAIL maybe", source_lang="en-US")
        self.assertTrue(seg.uncertain)
        self.assertLess(seg.confidence, 1.0)


if __name__ == "__main__":
    unittest.main()