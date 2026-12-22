import array
import json
import math
import tempfile
import unittest
import wave
from pathlib import Path

from amika_ng.interpret.asr import (AsrUnavailable, WhisperCppAsr, ensure_wav_16k_mono)
from amika_ng.selfmodel.audio_vad import EnergyVad, read_wav_pcm16


def _tone(seconds: float, freq: float = 220.0, amp: int = 9000, rate: int = 16000) -> array.array:
    n = int(seconds * rate)
    return array.array("h", [int(amp * math.sin(2 * math.pi * freq * i / rate)) for i in range(n)])


def _silence(seconds: float, rate: int = 16000) -> array.array:
    return array.array("h", [0] * int(seconds * rate))


class VadTests(unittest.TestCase):
    def test_energy_vad_finds_two_speech_segments(self):
        pcm = _silence(0.4) + _tone(0.8) + _silence(0.8) + _tone(0.6) + _silence(0.5)
        vad = EnergyVad(threshold=0.015, frame_ms=30, min_silence_ms=300,
                        min_speech_ms=200, max_segment_s=15.0, pad_ms=0)
        segments = vad.segments(pcm.tobytes(), 16000)
        self.assertEqual(len(segments), 2)
        self.assertAlmostEqual(segments[0][0], 0.4, delta=0.08)
        self.assertAlmostEqual(segments[0][1], 1.2, delta=0.08)
        self.assertAlmostEqual(segments[1][0], 2.0, delta=0.08)
        self.assertAlmostEqual(segments[1][1], 2.6, delta=0.08)

    def test_energy_vad_splits_long_segment(self):
        pcm = _tone(4.0)
        vad = EnergyVad(threshold=0.015, max_segment_s=1.5, pad_ms=0, min_silence_ms=200)
        segments = vad.segments(pcm.tobytes(), 16000)
        self.assertEqual(len(segments), 3)
        for start, end in segments:
            self.assertLessEqual(end - start, 1.6)

    def test_energy_vad_empty_and_short(self):
        vad = EnergyVad()
        self.assertEqual(vad.segments(b"", 16000), [])
        pcm = _silence(0.5) + _tone(0.05) + _silence(0.5)
        self.assertEqual(vad.segments(pcm.tobytes(), 16000), [])

    def test_read_wav_and_ensure_16k_mono(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            stereo = tmp_path / "stereo.wav"
            tone = _tone(0.6)
            interleaved = array.array("h")
            for v in tone:
                interleaved.append(v)
                interleaved.append(v)
            with wave.open(str(stereo), "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(interleaved.tobytes())
            rate, pcm = read_wav_pcm16(stereo)
            self.assertEqual(rate, 16000)
            self.assertEqual(len(pcm), len(tone) * 2)  # mono 16-bit
            converted = ensure_wav_16k_mono(stereo, tmp_path)
            with wave.open(str(converted), "rb") as w:
                self.assertEqual(w.getnchannels(), 1)
                self.assertEqual(w.getframerate(), 16000)
                self.assertEqual(w.getsampwidth(), 2)

            # 已经是 16k 单声道时直接返回原文件
            mono = tmp_path / "mono.wav"
            with wave.open(str(mono), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(16000)
                w.writeframes(tone.tobytes())
            self.assertEqual(ensure_wav_16k_mono(mono), mono)


class WhisperCppAsrTests(unittest.TestCase):
    def test_missing_binary_or_model_raises(self):
        asr = WhisperCppAsr("no_such_whisper.exe", "no_such_model.bin")
        self.assertFalse(asr.available())
        with self.assertRaises(AsrUnavailable):
            asr.validate()

    def test_build_command(self):
        asr = WhisperCppAsr("whisper-cli.exe", "model.bin", threads=4, language="en")
        cmd = asr.build_command(Path("a.wav"), Path("out"), "ru")
        self.assertEqual(cmd[0], "whisper-cli.exe")
        self.assertIn("-oj", cmd)
        self.assertIn("-of", cmd)
        self.assertIn("ru", cmd)
        self.assertIn("-t", cmd)
        self.assertIn("4", cmd)

    def test_parse_json_file_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.json"
            data = {
                "result": {"language": "en"},
                "transcription": [
                    {"offsets": {"from": 1500, "to": 4200}, "text": " Hello world"},
                    {"offsets": {"from": 4300, "to": 6000}, "text": "   "},
                    {"offsets": {"from": 6100, "to": 9000}, "text": " Second sentence"},
                ],
            }
            path.write_text(json.dumps(data), encoding="utf-8")
            detected, segs = WhisperCppAsr.parse_json_file(path)
            self.assertEqual(detected, "en")
            self.assertEqual(len(segs), 2)
            self.assertAlmostEqual(segs[0].t_start, 1.5)
            self.assertAlmostEqual(segs[0].t_end, 4.2)
            self.assertEqual(segs[0].text, "Hello world")
            self.assertEqual(segs[1].text, "Second sentence")

    def test_parse_json_file_timestamps_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "out.json"
            data = {"transcription": [
                {"timestamps": {"from": "00:00:01,500", "to": "00:00:03,000"}, "text": "Hi"},
            ]}
            path.write_text(json.dumps(data), encoding="utf-8")
            _detected, segs = WhisperCppAsr.parse_json_file(path)
            self.assertEqual(len(segs), 1)
            self.assertAlmostEqual(segs[0].t_start, 1.5)
            self.assertAlmostEqual(segs[0].t_end, 3.0)


if __name__ == "__main__":
    unittest.main()