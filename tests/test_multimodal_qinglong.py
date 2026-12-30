"""青龙多模态检查点与后端路由测试（纯 NumPy，无外部依赖）。"""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from amika_ng.selfmodel import media
from amika_ng.selfmodel.backend import SelfModelBackend
from amika_ng.selfmodel.multimodal_bridge import MultimodalBridge
from amika_ng.selfmodel.multimodal_core import (
    MultimodalTransformerLM, save_multimodal_checkpoint,
)
from amika_ng.selfmodel.multimodal_training import train_multimodal
from experiments.train_multimodal_qinglong import (
    AUDIO_MELS, AUDIO_FRAMES, EOS, PAD, PROMPT_AUDIO, PROMPT_IMAGE,
    build_vocab, encode_text,
)


def _make_red_png(path: Path) -> str:
    img = np.zeros((16, 16, 3), dtype=np.float64)
    img[:, :, 0] = 0.9
    return media.save_png(str(path), img)


def _make_high_wav(path: Path) -> str:
    sr = 16000
    t = np.arange(int(sr * 0.7), dtype=np.float64) / sr
    wave = 0.6 * np.sin(2.0 * np.pi * 1760.0 * t)
    return media.save_wav(str(path), wave, sr)


def _audio_tensor(path: str) -> np.ndarray:
    feats = media.log_mel_spectrogram(
        media.load_audio(path, target_sr=16000, n_mels=AUDIO_MELS,
                         n_fft=400, hop_length=160)[0],
        sr=16000, n_mels=AUDIO_MELS, n_fft=400, hop_length=160, fmax=4000.0,
    )
    if feats.shape[0] < AUDIO_FRAMES:
        feats = np.pad(feats, ((0, AUDIO_FRAMES - feats.shape[0]), (0, 0)))
    return feats[:AUDIO_FRAMES]


