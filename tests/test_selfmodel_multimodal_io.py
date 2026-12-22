"""多模态原始输入桥接测试：图像/音频预处理与文件条件生成。"""
import tempfile
import unittest
from pathlib import Path

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel.media import save_png, save_wav
from amika_ng.selfmodel.multimodal_core import MultimodalTransformerLM
from amika_ng.selfmodel.multimodal_io import (
    MultimodalRawPipeline, prepare_audio, prepare_image, resize_image_bilinear,
)


class MultimodalIOTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(31)

    def test_resize_image_bilinear_shapes_and_constant(self):
        img = np.full((4, 6, 3), 0.25)
        out = resize_image_bilinear(img, (8, 10))
        self.assertEqual(out.shape, (8, 10, 3))
        self.assertTrue(np.allclose(out, 0.25))
        gray = resize_image_bilinear(np.ones((2, 2)), (3, 3))
        self.assertEqual(gray.shape, (3, 3))
        with self.assertRaises(ValueError):
            resize_image_bilinear(img, (0, 4))

    def test_prepare_image_array_and_file(self):
        arr = (self.rng.uniform(0, 255, size=(5, 7, 3))).astype(np.uint8)
        t = prepare_image(arr, size=(8, 8), channels=3)
        self.assertEqual(t.shape, (1, 8, 8, 3))
        self.assertGreaterEqual(float(t.min()), 0.0)
        self.assertLessEqual(float(t.max()), 1.0)
        with self.assertRaises(ValueError):
            prepare_image(arr, channels=1)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "img.png"
            save_png(str(path), np.clip(arr / 255.0, 0, 1))
            from_file = prepare_image(path, size=(8, 8), channels=3)
            self.assertEqual(from_file.shape, (1, 8, 8, 3))
            self.assertLessEqual(float(from_file.max()), 1.0)

    def test_prepare_audio_wave_spec_and_file(self):
        sr = 16000
        t = np.arange(int(0.1 * sr)) / sr
        wave = 0.4 * np.sin(2 * np.pi * 440.0 * t)
        mel = prepare_audio(wave, sample_rate=sr, target_sr=sr, n_mels=8,
                            target_frames=6, hop_length=160)
        self.assertEqual(mel.shape, (1, 6, 8))
        self.assertTrue(np.all(np.isfinite(mel)))
        resampled = prepare_audio(wave, sample_rate=8000, target_sr=16000, n_mels=8)
        self.assertEqual(resampled.shape[0], 1)
        self.assertEqual(resampled.shape[2], 8)
        spec = self.rng.normal(size=(9, 8))
        trimmed = prepare_audio(spec, n_mels=8, max_frames=5, is_spectrogram=True)
        self.assertEqual(trimmed.shape, (1, 5, 8))
        with self.assertRaises(ValueError):
            prepare_audio(spec, n_mels=4, is_spectrogram=True)
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "a.wav"
            save_wav(str(path), wave, sr=sr)
            from_file = prepare_audio(path, target_sr=sr, n_mels=8, target_frames=7)
            self.assertEqual(from_file.shape, (1, 7, 8))

    def test_raw_pipeline_file_conditioned_generation(self):
        model = MultimodalTransformerLM(
            vocab_size=8, d_model=4, num_layers=1, num_heads=2, ffn_dim=8,
            max_seq=32, max_image_tokens=16, max_audio_tokens=16,
            image_channels=3, audio_channels=8, dropout=0.0, tie_weights=True,
            rng=np.random.default_rng(32))
        model.eval()
        pipe = MultimodalRawPipeline(model, image_size=(8, 8), audio_n_mels=8,
                                     audio_target_frames=8, sample_rate=16000)
        self.assertEqual(pipe.describe()["image_channels"], 3)
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "img.png"
            wav_path = Path(td) / "a.wav"
            img = self.rng.uniform(0, 1, size=(12, 16, 3))
            save_png(str(img_path), img)
            t = np.arange(1600) / 16000.0
            wave = 0.3 * np.sin(2 * np.pi * 330.0 * t)
            save_wav(str(wav_path), wave, sr=16000)
            out = pipe.generate(np.array([[0, 2]]), image=img_path, audio=wav_path,
                                max_new_tokens=3, temperature=0.0)
            self.assertEqual(out.shape, (1, 5))
            self.assertTrue(np.all(out[0, :2] == np.array([0, 2])))
        with self.assertRaises(ValueError):
            MultimodalRawPipeline(model, image_size=(8, 8), audio_n_mels=4)


if __name__ == "__main__":
    unittest.main()