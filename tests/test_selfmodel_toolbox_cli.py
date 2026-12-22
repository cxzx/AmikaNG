"""selfmodel-toolbox CLI 测试：状态/自检/视觉训练与评估/多模态训练与生成。"""
import argparse
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import amika_ng  # noqa: F401
import numpy as np

from amika_ng.selfmodel_toolbox_cli import register_cli


def _parse(argv):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command")
    register_cli(sub)
    return parser.parse_args(argv)


def _run(argv):
    args = _parse(argv)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = args.func(args)
    return rc, json.loads(buf.getvalue())


class ToolboxCLITests(unittest.TestCase):
    def test_register_in_main_cli_parser(self):
        from amika_ng.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["selfmodel-toolbox", "status", "--json"])
        self.assertEqual(args.toolbox_action, "status")
        self.assertTrue(callable(args.func))

    def test_status_and_smoke_json(self):
        rc, status = _run(["selfmodel-toolbox", "status", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(status["ok"])
        self.assertEqual(status["primary_backend"], "numpy_primary")
        self.assertIn("multimodal", status["capabilities"])
        rc, smoke = _run(["selfmodel-toolbox", "smoke", "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(smoke["ok"])
        self.assertTrue(smoke["checks"]["ok"])

    def test_train_and_eval_vision_cli(self):
        rng = np.random.default_rng(0)
        x = rng.normal(size=(4, 4, 4, 1))
        labels = np.array([0, 0, 1, 1], dtype=np.int64)
        with tempfile.TemporaryDirectory() as td:
            npz = str(Path(td) / "vision.npz")
            ckpt = str(Path(td) / "vision_ckpt.npz")
            np.savez(npz, x=x, labels=labels)
            rc, out = _run(["selfmodel-toolbox", "train-vision", "--npz", npz,
                            "--channels", "4", "--num-classes", "2", "--ndim", "2",
                            "--steps", "2", "--lr", "0.01", "--save", ckpt, "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(out["ok"])
            self.assertEqual(out["steps"], 2)
            self.assertTrue(Path(ckpt).exists())
            rc, ev = _run(["selfmodel-toolbox", "eval-vision", "--checkpoint", ckpt,
                           "--npz", npz, "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(ev["metrics"]["samples"], 4)
            self.assertIn("accuracy", ev["metrics"])

    def test_train_and_generate_multimodal_cli(self):
        with tempfile.TemporaryDirectory() as td:
            npz = str(Path(td) / "mm.npz")
            ckpt = str(Path(td) / "mm_ckpt.npz")
            np.savez(
                npz,
                text_ids=np.array([[0, 1], [2, 3]], dtype=np.int64),
                targets=np.array([[1, 2], [3, 4]], dtype=np.int64),
                image=np.random.default_rng(1).normal(size=(2, 3, 3, 1)),
                audio=np.random.default_rng(2).normal(size=(2, 5, 1)),
            )
            rc, out = _run([
                "selfmodel-toolbox", "train-multimodal", "--npz", npz,
                "--steps", "2", "--vocab-size", "6", "--d-model", "4",
                "--num-layers", "1", "--num-heads", "2", "--ffn-dim", "8",
                "--max-seq", "16", "--max-image-tokens", "4",
                "--max-audio-tokens", "4", "--image-channels", "1",
                "--audio-channels", "1", "--lr", "0.01", "--save", ckpt, "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(out["model"]["config"]["audio_channels"], 1)
            self.assertTrue(Path(ckpt).exists())
            rc, gen = _run([
                "selfmodel-toolbox", "generate-multimodal", "--checkpoint", ckpt,
                "--prompt", "0,1", "--max-new-tokens", "2",
                "--temperature", "0.0", "--json"])
            self.assertEqual(rc, 0)
            self.assertEqual(gen["prompt"], [0, 1])
            self.assertEqual(len(gen["tokens"]), 4)
            self.assertEqual(len(gen["continuation"]), 2)

    def test_invalid_action_returns_error_json(self):
        rc, out = _run(["selfmodel-toolbox", "train-vision", "--json"])
        self.assertEqual(rc, 1)
        self.assertFalse(out["ok"])
        self.assertIn("error", out)


if __name__ == "__main__":
    unittest.main()