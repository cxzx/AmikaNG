"""自研音频生成解码、log-mel 反演与 WAV 导出测试。"""
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import media
from amika_ng.selfmodel.generative_decoders import AudioDecoder
from amika_ng.selfmodel.generative_pipeline import (
    AudioAutoencoder, decode_audio_tokens_to_wav,
    load_audio_autoencoder_checkpoint, save_audio_autoencoder_checkpoint,
    train_audio_decoder,
)
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads


class MelWaveformTests(unittest.TestCase):
    def test_log_mel_to_waveform_peaks_near_tone(self):
        sr = 16000
        t = np.arange(int(sr * 0.2)) / sr
        x = 0.4 * np.sin(2.0 * np.pi * 440.0 * t)
        mel = media.log_mel_spectrogram(x, sr=sr, n_mels=32, n_fft=400, hop_length=160)
        wav = media.mel_to_waveform(mel, sr=sr, n_fft=400, hop_length=160,
                                    n_mels=32, n_iter=12,
                                    rng=np.random.default_rng(5))
        self.assertGreater(wav.size, 1000)
        self.assertTrue(np.all(np.isfinite(wav)))
        self.assertLessEqual(float(np.max(np.abs(wav))), 1.0)
        spec = np.abs(np.fft.rfft(wav * np.hanning(wav.size)))
        freqs = np.fft.rfftfreq(wav.size, 1.0 / sr)
        band = (freqs >= 100) & (freqs <= 2000)
        peak = freqs[band][np.argmax(spec[band])]
        self.assertLess(abs(peak - 440.0), 40.0)

    def test_save_wav_roundtrip(self):
        sr = 8000
        rng = np.random.default_rng(11)
        x = np.clip(rng.normal(0, 0.2, size=400), -1, 1)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/a.wav"
            media.save_wav(p, x, sr=sr)
            y, got_sr = media.decode_wav_bytes(open(p, "rb").read())
            self.assertEqual(got_sr, sr)
            self.assertEqual(y.shape, x.shape)
            self.assertTrue(np.allclose(x, y, atol=1e-3))


class AudioDecoderTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(13)

    def test_audio_decoder_grads(self):
        dec = AudioDecoder(2, out_channels=3, hidden_dim=2, scale=2, rng=self.rng)
        tokens = self.rng.normal(size=(1, 3, 2))
        y = dec.forward(tokens)
        self.assertEqual(y.shape, (1, 6, 3))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, dec, tokens, up, atol=1e-4)
        check_param_grads(self, dec, tokens, up, atol=1e-4)

    def test_audio_autoencoder_grads(self):
        ae = AudioAutoencoder(audio_len=8, in_channels=2, d_model=2, hidden_dim=2,
                              rng=self.rng)
        x = self.rng.normal(size=(1, 8, 2))
        y = ae.forward(x)
        self.assertEqual(y.shape, (1, 8, 2))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, ae, x, up, atol=1e-4)
        check_param_grads(self, ae, x, up, atol=1e-4)

    def test_audio_autoencoder_fit_and_checkpoint(self):
        ae = AudioAutoencoder(audio_len=16, in_channels=4, d_model=4, hidden_dim=4,
                              rng=self.rng)
        batch = self.rng.normal(-2.0, 0.5, size=(2, 16, 4))
        before = float(np.mean((ae.reconstruct(batch) - batch) ** 2))
        hist = ae.fit(batch, steps=25, lr=2e-2)
        self.assertEqual(len(hist), 25)
        self.assertTrue(all(np.isfinite(v) for v in hist))
        self.assertLess(hist[-1], before * 0.8)
        out = ae.reconstruct(batch)
        with tempfile.TemporaryDirectory() as td:
            ckpt = td + "/audio_ae.npz"
            save_audio_autoencoder_checkpoint(ckpt, ae, metadata={"tag": "a"})
            ae2, meta = load_audio_autoencoder_checkpoint(ckpt)
            self.assertEqual(meta.get("tag"), "a")
            self.assertEqual(ae2.config_dict(), ae.config_dict())
            self.assertTrue(np.allclose(ae2.reconstruct(batch), out, atol=1e-8))

    def test_train_audio_decoder_and_export_wav(self):
        dec = AudioDecoder(2, out_channels=8, hidden_dim=4, scale=2, rng=self.rng)
        tokens = self.rng.normal(size=(1, 8, 2))
        targets = np.linspace(-3.0, 0.0, 16 * 8).reshape(1, 16, 8)
        hist = train_audio_decoder(dec, tokens, targets, steps=15, lr=2e-2)
        self.assertLess(hist[-1], hist[0])
        with tempfile.TemporaryDirectory() as td:
            p = td + "/out.wav"
            decode_audio_tokens_to_wav(dec, tokens, p, sr=8000, n_fft=128,
                                       hop_length=64, n_iter=4, fmax=4000.0,
                                       rng=np.random.default_rng(17))
            wav, sr = media.decode_wav_bytes(open(p, "rb").read())
            self.assertEqual(sr, 8000)
            self.assertGreater(wav.size, 0)
            self.assertTrue(np.all(np.isfinite(wav)))


if __name__ == "__main__":
    unittest.main()