"""青龙多模态 V4 测试：深度/热成像/IMU/触觉/环境/生理传感器与网关转发。"""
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
    EOS, PAD, PROMPT_DEPTH, PROMPT_ENV, PROMPT_IMU, PROMPT_PHYSIO,
    PROMPT_TACTILE, PROMPT_THERMAL, _depth_sample, _env_sample,
    _imu_sample, _physio_sample, _tactile_sample, _thermal_sample,
    build_vocab_v4, encode_text,
)


def _v4_checkpoint(td: str):
    vocab_list = build_vocab_v4()
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    model = MultimodalTransformerLM(
        vocab_size=len(vocab_list), d_model=24, num_layers=1, num_heads=2,
        ffn_dim=48, max_seq=160, max_image_tokens=16, max_audio_tokens=32,
        max_video_tokens=48, max_event_tokens=1, event_vocab_size=11,
        image_channels=3, audio_channels=32, audio_chunk=4, patch_unshuffle=4,
        max_depth_tokens=16, max_thermal_tokens=16,
        max_sensor_tokens=8, sensor_channels=8, sensor_chunk=4, sensor_types=4,
        encoder_free=True, video_temporal_mode="diffs", rng=np.random.default_rng(9),
    )
    meta = {
        "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
        "prompts": {
            "image_color": "看图主色?", "image_screen": "截图状态?",
            "audio_pitch": "听音音高?", "audio_command": "语音指令?",
            "video_motion": "视频动作?", "event": "识别状态?",
            "omni_av": "音画状态?", "omni_screen_event": "界面事件?",
            "depth_state": PROMPT_DEPTH, "thermal_state": PROMPT_THERMAL,
            "imu_state": PROMPT_IMU, "tactile_state": PROMPT_TACTILE,
            "env_state": PROMPT_ENV, "physio_state": PROMPT_PHYSIO,
        },
        "image_size": [32, 32], "audio_frames": 128, "audio_n_mels": 32,
        "sample_rate": 16000, "video_size": [16, 16], "video_frames": 3,
        "event_vocab": ["happy", "sad", "angry", "calm", "nod", "shake", "wave",
                        "look_left", "look_right", "lips_open", "lips_closed"],
        "modalities": ["text", "image", "audio", "video", "event", "depth",
                       "thermal", "imu", "tactile", "env", "physio"],
        "sensor_kinds": ["imu", "tactile", "env", "physio"],
        "multimodal": True, "name": "TestV4", "video_temporal_mode": "diffs",
        "confidence_threshold": 0.55,
    }
    ckpt = Path(td) / "model.npz"
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    return ckpt, vocab_list, vocab


