"""提示词契约与失败分诊测试（clean-room 自研）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import amika_ng.gen_backends as gb
from amika_ng import prompt_contract as pc


class PromptContractTests(unittest.TestCase):
    def test_budget_and_lint(self):
        self.assertEqual(pc.prompt_budget("image"), (1400, 1600))
        self.assertEqual(pc.lint_prompt("一只猫在窗台晒太阳", "image"), [])
        warn = pc.lint_prompt("猫" * 1500, "image")
        self.assertEqual([f["id"] for f in warn], ["prompt.budget_warn"])
        err = pc.lint_prompt("猫" * 1700, "image")
        self.assertIn("prompt.budget_exceeded", {f["id"] for f in err})
        self.assertEqual([f["severity"] for f in err if f["id"] == "prompt.budget_exceeded"], ["error"])

    def test_risky_phrase_and_video_timeline_hints(self):
        f = pc.lint_prompt("a sinister figure leans menacingly, extreme close-up on face, pink blush", "image")
        self.assertTrue(any(x["id"] == "prompt.risky_phrase" for x in f))
        self.assertTrue(all(x["severity"] == "warn" for x in f))
        self.assertTrue(all(x.get("suggestion") for x in f if x["id"] == "prompt.risky_phrase"))
        v = pc.lint_prompt("龙女在月下回头，镜头缓慢推进", "video")
        self.assertIn("prompt.video.no_timeline", {x["id"] for x in v})
        v2 = pc.lint_prompt("时间轴 0-3秒：回头；3-6秒：转身", "video")
        self.assertNotIn("prompt.video.no_timeline", {x["id"] for x in v2})

    def test_build_video_prompt_and_structure_validation(self):
        p = pc.build_video_prompt(
            "东方青龙少女在月下竹林回头", duration=6,
            shots=[{"t0": 3, "t1": 6, "desc": "转身抬手", "camera": "缓慢推进", "sfx": "竹叶声"},
                   {"t0": 0, "t1": 3, "desc": "侧身站立，回眸", "camera": "中景固定", "dialogue": "（无）"}],
            style="国风电影感，冷月光", audio="环境音 + 古琴",
            assets=[{"ref": "@图片1", "role": "龙女的面孔、发型、服装", "scope": "全片", "forbid": "不要迁移背景"}],
            constraints="角色服装与光线全片一致", negative="文字、水印")
        self.assertIn("【素材说明】", p)
        self.assertIn("【一句话概述】", p)
        self.assertIn("【时间轴】", p)
        self.assertIn("【全局补充】", p)
        # 排序后 0-3 秒在 3-6 秒前
        self.assertLess(p.index("0-3秒"), p.index("3-6秒"))
        self.assertEqual(pc.validate_video_structure(p, duration=6), [])
        self.assertEqual(pc.lint_prompt(p, "video"), [])

    def test_validate_video_structure_findings(self):
        bad = "【一句话概述】x\n【时间轴】\n0-3秒：a。\n5-8秒：b。\n4-6秒：c。\n8-7秒：d。"
        ids = {f["id"] for f in pc.validate_video_structure(bad, duration=12)}
        self.assertIn("structure.gap", ids)
        self.assertIn("structure.short_of_duration", ids)
        self.assertIn("structure.segment_reversed", ids)
        self.assertIn("structure.missing.一句话概述", {f["id"] for f in pc.validate_video_structure("无结构")})
        self.assertIn("structure.no_segments", {f["id"] for f in pc.validate_video_structure("【一句话概述】\n【时间轴】\n")})

    def test_classify_failure(self):
        cases = {
            "ret=1046, message=InvalidNode": "prompt_too_long",
            "generation failed: final generation failed": "moderation",
            "HTTP 429 Too Many Requests": "rate_limited",
            "TimeoutExpired: 300s": "timeout",
            "401 Unauthorized: not logged in": "auth",
            "command not found: dreamina": "unavailable",
            "ConnectionResetError: connection reset by peer": "network",
            "something weird happened": "unknown",
        }
        for text, cat in cases.items():
            r = pc.classify_failure(text)
            self.assertEqual(r["category"], cat, text)
            self.assertTrue(r["hint"])
            self.assertIn(cat, pc.FAILURE_PLAYBOOK)
        self.assertTrue(pc.classify_failure("429")["retryable"])
        self.assertFalse(pc.classify_failure("InvalidNode")["retryable"])
        self.assertFalse(pc.classify_failure("generation failed")["retryable"])

    def test_gen_backends_integration(self):
        # 请求 lint：超预算 → error 拦截，不发后端
        res = gb.generate(gb.GenRequest(kind="image", prompt="猫" * 1700, size="256x256"), prefer=["mock"])
        self.assertFalse(res.ok)
        self.assertIn("prompt.budget_exceeded", {f["id"] for f in res.findings})
        self.assertEqual(res.attempts, [])
        # 高风险措辞 → warn 放行
        with tempfile.TemporaryDirectory() as td:
            r2 = gb.generate(gb.GenRequest(kind="image", prompt="a sinister figure in a forest", size="256x256",
                                           output_dir=td), prefer=["mock"])
            self.assertTrue(r2.ok, r2.error)
            self.assertIn("prompt.risky_phrase", {f["id"] for f in r2.findings})
        # 即梦 CLI 失败 → meta.failure 分诊
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            script = d / "fail.py"
            script.write_text('import sys; sys.stderr.write("ret=1046, message=InvalidNode\\n"); sys.exit(2)\n',
                              encoding="utf-8")
            cfg = {"gen_backends": {"jimeng_cmd": [sys.executable, str(script)]}}
            r3 = gb.generate(gb.GenRequest(kind="image", prompt="海边日落", size="256x256", output_dir=str(d / "o")),
                             config=cfg, prefer=["jimeng"])
            self.assertFalse(r3.ok)
            self.assertEqual(r3.meta.get("failure", {}).get("category"), "prompt_too_long")


if __name__ == "__main__":
    unittest.main()