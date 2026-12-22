"""生成后端适配器契约测试：校验表、提示词模板、离线 mock、即梦 CLI 适配器（假脚本）、链式回退。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import amika_ng.gen_backends as gb
from amika_ng.image_gen import make_placeholder_png

PNG = make_placeholder_png("seed", width=64, height=64, seed=1)


def _write_script(dir_: Path, body: str, name: str = "fake_jimeng.py") -> Path:
    p = dir_ / name
    p.write_text(body, encoding="utf-8")
    return p


OK_SCRIPT = f'''
import argparse, pathlib
p = argparse.ArgumentParser()
for f in ("--kind", "--prompt", "--size", "--out-dir", "--duration", "--seed"):
    p.add_argument(f)
p.add_argument("--count", type=int, default=1)
p.add_argument("--ref", action="append")
a = p.parse_args()
out = pathlib.Path(a.out_dir); out.mkdir(parents=True, exist_ok=True)
data = {PNG!r}
for i in range(a.count):
    (out / f"jm_{{i+1}}.png").write_bytes(data)
( out / "meta.txt").write_text(a.kind + "|" + a.size + "|" + str(a.count) + "|" + ",".join(a.ref or []), encoding="utf-8")
print("ok")
'''

FAIL_SCRIPT = 'import sys; sys.stderr.write("mock failure: not logged in\\n"); sys.exit(3)\n'


class GenBackendsTests(unittest.TestCase):
    def test_validate_request(self):
        self.assertEqual(gb.validate_request(gb.GenRequest(kind="image", prompt="一只猫", size="512x512")), [])
        ids = lambda f: {x["id"] for x in f if x["severity"] == "error"}
        self.assertIn("req.prompt_empty", ids(gb.validate_request(gb.GenRequest(kind="image", prompt=" "))))
        self.assertIn("req.prompt_too_long", ids(gb.validate_request(gb.GenRequest(kind="image", prompt="x" * 3000))))
        self.assertIn("req.count_out_of_range", ids(gb.validate_request(gb.GenRequest(kind="image", prompt="abc", count=9))))
        self.assertIn("req.kind_unknown", ids(gb.validate_request(gb.GenRequest(kind="audio", prompt="abc"))))
        self.assertIn("req.aspect_extreme", ids(gb.validate_request(gb.GenRequest(kind="image", prompt="abc", size="1024x200"))))
        self.assertIn("req.ref_missing", ids(gb.validate_request(
            gb.GenRequest(kind="image_edit", prompt="改图", reference_images=["/no/such/file.png"]))))
        self.assertIn("req.edit_no_ref", ids(gb.validate_request(gb.GenRequest(kind="image_edit", prompt="改图"))))
        self.assertIn("req.duration_invalid", ids(gb.validate_request(gb.GenRequest(kind="video", prompt="abc", duration=99))))
        with tempfile.TemporaryDirectory() as td:
            ok_ref = Path(td) / "ref.png"; ok_ref.write_bytes(PNG)
            req = gb.GenRequest(kind="image_edit", prompt="把背景换成海边", reference_images=[str(ok_ref)], size="512x512")
            self.assertEqual(gb.validate_request(req), [])

    def test_validate_result(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            good = d / "a.png"; good.write_bytes(PNG)
            req = gb.GenRequest(kind="image", prompt="abc", count=1)
            ok_res = gb.GenResult(ok=True, provider="x", kind="image", assets=[str(good)])
            self.assertEqual(gb.validate_result(ok_res, req), [])
            self.assertTrue(gb.is_deliverable(ok_res, req))
            zero = d / "z.png"; zero.write_bytes(b"")
            self.assertIn("res.asset_zero_bytes", {f["id"] for f in gb.validate_result(
                gb.GenResult(ok=True, assets=[str(zero)]), req)})
            bad = d / "b.png"; bad.write_bytes(b"not an image at all" * 10)
            self.assertIn("res.asset_bad_magic", {f["id"] for f in gb.validate_result(
                gb.GenResult(ok=True, assets=[str(bad)]), req)})
            self.assertIn("res.asset_missing", {f["id"] for f in gb.validate_result(
                gb.GenResult(ok=True, assets=[str(d / "none.png")]), req)})
            self.assertIn("res.no_assets", {f["id"] for f in gb.validate_result(gb.GenResult(ok=True, assets=[]), req)})
            # 要求视频却给图片 → error
            vres = gb.GenResult(ok=True, kind="video", assets=[str(good)])
            self.assertIn("res.video_got_image", {f["id"] for f in gb.validate_result(vres, gb.GenRequest(kind="video", prompt="abc"))})
            # 数量不足 → warn（不拦截）
            short = gb.validate_result(gb.GenResult(ok=True, assets=[str(good)]), gb.GenRequest(kind="image", prompt="abc", count=3))
            self.assertEqual([f["id"] for f in short], ["res.count_short"])
            self.assertFalse(gb.has_errors(short))

    def test_prompt_templates(self):
        p = gb.render_prompt("character_keyframe", subject="东方青龙少女", action="回头", scene="月下竹林",
                             lighting="冷月光", style="国风插画")
        self.assertIn("东方青龙少女", p)
        self.assertIn("无文字", p)
        with self.assertRaises(ValueError):
            gb.render_prompt("product_shot", product="耳机")
        with self.assertRaises(KeyError):
            gb.render_prompt("no_such_template")
        # 模板驱动：template 填写后自动渲染 prompt
        req = gb.GenRequest(kind="image", template="image_edit", template_slots={"instruction": "把背景换成海边"},
                            prompt="", size="256x256", count=1, output_dir=tempfile.mkdtemp())
        res = gb.generate(req, prefer=["mock"])
        self.assertTrue(res.ok)
        self.assertIn("把背景换成海边", res.meta.get("prompt", "") or req.prompt)

    def test_offline_mock_backend(self):
        with tempfile.TemporaryDirectory() as td:
            req = gb.GenRequest(kind="image", prompt="测试占位图", count=2, size="256x256", output_dir=td, name="t")
            res = gb.generate(req, prefer=["mock"])
            self.assertTrue(res.ok, res.error)
            self.assertEqual(res.provider, "mock")
            self.assertEqual(len(res.assets), 2)
            self.assertTrue(all(Path(a).is_file() and Path(a).read_bytes().startswith(b"\x89PNG") for a in res.assets))
            self.assertTrue(gb.is_deliverable(res, req))
            self.assertEqual(res.attempts[0]["provider"], "mock")

    def test_error_request_blocked_before_backend(self):
        res = gb.generate(gb.GenRequest(kind="image", prompt=""), prefer=["mock"])
        self.assertFalse(res.ok)
        self.assertIn("req.prompt_empty", {f["id"] for f in res.findings})
        self.assertEqual(res.attempts, [])

    def test_jimeng_cli_adapter_with_fake_script(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            script = _write_script(d, OK_SCRIPT)
            b = gb.JimengCliBackend(cmd=[sys.executable, str(script)])
            self.assertTrue(b.available())
            ref = d / "ref.png"; ref.write_bytes(PNG)
            req = gb.GenRequest(kind="image_edit", prompt="换成夜景", count=2, size="512x512", output_dir=str(d / "out"),
                                reference_images=[str(ref)], name="jm")
            res = b.generate(req)
            self.assertTrue(res.ok, res.error)
            self.assertEqual(len(res.assets), 2)
            meta = (d / "out" / "meta.txt").read_text(encoding="utf-8")
            self.assertEqual(meta, f"image_edit|512x512|2|{ref}")
            # 第二次调用不会把上次产出算作新文件
            res2 = b.generate(req)
            self.assertEqual(len(res2.assets), 2)

    def test_jimeng_unavailable_and_fallback_chain(self):
        # 未配置 → 不可用
        self.assertFalse(gb.JimengCliBackend(cmd=[]).available())
        b = gb.JimengCliBackend(cmd=["definitely-not-a-real-exe-xyz"])
        self.assertFalse(b.available())
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            script = _write_script(d, FAIL_SCRIPT, "fail.py")
            cfg = {"gen_backends": {"jimeng_cmd": [sys.executable, str(script)]}}
            req = gb.GenRequest(kind="image", prompt="海边日落", count=1, size="256x256", output_dir=str(d / "out"))
            res = gb.generate(req, config=cfg, prefer=["jimeng", "mock"])
            self.assertTrue(res.ok, res.error)
            self.assertEqual(res.provider, "mock")
            self.assertEqual(res.attempts[0]["provider"], "jimeng")
            self.assertFalse(res.attempts[0]["ok"])
            self.assertIn("退出码 3", res.attempts[0]["error"])
            self.assertEqual(res.attempts[1]["provider"], "mock")
            # 只有 jimeng 且失败 → 整体失败，错误信息带出
            res2 = gb.generate(req, config=cfg, prefer=["jimeng"])
            self.assertFalse(res2.ok)
            self.assertIn("退出码 3", res2.error)

    def test_video_needs_jimeng(self):
        chain = gb.resolve_chain("video", config={}, prefer=["jimeng", "image_gen", "mock"])
        self.assertEqual(chain, [])
        res = gb.generate(gb.GenRequest(kind="video", prompt="龙女在月下回头", duration=5, size="720x1280"),
                          config={}, prefer=["jimeng", "image_gen", "mock"])
        self.assertFalse(res.ok)
        self.assertIn("没有可用后端", res.error)


if __name__ == "__main__":
    unittest.main()