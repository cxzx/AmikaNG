"""自研图像/视频生成训练管线、JPEG 与 GIF 编解码测试。"""
import base64
import tempfile
import unittest

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel import media
from amika_ng.selfmodel.generative_decoders import ImageDecoder, VideoDecoder
from amika_ng.selfmodel.generative_pipeline import (
    ImageAutoencoder, ImageEncoder, TextToImageModel, decode_tokens_to_png,
    decode_video_tokens_to_gif, load_image_autoencoder_checkpoint,
    load_text_to_image_checkpoint, save_image_autoencoder_checkpoint,
    save_text_to_image_checkpoint, train_decoder,
)
from test_selfmodel_nn_toolbox import check_input_grad, check_param_grads

# 由系统图像工具生成的 32x24 四象限（红/绿/蓝/黄）基线 JPEG
_JPEG_COLOR_B64 = (
    "/9j/4AAQSkZJRgABAQEAYABgAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/2wBDAQMEBAUEBQkFBQkUDQsNFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBT/wAARCAAYACADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD50orgf+Fq/wDUL/8AJj/7Gj/hav8A1C//ACY/+xpf8QS4/wD+hd/5Vof/ACw/vD/iL/BH/Qf/AOU63/ys/QSivZf+Gdf+pg/8kv8A7ZR/wzr/ANTB/wCSX/2yv4D/ALcy/wD5+fhL/I/xH/4hbxf/ANAX/lSl/wDJn4r0UUV/0oH9IH9BtFFFf8q5+4H/2Q=="
)


class JPEGCodecTests(unittest.TestCase):
    def test_decode_color_jpeg_quadrants(self):
        raw = base64.b64decode(_JPEG_COLOR_B64)
        img = media.decode_jpeg_bytes(raw)
        self.assertEqual(img.shape, (24, 32, 3))
        self.assertEqual(img.dtype, np.uint8)
        red = img[2:10, 2:14].mean(axis=(0, 1))
        green = img[2:10, 18:30].mean(axis=(0, 1))
        blue = img[14:22, 2:14].mean(axis=(0, 1))
        yellow = img[14:22, 18:30].mean(axis=(0, 1))
        self.assertGreater(red[0], 200); self.assertLess(red[1], 60); self.assertLess(red[2], 60)
        self.assertGreater(green[1], 200); self.assertLess(green[0], 60)
        self.assertGreater(blue[2], 200); self.assertLess(blue[0], 60)
        self.assertGreater(yellow[0], 200); self.assertGreater(yellow[1], 200); self.assertLess(yellow[2], 60)

    def test_load_image_jpeg_and_reject_progressive(self):
        raw = base64.b64decode(_JPEG_COLOR_B64)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/a.jpg"
            open(p, "wb").write(raw)
            arr = media.load_image(p)
            self.assertEqual(arr.shape, (24, 32, 3))
            self.assertTrue(np.all((arr >= 0) & (arr <= 1)))
        bad = bytearray(raw)
        idx = bad.find(b"\xff\xc0")
        self.assertGreater(idx, 0)
        bad[idx + 1] = 0xC2
        with self.assertRaises(ValueError):
            media.decode_jpeg_bytes(bytes(bad))


