"""青龙 V2 五模态检查点、桥接器与后端路由测试（纯 NumPy，无外部依赖）。

覆盖：
  * V2 架构/权重保存加载（image/audio/video/event 五模态）
  * 原始文件路径输入：PNG / WAV / GIF / 事件 token
  * 后端 SelfModelBackend 与 SuperModelBackend 的真实多模态路由
  * 网关保留多模态附件字段
"""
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
    # 与 media.load_audio / prepare_audio 运行时默认特征保持同一条链路。
    feats = media.load_audio(path, target_sr=16000, n_mels=AUDIO_MELS,
                             n_fft=400, hop_length=160)[0]
    if feats.shape[0] < AUDIO_FRAMES:
        feats = np.pad(feats, ((0, AUDIO_FRAMES - feats.shape[0]), (0, 0)))
    return feats[:AUDIO_FRAMES]


def _make_motion_gif(path: Path) -> str:
    frames = np.full((3, 16, 16, 3), 0.1, dtype=np.float64)
    for i, x in enumerate((4, 8, 12)):
        frames[i, 6:10, x - 2:x + 2, :] = 0.9
    return media.save_gif(str(path), frames, fps=4.0)


class MultimodalQinglongTests(unittest.TestCase):
    def test_tiny_trained_checkpoint_predicts_v1_image_and_audio(self):
        """V1 三模态旧检查点仍可加载、生成并路由（向后兼容）。"""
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
            bridge = MultimodalBridge.from_checkpoint(ckpt)
            self.assertEqual(bridge.pipeline.image_size, (16, 16))
            self.assertEqual(bridge.pipeline.audio_target_frames, AUDIO_FRAMES)
            out = bridge.generate(np.asarray([img_prompt]), image=png, max_new_tokens=2, temperature=0.0)
            gen = [int(x) for x in out[0, len(img_prompt):] if int(x) not in (EOS, PAD)]
            self.assertTrue(gen and vocab_list[gen[0]] == "红")

            b = SelfModelBackend("amika", {"store_dir": td},
                                 full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
            self.assertTrue(b._load_mm_bridge_locked())
            res_aud = b.multimodal_generate(audio=wav, task="audio")
            self.assertTrue(res_aud["ok"], res_aud)
            self.assertEqual(res_aud["text"], "高")
            st = b.multimodal_status()
            self.assertTrue(st["loaded"])
            self.assertEqual(st["modalities"], ["text", "image", "audio"])

    def test_v2_checkpoint_supports_five_modalities_and_raw_files(self):
        """V2 模型权重包含 image/audio/video/event 四个非文本模态并可真实前向。"""
        vocab_list = build_vocab()
        vocab = {ch: i for i, ch in enumerate(vocab_list)}
        model = MultimodalTransformerLM(
            vocab_size=len(vocab_list), d_model=16, num_layers=1, num_heads=2,
            ffn_dim=32, max_seq=64, max_image_tokens=16, max_audio_tokens=8,
            max_video_tokens=48, max_event_tokens=1, event_vocab_size=4,
            image_channels=3, audio_channels=32, audio_chunk=4, patch_unshuffle=4,
            encoder_free=True, rng=np.random.default_rng(3),
        )
        meta = {
            "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
            "prompts": {"image_color": PROMPT_IMAGE, "audio_pitch": PROMPT_AUDIO,
                        "video_motion": "视频动作?", "event": "识别状态?"},
            "image_size": [16, 16], "audio_frames": 32, "audio_n_mels": 32,
            "sample_rate": 16000, "video_size": [16, 16], "video_frames": 3,
            "event_vocab": ["happy", "sad", "nod", "wave"],
            "modalities": ["text", "image", "audio", "video", "event"],
            "multimodal": True, "name": "TestV2",
        }
        with tempfile.TemporaryDirectory() as td:
            ckpt = Path(td) / "model.npz"
            save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
            bridge = MultimodalBridge.from_checkpoint(ckpt)
            st = bridge.status()
            self.assertEqual(st["modalities"], ["text", "image", "audio", "video", "event"])
            self.assertEqual(st["events"], meta["event_vocab"])
            self.assertEqual(st["image_size"], [16, 16])
            self.assertEqual(st["audio_n_mels"], 32)
            self.assertEqual(bridge.pipeline.audio_target_frames, 32)

            gif = _make_motion_gif(Path(td) / "motion.gif")
            vt = bridge.video_tensor(gif)
            self.assertEqual(vt.shape, (1, 3, 16, 16, 3))
            et = bridge.event_tensor(["happy", "nod"])
            self.assertEqual(int(et[0, 0]), 0)
            pv = encode_text("视频动作?", vocab)
            out = bridge.generate(np.asarray([pv]), video=gif, max_new_tokens=2, temperature=0.0)
            self.assertEqual(out.shape[0], 1)

            b = SelfModelBackend("amika", {"store_dir": td},
                                 full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
            self.assertTrue(b._load_mm_bridge_locked())
            ev = b.multimodal_generate(event=["happy"], task="event")
            self.assertTrue(ev["ok"], ev)
            self.assertEqual(ev["model"], "TestV2")
            self.assertIn("event", b.multimodal_status()["modalities"])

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
        video_out = h._self_core_messages([{"role": "user", "content": "视频动作是什么？",
                                             "video_path": "C:/tmp/motion.gif"}])
        self.assertEqual(video_out[0].get("video_path"), "C:/tmp/motion.gif")
        event_out = h._self_core_messages([{"role": "user", "content": "识别状态",
                                             "events": ["happy"]}])
        self.assertEqual(event_out[0].get("events"), ["happy"])

    def test_chat_routes_runtime_multimodal_checkpoint(self):
        # 真实运行时检查点可用时才跑路由集成断言；缺失时跳过，避免测试依赖数据目录。
        root = Path(__file__).resolve().parents[1]
        ckpt = root / "data" / "supermodel" / "multimodal" / "model.npz"
        if not ckpt.is_file():
            self.skipTest("运行时多模态检查点不存在")
        cfg = {"store_dir": str(root / "data" / "supermodel")}
        b = SelfModelBackend("amika", cfg, full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
        self.assertTrue(b._load_mm_bridge_locked())
        st = b.multimodal_status()
        self.assertIn("image", st["modalities"])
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
            if "video" in st["modalities"]:
                gif = _make_motion_gif(Path(td) / "motion.gif")
                rv = b.chat([{"role": "user", "content": "视频动作是什么？", "video_path": gif}])
                self.assertIn("视频动作", rv.content)
                self.assertIn("multimodal_model", rv.raw or {})
            if "event" in st["modalities"]:
                re = b.chat([{"role": "user", "content": "识别状态", "events": ["happy"]}])
                self.assertIn("事件识别", re.content)


if __name__ == "__main__":
    unittest.main()
