import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import tempfile
import unittest

from amika_ng import coding_skills as cs
from amika_ng.config import DEFAULT_CONFIG


class TestCodingSkillsLibrary(unittest.TestCase):
    def setUp(self):
        self.lib = cs.library_from_config({"coding_skills": {"enabled": True}})

    def test_bundled_pack_loaded(self):
        self.assertGreaterEqual(len(self.lib), 20)
        names = self.lib.names()
        for expected in ("tdd", "diagnose", "to-prd", "to-issues", "triage",
                         "grill-with-docs", "improve-codebase-architecture", "zoom-out",
                         "prototype", "setup-matt-pocock-skills"):
            self.assertIn(expected, names)
        self.assertIn("engineering", self.lib.categories())
        tdd = self.lib.get("tdd")
        self.assertIsNotNone(tdd)
        self.assertIn("Test-driven", tdd.description)
        self.assertEqual(tdd.category, "engineering")
        self.assertFalse(tdd.disable_model_invocation)
        self.assertTrue(self.lib.get("setup-matt-pocock-skills").disable_model_invocation)

    def test_search_chinese_and_english(self):
        res = self.lib.search("帮我修 bug 调试", top_k=3)
        self.assertEqual(res[0]["name"], "diagnose")
        res2 = self.lib.search("test-driven development", top_k=3)
        self.assertEqual(res2[0]["name"], "tdd")
        res3 = self.lib.search("产品需求文档 PRD", top_k=3)
        self.assertEqual(res3[0]["name"], "to-prd")
        self.assertEqual(self.lib.search(""), [])

    def test_render_includes_refs_and_truncates(self):
        r = self.lib.render("tdd", include_refs=True, max_chars=12000)
        self.assertIn("Test-Driven Development", r["text"])
        self.assertIn("tests.md", r["refs"])
        self.assertGreater(len(r["text"]), len(self.lib.get("tdd").body))
        small = self.lib.render("diagnose", include_refs=False, max_chars=500)
        self.assertTrue(small["truncated"])
        self.assertLessEqual(len(small["text"]), 540)
        with self.assertRaises(cs.CodingSkillsError):
            self.lib.render("no-such-skill")

    def test_slash_command_parsing(self):
        skill, rest = self.lib.parse_slash("/tdd 给登录模块补测试")
        self.assertEqual(skill.name, "tdd")
        self.assertEqual(rest, "给登录模块补测试")
        skill2, rest2 = self.lib.parse_slash("/skill diagnose 程序崩溃")
        self.assertEqual(skill2.name, "diagnose")
        self.assertEqual(rest2, "程序崩溃")
        s3, r3 = self.lib.parse_slash("普通问题 /tdd")
        self.assertIsNone(s3)
        self.assertEqual(r3, "普通问题 /tdd")

    def test_build_block_explicit_and_auto(self):
        cfg = {"coding_skills": {"enabled": True}}
        plan = self.lib.build_block("/tdd 给登录模块补测试", cfg)
        self.assertTrue(plan["explicit"])
        self.assertEqual(plan["skills"], ["tdd"])
        self.assertEqual(plan["remainder"], "给登录模块补测试")
        self.assertIn("Test-Driven Development", plan["block"])
        self.assertIn("/tdd", plan["block"])

        auto = self.lib.build_block("帮我重构这个模块并补单元测试", cfg)
        self.assertFalse(auto["explicit"])
        self.assertTrue(auto["skills"])
        self.assertIn("编程能力已启用", auto["block"])
        self.assertLessEqual(len(auto["block"]), 9000 + 50)

        none = self.lib.build_block("今天天气怎么样", cfg)
        self.assertEqual(none["block"], "")
        self.assertEqual(none["skills"], [])

        off = self.lib.build_block("帮我用 TDD 写代码", {"coding_skills": {"enabled": False}})
        self.assertEqual(off["block"], "")

        no_auto = self.lib.build_block("帮我用 TDD 写代码", {"coding_skills": {"enabled": True, "auto_inject": False}})
        self.assertEqual(no_auto["block"], "")
        # 显式命令仍可用
        still = self.lib.build_block("/tdd 写代码", {"coding_skills": {"enabled": True, "auto_inject": False}})
        self.assertIn("Test-Driven Development", still["block"])

    def test_budget_is_respected(self):
        cfg = {"coding_skills": {"enabled": True, "max_inject_chars": 2000, "max_skills": 2}}
        plan = self.lib.build_block("调试 bug 并重构架构", cfg)
        self.assertLessEqual(len(plan["block"]), 2400)
        self.assertTrue(plan["skills"])

    def test_prepare_messages_injects_and_strips(self):
        cfg = {"coding_skills": {"enabled": True}}
        messages = [{"role": "system", "content": "原有系统提示"},
                    {"role": "user", "content": "/diagnose 启动时崩溃"}]
        out = cs.prepare_messages(messages, cfg)
        self.assertEqual(len(out), 2)
        self.assertIn("编程技能已加载", out[0]["content"])
        self.assertTrue(out[0]["content"].endswith("原有系统提示"))
        self.assertEqual(out[1]["content"], "启动时崩溃")
        # 不改原消息
        self.assertEqual(messages[1]["content"], "/diagnose 启动时崩溃")

        # 没有 system 消息时插入一条
        out2 = cs.prepare_messages([{"role": "user", "content": "帮我写一个 Python 脚本并加单元测试"}], cfg)
        self.assertEqual(len(out2), 2)
        self.assertEqual(out2[0]["role"], "system")
        self.assertIn("编程能力已启用", out2[0]["content"])

        # 普通聊天不注入
        plain = [{"role": "user", "content": "讲个笑话"}]
        self.assertIs(cs.prepare_messages(plain, cfg), plain)
        # 关闭时不注入
        self.assertIs(cs.prepare_messages(messages, {"coding_skills": {"enabled": False}}), messages)
        # 多模态 content 列表
        mm = [{"role": "user", "content": [{"type": "text", "text": "/tdd 修复这个函数"}]}]
        out3 = cs.prepare_messages(mm, cfg)
        self.assertEqual(len(out3), 2)
        self.assertEqual(out3[0]["role"], "system")