class GIFCodecTests(unittest.TestCase):
    def test_single_frame_exact_palette_and_load_image(self):
        img = np.array([[[255, 0, 0], [0,255, 0]],
                        [[0, 0, 255], [255, 255, 255]]], dtype=np.uint8)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/a.gif"
            media.save_gif(p, img)
            frames = media.decode_gif_bytes(open(p, "rb").read())
            self.assertEqual(len(frames), 1)
            self.assertEqual(frames[0].shape, (2, 2, 4))
            self.assertTrue(np.array_equal(frames[0][:, :, :3], img))
            self.assertTrue(np.all(frames[0][:, :, 3] == 255))
            loaded = media.load_image(p)
            self.assertEqual(loaded.shape, (2, 2, 3))
            self.assertTrue(np.allclose(loaded, img / 255.0, atol=1e-6))

    def test_animation_frames_loop_and_delay(self):
        frames = np.zeros((3, 8, 8, 3), dtype=np.uint8)
        frames[0, :, :] = [255, 0, 0]
        frames[1, :, :] = [0, 255, 0]
        frames[2, :, :] = [0, 0, 255]
        with tempfile.TemporaryDirectory() as td:
            p = td + "/anim.gif"
            media.save_gif(p, frames, fps=4.0, loop=2)
            got, info = media.decode_gif_frames(open(p, "rb").read())
            self.assertEqual(len(got), 3)
            self.assertEqual(info["size"], (8, 8))
            self.assertEqual(info["loop"], 2)
            self.assertEqual(info["delays_ms"][0], 250)
            for i in range(3):
                self.assertTrue(np.array_equal(got[i][:, :, :3], frames[i]))

    def test_lzw_large_noisy_frame_roundtrip(self):
        rng = np.random.default_rng(71)
        img = rng.integers(0, 256, size=(64, 64, 3), dtype=np.uint8)
        with tempfile.TemporaryDirectory() as td:
            p = td + "/noise.gif"
            media.save_gif(p, img)
            got = media.load_gif(p)[0][:, :, :3]
            pal = media._gif_332_palette()
            idx = media._gif_quantize_332(img)
            self.assertTrue(np.array_equal(got, pal[idx]))


class ImageEncoderGradTests(unittest.TestCase):
    def test_encoder_input_and_param_grads(self):
        rng = np.random.default_rng(73)
        enc = ImageEncoder(in_channels=2, d_model=2, rng=rng)
        x = rng.normal(size=(1, 8, 8, 2))
        y = enc.forward(x)
        self.assertEqual(y.shape, (1, 4, 2))
        up = rng.normal(size=y.shape)
        check_input_grad(self, enc, x, up, atol=1e-4)
        check_param_grads(self, enc, x, up, atol=1e-4)


class AutoencoderTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(79)
        self.x = np.clip(self.rng.normal(0.5, 0.2, size=(1, 8, 8, 2)), 0, 1)

    def test_autoencoder_grads(self):
        ae = ImageAutoencoder(image_size=(8, 8), in_channels=2, d_model=2,
                              hidden_dim=2, rng=self.rng)
        y = ae.forward(self.x)
        self.assertEqual(y.shape, (1, 8, 8, 2))
        up = self.rng.normal(size=y.shape)
        check_input_grad(self, ae, self.x, up, atol=1e-4)
        check_param_grads(self, ae, self.x, up, atol=1e-4)

    def test_fit_reduces_loss_and_roundtrip(self):
        ae = ImageAutoencoder(image_size=(8, 8), in_channels=3, d_model=4,
                              hidden_dim=4, rng=self.rng)
        batch = np.clip(self.rng.normal(0.5, 0.25, size=(2, 8, 8, 3)), 0, 1)
        before = float(np.mean((ae.reconstruct(batch) - batch) ** 2))
        hist = ae.fit(batch, steps=40, lr=2e-2)
        self.assertEqual(len(hist), 40)
        self.assertTrue(all(np.isfinite(v) for v in hist))
        self.assertLess(hist[-1], before * 0.7)
        recon = ae.reconstruct(batch)
        self.assertTrue(np.all((recon > 0) & (recon < 1)))
        u8 = ae.reconstruct(batch, to_uint8=True)
        self.assertEqual(u8.dtype, np.uint8)
        with tempfile.TemporaryDirectory() as td:
            ckpt = td + "/ae.npz"
            save_image_autoencoder_checkpoint(ckpt, ae, metadata={"tag": "t"})
            ae2, meta = load_image_autoencoder_checkpoint(ckpt)
            self.assertEqual(meta.get("tag"), "t")
            self.assertEqual(ae2.config_dict(), ae.config_dict())
            self.assertTrue(np.allclose(ae2.reconstruct(batch), recon, atol=1e-8))
            png = td + "/recon.png"
            media.save_png(png, u8[0])
            self.assertEqual(media.load_image(png).shape, (8, 8, 3))


