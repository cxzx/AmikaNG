"""主核工具箱统一注册表：全部模块归口、覆盖率、懒加载与 CLI modules 动作。"""
import argparse
import io
import json
import unittest
from contextlib import redirect_stdout

from amika_ng.selfmodel import toolbox
from amika_ng.selfmodel_toolbox_cli import _action_modules, _action_status, register_cli


class ToolboxRegistryTests(unittest.TestCase):
    def test_every_module_is_classified(self):
        cov = toolbox.verify_coverage()
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["unclassified"], [])
        self.assertEqual(cov["total_modules"], cov["classified_modules"])
        self.assertEqual(cov["coverage"], 1.0)
        # 主核可写（0.42.0 自动归口）：数量随归口增长，与清单一致且不少于基线 60
        self.assertEqual(cov["core_modules"], len(toolbox.list_modules(lane="selfmodel_core")))
        self.assertGreaterEqual(cov["core_modules"], 60)
        self.assertGreater(cov["total_modules"], 100)

        reg = toolbox.discover_modules()
        # 关键模块必须归到正确入口
        self.assertEqual(reg["amika_ng.selfmodel.memory_store"]["lane"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.selfmodel.ears"]["lane"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.selfmodel.toolbox"]["lane"], "selfmodel_core")
        self.assertEqual(reg["amika_ng.agent"]["lane"], "selfmodel_toolbox")
        self.assertEqual(reg["amika_ng.agent"]["category"], "orchestration")
        self.assertEqual(reg["amika_ng.interpret.capture"]["category"], "interpret")
        self.assertEqual(reg["amika_ng.research"]["category"], "research")
        self.assertEqual(reg["amika_ng.backends.base"]["category"], "backends")

    def test_categories_and_filters(self):
        cats = toolbox.categories()
        self.assertIn("selfmodel_core", cats)
        self.assertIn("orchestration", cats)
        core = toolbox.list_modules(lane="selfmodel_core")
        self.assertGreaterEqual(len(core), 60)
        agents = toolbox.list_modules(category="orchestration")
        names = {m["module"] for m in agents}
        self.assertIn("amika_ng.agent", names)
        self.assertIn("amika_ng.router", names)
        self.assertIn("amika_ng.agent", toolbox.names_in_category("orchestration"))

    def test_lazy_load_and_call(self):
        mod = toolbox.load("amika_ng.selfmodel.stats_core")
        self.assertTrue(hasattr(mod, "describe"))
        self.assertEqual(toolbox.load("stats_core").__name__, "amika_ng.selfmodel.stats_core")
        self.assertEqual(toolbox.call("selfmodel.stats_core", "describe", [1, 2, 3])["n"], 3)
        info = toolbox.get_module_info("agent")
        self.assertEqual(info["module"], "amika_ng.agent")
        with self.assertRaises(KeyError):
            toolbox.load("not_a_real_module")

    def test_cli_modules_action_and_status(self):
        parser = argparse.ArgumentParser()
        sub = parser.add_subparsers(dest="command")
        register_cli(sub)
        args = parser.parse_args(["selfmodel-toolbox", "modules", "--json", "--lane", "selfmodel_core"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(_action_modules(args), 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertEqual(out["summary"]["core_modules"], len(out["modules"]))
        self.assertGreaterEqual(len(out["modules"]), 60)
        self.assertTrue(all(m["lane"] == "selfmodel_core" for m in out["modules"]))

        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(_action_status(argparse.Namespace(json=True)), 0)
        status = json.loads(buf.getvalue())
        reg = status["capabilities"]["toolbox_registry"]
        self.assertEqual(reg["coverage"], 1.0)
        self.assertEqual(reg["unclassified"], [])
        self.assertIn("modules", status["actions"])


if __name__ == "__main__":
    unittest.main()

