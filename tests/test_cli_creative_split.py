"""架构优化 ADR-006 第一步冒烟：cli.py 创作命令组拆分到 cli_creative.py。

覆盖：
1. re-export 身份一致（cli.cmd_* is cli_creative.cmd_*），build_parser 仍能解析全部子命令；
2. 拆分后 cli.py 不再定义这 5 个函数（避免双份实现漂移）；
3. 存量 bug 修复：cmd_image 传 --out-dir 不再 NameError（resolve_config_path 未导入）。
"""
from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import amika_ng.cli as cli
import amika_ng.cli_creative as cc

GROUP = ("cmd_image", "cmd_voice", "cmd_design", "cmd_story", "cmd_cad")


class CliCreativeSplitTests(unittest.TestCase):
    def test_reexport_identity_and_parser(self):
        for name in GROUP:
            self.assertIs(getattr(cli, name), getattr(cc, name), name)
        parser = cli.build_parser()
        sub = [a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict)][0].choices
        for cmd in ("image", "voice", "design", "story", "cad"):
            self.assertIn(cmd, sub)

    def test_cli_no_longer_defines_creative_funcs(self):
        src = Path(cli.__file__).read_text(encoding="utf-8")
        top_funcs = {n.name for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)}
        for name in GROUP:
            self.assertNotIn(name, top_funcs, f"{name} 仍定义在 cli.py，拆分出现双份实现")
        csrc = Path(cc.__file__).read_text(encoding="utf-8")
        ctop = {n.name for n in ast.parse(csrc).body if isinstance(n, ast.FunctionDef)}
        for name in GROUP:
            self.assertIn(name, ctop)

    def test_cmd_image_out_dir_no_nameerror(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config.json"
            cfg.write_text(json.dumps({}), encoding="utf-8")
            args = SimpleNamespace(img_action="status", config=str(cfg), json=True, out_dir="out_imgs",
                                   prompt=[], count=1, size=None, provider=None, model=None,
                                   prompts_file=None, image=None)
            rc = cc.cmd_image(args)
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()