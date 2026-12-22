import json
import tempfile
import unittest
from pathlib import Path

from amika_ng.backends.base import ChatResult
from amika_ng.interpret.models import AsrSegment, InterpretError
from amika_ng.interpret.pipeline import (OfflineInterpreter, build_store, runtime_status)
from amika_ng.selfmodel.memory_store import MemoryStore


class FakeAsr:
    def __init__(self, segments, detected="en-US"):
        self.segments = segments
        self.detected = detected
        self.model = Path("fake-model.bin")

    def transcribe(self, wav_path, language=None):
        return self.detected, self.segments


class PipelineRouter:
    def __init__(self, minutes_json):
        self.minutes_json = minutes_json
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        system = messages[0]["content"]
        if "meeting secretary" in system:
            return ChatResult(content=self.minutes_json, model="fake-llm")
        user = messages[-1]["content"]
        return ChatResult(content=f"中文[{user}]", model="fake-llm")


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = {
            "_config_path": str(self.root / "config.json"),
            "memory": {"enabled": True, "db_path": "data/test.db"},
            "interpret": {
                "mode": "standard", "source_lang": "auto", "target_lang": "zh-CN",
                "back_check": False,
                "asr": {
                    "binary": "runtime/asr/whisper-cli.exe",
                    "model": "runtime/asr/models/base.bin",
                    "model_high": "runtime/asr/models/high.bin",
                },
                "meeting": {"export_dir": "output/meetings", "write_memory": True},
            },
            "ui": {"locale": "zh-CN"},
        }
        self.wav = self.root / "meeting.wav"
        self.wav.write_bytes(b"RIFFfake")  # 仅作为文件存在检查；FakeAsr 不真正读取
        self.store = build_store(self.config)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def _make_interp(self, router=None, asr=None):
        interp = OfflineInterpreter(self.config, store=self.store, router=router)
        fake = asr or FakeAsr([
            AsrSegment(0.0, 2.0, "Hello everyone"),
            AsrSegment(2.5, 5.0, "Let us start the lecture"),
        ])
        interp.asr_for_mode = lambda mode: fake  # type: ignore[assignment]
        return interp

    def test_full_pipeline_with_llm_translation_and_minutes(self):
        minutes = {
            "topic": "课程录音", "time": "00:00 – 00:05", "participants": ["Teacher"],
            "agenda": ["课程介绍"], "discussion": ["开始课程"],
            "decisions": [], "todos": [{"owner": "Teacher", "task": "Read chapter 1", "deadline": "Friday"}],
            "risks": [], "summary": "简短摘要",
        }
        router = PipelineRouter(json.dumps(minutes, ensure_ascii=False))
        interp = self._make_interp(router=router)
        result = interp.transcribe_file(self.wav, title="课程录音", speaker="Teacher")
        self.assertEqual(result["detected_language"], "en-US")
        self.assertEqual(len(result["segments"]), 2)
        self.assertTrue(all(seg["translated_text"].startswith("中文[") for seg in result["segments"]))
        self.assertEqual(result["minutes"]["topic"], "课程录音")
        self.assertEqual(result["minutes"]["_generated_by"], "llm")
        self.assertEqual(result["minutes"]["todos"][0]["deadline"], "Friday")
        self.assertEqual(len(result["exports"]), 1)
        export_path = Path(result["exports"][0])
        self.assertTrue(export_path.is_file())
        self.assertIn("output", str(export_path).lower())
        self.assertIsNotNone(result["memory_id"])
        hits = self.store.search("chapter 1", k=5)
        self.assertTrue(any(h["kind"] == "meeting" for h in hits))
        # 2 次翻译 + 1 次纪要
        self.assertEqual(len(router.calls), 3)

    def test_pipeline_without_router_still_exports(self):
        interp = self._make_interp(router=None)
        result = interp.transcribe_file(self.wav, title="无模型", write_memory=False)
        self.assertEqual(len(result["segments"]), 2)
        self.assertEqual(result["segments"][0]["translated_text"], "")
        self.assertEqual(result["minutes"]["_generated_by"], "heuristic")
        self.assertEqual(len(result["exports"]), 1)
        self.assertTrue(any("没有可用的翻译模型" in note for note in result["notes"]))

    def test_pipeline_no_speech_returns_message(self):
        interp = self._make_interp(asr=FakeAsr([]))
        result = interp.transcribe_file(self.wav)
        self.assertIsNone(result["meeting_id"])
        self.assertEqual(result["segments"], [])
        self.assertIn("没有识别到语音", result["message"])

    def test_invalid_mode_raises(self):
        interp = self._make_interp()
        with self.assertRaises(InterpretError):
            interp.transcribe_file(self.wav, mode="ultra")

    def test_runtime_status_and_relative_paths(self):
        st = runtime_status(self.config)
        self.assertTrue(st["asr_binary"].startswith(str(self.root)))
        self.assertFalse(st["asr_binary_exists"])
        self.assertFalse(st["asr_model_exists"])
        self.assertFalse(st["asr_model_high_exists"])
        self.assertEqual(st["memory_db"], str((self.root / "data" / "test.db").resolve()))
        self.assertTrue(Path(st["memory_db"]).is_file())

    def test_high_precision_falls_back_to_standard_model_note(self):
        # 只有标准模型存在、高精度模型缺失时：回退到标准模型并给出提示
        models_dir = self.root / "runtime" / "asr" / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        (models_dir / "base.bin").write_bytes(b"GGUF")
        interp = OfflineInterpreter(self.config, store=self.store, router=None)
        asr = interp.asr_for_mode("high_precision")
        self.assertTrue(interp.notes)
        self.assertIn("退回标准模型", interp.notes[0])
        self.assertEqual(asr.model.name, "base.bin")


if __name__ == "__main__":
    unittest.main()