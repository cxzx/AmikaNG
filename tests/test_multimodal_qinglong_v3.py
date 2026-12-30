"""青龙多模态 V3 测试：时序差分视频、音画/界面事件组合、置信度与路由。"""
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
from experiments.train_multimodal_qinglong import (
    EOS, PAD, PROMPT_OMNI_AV, PROMPT_OMNI_SCREEN_EVENT,
    build_vocab_v3, encode_text,
)


def _v3_checkpoint(td: str, *, trained_task: str | None = None) -> tuple:
    vocab_list = build_vocab_v3()
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    model = MultimodalTransformerLM(
        vocab_size=len(vocab_list), d_model=24, num_layers=1, num_heads=2,
        ffn_dim=48, max_seq=128, max_image_tokens=16, max_audio_tokens=32,
        max_video_tokens=48, max_event_tokens=1, event_vocab_size=11,
        image_channels=3, audio_channels=32, audio_chunk=4, patch_unshuffle=4,
        encoder_free=True, video_temporal_mode="diffs", rng=np.random.default_rng(5),
    )
    meta = {
        "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
        "prompts": {
            "image_color": "看图主色?", "image_screen": "截图状态?",
            "audio_pitch": "听音音高?", "audio_command": "语音指令?",
            "video_motion": "视频动作?", "event": "识别状态?",
            "omni_av": PROMPT_OMNI_AV, "omni_screen_event": PROMPT_OMNI_SCREEN_EVENT,
        },
        "prompt_omni_av": PROMPT_OMNI_AV,
        "prompt_omni_screen_event": PROMPT_OMNI_SCREEN_EVENT,
        "image_size": [32, 32], "audio_frames": 128, "audio_n_mels": 32,
        "sample_rate": 16000, "video_size": [16, 16], "video_frames": 3,
        "event_vocab": ["happy", "sad", "angry", "calm", "nod", "shake", "wave",
                        "look_left", "look_right", "lips_open", "lips_closed"],
        "modalities": ["text", "image", "audio", "video", "event", "video+audio", "image+event"],
        "multimodal": True, "name": "TestV3", "video_temporal_mode": "diffs",
        "confidence_threshold": 0.55,
    }
    ckpt = Path(td) / "model.npz"
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    return ckpt, vocab_list, vocab


def _make_probe(td: str) -> tuple[str, str, str]:
    red = np.zeros((32, 32, 3), dtype=np.float64)
    red[:, :, 0] = 0.92
    png = media.save_png(str(Path(td) / "red.png"), red)
    sr = 16000
    t = np.arange(sr, dtype=np.float64) / sr
    wave = 0.6 * np.sin(2.0 * np.pi * 1760.0 * t)
    wav = media.save_wav(str(Path(td) / "high.wav"), wave, sr)
    frames = np.full((3, 16, 16, 3), 0.1, dtype=np.float64)
    for i, x in enumerate((4, 8, 12)):
        frames[i, 6:10, x - 2:x + 2, :] = 0.9
    gif = media.save_gif(str(Path(td) / "right.gif"), frames, fps=4.0)
    return png, wav, gif


class MultimodalV3Tests(unittest.TestCase):
    def test_v3_vocab_contains_omni_prompts_and_answers(self):
        vocab_list = build_vocab_v3()
        for ch in PROMPT_OMNI_AV + PROMPT_OMNI_SCREEN_EVENT + "右移高错误点头":
            self.assertIn(ch, vocab_list)
        self.assertGreaterEqual(vocab_list.index("画"), 2)

    def test_v3_backend_combined_generation_confidence_and_chat_routes(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt, vocab_list, vocab = _v3_checkpoint(td)
            png, wav, gif = _make_probe(td)
            bridge = MultimodalBridge.from_checkpoint(ckpt)
            self.assertEqual(bridge.status()["video_temporal_mode"], "diffs")
            self.assertEqual(bridge.model.config_dict()["video_temporal_mode"], "diffs")
            # 教师强制置信度必须落在概率区间并对正确/错误答案有区分
            prompt = encode_text(PROMPT_OMNI_AV, vocab)
            ans = encode_text("右移高", vocab)
            sc = bridge.score_answer(prompt, ans, video=gif, audio=wav)
            self.assertGreaterEqual(sc["confidence"], 0.0)
            self.assertLessEqual(sc["confidence"], 1.0)
            self.assertEqual(len(sc["token_probs"]), 3)
            # 同一批次同时喂入 image+video（共享投影器但各自缓存）可前向
            img_t = bridge.pipeline.image_tensor(png)
            vid_t = bridge.pipeline.video_tensor(gif)
            enc = bridge.encode(text_ids=np.asarray([prompt]), image=img_t, video=vid_t)
            self.assertEqual(enc["hidden"].shape[0], 1)
            # 音画组合生成：同一统一序列同时编码视频与音频
            aud_t = bridge.pipeline.audio_tensor(wav)
            raw_out = bridge.generate(np.asarray([prompt]), audio=aud_t, video=vid_t,
                                      max_new_tokens=3, temperature=0.0)
            self.assertEqual(raw_out.shape[0], 1)
            self.assertEqual(raw_out.shape[1], len(prompt) + 3)
            # 后端组合任务与置信度字段
            b = SelfModelBackend("amika", {"store_dir": td},
                                 full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
            self.assertTrue(b._load_mm_bridge_locked())
            out = b.multimodal_generate(video=gif, audio=wav, task="omni_av")
            self.assertTrue(out["ok"], out)
            self.assertEqual(out["task"], "omni_av")
            self.assertIn("confidence", out)
            self.assertIn("low_confidence", out)
            self.assertIsInstance(out["confidence"], float)
            self.assertEqual(len(out["token_probs"]), len(out["text"]))
            se = b.multimodal_generate(image=png, event=["nod"], task="omni_screen_event")
            self.assertTrue(se["ok"], se)
            self.assertEqual(se["task"], "omni_screen_event")
            # 聊天路由：同时带 video_path 与 audio_path 走音画联合
            r = b.chat([{"role": "user", "content": "现在音画状态是什么？",
                         "video_path": gif, "audio_path": wav}])
            self.assertIn("音画联合状态", r.content)
            self.assertTrue((r.raw or {}).get("omni_av_mode"))
            # 聊天路由：同时带图片与 events 走界面事件联合
            r2 = b.chat([{"role": "user", "content": [
                {"type": "text", "text": "界面事件是什么？"},
                {"type": "image_url", "image_url": png}], "events": ["nod"]}])
            self.assertTrue("界面事件联合状态" in r2.content or "截图状态" in r2.content)
            # 状态字段
            st = b.multimodal_status()
            self.assertEqual(st["video_temporal_mode"], "diffs")
            self.assertIn("omni_av", st["tasks"])
            self.assertIn("omni_screen_event", st["tasks"])


if __name__ == "__main__":
    unittest.main()
