"""媒体解码、图像/视频生成解码器、CLIP 视觉适配器测试。"""
import json
import struct
import tempfile
import unittest
import wave

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import media
from amika_ng.selfmodel.clip_encoder import (
    CLIPVisionEncoder, clip_status, load_safetensors,
)
from amika_ng.selfmodel.generative_decoders import ImageDecoder, VideoDecoder
from amika_ng.selfmodel.multimodal_core import MultimodalTransformerLM
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads


def _write_safetensors(path, tensors):
    header, blobs, offset = {}, [], 0
    for name, arr in tensors.items():
        a = np.ascontiguousarray(arr, dtype=np.float32)
        data = bytearray(a.tobytes())
        header[name] = {"dtype": "F32", "shape": list(a.shape),
                        "data_offsets": [offset, offset + len(data)]}
        blobs.append(bytes(data))
        offset += len(data)
    hb = json.dumps(header).encode("utf-8")
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(hb)) + hb + b"".join(blobs))


def _tiny_clip_weights(prefix="visual.", openclip=False):
    rng = np.random.default_rng(77)
    d, c, p, mlp, out = 4, 3, 2, 8, 3
    n = 4  # 2x2 patch grid
    w = {
        "class_embedding": rng.normal(0, 0.1, size=(d,)),
        "positional_embedding": rng.normal(0, 0.1, size=(n + 1, d)),
        "conv1.weight" if not openclip else "patch_embedding.weight": rng.normal(0, 0.1, size=(d, c, p, p)),
        "conv1.bias" if not openclip else "patch_embedding.bias": rng.normal(0, 0.1, size=(d,)),
        "ln_pre.weight": np.ones(d), "ln_pre.bias": np.zeros(d),
        "ln_post.weight": np.ones(d), "ln_post.bias": np.zeros(d),
        "proj": rng.normal(0, 0.1, size=(d, out)),
    }
    b = "transformer.resblocks.0."
    w.update({
        b + "ln_1.weight": np.ones(d), b + "ln_1.bias": np.zeros(d),
        b + "attn.in_proj_weight": rng.normal(0, 0.1, size=(3 * d, d)),
        b + "attn.in_proj_bias": rng.normal(0, 0.1, size=(3 * d,)),
        b + "attn.out_proj.weight": rng.normal(0, 0.1, size=(d, d)),
        b + "attn.out_proj.bias": rng.normal(0, 0.1, size=(d,)),
        b + "ln_2.weight": np.ones(d), b + "ln_2.bias": np.zeros(d),
    })
    if openclip:
        w[b + "mlp.c_fc.weight"] = rng.normal(0, 0.1, size=(mlp, d))
        w[b + "mlp.c_fc.bias"] = rng.normal(0, 0.1, size=(mlp,))
        w[b + "mlp.c_proj.weight"] = rng.normal(0, 0.1, size=(d, mlp))
        w[b + "mlp.c_proj.bias"] = rng.normal(0, 0.1, size=(d,))
    else:
        w[b + "mlp.c.fc1.weight"] = rng.normal(0, 0.1, size=(mlp, d))
        w[b + "mlp.c.fc1.bias"] = rng.normal(0, 0.1, size=(mlp,))
        w[b + "mlp.c.fc2.weight"] = rng.normal(0, 0.1, size=(d, mlp))
        w[b + "mlp.c.fc2.bias"] = rng.normal(0, 0.1, size=(d,))
    return {prefix + k: v for k, v in w.items()}


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(51)

    def test_png_roundtrip_and_resize(self):
        img = self.rng.integers(0, 256, size=(6, 8, 3), dtype=np.uint8)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/a.png"
            media.save_png(p, img)
            loaded = media.load_image(p)
            self.assertEqual(loaded.shape, (6, 8, 3))
            self.assertTrue(np.allclose(loaded, img.astype(np.float64) / 255.0, atol=1.5 / 255.0))
            small = media.load_image(p, size=(3, 4), channels=1)
            self.assertEqual(small.shape, (3, 4, 1))
            self.assertTrue(np.all((small >= 0) & (small <= 1)))
            gray_path = td + "/g.png"
            media.save_png(gray_path, img[:, :, 0])
            g = media.load_image(gray_path, channels=3)
            self.assertEqual(g.shape, (6, 8, 3))

    def test_bmp_and_pnm_decode(self):
        # 2x2 24-bit BMP（红、绿 / 蓝、白）
        pixels = np.array([[[0, 0, 255], [0, 255, 0]], [[255, 0, 0], [255, 255, 255]]], dtype=np.uint8)  # BGR
        row0 = pixels[0].tobytes()
        row1 = pixels[1].tobytes()
        pad = b"\x00\x00"
        data = bytearray(b"BM" + struct.pack("<IHHI", 54 + 8 * 2, 0, 0, 54))
        data += struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0)
        data += row0 + pad + row1 + pad
        arr = media.decode_bmp_bytes(bytes(data))
        self.assertEqual(arr.shape, (2, 2, 3))
        self.assertTrue(np.array_equal(arr[0, 0], np.array([0, 0, 255], dtype=np.uint8)))
        self.assertTrue(np.array_equal(arr[1, 1], np.array([0, 255, 0], dtype=np.uint8)))
        self.assertTrue(np.array_equal(arr[0, 1], np.array([255, 255, 255], dtype=np.uint8)))
        ppm = b"P6\n2 2\n255\n" + bytes([10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120])
        pnm = media.decode_pnm_bytes(ppm)
        self.assertEqual(pnm.shape, (2, 2, 3))
        self.assertEqual(int(pnm[0, 0, 0]), 10)

    def test_wav_and_log_mel(self):
        sr = 16000
        t = np.arange(int(sr * 0.1)) / sr
        tone = (0.5 * np.sin(2 * np.pi * 440.0 * t) * 32767).astype("<i2")
        with tempfile.TemporaryDirectory() as td:
            p = td + "/a.wav"
            with wave.open(p, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(tone.tobytes())
            feats, out_sr = media.load_audio(p, target_sr=8000, n_mels=16, n_fft=256, hop_length=80)
            self.assertEqual(out_sr, 8000)
            self.assertEqual(feats.shape[1], 16)
            self.assertGreater(feats.shape[0], 0)
            self.assertTrue(np.all(np.isfinite(feats)))
            raw, raw_sr = media.decode_wav_bytes(open(p, "rb").read())
            self.assertEqual(raw_sr, sr)
            self.assertAlmostEqual(float(np.max(np.abs(raw))), 0.5, delta=0.02)
            res = media.resample_audio(raw, sr, 8000)
            self.assertEqual(res.shape[0], 800)


class DecoderTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(53)

    def test_image_decoder_grad_and_output(self):
        dec = ImageDecoder(2, grid_size=(2, 2), out_channels=1, hidden_dim=2, scale=2, rng=self.rng)
        tokens = self.rng.normal(size=(1, 4, 2))
        y = dec.forward(tokens)
        self.assertEqual(y.shape, (1, 4, 4, 1))
        self.assertTrue(np.all((y > 0) & (y < 1)))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, dec, tokens, up, atol=1e-4)
        check_param_grads(self, dec, tokens, up, atol=1e-4)
        img = dec.decode_image(tokens)
        self.assertEqual(img.dtype, np.uint8)
        self.assertEqual(img.shape, (1, 4, 4, 1))

    def test_video_decoder_grad_and_png(self):
        dec = VideoDecoder(2, grid_size=(2, 2), frame_patches=4, out_channels=3,
                           hidden_dim=2, scale=2, rng=self.rng)
        tokens = self.rng.normal(size=(1, 8, 2))  # 2 帧
        y = dec.forward(tokens)
        self.assertEqual(y.shape, (1, 2, 4, 4, 3))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, dec, tokens, up, atol=1e-4)
        check_param_grads(self, dec, tokens, up, atol=1e-4)
        frames = dec.decode_video(tokens)
        self.assertEqual(frames.shape, (1, 2, 4, 4, 3))
        with tempfile.TemporaryDirectory() as td:
            p = td + "/frame.png"
            media.save_png(p, frames[0, 0])
            back = media.load_image(p)
            self.assertEqual(back.shape, (4, 4, 3))


class CLIPAdapterTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(57)
        self.image = self.rng.normal(size=(1, 4, 4, 3))

    def test_clip_status_and_missing_weights(self):
        st = clip_status()
        self.assertFalse(st["bundled_pretrained_weights"])
        self.assertFalse(st["network_download"])
        with self.assertRaises(FileNotFoundError):
            CLIPVisionEncoder.from_pretrained("")

    def test_clip_npz_openai_keys_forward(self):
        w = _tiny_clip_weights(prefix="visual.", openclip=False)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/clip.npz"
            np.savez(p, **w)
            self.assertTrue(clip_status(p)["available"])
            enc = CLIPVisionEncoder.from_pretrained(p, heads=2)
            self.assertEqual(enc.width, 4)
            self.assertEqual(enc.patch_size, 2)
            emb = enc.encode(self.image, apply_preprocess=False)
            self.assertEqual(emb.shape, (1, 3))
            toks = enc.encode(self.image, apply_preprocess=False, return_tokens=True)
            self.assertEqual(toks.shape, (1, 5, 4))
            self.assertTrue(np.all(np.isfinite(emb)))

    def test_clip_safetensors_openclip_keys(self):
        w = _tiny_clip_weights(prefix="visual.", openclip=True)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/clip.safetensors"
            _write_safetensors(p, w)
            loaded = load_safetensors(p)
            self.assertIn("visual.class_embedding", loaded)
            enc = CLIPVisionEncoder.from_pretrained(p, heads=2)
            toks = enc.encode(self.image, apply_preprocess=False, return_tokens=True)
            self.assertEqual(toks.shape, (1, 5, 4))

    def test_clip_tokens_feed_multimodal_core(self):
        w = _tiny_clip_weights(prefix="visual.", openclip=False)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/clip.npz"
            np.savez(p, **w)
            enc = CLIPVisionEncoder.from_pretrained(p, heads=2)
            toks = enc.encode(self.image, apply_preprocess=False, return_tokens=True)
        mm = MultimodalTransformerLM(
            vocab_size=6, d_model=4, num_layers=1, num_heads=2, ffn_dim=8,
            max_seq=8, max_image_tokens=6, max_audio_tokens=4,
            image_channels=3, audio_channels=1, dropout=0.0,
            rng=np.random.default_rng(59),
        )
        mm.eval()
        logits = mm.forward(text_ids=np.array([[0, 1]]), image_tokens=toks)
        self.assertEqual(logits.shape, (1, 7, 6))
        self.assertEqual(mm.text_slice(), slice(5, 7))


if __name__ == "__main__":
    unittest.main()