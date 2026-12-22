"""架构优化 ADR-006 第二阶段冒烟：cli_util / cli_research / cli_selfmodel 拆分。

覆盖：
1. re-export 身份一致 + build_parser 仍含 think/selfmodel/research 子命令；
2. cli.py 不再定义被抽出的函数（防双份实现漂移）；
3. 命令冒烟：think status / selfmodel status / research status 在临时配置下返回 0；
4. 研究辅助纯函数：_split_terms / _parse_numbers / _existing_file / _read_csv_columns。
"""
from __future__ import annotations

import ast
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import amika_ng.cli as cli
import amika_ng.cli_research as cr
import amika_ng.cli_selfmodel as cs
import amika_ng.cli_util as cu

MODULE_MAP = {
    "cli_util": cu,
    "cli_research": cr,
    "cli_selfmodel": cs,
}
NAMES = {
    "cli_util": ["_cli_router"],
    "cli_research": ["cmd_research", "_split_terms", "_read_effect_table", "_read_csv_columns",
                     "_parse_numbers", "_existing_file"],
    "cli_selfmodel": ["cmd_selfmodel", "cmd_think"],
}


class CliSplitStage2Tests(unittest.TestCase):
    def test_reexport_identity_and_parser(self):
        for modname, mod in MODULE_MAP.items():
            for name in NAMES[modname]:
                self.assertIs(getattr(cli, name), getattr(mod, name), name)
        parser = cli.build_parser()
        sub = [a for a in parser._actions if hasattr(a, "choices") and isinstance(a.choices, dict)][0].choices
        for cmd in ("think", "selfmodel", "research"):
            self.assertIn(cmd, sub)

    def test_cli_and_modules_do_not_duplicate_definitions(self):
        cli_funcs = {n.name for n in ast.parse(Path(cli.__file__).read_text(encoding="utf-8")).body
                     if isinstance(n, ast.FunctionDef)}
        for modname, mod in MODULE_MAP.items():
            mod_funcs = {n.name for n in ast.parse(Path(mod.__file__).read_text(encoding="utf-8")).body
                         if isinstance(n, ast.FunctionDef)}
            for name in NAMES[modname]:
                self.assertNotIn(name, cli_funcs, f"{name} 仍定义在 cli.py")
                self.assertIn(name, mod_funcs, f"{name} 未定义在 {modname}.py")

    def test_status_commands_smoke(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "config.json"
            cfg.write_text(json.dumps({}), encoding="utf-8")
            rc = cs.cmd_think(SimpleNamespace(config=str(cfg), json=True, mode=None, text=[], status=True,
                                              depth=None, trace=False))
            self.assertEqual(rc, 0)
            rc = cs.cmd_selfmodel(SimpleNamespace(sm_action="status", config=str(cfg), json=True))
            self.assertEqual(rc, 0)
            rc = cr.cmd_research(SimpleNamespace(res_action="status", config=str(cfg), json=True, text=[],
                                                 offline=True))
            self.assertEqual(rc, 0)

    def test_research_helpers(self):
        self.assertEqual(cr._split_terms("甲, 乙；丙;丁"), ["甲", "乙", "丙", "丁"])
        self.assertEqual(cr._parse_numbers("1，2.5; 3"), [1.0, 2.5, 3.0])
        with tempfile.TemporaryDirectory() as td:
            csv_path = Path(td) / "t.csv"
            csv_path.write_text("effect,se,label\n0.5,0.1,study1\n0.8,0.2,study2\n", encoding="utf-8")
            self.assertIsNotNone(cr._existing_file(str(csv_path)))
            self.assertIsNone(cr._existing_file("not-a-real-file-xyz"))
            cols = cr._read_csv_columns(str(csv_path))
            self.assertEqual(cols["effect"], ["0.5", "0.8"])
            rows = cr._read_effect_table(str(csv_path))
            self.assertEqual(len(rows), 2)
            self.assertAlmostEqual(rows[0]["effect"], 0.5)


if __name__ == "__main__":
    unittest.main()