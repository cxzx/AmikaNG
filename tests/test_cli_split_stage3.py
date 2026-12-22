"""架构优化 ADR-006 第三阶段冒烟：cli_live 拆分（live/tray 组）+ portal 子命令注册。

覆盖：
1. re-export 身份一致（cli.cmd_live is cli_live.cmd_live 等）+ build_parser 仍含 live/tray/portal；
2. cli.py 不再定义被抽出的函数（防双份实现漂移），cli_live.py 内定义齐全；
3. _fmt_clock 行为不变（小时/分秒两种格式）。
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

import amika_ng.cli as cli
import amika_ng.cli_live as cl

NAMES = ["_fmt_clock", "_print_device_list", "_print_live_result", "cmd_live",
         "_open_settings_window", "cmd_tray"]


class CliSplitStage3Tests(unittest.TestCase):
    def test_reexport_identity_and_parser(self):
        for name in NAMES:
            self.assertIs(getattr(cli, name), getattr(cl, name), name)
        parser = cli.build_parser()
        sub = [a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict)][0].choices
        for cmd in ("live", "tray", "portal"):
            self.assertIn(cmd, sub)

    def test_no_duplicate_definitions(self):
        cli_funcs = {n.name for n in ast.parse(Path(cli.__file__).read_text(encoding="utf-8")).body
                     if isinstance(n, ast.FunctionDef)}
        live_funcs = {n.name for n in ast.parse(Path(cl.__file__).read_text(encoding="utf-8")).body
                      if isinstance(n, ast.FunctionDef)}
        for name in NAMES:
            self.assertNotIn(name, cli_funcs, f"{name} 仍定义在 cli.py")
            self.assertIn(name, live_funcs, f"{name} 未定义在 cli_live.py")

    def test_fmt_clock(self):
        self.assertEqual(cl._fmt_clock(0), "00:00")
        self.assertEqual(cl._fmt_clock(59.6), "01:00")
        self.assertEqual(cl._fmt_clock(61), "01:01")
        self.assertEqual(cl._fmt_clock(3661), "1:01:01")
        self.assertEqual(cl._fmt_clock(-5), "00:00")


if __name__ == "__main__":
    unittest.main()