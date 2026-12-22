"""0.15.0：本地软件探测/启动/自动安装（localapps）+ 自研内容生成器（maker）+ 商业能力（business）+ DSH 插件市场自研镜像（plugin_hub）自检。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from amika_ng import agent as agent_mod
from amika_ng import business as biz
from amika_ng import cli as cli_mod
from amika_ng import localapps as la
from amika_ng import maker
from amika_ng import plugin_hub as hub

ROOT = Path(__file__).resolve().parents[1]


class _FakeRouter:
    def __init__(self, content="这是助手的回复。"):
        self.content = content
        self.seen = []

    def chat(self, messages, **kw):
        self.seen.append(messages)
        return SimpleNamespace(content=self.content, model="fake-model")

    def close(self):
        pass


class _FakeCompanion:
    def __init__(self):
        self.calls = []

    def set_state(self, s):
        self.calls.append(("state", s))

    def do_action(self, a, d=None):
        self.calls.append(("action", a))
        return True

    def say(self, t, duration=5.0):
        self.calls.append(("say", t))

    def set_level(self, v):
        pass


class _FakeMemory:
    def search(self, query, k=8, **kw):
        return []

    def add_memory(self, content, **kw):
        return 1

    def close(self):
        pass


def _tmp_config(tmp: Path) -> dict:
    cfg_path = tmp / "config.json"
    cfg = {
        "storage": {"enabled": True, "min_free_gb": 0, "reserve_gb": 0, "min_free_mb": 0, "threshold_mb": 0},
        "maker": {"open_after": False, "pdf_auto_install": False},
        "business": {"ledger_path": str(tmp / "ledger.sqlite3")},
        "plugin_hub": {"cache_ttl_s": 3600, "timeout_s": 5},
        "localapps": {"cache_ttl_s": 3600},
    }
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    return {"_config_path": str(cfg_path), "_config_dir": str(tmp), **cfg}


# ============================================================ localapps
class LocalAppsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = _tmp_config(self.tmp)
        self._orig_run = la._run_command
        self._orig_winget = la._winget_available
        self._orig_choco = la._choco_available
        la._run_command = lambda cmd, timeout_s=1800.0, log=None: {"exit_code": 1, "output_tail": "not found", "timed_out": False}
        la._winget_available = lambda: r"C:\Fake\winget.exe"
        la._choco_available = lambda: r"C:\Fake\choco.exe"

    def tearDown(self):
        la._run_command = self._orig_run
        la._winget_available = self._orig_winget
        la._choco_available = self._orig_choco
        self._tmp.cleanup()

    def test_catalog_structure(self):
        self.assertGreaterEqual(len(la.SOFTWARE_CATALOG), 50)
        cats = {e["category"] for e in la.SOFTWARE_CATALOG}
        for c in ("office", "design", "dev", "media", "utility"):
            self.assertIn(c, cats)
        for e in la.SOFTWARE_CATALOG:
            self.assertTrue(e.get("id") and e.get("name") and e.get("category"))

    def test_find_catalog_aliases(self):
        self.assertIsNotNone(la.find_catalog("excel"))
        self.assertIsNotNone(la.find_catalog("LibreOffice"))
        self.assertIsNotNone(la.find_catalog("7z"))
        self.assertIsNone(la.find_catalog("definitely-not-a-real-app-xyz"))

    def test_discover_apps_and_cache(self):
        apps = la.discover_apps(self.cfg, refresh=True)
        self.assertIsInstance(apps, list)
        self.assertGreaterEqual(len(apps), 1)
        for a in apps[:20]:
            for key in ("id", "name", "exe", "category"):
                self.assertIn(key, a)
        cache = la.cache_file(self.cfg) if hasattr(la, "cache_file") else self.tmp / "data" / "apps" / "apps_cache.json"
        self.assertTrue(any((self.tmp / "data" / "apps").glob("*.json")), "应写入探测缓存")
        apps2 = la.discover_apps(self.cfg)
        self.assertGreaterEqual(len(apps2), len(apps))

    def test_resolve_app(self):
        apps = [{"id": "excel", "name": "Excel", "exe": r"C:\fake\EXCEL.EXE", "category": "office"}]
        hit = la.resolve_app("excel", apps=apps)
        self.assertIsNotNone(hit)
        self.assertIsNone(la.resolve_app("nope-xyz", apps=apps))

    def test_launch_dry_run_catalog(self):
        entry = la.find_catalog("7zip") or la.find_catalog("7z")
        self.assertIsNotNone(entry)
        res = la.launch_app(entry["id"], config=self.cfg, dry_run=True, apps=[])
        self.assertIn("ok", res)

    def test_launch_missing_reports_error(self):
        res = la.launch_app("不存在的软件xyz", config=self.cfg, apps=[])
        self.assertFalse(res.get("ok"))
        self.assertTrue(res.get("error"))

    def test_install_unknown_fails_cleanly(self):
        res = la.install_app("no-such-app-xyz", config=self.cfg)
        self.assertFalse(res.get("ok"))
        self.assertTrue(res.get("error"))

    def test_install_stubbed_success_marks_called(self):
        calls = []

        def fake_run(cmd, timeout_s=1800.0, log=None):
            calls.append(list(cmd))
            return {"exit_code": 0, "output_tail": "installed", "timed_out": False}

        la._run_command = fake_run
        res = la.install_app("7zip", config=self.cfg)
        # 若本机恰好已装会直接 already_installed；否则至少尝试了安装器命令
        self.assertTrue(res.get("ok") or res.get("already_installed") or calls)
        if calls:
            self.assertIn("winget", " ".join(calls[0]).lower())

    def test_doctor_and_missing_summary(self):
        text = la.missing_summary(self.cfg, limit=5)
        self.assertTrue("安装" in text or "已安装" in text)
        rep = la.doctor(self.cfg)
        for key in ("catalog", "installed_catalog", "missing", "installers", "auto_installable", "total_discovered"):
            self.assertIn(key, rep)
        self.assertGreaterEqual(rep["catalog"], 50)
        self.assertIsInstance(la.format_apps([{"name": "Excel", "exe": r"C:\x\excel.exe", "category": "office"}]), str)


# ============================================================ maker
class MakerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = _tmp_config(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def test_normalize_kind(self):
        self.assertEqual(maker.normalize_kind("word"), "docx")
        self.assertEqual(maker.normalize_kind("ppt"), "pptx")
        self.assertEqual(maker.normalize_kind("excel"), "xlsx")

    def test_docx_structure(self):
        out = self.tmp / "a.docx"
        res = maker.make("docx", "# 标题\n\n第一段\n\n- 条目一\n- 条目二", out=out, config=self.cfg)
        self.assertTrue(out.is_file())
        self.assertEqual(res["kind"], "docx")
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            self.assertIn("word/document.xml", names)
            xml = z.read("word/document.xml").decode("utf-8")
            self.assertIn("第一段", xml)
            self.assertIn("条目一", xml)

    def test_xlsx_offline_rows(self):
        out = self.tmp / "b.xlsx"
        res = maker.make("xlsx", "商品,数量\n奶茶,12\n咖啡,8", out=out, config=self.cfg)
        self.assertTrue(out.is_file())
        self.assertGreater(res["bytes"], 500)
        with zipfile.ZipFile(out) as z:
            self.assertIn("xl/workbook.xml", z.namelist())
            sheet = next(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))
            xml = z.read(sheet).decode("utf-8")
            self.assertIn("奶茶", xml)
            self.assertIn("12", xml)

    def test_xlsx_spec_formula(self):
        out = self.tmp / "c.xlsx"
        spec = {"sheets": [{"name": "销售", "rows": [["项目", "金额"], ["A", 10], ["B", 20], ["合计", "=SUM(B2:B3)"]]}]}
        maker.make_from_spec("xlsx", spec, out=out, config=self.cfg)
        with zipfile.ZipFile(out) as z:
            xml = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("SUM(B2:B3)", xml)
            wb = z.read("xl/workbook.xml").decode("utf-8")
            self.assertIn("销售", wb)

    def test_pptx_structure(self):
        out = self.tmp / "d.pptx"
        spec = {"title": "AmikaNG 路演", "slides": [
            {"title": "封面", "bullets": ["AmikaNG", "桌面助手"]},
            {"title": "市场", "bullets": ["需求", "增长"]}]}
        maker.make_from_spec("pptx", spec, out=out, config=self.cfg)
        self.assertTrue(out.is_file())
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            slides = [n for n in names if n.startswith("ppt/slides/slide") and n.endswith(".xml")]
            self.assertEqual(len(slides), 2)
            all_xml = "".join(z.read(n).decode("utf-8") for n in slides)
            self.assertIn("市场", all_xml)

    def test_svg_chart_offline_with_numbers(self):
        out = self.tmp / "e.svg"
        res = maker.make("svg", "月度销售柱状图 120 90 150", out=out, config=self.cfg)
        self.assertTrue(out.is_file())
        text = out.read_text(encoding="utf-8")
        self.assertIn("<svg", text)
        self.assertIn("150", text)
        with self.assertRaises(maker.MakerError):
            maker.make("svg", "没有任何数字的图表", out=self.tmp / "f.svg", config=self.cfg)

    def test_svg_spec_pie_line(self):
        for t in ("pie", "line", "bar"):
            txt = maker.chart_svg({"type": t, "title": "T", "labels": ["a", "b", "c"], "series": [{"name": "s", "values": [1, 2, 3]}]})
            self.assertIn("<svg", txt)

    def test_markdown_and_html(self):
        md = self.tmp / "g.md"
        html = self.tmp / "g.html"
        maker.make("md", "# 标题\n\n正文", out=md, config=self.cfg)
        self.assertIn("标题", md.read_text(encoding="utf-8"))
        maker.make("html", "# 标题\n\n正文", out=html, config=self.cfg)
        ht = html.read_text(encoding="utf-8")
        self.assertIn("<html", ht.lower())
        self.assertIn("正文", ht)

    @unittest.skipUnless(shutil.which("python") is not None, "python not available")
    def test_pdf_with_reportlab_if_present(self):
        try:
            import reportlab  # noqa: F401
        except Exception:
            self.skipTest("reportlab 未安装")
        out = self.tmp / "h.pdf"
        res = maker.make("pdf", "# 标题\n\n正文内容", out=out, config=self.cfg)
        self.assertTrue(out.is_file())
        self.assertTrue(out.read_bytes().startswith(b"%PDF"))

    def test_make_from_prompt_with_fake_router_docx(self):
        router = _FakeRouter(content=json.dumps({"title": "周报", "blocks": [{"type": "heading", "text": "本周完成"}, {"type": "paragraph", "text": "开发了 maker 模块"}]}, ensure_ascii=False))
        out = self.tmp / "p.docx"
        res = maker.make_from_prompt("docx", "一周工作总结", router, out=out, config=self.cfg)
        self.assertTrue(out.is_file())
        with zipfile.ZipFile(out) as z:
            self.assertIn("开发了 maker 模块", z.read("word/document.xml").decode("utf-8"))

    def test_format_reply(self):
        s = maker.format_reply({"kind": "docx", "path": "x.docx", "bytes": 1234})
        self.assertIn("DOCX", s)
        self.assertIn("1234", s)


# ============================================================ business
class BusinessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = _tmp_config(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()

    def test_breakeven(self):
        r = biz.breakeven(9000, 25, 10)
        self.assertEqual(r["breakeven_units"], 600)
        self.assertEqual(r["breakeven_revenue"], 15000.0)

    def test_unit_economics(self):
        r = biz.unit_economics(30, 12, 1000, 6000)
        self.assertEqual(r["contribution_units"], 18.0)
        self.assertEqual(r["total_profit"], 12000.0)
        self.assertGreater(r["margin_of_safety_pct"], 0)

    def test_pricing(self):
        r = biz.pricing(10, target_margin_pct=60)
        self.assertAlmostEqual(r["suggested_price"], 25.0, places=1)

    def test_cashflow_shortfall(self):
        r = biz.cashflow_forecast(1000, inflows=[500], outflows=[2000], months=3)
        self.assertEqual(r["months"], 3)
        self.assertEqual(r["shortfall_month"], 1)

    def test_projection_and_market(self):
        r = biz.financial_projection(6, 10000, 10, 50, 2000, 5000, 0, 0)
        self.assertEqual(len(r["rows"]), 6)
        m = biz.market_sizing(1000000, 30, 10)
        self.assertEqual(m["sam"], 300000.0)
        self.assertEqual(m["som"], 30000.0)

    def test_calc_dispatch(self):
        self.assertIn("breakeven_units", biz.calc("breakeven", {"price": 20, "unit_cost": 5, "fixed_costs": 3000}))

    def test_canvas_swot_guide(self):
        c = biz.business_model_canvas("奶茶店", {"value_propositions": "好喝不贵"})
        self.assertIn("blocks", c)
        self.assertEqual(len(c["blocks"]), len(biz.CANVAS_BLOCKS))
        self.assertGreater(c["completeness_pct"], 0)
        self.assertIn("奶茶店", biz.canvas_text(c))
        s = biz.swot(["口味好"], ["资金少"], ["外卖"], ["竞争"])
        self.assertIn("口味好", biz.swot_text(s))
        self.assertTrue(s["strategies"]["SO_进攻"])
        g = biz.guide("定价")
        self.assertIn("topic", g)
        self.assertIn("定价", biz.guide_text(g))

    def test_plan_markdown_and_export_docx(self):
        data = {"name": "奶茶店创业计划", "problem": "年轻人排队久", "solution": "线上下单", "market": "大学城",
                "business_model": "单杯售卖", "competition": "本地小店", "financials": "首月盈亏平衡"}
        md = biz.business_plan_markdown("奶茶店创业计划", data)
        self.assertIn("奶茶店创业计划", md)
        out = self.tmp / "plan.docx"
        res = biz.export_plan("奶茶店创业计划", data, out=out, fmt="docx", router=_FakeRouter("这是商业计划书正文。"), config=self.cfg)
        self.assertTrue(out.is_file())
        self.assertEqual(res["path"], str(out))

    def test_ledger_flow(self):
        led = biz.ledger_from_config(self.cfg)
        try:
            led.add_product("M1", "奶茶", price=12, unit_cost=4, stock=50)
            led.add_customer("张三", phone="123")
            o = led.add_order("张三", [("M1", 3, None)])
            self.assertAlmostEqual(o["total"], 36.0)
            self.assertAlmostEqual(o["gross_profit"], 24.0)
            p = led.list_products()[0]
            self.assertEqual(p["stock"], 47)
            led.restock("M1", 10, unit_cost=4.5)
            self.assertEqual(led.list_products()[0]["stock"], 57)
            led.record_expense(100, category="房租")
            led.add_transaction("income", 200, category="其他")
            rep = led.report()
            self.assertAlmostEqual(rep["sales_revenue"], 36.0)
            self.assertAlmostEqual(rep["expenses"], 100.0)
            self.assertAlmostEqual(rep["net_profit"], 24.0 - 100.0 + 200.0)
            o2 = led.add_order("张三", [("M1", 1, None)], paid=False)
            self.assertIn("receivables", led.report())
            led.mark_paid(o2["order_id"])
            self.assertEqual(len(led.report()["receivables"]), 0)
            text = led.report_text(led.report(), "¥")
            self.assertIn("经营报表", text)
            self.assertIn("销售额", text)
            self.assertEqual(len(led.list_customers()), 1)
        finally:
            led.close()


# ============================================================ plugin_hub
_FAKE_CATALOG = [
    {"s": "mem-palace", "o": "acme", "n": "Memory Palace", "vr": "1.2.0", "c": "memory", "t": ["记忆", "memory"],
     "d": "长期记忆管理", "r": {"repo": "https://github.com/acme/mem-palace"}, "sg": 100, "fk": 10, "u": "2026-01-01",
     "r.npmPackage": "@acme/mem-palace", "ic": "dsh install mem-palace", "v": True},
    {"s": "bloomtutor", "o": "bloom", "n": "Bloom Tutor", "vr": "0.5.0", "c": "knowledge", "t": ["学习", "tutor"],
     "d": "深度讲解学习技能", "r": {"repo": "https://github.com/bloom/bloomtutor"}, "sg": 50, "fk": 5, "u": "2025-12-01",
     "r.npmPackage": "@bloom/bloomtutor", "ic": "dsh install bloomtutor", "v": True},
    {"s": "ui-skin", "o": "ux", "n": "UI Skin", "vr": "2.0.0", "c": "interface", "t": ["界面"],
     "d": "换肤插件", "r": {"repo": "https://github.com/ux/ui-skin"}, "sg": 20, "fk": 2, "u": "2025-10-01",
     "r.npmPackage": "@ux/ui-skin", "ic": "dsh install ui-skin", "v": False},
]


class PluginHubTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = _tmp_config(self.tmp)
        self._orig_http = hub._http_get
        self._orig_tree = hub._github_tree
        self.calls = []

        def fake_http(url, timeout=90.0):
            self.calls.append(url)
            if url.endswith("plugins.zh.json"):
                return json.dumps(_FAKE_CATALOG, ensure_ascii=False).encode("utf-8")
            if "SKILL.md" in url:
                return "---\nname: bloomtutor\ndescription: test skill\n---\n\n# BloomTutor\n\n按步骤讲解。\n".encode("utf-8")
            raise AssertionError("unexpected url " + url)

        def fake_tree(repo, timeout=25.0):
            return [{"path": "docs/README.md"}, {"path": "skills/learn-deep/SKILL.md", "type": "blob"}]

        hub._http_get = fake_http
        hub._github_tree = fake_tree

    def tearDown(self):
        hub._http_get = self._orig_http
        hub._github_tree = self._orig_tree
        self._tmp.cleanup()

    def test_categories_and_native_coverage(self):
        self.assertEqual(len(hub.CATEGORIES), 11)
        keys = {row["key"] for row in hub.NATIVE_COVERAGE}
        for c in hub.CATEGORIES:
            self.assertIn(c, keys)
            adv = hub.native_advice({"category": c, "tags": [], "name": "x", "description": ""})
            self.assertTrue(adv.get("native"))
            self.assertTrue(adv.get("modules"))

    def test_fetch_search_get_stats(self):
        items = hub.fetch_catalog(self.cfg, refresh=True)
        self.assertEqual(len(items), 3)
        res = hub.search("记忆", config=self.cfg, sort="relevance")
        self.assertEqual(res["total"], 3)
        self.assertEqual(res["results"][0]["slug"], "mem-palace")
        self.assertIsNotNone(hub.get("bloomtutor", config=self.cfg))
        st = hub.stats(self.cfg)
        self.assertEqual(st["total"], 3)
        self.assertEqual(st["by_category"]["interface"], 1)
        # 缓存生效：不再联网
        n = len(self.calls)
        hub.fetch_catalog(self.cfg)
        self.assertEqual(len(self.calls), n)

    def test_offline_fallback_uses_cache(self):
        hub.fetch_catalog(self.cfg, refresh=True)

        def boom(url, timeout=90.0):
            raise OSError("network down")

        hub._http_get = boom
        items = hub.fetch_catalog(self.cfg, refresh=True)
        self.assertEqual(len(items), 3)

    def test_format_helpers(self):
        hub.fetch_catalog(self.cfg, refresh=True)
        item = hub.get("mem-palace", config=self.cfg)
        self.assertIn("Memory Palace", hub.format_item(item))
        self.assertIn("Memory Palace", hub.format_results(hub.search("memory", config=self.cfg)))
        rows = hub.cover(self.cfg)
        self.assertEqual(len(rows), 11)
        self.assertIn("原生", hub.format_cover(rows))
        self.assertIn("3", hub.format_stats(hub.stats(self.cfg)))

    def test_import_skill(self):
        out = hub.import_skill("bloomtutor", config=self.cfg)
        path = Path(out["path"])
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        self.assertIn("按步骤讲解", text)
        self.assertIn("name:", text)
        # 再次导入默认跳过（已存在）
        again = hub.import_skill("bloomtutor", config=self.cfg)
        self.assertTrue(again.get("already"))
        rows = hub.list_local_skills(self.cfg)
        self.assertTrue(any(r["slug"] == "bloomtutor" for r in rows))


# ============================================================ CLI / 助手 / Agent 接线
class WiringTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = _tmp_config(self.tmp)
        self.cfg_path = self.tmp / "config.json"

    def tearDown(self):
        self._tmp.cleanup()

    def _run_cli(self, argv):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli_mod.main(argv + ["--config", str(self.cfg_path)])
        return code, buf.getvalue()

    def test_cli_registered(self):
        p = cli_mod.build_parser()
        for cmd in ("apps", "make", "business", "hub"):
            self.assertIn(cmd, p._subparsers._group_actions[0].choices)

    def test_cli_apps_and_make_and_business(self):
        code, out = self._run_cli(["apps", "doctor"])
        self.assertEqual(code, 0)
        self.assertIn("内置软件目录", out)
        code, out = self._run_cli(["make", "md", "测试", "--out", str(self.tmp / "a.md"), "--offline"])
        self.assertEqual(code, 0)
        self.assertTrue((self.tmp / "a.md").is_file())
        code, out = self._run_cli(["business", "breakeven", "--price", "25", "--cost", "10", "--fixed", "9000", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["breakeven_units"], 600)
        code, out = self._run_cli(["business", "ledger", "add-product", "A1", "奶茶", "--price", "12", "--cost", "4", "--stock", "10"])
        self.assertEqual(code, 0)
        code, out = self._run_cli(["business", "ledger", "sale", "张三", "A1:2", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])
        code, out = self._run_cli(["business", "ledger", "report"])
        self.assertEqual(code, 0)
        self.assertIn("经营报表", out)

    def test_cli_hub_with_cache(self):
        d = self.tmp / "data" / "plugin_hub"
        d.mkdir(parents=True, exist_ok=True)
        (d / "plugins.zh.json").write_text(json.dumps(_FAKE_CATALOG, ensure_ascii=False), encoding="utf-8")
        code, out = self._run_cli(["hub", "stats", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["total"], 3)
        code, out = self._run_cli(["hub", "cover"])
        self.assertEqual(code, 0)

    def test_pet_assistant_commands(self):
        from amika_ng.config import load_config
        from amika_ng.pet_assistant import PetAssistant
        cfg = load_config(str(self.cfg_path))
        comp = _FakeCompanion()
        pa = PetAssistant(cfg, companion=comp, router=_FakeRouter(), memory=_FakeMemory(), auto_speak=False)
        r = pa.handle("/软件")
        self.assertTrue(r["ok"])
        self.assertIn("软件", r["text"])
        r = pa.handle("/生成 docx 一周工作总结")
        self.assertTrue(r["ok"])
        self.assertIn("已生成 DOCX", r["text"])
        r = pa.handle("/生意 奶茶店怎么定价")
        self.assertTrue(r["ok"])
        self.assertTrue(r["text"])
        r = pa.handle("/记账 支出 300 原料 进货")
        self.assertTrue(r["ok"])
        r = pa.handle("/记账 收入 1200 销售")
        self.assertTrue(r["ok"])
        r = pa.handle("/账本")
        self.assertTrue(r["ok"])
        self.assertIn("净利润", r["text"])
        r = pa.handle("/技能覆盖")
        self.assertTrue(r["ok"])
        self.assertIn("11", r["text"])
        r = pa.handle("/打开")
        self.assertFalse(r["ok"])

    def test_agent_registry_has_new_tools(self):
        reg = agent_mod.build_registry(self.cfg, router=_FakeRouter())
        names = {t["name"] if isinstance(t, dict) else getattr(t, "name", "") for t in getattr(reg, "tools", getattr(reg, "_tools", {}))} if not hasattr(reg, "list") else set()
        try:
            names = set(reg.list())
        except Exception:
            pass
        if not names:
            names = set(getattr(reg, "tools", {}).keys()) if isinstance(getattr(reg, "tools", None), dict) else set(getattr(reg, "_tools", {}).keys())
        for tool in ("apps_list", "app_launch", "app_install", "make_document", "business_calc", "ledger", "hub_search", "hub_cover", "hub_import"):
            self.assertIn(tool, names, f"缺少工具 {tool}；实际：{sorted(names)[:20]}")


# ============================================================ 自研 / 无第三方 win32 依赖
class SelfDevelopedTests(unittest.TestCase):
    def test_no_third_party_win32_imports_in_package(self):
        import ast
        forbidden = ("win32", "pywin32", "win32api", "win32con", "win32gui", "win32process", "win32com",
                     "pywintypes", "pythoncom", "comtypes", "pywinauto", "uiautomation", "wmi")
        offenders = []
        for p in (ROOT / "amika_ng").rglob("*.py"):
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0].lower() in forbidden:
                            offenders.append(f"{p.relative_to(ROOT)}:{node.lineno} import {alias.name}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.module.split(".")[0].lower() in forbidden:
                        offenders.append(f"{p.relative_to(ROOT)}:{node.lineno} from {node.module}")
        self.assertEqual(offenders, [], "发现第三方 win32 依赖：" + "; ".join(offenders))

    def test_requirements_no_pywin32(self):
        for name in ("requirements-local.txt",):
            p = ROOT / name
            if p.is_file():
                txt = p.read_text(encoding="utf-8", errors="replace").lower()
                for bad in ("pywin32", "pypiwin32", "win32api", "comtypes", "pywinauto"):
                    self.assertNotIn(bad, txt, f"{name} 不应依赖 {bad}")

    def test_new_modules_import_without_win32(self):
        # 0.15.0 新模块纯标准库实现；在无 win32 包的环境下可导入
        for mod in (la, maker, biz, hub):
            self.assertTrue(mod.__name__.startswith("amika_ng."))
        # 自研实现标识：新模块不得引用第三方 win32 相关模块对象
        for mod in (la, maker, biz, hub):
            src = Path(mod.__file__).read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("import win32", src.lower())


if __name__ == "__main__":
    unittest.main()