class TestCodingSkillsProjectSetup(unittest.TestCase):
    def test_setup_local_and_custom_labels_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            (root / "AGENTS.md").write_text("# 已有文档\n\n用户自己的说明。\n", encoding="utf-8")
            res = cs.setup_project(root, tracker="local", layout="single",
                                   labels={"ready-for-agent": "afk-ready"},
                                   main_file="AGENTS.md")
            self.assertTrue(res["ok"])
            self.assertIn("docs/agents/issue-tracker.md", res["written"])
            self.assertIn("AGENTS.md", res["written"])
            issue = (root / "docs/agents/issue-tracker.md").read_text(encoding="utf-8")
            self.assertIn(".scratch", issue)
            labels = (root / "docs/agents/triage-labels.md").read_text(encoding="utf-8")
            self.assertIn("`afk-ready`", labels)
            self.assertTrue((root / "CONTEXT.md").is_file())
            agent = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("用户自己的说明", agent)
            self.assertIn("## Agent skills", agent)
            self.assertIn("docs/agents/triage-labels.md", agent)
            # 再次运行不重复
            res2 = cs.setup_project(root, tracker="github", main_file="AGENTS.md", force=True)
            agent2 = (root / "AGENTS.md").read_text(encoding="utf-8")
            self.assertEqual(agent2.count("## Agent skills"), 1)
            self.assertIn("GitHub Issues", agent2)
            self.assertIn("docs/agents/issue-tracker.md", res2["written"])
            self.assertIn("gh", (root / "docs/agents/issue-tracker.md").read_text(encoding="utf-8"))

    def test_setup_prefers_existing_claude_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "CLAUDE.md").write_text("# Claude 指引\n", encoding="utf-8")
            res = cs.setup_project(root, tracker="gitlab")
            self.assertEqual(res["main_file"], "CLAUDE.md")
            self.assertFalse((root / "AGENTS.md").exists())
            self.assertIn("GitLab", (root / "CLAUDE.md").read_text(encoding="utf-8"))
            self.assertIn("glab", (root / "docs/agents/issue-tracker.md").read_text(encoding="utf-8"))
            with self.assertRaises(cs.CodingSkillsError):
                cs.setup_project(root, tracker="jira")

    def test_custom_extra_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "my-skill"
            d.mkdir()
            (d / "SKILL.md").write_text("---\nname: my-skill\ndescription: 我的私有技能\n---\n\n# 私有流程\n步骤一\n",
                                        encoding="utf-8")
            lib = cs.library_from_config({"coding_skills": {"enabled": True, "extra_dirs": [str(tmp)]}})
            s = lib.get("my-skill")
            self.assertIsNotNone(s)
            self.assertEqual(s.category, "custom")
            self.assertEqual(lib.search("私有技能")[0]["name"], "my-skill")


