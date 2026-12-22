# -*- coding: utf-8 -*-
"""0.33.0 前沿参考项目自研功能测试（可独立运行，不依赖网络）。"""
from __future__ import annotations

import json
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path

from amika_ng import selfmigrate as sm
from amika_ng import frontier_agents as fa
from amika_ng import frontier_studio as fs
from amika_ng import frontier_office as fo
from amika_ng import sand3d
from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS, CapabilityDispatcher


class FrontierTests(unittest.TestCase):
    def test_capabilities_unique_and_available(self):
        names = [s["name"] for s in CAPABILITY_SPECS]
        self.assertGreaterEqual(len(names), 134)
        self.assertEqual(len(names), len(set(names)))
        hub = CapabilityDispatcher({}, auto_bind=False)
        self.assertTrue(all(hub.module_available(s["module"]) for s in CAPABILITY_SPECS))

    def test_self_migrate_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "old"; root.mkdir(); (root / "note.txt").write_text("hello 搬家", encoding="utf-8")
            bundle = Path(td) / "bundle.zip"
            res = sm.create_bundle(bundle, source_root=root, include_software=False)
            self.assertTrue(res["ok"]); self.assertTrue(bundle.exists())
            rep = sm.restore(bundle, Path(td) / "new")
            self.assertTrue(rep["ok"], rep); self.assertEqual(rep["restored"], 1)
            files = list((Path(td) / "new").rglob("note.txt"))
            self.assertEqual(files[0].read_text(encoding="utf-8"), "hello 搬家")

    def test_screen_agent_dry_run_and_gate(self):
        plan = fa.screen_agent_plan("点击 500 500；输入 你好；按键 enter；滚动 -3")
        self.assertEqual([a["action"] for a in plan["actions"]], ["click", "type", "press", "scroll"])
        calls = []
        r = fa.run_screen_agent("点击 10 20；然后输入 hi", execute=True, executor=lambda a: calls.append(a) or "ok")
        self.assertTrue(r["ok"]); self.assertEqual(len(calls), 2)
        blocked = fa.run_screen_agent("删除所有文件", execute=True, executor=lambda a: calls.append(a))
        self.assertFalse(blocked["ok"]); self.assertEqual(len(calls), 2)

    def test_lan_panel_hello_and_auth(self):
        srv = fa.PanelServer(port=0, token="secret")
        try:
            info = srv.start(); port = info["port"]
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=5) as r:
                data = json.loads(r.read()); self.assertTrue(data["ok"]); self.assertEqual(data["service"], "amika-panel")
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/cmd", data=b'{"command":"home"}', method="POST")
            with self.assertRaises(urllib.error.HTTPError): urllib.request.urlopen(req, timeout=5)
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
                self.assertIn(b"AmikaNG", r.read())
        finally:
            srv.stop()

    def test_phone_gateway(self):
        g = fa.PhoneGateway(dry_run=True)
        self.assertEqual(g.classify("com.tencent.mm", "open_app")["decision"], "allow")
        self.assertEqual(g.classify("com.tencent.mm", "tap", "转账")["decision"], "needs_approval")
        self.assertEqual(g.classify("com.bank", "input", "密码")["decision"], "deny")
        p = g.propose("com.tencent.mm", "send", "消息"); self.assertEqual(p["status"], "pending")
        self.assertFalse(g.approve(p["id"])["ok"]); self.assertTrue(g.approve(p["id"], user_confirmed=True)["ok"])

    def test_mobile_persona_testers(self):
        spec = {"screens": {"home": {"elements": [{"id": "a", "label": "", "go": "list", "rect": [0, 0, 20, 20]},
                                                {"id": "b", "label": "详情", "go": "missing"}]}, "list": {"links": {}}}}
        r = fa.mobile_testers(spec, personas=[{"name": "t", "style": "fast"}])
        types = {i["type"] for i in r["issues"]}
        self.assertIn("unlabeled_control", types); self.assertIn("broken_navigation", types); self.assertTrue(r["runs"][0]["replayable"])

    def test_reverse_and_kanban(self):
        with tempfile.TemporaryDirectory() as td:
            f = Path(td) / "a.txt"; f.write_text("hello world\n# 标题\n", encoding="utf-8")
            r = fs.reverse_profile(str(f), mode="deep"); self.assertTrue(r["ok"]); self.assertEqual(r["coverage"], 0.85)
        k = fs.build_kanban("目标：交付新版本\n- 已完成接口\n- 阻塞：等待审批\n交付：报告.zip")
        self.assertIn("等待审批", " ".join(k["board"]["blockers"])); self.assertTrue(k["board"]["subtasks"])

    def test_content_pipeline(self):
        srt = "1\n00:00:00,000 --> 00:00:05,000\n关键在于我们先看结果\n\n2\n00:00:05,000 --> 00:00:16,000\n为什么不能这样做？因为成本太高。\n"
        clips = fs.autoclip(srt); self.assertTrue(clips["ok"]); self.assertTrue(clips["clips"])
        self.assertEqual(clips["clips"][0]["vertical_plan"]["ratio"], "9:16")
        cp = fs.creator_pipeline("测试主题", out_dir=tempfile.mkdtemp()); self.assertTrue(Path(cp["files"]["storyboard"]).exists())
        vp = fs.video_plan("海边日落", duration=10); self.assertEqual(vp["frames"], 300); self.assertEqual(len(vp["shots"]), 2)

    def test_lowcode_and_research(self):
        with tempfile.TemporaryDirectory() as td:
            app = fs.lowcode_app({"title": "客户表", "entities": {"customers": ["name", "phone"]}}, Path(td) / "app.html")
            self.assertTrue(app["ok"]); self.assertIn("localStorage", Path(app["path"]).read_text(encoding="utf-8"))
            rs = fs.research_studio("本文提出一种新方法。实验表明准确率提升 10%。现有工作缺乏真实场景验证。", out_dir=Path(td) / "r")
            self.assertTrue(rs["ok"]); self.assertIn("rebuttal", json.dumps(rs["idea_card"], ensure_ascii=False))

    def test_sand3d_all_exports(self):
        with tempfile.TemporaryDirectory() as td:
            for ext in ("obj", "stl", "glb", "urdf", "usda", "ifc"):
                r = sand3d.render_demo(Path(td) / f"washer.{ext}")
                self.assertTrue(r["ok"], ext); self.assertGreater(r["export"]["bytes"], 50)
            self.assertEqual((Path(td) / "washer.glb").read_bytes()[:4], b"glTF")
            spec = {"name": "table", "parts": [{"type": "box", "name": "top", "size": [1, .5, .05], "at": [0, 0, .75]},
                                                {"type": "cylinder", "name": "leg", "radius": .03, "height": .75, "at": [.4, .2, .375]}],
                    "joints": []}
            b = sand3d.build_from_spec(spec, Path(td) / "table.glb"); self.assertEqual(b["parts"], 2)

    def test_office_outputs(self):
        with tempfile.TemporaryDirectory() as td:
            doc = fo.gongwen_docx({"title": "关于开展工作的通知", "issuer": "某单位", "doc_no": "某发〔2026〕1号", "red_head": True,
                                   "body": ["一、总体要求", "（一）提高认识", "正文内容测试。"], "attachments": ["附件1"]}, Path(td) / "gw.docx")
            self.assertTrue(doc["ok"]); self.assertEqual(doc["standard"], "GB/T 9704-2012")
            with zipfile.ZipFile(doc["path"]) as z:
                self.assertIn("word/document.xml", z.namelist()); self.assertIn("仿宋_GB2312", z.read("word/document.xml").decode("utf-8"))
            xl = fo.genoffice_build("xlsx", "报表", [["名称", "值"], ["a", 1]], Path(td) / "t.xlsx"); self.assertTrue(xl["ok"])
            self.assertTrue(zipfile.is_zipfile(xl["path"]))
            conv = fo.convert_files(Path(td) / "a.md", Path(td) / "a.html"); (Path(td) / "a.md").write_text("# hi", encoding="utf-8")
            conv = fo.convert_files(Path(td) / "a.md", Path(td) / "a.html"); self.assertTrue(conv["ok"])

    def test_design_job_trade_game_cad_edge(self):
        u = fo.uiux_design("AI 笔记应用", out_html=tempfile.mktemp(suffix=".html")); self.assertEqual(u["tokens"]["contrast"]["ink_on_bg"], "AAA")
        fp = fo.floorplan_design([{"name": "客厅", "x": 0, "y": 0, "w": 4000, "h": 3000, "material": "木地板"}], furniture=[{"name": "沙发", "x": 500, "y": 500}])
        self.assertAlmostEqual(fp["total_area_m2"], 12.0); self.assertAlmostEqual(fp["total_cost"], 12 * 1.05 * 220)
        jobs = fo.job_search({"name": "张三", "skills": ["python", "sql"], "location": "上海"}, [
            {"title": "Python 数据工程师", "company": "A", "description": "python sql", "salary_min": 20, "salary_max": 30, "location": "上海"},
            {"title": "设计师", "company": "B", "description": "figma", "salary": 15}])
        self.assertEqual(jobs["ranked"][0]["job"]["company"], "A"); self.assertIn("Python", jobs["ranked"][0]["tailored_cv"])
        tr = fo.trade_research([100 + i * .5 + (i % 5 - 2) for i in range(60)]); self.assertTrue(tr["research_only"]); self.assertIn("max_drawdown", tr)
        with tempfile.TemporaryDirectory() as td:
            g = fo.game_studio({"title": "测试游戏"}, Path(td) / "game"); self.assertTrue(Path(g["files"]["game"]).exists()); self.assertTrue(g["playtest"]["passed"])
            cad = fo.solidcraft_cad({"length": 100, "width": 60, "height": 30}, Path(td) / "cad"); self.assertTrue(Path(cad["stl"]["path"]).exists()); self.assertGreater(cad["summary"]["triangles"], 100)
        ed = fo.cosmo_edge_analytics([{"frame": 1, "label": "person", "bbox": [40, 40, 20, 30]}], [{"id": "zone1", "type": "zone_intrusion", "labels": ["person"], "zone": [40, 40, 80, 80]}])
        self.assertEqual(ed["event_count"], 1)
        dr = fo.drama_studio("都市逆袭", episodes=2); self.assertEqual(len(dr["episodes"]), 2); self.assertTrue(dr["episodes"][0]["interactive_choices"])

    def test_openfuse_and_rescue(self):
        r = fo.OpenFuseRunner({"echo": lambda text="": text}); r.add_task("测试", steps=[{"tool": "echo", "args": {"text": "ok"}}])
        self.assertTrue(r.run_next()["done"]); r.take_control(True); r.add_task("x"); self.assertTrue(r.run_next().get("paused"))
        from amika_ng import superrescue
        plan = superrescue.rescue_kernel_plan(); self.assertIn("recovery_actions", plan)
        denied = superrescue.rescue_kernel_action("repair-boot"); self.assertTrue(denied.get("needs_confirm"))

    def test_corpus_written(self):
        root = Path(__file__).resolve().parents[1]
        rows = [json.loads(l) for l in (root / "data" / "supermodel" / "conversations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
        matched = [r for r in rows if r.get("source") == "curriculum:frontier-033"]
        self.assertEqual(len(matched), 76)
        for r in matched[:20]:
            if r.get("kind") == "tool_call":
                call = json.loads(r["assistant"]); self.assertTrue(call.get("tool")); self.assertIsInstance(call.get("args"), dict)


if __name__ == "__main__":
    unittest.main(verbosity=2)