class MultimodalQinglongTests(unittest.TestCase):
    def test_tiny_trained_checkpoint_predicts_image_and_audio(self):
        vocab_list = build_vocab()
        vocab = {ch: i for i, ch in enumerate(vocab_list)}
        img_prompt = encode_text(PROMPT_IMAGE, vocab)
        aud_prompt = encode_text(PROMPT_AUDIO, vocab)
        seq_img = img_prompt + [vocab["红"], EOS]
        seq_aud = aud_prompt + [vocab["高"], EOS]
        with tempfile.TemporaryDirectory() as td:
            png = _make_red_png(Path(td) / "red.png")
            wav = _make_high_wav(Path(td) / "high.wav")
            img = media.load_image(png, size=(16, 16), channels=3, normalize=True)[None, ...]
            aud = _audio_tensor(wav)[None, ...]
            model = MultimodalTransformerLM(
                vocab_size=len(vocab_list), d_model=8, num_layers=1, num_heads=2,
                ffn_dim=16, max_seq=32, max_image_tokens=16, max_audio_tokens=16,
                image_channels=3, audio_channels=AUDIO_MELS, tie_weights=True,
                rng=np.random.default_rng(7),
            )
            batches = [
                {"text_ids": np.asarray([seq_img[:-1]]), "targets": np.asarray([seq_img[1:]]),
                 "image": img},
                {"text_ids": np.asarray([seq_aud[:-1]]), "targets": np.asarray([seq_aud[1:]]),
                 "audio": aud},
            ]
            train_multimodal(model, batches, steps=120, lr=0.05, weight_decay=0.0, grad_clip=5.0)
            ckpt = Path(td) / "multimodal" / "model.npz"
            ckpt.parent.mkdir(parents=True, exist_ok=True)
            meta = {
                "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
                "prompt_image": PROMPT_IMAGE, "prompt_audio": PROMPT_AUDIO,
                "image_size": [16, 16], "audio_frames": AUDIO_FRAMES,
                "audio_n_mels": AUDIO_MELS, "sample_rate": 16000,
                "modalities": ["text", "image", "audio"], "multimodal": True,
            }
            save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
            # 桥接器必须支持原始文件路径（不是只接受张量）
            bridge = MultimodalBridge.from_checkpoint(
                ckpt, image_size=(16, 16), audio_target_frames=AUDIO_FRAMES, sample_rate=16000)
            out = bridge.generate(np.asarray([img_prompt]), image=png, max_new_tokens=2, temperature=0.0)
            gen = [int(x) for x in out[0, len(img_prompt):] if int(x) not in (EOS, PAD)]
            self.assertTrue(gen and vocab_list[gen[0]] == "红")

            b = SelfModelBackend("amika", {"store_dir": td},
                                 full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
            self.assertTrue(b._load_mm_bridge_locked())
            res_img = b.multimodal_generate(image=png, task="image")
            self.assertTrue(res_img["ok"], res_img)
            self.assertEqual(res_img["text"], "红")
            res_aud = b.multimodal_generate(audio=wav, task="audio")
            self.assertTrue(res_aud["ok"], res_aud)
            self.assertEqual(res_aud["text"], "高")
            st = b.multimodal_status()
            self.assertTrue(st["loaded"])
            self.assertEqual(st["modalities"], ["text", "image", "audio"])

            # 线上实际使用的 amika-super 后端也要把颜色/音高路由到同一多模态权重
            from amika_ng.supermode import SuperModelBackend
            sb = SuperModelBackend("amika-super", {"store_dir": td},
                                   full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
            sb._inner = b
            sb._engine = "neural"
            sb._tier = {"id": "pro", "max_new_tokens": 32}
            sb._loaded_at = 1.0
            rimg = sb.chat([{"role": "user", "content": [
                {"type": "text", "text": "这张图的主色是什么？"},
                {"type": "image_url", "image_url": png}]}])
            self.assertEqual(rimg.content, "图片主色：红。")
            self.assertEqual((rimg.raw or {}).get("engine"), "multimodal")
            raud = sb.chat([{"role": "user", "content": "这段音频的音高是什么？", "audio_path": wav}])
            self.assertEqual(raud.content, "音频音高判断：高。")
            self.assertEqual((raud.raw or {}).get("engine"), "multimodal")

    def test_gateway_preserves_multimodal_attachments_for_self_core(self):
        from amika_ng.gateway import GatewayHandler, _normalize_messages
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "这张图的主色是什么？"},
            {"type": "image_url", "image_url": "C:/tmp/red.png"}]}]
        norm = _normalize_messages(msgs)
        self.assertIsInstance(norm[0]["content"], list)
        h = GatewayHandler.__new__(GatewayHandler)
        out = h._self_core_messages(norm)
        self.assertIsInstance(out[0]["content"], list)
        self.assertTrue(any(p.get("type") == "image_url" for p in out[0]["content"]))
        audio_out = h._self_core_messages([{"role": "user", "content": "音高是什么？",
                                             "audio_path": "C:/tmp/high.wav"}])
        self.assertEqual(audio_out[0].get("audio_path"), "C:/tmp/high.wav")

    def test_chat_routes_color_and_pitch_to_multimodal(self):
        # 真实运行时检查点可用时才跑路由集成断言；缺失时跳过，避免测试依赖数据目录。
        root = Path(__file__).resolve().parents[1]
        ckpt = root / "data" / "supermodel" / "multimodal" / "model.npz"
        if not ckpt.is_file():
            self.skipTest("运行时多模态检查点不存在")
        cfg = {"store_dir": str(root / "data" / "supermodel")}
        b = SelfModelBackend("amika", cfg, full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
        self.assertTrue(b._load_mm_bridge_locked())
        with tempfile.TemporaryDirectory() as td:
            png = _make_red_png(Path(td) / "red.png")
            wav = _make_high_wav(Path(td) / "high.wav")
            r = b.chat([{"role": "user", "content": [
                {"type": "text", "text": "这张图的主色是什么？"},
                {"type": "image_url", "image_url": png}]}])
            self.assertEqual(r.content, "图片主色：红。")
            self.assertIn("multimodal_model", r.raw or {})
            r2 = b.chat([{"role": "user", "content": "这段音频的音高是什么？", "audio_path": wav}])
            self.assertEqual(r2.content, "音频音高判断：高。")
            self.assertIn("multimodal_model", r2.raw or {})


if __name__ == "__main__":
    unittest.main()