class MultimodalV4Tests(unittest.TestCase):
    def test_v4_vocab_and_new_prompts(self):
        vocab_list = build_vocab_v4()
        for ch in PROMPT_DEPTH + PROMPT_THERMAL + PROMPT_IMU + PROMPT_TACTILE + PROMPT_ENV + PROMPT_PHYSIO:
            self.assertIn(ch, vocab_list)
        for ans in ("左", "右", "中", "无", "静止", "左倾", "轻触", "重压", "晴昼", "雪夜", "平静", "紧张"):
            for ch in ans:
                self.assertIn(ch, vocab_list)

    def test_v4_extra_modalities_forward_backward_generate_and_routes(self):
        with tempfile.TemporaryDirectory() as td:
            ckpt, vocab_list, vocab = _v4_checkpoint(td)
            rng = np.random.default_rng(4)
            dep_path = media.save_png(str(Path(td) / "depth.png"), _depth_sample(rng, "left"))
            thm_path = media.save_png(str(Path(td) / "thermal.png"), _thermal_sample(rng, "right"))
            imu = _imu_sample(rng, "left")
            env = _env_sample(rng, "rainy_day")
            physio = _physio_sample(rng, "stress")
            tactile = _tactile_sample(rng, "heavy")
            bridge = MultimodalBridge.from_checkpoint(ckpt)
            st = bridge.status()
            self.assertTrue(st["depth_enabled"])
            self.assertTrue(st["thermal_enabled"])
            self.assertTrue(st["sensor_enabled"])

            # 深度/热成像张量经共享视觉编码器 + 独立模态嵌入
            prompt = encode_text(PROMPT_DEPTH, vocab)
            out = bridge.generate(np.asarray([prompt]), depth=dep_path, max_new_tokens=2, temperature=0.0)
            self.assertEqual(out.shape[1], len(prompt) + 2)
            sc = bridge.score_answer(prompt, encode_text("左", vocab), depth=dep_path)
            self.assertGreaterEqual(sc["confidence"], 0.0)
            self.assertLessEqual(sc["confidence"], 1.0)
            # 传感器四种类型混合 batch 前向与反传（同编码器、不同模态嵌入）
            text_ids = np.asarray([encode_text(PROMPT_ENV + "雨昼", vocab)[:-1]] * 2, dtype=np.int64)
            sensor = np.stack([imu, env], axis=0)
            logits = bridge.model.forward(text_ids=text_ids, sensor=sensor,
                                          sensor_type=np.asarray([0, 2]))
            targets = np.asarray([encode_text(PROMPT_ENV + "雨昼", vocab)[1:]] * 2, dtype=np.int64)
            loss, dlogits = bridge.model.text_loss(logits, targets)
            bridge.model.backward(dlogits)
            self.assertGreater(loss, 0.0)

            b = SelfModelBackend("amika", {"store_dir": td},
                                 full_config={"multimodal_bridge": {"checkpoint": str(ckpt)}})
            self.assertTrue(b._load_mm_bridge_locked())
            for kwargs, task in [
                ({"depth": dep_path}, "depth_state"),
                ({"thermal": thm_path}, "thermal_state"),
                ({"sensor": imu, "sensor_type": "imu"}, "imu_state"),
                ({"sensor": tactile, "sensor_type": "tactile"}, "tactile_state"),
                ({"sensor": env, "sensor_type": "env"}, "env_state"),
                ({"sensor": physio, "sensor_type": "physio"}, "physio_state"),
            ]:
                res = b.multimodal_generate(task=task, **kwargs)
                self.assertTrue(res.get("ok"), (task, res))
                self.assertEqual(res["task"], task)
                self.assertIn("confidence", res)
                self.assertIsInstance(res["low_confidence"], bool)
            # 聊天路由：深度、热成像、环境传感器
            r = b.chat([{"role": "user", "content": "深度位置是什么？", "depth_path": dep_path}])
            self.assertIn("深度位置", r.content)
            self.assertTrue((r.raw or {}).get("depth_mode"))
            r2 = b.chat([{"role": "user", "content": "热源在哪里？", "thermal_path": thm_path}])
            self.assertIn("热源位置", r2.content)
            self.assertTrue((r2.raw or {}).get("thermal_mode"))
            r3 = b.chat([{"role": "user", "content": "环境传感状态？",
                          "sensor": env.tolist(), "sensor_kind": "env"}])
            self.assertIn("传感器状态", r3.content)
            self.assertTrue((r3.raw or {}).get("sensor_mode"))
            st2 = b.multimodal_status()
            self.assertTrue(st2["depth_enabled"])
            self.assertTrue(st2["sensor_enabled"])
            self.assertEqual(st2["sensor_types"], ["imu", "tactile", "env", "physio"])

    def test_training_batch_inputs_forward_new_modalities(self):
        """训练封装必须把深度/热成像/传感器键原样送入 forward（防止静默丢弃）。"""
        from amika_ng.selfmodel.multimodal_training import _batch_inputs
        batch = {
            "text_ids": np.zeros((1, 3), dtype=np.int64),
            "targets": np.zeros((1, 3), dtype=np.int64),
            "depth": np.zeros((1, 3, 32, 32), dtype=np.float32),
            "thermal": np.zeros((1, 3, 32, 32), dtype=np.float32),
            "sensor": np.zeros((1, 32, 8), dtype=np.float32),
            "sensor_type": np.asarray([2], dtype=np.int64),
        }
        items = _batch_inputs(batch)
        for key in ("depth", "thermal", "sensor", "sensor_type"):
            self.assertIn(key, items)

    def test_gateway_preserves_new_modality_fields(self):
        from amika_ng.gateway import GatewayHandler, _normalize_messages
        h = GatewayHandler.__new__(GatewayHandler)
        msg = {"role": "user", "content": "环境状态",
               "sensor": [[0.1, 0.2, 0.3]], "sensor_kind": "env",
               "depth_path": "C:/tmp/depth.png", "thermal_path": "C:/tmp/thermal.png"}
        norm = _normalize_messages([dict(msg)])
        out = h._self_core_messages(norm)
        self.assertEqual(out[0].get("sensor_kind"), "env")
        self.assertEqual(out[0].get("depth_path"), "C:/tmp/depth.png")
        self.assertEqual(out[0].get("thermal_path"), "C:/tmp/thermal.png")
        self.assertIn("sensor", out[0])
        parts_msg = [{"role": "user", "content": [
            {"type": "text", "text": "传感器"},
            {"type": "sensor", "sensor_kind": "imu", "data": [0.1, 0.2]}]}]
        norm2 = _normalize_messages(parts_msg)
        self.assertIsInstance(norm2[0]["content"], list)
        out2 = h._self_core_messages(norm2)
        self.assertTrue(any(p.get("type") == "sensor" for p in out2[0]["content"]))


if __name__ == "__main__":
    unittest.main()
