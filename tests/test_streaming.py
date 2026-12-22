"""流式 VAD 与实时同传会话测试（使用合成音频与 Fake ASR/翻译，不依赖真实模型）。"""
import array
import copy
import math
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from amika_ng.config import DEFAULT_CONFIG
from amika_ng.i18n import I18n
from amika_ng.interpret.live import sources_from_arg
from amika_ng.interpret.models import AsrSegment, TranslationResult
from amika_ng.interpret.pipeline import OfflineInterpreter
from amika_ng.interpret.streaming import RealtimeInterpreter, StreamingVad
from amika_ng.selfmodel.memory_store import HashingEmbedder, MemoryStore

SR = 16000


def tone(seconds: float, freq: float = 440.0, amp: float = 0.4) -> bytes:
    n = int(SR * seconds)
    samples = array.array("h", (int(amp * 32767 * math.sin(2 * math.pi * freq * i / SR)) for i in range(n)))
    return samples.tobytes()


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(SR * seconds)


class StreamingVadTests(unittest.TestCase):
    def test_splits_on_silence_with_pre_roll_and_pad(self):
        vad = StreamingVad(threshold=0.05, frame_ms=20, min_silence_ms=100, min_speech_ms=60,
                           max_segment_s=5.0, pad_ms=20, pre_roll_ms=40)
        stream = silence(0.2) + tone(0.3) + silence(0.3) + tone(0.2) + silence(0.3)
        segs = []
        for i in range(0, len(stream), 777):  # 非整帧块，验证内部攒帧
            segs += vad.feed(stream[i:i + 777])
        segs += vad.flush()
        self.assertEqual(len(segs), 2)
        self.assertAlmostEqual(segs[0].duration, 0.32, delta=0.05)  # 0.30 + pad 0.02
        self.assertAlmostEqual(segs[1].duration, 0.22, delta=0.05)
        self.assertGreater(segs[0].t_start, 0.12)
        self.assertLess(segs[0].t_start, 0.24)
        self.assertEqual(segs[0].sample_rate, SR)
        self.assertEqual(len(segs[0].pcm), int(round(segs[0].duration * SR)) * 2)

    def test_forced_cut_on_max_segment(self):
        vad = StreamingVad(threshold=0.05, frame_ms=20, min_silence_ms=100, min_speech_ms=60,
                           max_segment_s=0.3, pad_ms=20, pre_roll_ms=40)
        stream = tone(1.0)
        segs = []
        for i in range(0, len(stream), 640):
            segs += vad.feed(stream[i:i + 640])
        segs += vad.flush()
        self.assertGreaterEqual(len(segs), 3)
        for seg in segs:
            self.assertLessEqual(seg.duration, 0.32)
        self.assertAlmostEqual(sum(s.duration for s in segs), 1.0, delta=0.08)

    def test_short_blip_is_ignored(self):
        vad = StreamingVad(threshold=0.05, frame_ms=20, min_silence_ms=60, min_speech_ms=100,
                           max_segment_s=5.0, pad_ms=20, pre_roll_ms=40)
        segs = vad.feed(silence(0.1) + tone(0.04) + silence(0.2))
        segs += vad.flush()
        self.assertEqual(segs, [])
        self.assertGreaterEqual(vad.dropped_short, 1)

    def test_flush_emits_trailing_speech(self):
        vad = StreamingVad(threshold=0.05, frame_ms=20, min_silence_ms=500, min_speech_ms=60,
                           max_segment_s=5.0, pad_ms=20, pre_roll_ms=0)
        segs = vad.feed(silence(0.1) + tone(0.25))
        self.assertEqual(segs, [])
        segs += vad.flush()
        self.assertEqual(len(segs), 1)
        self.assertGreater(segs[0].duration, 0.2)


class FakeAsr:
    model = "fake/ggml-base.bin"

    def __init__(self):
        self.calls = 0

    def transcribe(self, wav_path, language=None):
        self.calls += 1
        with wave.open(str(wav_path), "rb") as wav:
            self.assertions = (wav.getframerate(), wav.getnchannels(), wav.getsampwidth())
            frames = wav.getnframes()
        if self.assertions != (16000, 1, 2) or frames <= 0:
            raise AssertionError(f"bad seg wav: {self.assertions}, {frames}")
        return "en", [AsrSegment(0.0, 0.4, "hello world")]