class TestCodingSkillsIntegration(unittest.TestCase):
    def test_config_and_settings_roundtrip(self):
        self.assertIn("coding_skills", DEFAULT_CONFIG)
        self.assertTrue(DEFAULT_CONFIG["coding_skills"]["enabled"])
        from amika_ng.settings_ui import form_from_config, apply_form
        cfg = {"coding_skills": {"enabled": True, "auto_inject": True, "max_inject_chars": 9000,
                                 "max_skills": 2, "extra_dirs": ["D:/skills"]}}
        form = form_from_config(cfg)
        self.assertTrue(form["coding_skills_enabled"])
        self.assertEqual(form["coding_skills_max_chars"], 9000)
        self.assertEqual(form["coding_skills_extra_dirs"], "D:/skills")
        form.update({"coding_skills_enabled": False, "coding_skills_auto_inject": False,
                     "coding_skills_max_chars": "999999", "coding_skills_max_skills": "0",
                     "coding_skills_extra_dirs": "D:/a; E:/b\nF:/c"})
        apply_form(cfg, form)
        self.assertFalse(cfg["coding_skills"]["enabled"])
        self.assertFalse(cfg["coding_skills"]["auto_inject"])
        self.assertEqual(cfg["coding_skills"]["max_inject_chars"], 24000)
        self.assertEqual(cfg["coding_skills"]["max_skills"], 1)
        self.assertEqual(cfg["coding_skills"]["extra_dirs"], ["D:/a", "E:/b", "F:/c"])

    def test_agent_registry_has_coding_tools(self):
        from amika_ng.agent import build_registry, AgentRunner
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"agent": {"workspace": tmp}}
            reg = build_registry(cfg)
            for name in ("coding_skills_list", "coding_skill_get", "coding_skill_search", "coding_project_setup"):
                self.assertIn(name, reg)
            listed = reg.get("coding_skills_list").handler({})
            self.assertTrue(listed["ok"])
            self.assertGreaterEqual(listed["count"], 20)
            got = reg.get("coding_skill_get").handler({"name": "tdd", "max_chars": 3000})
            self.assertTrue(got["ok"])
            self.assertIn("Test-Driven", got["text"])
            setup = reg.get("coding_project_setup").handler({"path": "demo", "tracker": "local"})
            self.assertTrue(setup["ok"])
            self.assertTrue((Path(tmp) / "demo" / "docs" / "agents" / "issue-tracker.md").is_file())
            runner = AgentRunner(cfg, router=None)
            prompt = runner._system_prompt("用 TDD 给项目加一个功能")
            self.assertIn("编程技能", prompt)
            self.assertIn("Test-Driven", prompt)
            plain = runner._system_prompt("你好")
            self.assertNotIn("技能 /tdd", plain)

    def test_gateway_applies_coding_skills(self):
        from amika_ng.gateway import GatewayHandler
        handler = type("H", (), {})()
        handler.config = {"coding_skills": {"enabled": True}}
        handler.server = type("S", (), {"config": handler.config})()
        msgs = [{"role": "user", "content": "/tdd 实现一个计算器"}]
        out = GatewayHandler._apply_coding_skills(handler, msgs)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["role"], "system")
        self.assertIn("Test-Driven Development", out[0]["content"])
        self.assertEqual(out[1]["content"], "实现一个计算器")
        plain = [{"role": "user", "content": "你好"}]
        self.assertIs(GatewayHandler._apply_coding_skills(handler, plain), plain)

    def test_status_report(self):
        st = cs.status({"coding_skills": {"enabled": True}})
        self.assertTrue(st["enabled"])
        self.assertGreaterEqual(st["count"], 20)
        self.assertIn("engineering", st["categories"])
        self.assertIn("tdd", st["skills"])


if __name__ == "__main__":
    unittest.main()