class DecoderPipelineTests(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(83)

    def test_train_image_decoder(self):
        dec = ImageDecoder(2, grid_size=(2, 2), out_channels=3, hidden_dim=4,
                           scale=2, rng=self.rng)
        tokens = self.rng.normal(size=(2, 4, 2))
        targets = np.clip(self.rng.normal(0.5, 0.2, size=(2, 4, 4, 3)), 0, 1)
        hist = train_decoder(dec, tokens, targets, steps=30, lr=2e-2, batch_size=1)
        self.assertEqual(len(hist), 30)
        self.assertTrue(np.isfinite(hist[-1]))
        self.assertLess(hist[-1], hist[0])
        with tempfile.TemporaryDirectory() as td:
            p = td + "/dec.png"
            decode_tokens_to_png(dec, tokens[:1], p)
            self.assertEqual(media.load_image(p).shape, (4, 4, 3))

    def test_train_video_decoder_and_gif(self):
        dec = VideoDecoder(2, grid_size=(2, 2), frame_patches=4, out_channels=3,
                           hidden_dim=3, scale=2, rng=self.rng)
        tokens = self.rng.normal(size=(1, 8, 2))
        targets = np.clip(self.rng.normal(0.5, 0.2, size=(1, 2, 4, 4, 3)), 0, 1)
        hist = train_decoder(dec, tokens, targets, steps=15, lr=2e-2)
        self.assertLess(hist[-1], hist[0])
        with tempfile.TemporaryDirectory() as td:
            p = td + "/video.gif"
            decode_video_tokens_to_gif(dec, tokens, p, fps=4.0)
            frames, info = media.decode_gif_frames(open(p, "rb").read())
            self.assertEqual(len(frames), 2)
            self.assertEqual(info["size"], (4, 4))
            self.assertEqual(info["delays_ms"][0], 250)


class TextToImageTests(unittest.TestCase):
    def test_text_to_image_param_grads(self):
        rng = np.random.default_rng(89)
        model = TextToImageModel(vocab_size=5, image_size=(4, 4), in_channels=2,
                                 d_model=2, num_layers=1, num_heads=1, ffn_dim=4,
                                 max_seq=4, hidden_dim=2, rng=rng)
        ids = np.array([[1, 2, 3]], dtype=np.int64)
        y = model.forward(ids)
        self.assertEqual(y.shape, (1, 4, 4, 2))
        up = rng.normal(size=y.shape)
        check_param_grads(self, model, ids, up, atol=1e-4)

    def test_text_to_image_fit_generate_and_checkpoint(self):
        rng = np.random.default_rng(97)
        model = TextToImageModel(vocab_size=8, image_size=(8, 8), in_channels=3,
                                 d_model=4, num_layers=1, num_heads=2, ffn_dim=8,
                                 max_seq=6, hidden_dim=4, rng=rng)
        ids = np.array([[1, 2], [3, 4]], dtype=np.int64)
        targets = np.zeros((2, 8, 8, 3), dtype=np.float64)
        targets[0, :, :, 0] = 1.0
        targets[1, :, :, 1] = 1.0
        before = float(np.mean((model.generate(ids) - targets) ** 2))
        hist = model.fit(ids, targets, steps=30, lr=2e-2)
        self.assertEqual(len(hist), 30)
        self.assertTrue(all(np.isfinite(v) for v in hist))
        self.assertLess(hist[-1], before * 0.8)
        out = model.generate(ids)
        self.assertTrue(np.all((out > 0) & (out < 1)))
        u8 = model.generate(ids, to_uint8=True)
        self.assertEqual(u8.dtype, np.uint8)
        with tempfile.TemporaryDirectory() as td:
            ckpt = td + "/t2i.npz"
            save_text_to_image_checkpoint(ckpt, model, metadata={"tag": "t2i"})
            model2, meta = load_text_to_image_checkpoint(ckpt)
            self.assertEqual(meta.get("tag"), "t2i")
            self.assertEqual(model2.config_dict(), model.config_dict())
            self.assertTrue(np.allclose(model2.generate(ids), out, atol=1e-8))


if __name__ == "__main__":
    unittest.main()