class FakeTranslator:
    def __init__(self):
        self.texts = []

    def translate(self, text, **kwargs):
        self.texts.append(text)
        return TranslationResult(text="你好世界", confidence=0.95, model="fake")


class RealtimeInterpreterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["_config_path"] = str(self.root / "config.json")
        cfg["memory"]["db_path"] = "mem.db"
        cfg["interpret"]["source_lang"] = "auto"
        cfg["interpret"]["target_lang"] = "zh-CN"
        cfg["interpret"]["meeting"]["export_dir"] = "out"
        cfg["interpret"]["meeting"]["write_memory"] = False
        cfg["interpret"]["vad"].update({
            "threshold": 0.05, "min_silence_ms": 80, "min_speech_ms": 60,
            "max_segment_s": 5.0, "pad_ms": 20, "pre_roll_ms": 40,
        })
        self.cfg = cfg
        self.store = MemoryStore(self.root / "mem.db", embedder=HashingEmbedder(64))

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_end_to_end_with_fake_asr_and_translator(self):
        events = []
        asr = FakeAsr()
        translator = FakeTranslator()
        with mock.patch.object(OfflineInterpreter, "asr_for_mode", lambda self, mode: asr), \
                mock.patch.object(OfflineInterpreter, "build_translator", lambda self, store, **kw: translator):
            rt = RealtimeInterpreter(
                self.cfg, store=self.store, router=object(), i18n=I18n("zh-CN"),
                on_event=events.append, generate_minutes=False, export=False,
            )
            rt.start()
            stream = silence(0.15) + tone(0.25) + silence(0.25) + tone(0.2) + silence(0.25)
            for i in range(0, len(stream), 800):
                rt.feed(stream[i:i + 800], speaker="麦克风")
            result = rt.stop(finalize=True)

        segments = result["segments"]
        self.assertEqual(len(segments), 2)
        self.assertEqual(asr.calls, 2)
        for seg in segments:
            self.assertEqual(seg["source_text"], "hello world")
            self.assertEqual(seg["translated_text"], "你好世界")
            self.assertEqual(seg["speaker"], "麦克风")
            self.assertFalse(seg["uncertain"])
        self.assertEqual(len(translator.texts), 2)
        self.assertLess(segments[0]["t_end"], segments[1]["t_start"] + 0.01)
        # 事件流
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds.count("segment"), 2)
        self.assertIn("done", kinds)
        self.assertEqual(events[-1]["segments"], 2)
        # 已实时写入数据库
        meeting = self.store.get_meeting(result["meeting_id"])
        self.assertEqual(len(meeting["segments"]), 2)
        # 重复 stop 返回缓存结果
        self.assertEqual(rt.stop(finalize=True)["meeting_id"], result["meeting_id"])

    def test_feed_after_stop_raises(self):
        with mock.patch.object(OfflineInterpreter, "asr_for_mode", lambda self, mode: FakeAsr()), \
                mock.patch.object(OfflineInterpreter, "build_translator", lambda self, store, **kw: None):
            rt = RealtimeInterpreter(self.cfg, store=self.store, router=None, i18n=I18n("zh-CN"),
                                     on_event=None, generate_minutes=False, export=False)
            rt.start()
            rt.stop(finalize=False)
            with self.assertRaises(Exception):
                rt.feed(tone(0.1), speaker="x")

    def test_no_router_notes_and_source_language(self):
        with mock.patch.object(OfflineInterpreter, "asr_for_mode", lambda self, mode: FakeAsr()):
            rt = RealtimeInterpreter(self.cfg, store=self.store, router=None, i18n=I18n("zh-CN"),
                                     on_event=None, generate_minutes=False, export=False)
            self.assertTrue(any("模型" in n for n in rt.notes))
            self.assertEqual(rt.session.translator, None)


class SourceArgTests(unittest.TestCase):
    def test_sources_from_arg(self):
        self.assertEqual(sources_from_arg("both"), ("mic", "loopback"))
        self.assertEqual(sources_from_arg(""), ("mic", "loopback"))
        self.assertEqual(sources_from_arg("mic"), ("mic",))
        self.assertEqual(sources_from_arg("loopback"), ("loopback",))
        with self.assertRaises(ValueError):
            sources_from_arg("camera")


if __name__ == "__main__":
    unittest.main()