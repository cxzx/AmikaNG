"""0.21.0：Amika-Super 自研超模型（去本地大模型依赖 + 自动探测自适应安装）与系统控制中心测试。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from amika_ng import supermode as sp
from amika_ng import syscontrol as sc
from amika_ng import cli

ROOT = Path(__file__).resolve().parents[1]


class SuperTierTests(unittest.TestCase):
    def test_choose_tier_matrix(self):
        self.assertEqual(sp.choose_tier({"ram_total_mb": 512, "numpy": False})["id"], "lite")
        self.assertEqual(sp.choose_tier({"ram_total_mb": 1500, "numpy": True})["id"], "nano")
        self.assertEqual(sp.choose_tier({"ram_total_mb": 4096, "numpy": True})["id"], "micro")
        self.assertEqual(sp.choose_tier({"ram_total_mb": 8192, "numpy": True})["id"], "standard")
        self.assertEqual(sp.choose_tier({"ram_total_mb": 16384, "vram_total_mb": 0, "numpy": True})["id"], "pro")
        self.assertEqual(sp.choose_tier({"ram_total_mb": 32768, "vram_total_mb": 12288, "numpy": True})["id"], "ultra")

    def test_detect_hardware_dict_and_force_numpy(self):
        hw = sp.detect_hardware_profile({"ram_total_mb": 2048, "vram_total_mb": 0, "numpy": True}, force_numpy=False)
        self.assertFalse(hw["numpy"])
        self.assertEqual(sp.choose_tier(hw)["id"], "lite")
        self.assertIn("disks", hw)
        self.assertIn("os", hw)

    def test_tier_params_and_lite(self):
        self.assertEqual(sp.estimate_params("lite"), 0)
        self.assertGreater(sp.estimate_params("ultra"), sp.estimate_params("standard"))
        self.assertIn("Amika-Super", sp.tier_info("standard")["label"])
        with self.assertRaises(ValueError):
            sp.tier_info("no-such-tier")


class SuperInstallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.cfg = self.dir / "config.json"
        self.cfg.write_text(json.dumps({
            "local": {"enabled": True},
            "providers": [
                {"name": "local", "type": "local_llama", "enabled": True},
                {"name": "deepseek", "type": "openai", "enabled": True, "api_key": "x"},
            ],
            "webui": {"enabled": False},
        }, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_respects_low_numpy_downgrade(self):
        plan = sp.plan_install({"local": {"enabled": True}}, hardware={"ram_total_mb": 4096, "numpy": False},
                               tier="pro", cwd=str(self.dir))
        self.assertEqual(plan["tier_id"], "lite")
        self.assertTrue(plan["notes"])
        self.assertEqual(plan["engine"], "lite")

    def test_plan_ultra_downgrades_on_low_ram(self):
        plan = sp.plan_install({"local": {"enabled": True}}, hardware={"ram_total_mb": 4096, "vram_total_mb": 0, "numpy": True},
                               tier="ultra", cwd=str(self.dir))
        self.assertNotEqual(plan["tier_id"], "ultra")
        self.assertTrue(plan["notes"])

    def test_install_patches_config_and_seeds_weights(self):
        res = sp.install(str(self.cfg), hardware={"ram_total_mb": 8192, "vram_total_mb": 0, "numpy": True})
        self.assertTrue(res["ok"])
        self.assertTrue(res["config_updated"])
        self.assertEqual(res["tier_id"], "standard")
        data = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertFalse(data["local"]["enabled"])
        self.assertEqual(data["providers"][0]["type"], "amika_super")
        self.assertTrue(data["providers"][0]["enabled"])
        llama = [p for p in data["providers"] if p.get("type") == "local_llama"]
        self.assertTrue(llama and llama[0]["enabled"] is False)
        # 远程 provider 保留但不强开
        ds = [p for p in data["providers"] if p.get("name") == "deepseek"]
        self.assertTrue(ds and ds[0]["enabled"] is True)
        self.assertTrue(data["supermode"]["enabled"])
        self.assertEqual(data["selfmodel"]["mode"], "own")
        self.assertFalse(data["webui"]["enabled"])
        store = Path(res["store_dir"])
        self.assertTrue((store / sp.PROFILE_FILE).is_file())
        self.assertIn("model.npz", res["seeded"])

    def test_install_creates_missing_config(self):
        p = self.dir / "sub" / "new_config.json"
        res = sp.install(str(p), hardware={"ram_total_mb": 512, "numpy": False})
        self.assertTrue(res["ok"])
        self.assertEqual(res["tier_id"], "lite")
        self.assertTrue(p.is_file())
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["providers"][0]["type"], "amika_super")
        self.assertEqual(data["supermode"]["tier"], "lite")

    def test_status_after_install(self):
        sp.install(str(self.cfg), hardware={"ram_total_mb": 6144, "vram_total_mb": 0, "numpy": True})
        from amika_ng.config import load_config
        st = sp.status(load_config(str(self.cfg)))
        self.assertTrue(st["installed"])
        self.assertFalse(st["local_llama_enabled"])
        self.assertEqual(st["model_id"], sp.MODEL_ID)


class SuperBackendTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_lite_backend_chat_and_math(self):
        cfg = {"_config_path": str(self.dir / "config.json"),
               "supermode": {"enabled": True, "engine": "lite", "store_dir": "data/supermodel"}}
        be = sp.SuperModelBackend("amika-super", dict(cfg["supermode"]), full_config=cfg)
        res = be.chat([{"role": "user", "content": "你好"}])
        self.assertEqual(res.raw["engine"], "lite")
        self.assertIn("艾米卡", res.content)
        res2 = be.chat([{"role": "user", "content": "12+30"}])
        self.assertIn("42", res2.content)
        st = be.status()
        self.assertTrue(st["self_contained"])
        self.assertEqual(st["engine"], "lite")
        be.close()

    def test_lite_no_numpy_monkeypatch(self):
        orig = sp.numpy_available
        sp.numpy_available = lambda: False
        try:
            cfg = {"_config_path": str(self.dir / "config.json"),
                   "supermode": {"enabled": True, "store_dir": "data/supermodel"}}
            be = sp.SuperModelBackend("amika-super", dict(cfg["supermode"]), full_config=cfg)
            self.assertEqual(be.status()["engine"], "lite")
            be.close()
        finally:
            sp.numpy_available = orig

    def test_backend_auto_installs_and_router_uses_only_super(self):
        cfg_path = self.dir / "config.json"
        sp.install(str(cfg_path), hardware={"ram_total_mb": 8192, "vram_total_mb": 0, "numpy": True})
        from amika_ng.config import load_config
        from amika_ng.router import ProviderRouter
        cfg = load_config(str(cfg_path))
        router = ProviderRouter.from_config(cfg)
        self.assertEqual([b.provider_type for b in router.backends], ["amika_super"])
        res = router.chat([{"role": "user", "content": "你好"}])
        self.assertEqual(res.model, sp.MODEL_ID)
        self.assertEqual(res.raw["source"], "amika_super")
        models = router.list_models()
        self.assertTrue(any(m["id"] == sp.MODEL_ID for m in models))
        router.close()

    def test_backend_auto_profile_when_not_installed(self):
        cfg = {"_config_path": str(self.dir / "config.json"),
               "supermode": {"enabled": True, "store_dir": "data/auto_super"}}
        be = sp.SuperModelBackend("amika-super", dict(cfg["supermode"]), full_config=cfg)
        st = be.status()
        self.assertTrue(st["available"])
        self.assertTrue((self.dir / "data" / "auto_super" / sp.PROFILE_FILE).is_file())
        self.assertTrue(be.owns_model("amika-super-1"))
        self.assertTrue(be.owns_model("Amika-Super"))
        self.assertFalse(be.owns_model("gpt-4"))
        be.close()


class SysControlTests(unittest.TestCase):
    def test_info(self):
        res = sc.perform("info", {})
        self.assertTrue(res.get("ok"))
        self.assertIn("os", res)
        self.assertIn("memory", res)

    def test_process_list(self):
        res = sc.perform("list_processes", {"limit": 5})
        self.assertTrue(res.get("ok"))
        self.assertLessEqual(len(res.get("processes") or []), 5)

    def test_kill_requires_confirm_and_dry_run(self):
        res = sc.perform("kill_process", {"pid": 999999, "confirm": False})
        self.assertFalse(res["ok"])
        self.assertIn("confirm", res["error"])
        res2 = sc.perform("kill_process", {"pid": 999999, "confirm": True}, dry_run=True)
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["dry_run"])

    def test_run_command_gating(self):
        res = sc.perform("run_command", {"command": "echo hi", "confirm": True})
        self.assertFalse(res["ok"])
        self.assertIn("allow_shell", res["error"])
        cfg = {"system_control": {"allow_shell": True}}
        res2 = sc.perform("run_command", {"command": "echo hi", "confirm": False}, config=cfg)
        self.assertFalse(res2["ok"])
        res3 = sc.perform("run_command", {"command": "echo hi", "confirm": True}, config=cfg, dry_run=True)
        self.assertTrue(res3["ok"])
        self.assertTrue(res3["dry_run"])

    def test_power_gating_and_dry_run(self):
        res = sc.perform("power", {"op": "shutdown", "confirm": False})
        self.assertFalse(res["ok"])
        self.assertIn("confirm", res["error"])
        res2 = sc.perform("power", {"op": "shutdown", "confirm": True}, dry_run=True)
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["dry_run"])
        res3 = sc.perform("power", {"op": "lock"}, dry_run=True)
        self.assertTrue(res3["ok"])
        res_deny = sc.perform("power", {"op": "shutdown", "confirm": True},
                              config={"system_control": {"allow_power": False}}, dry_run=True)
        self.assertFalse(res_deny["ok"])

    def test_open_launch_dry_run(self):
        self.assertTrue(sc.perform("open", {"target": "https://example.com"}, dry_run=True)["ok"])
        self.assertTrue(sc.perform("launch", {"name": "notepad"}, dry_run=True)["ok"])

    def test_volume_brightness_clipboard_dry_run(self):
        self.assertTrue(sc.perform("volume", {"op": "set", "level": 30}, dry_run=True)["ok"])
        self.assertFalse(sc.perform("volume", {"op": "set"}, dry_run=True)["ok"])
        self.assertTrue(sc.perform("brightness", {"op": "get"}, dry_run=True)["ok"])
        self.assertTrue(sc.perform("clipboard", {"op": "set", "text": "abc"}, dry_run=True)["ok"])

    def test_service_gating(self):
        res = sc.perform("service", {"op": "start", "name": "sshd", "confirm": False}, dry_run=True)
        self.assertFalse(res["ok"])
        res2 = sc.perform("service", {"op": "start", "name": "sshd", "confirm": True}, dry_run=True)
        self.assertTrue(res2["ok"])
        res3 = sc.perform("service", {"op": "list"}, dry_run=True)
        self.assertTrue(res3["ok"])

    def test_disabled_config(self):
        res = sc.perform("info", {}, config={"system_control": {"enabled": False}})
        self.assertFalse(res["ok"])
        self.assertIn("关闭", res["error"])

    def test_cli_sysctrl_dry_run_json(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["sysctrl", "power", "shutdown", "--confirm", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertTrue(out["ok"])
        self.assertTrue(out["dry_run"])

    def test_cli_super_detect_json(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["super", "detect", "--json"])
        self.assertEqual(rc, 0)
        out = json.loads(buf.getvalue())
        self.assertIn("tier", out)
        self.assertIn("hardware", out)


class LatexEngineTests(unittest.TestCase):
    def test_math_svg_nested_formula(self):
        from amika_ng import latex_engine as le
        svg = le.render_math_svg(r"x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a} + \sum_{i=1}^{n} \alpha_i^2")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("</svg>", svg)
        self.assertIn("<line", svg)  # 分式横线
        self.assertIn("<path", svg)  # 根号
        self.assertIn("α", svg)
        self.assertIn("∑", svg)
        dims = le.math_dimensions(r"\frac{1}{2}")
        self.assertGreater(dims["width"], 0)
        self.assertGreater(dims["height"], 0)

    def test_math_matrix_and_cases(self):
        from amika_ng import latex_engine as le
        svg = le.render_math_svg(r"A = \begin{pmatrix} a & b \\ c & d \end{pmatrix}, \quad f = \begin{cases} x & x \ge 0 \\ -x & x < 0 \end{cases}")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("<path", svg)
        self.assertIn("≥", svg)

    def test_latex_document_compile(self):
        from amika_ng import latex_engine as le
        tex = (r"\documentclass{article}\title{排版测试}\author{Amika}\date{2026}" "\n"
               r"\begin{document}\maketitle\section{第一节}文本 \textbf{粗体} 公式 $E=mc^2$。"
               r"\begin{itemize}\item 条目一 \item 条目二\end{itemize}"
               r"\begin{equation}\sum_{k=1}^{n} k = \frac{n(n+1)}{2}\end{equation}\end{document}")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "doc.html"
            res = le.compile_document(tex, out_path=str(out))
            self.assertTrue(res["ok"])
            self.assertEqual(res["format"], "latex")
            self.assertGreaterEqual(res["math_count"], 2)
            html = out.read_text(encoding="utf-8")
            self.assertIn("<title>排版测试</title>", html)
            self.assertIn("<strong>粗体</strong>", html)
            self.assertIn("<ul>", html)
            self.assertIn("<svg", html)
            self.assertIn("<line", html)

    def test_markdown_math_compile(self):
        from amika_ng import latex_engine as le
        md = "# 报告\n\n行内 $a^2+b^2=c^2$ 与\n\n$$\n\\frac{1}{2}\n$$\n\n- **重点**\n- `code`\n\n```python\nprint(1)\n```\n"
        res = le.render_document_html(md)
        self.assertEqual(res["format"], "markdown")
        self.assertEqual(res["math_count"], 2)
        self.assertIn("<h1>报告</h1>", res["html"])
        self.assertIn("<strong>重点</strong>", res["html"])
        self.assertIn("<pre><code class=\"language-python\">", res["html"])

    def test_cli_latex_math_and_compile(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            svg = root / "f.svg"
            rc = cli.main(["latex", "math", r"\int_0^1 x^2 dx = \frac{1}{3}", "--out", str(svg)])
            self.assertEqual(rc, 0)
            self.assertTrue(svg.is_file())
            self.assertIn("<svg", svg.read_text(encoding="utf-8"))
            src = root / "a.tex"
            src.write_text(r"\section{CLI} $\sqrt{2}$ \textbf{ok}", encoding="utf-8")
            html = root / "a.html"
            rc2 = cli.main(["latex", "compile", str(src), "--out", str(html)])
            self.assertEqual(rc2, 0)
            self.assertTrue(html.is_file())
            self.assertIn("<svg", html.read_text(encoding="utf-8"))

    def test_pet_assistant_latex_command(self):
        from amika_ng.pet_assistant import PetAssistant
        with tempfile.TemporaryDirectory() as td:
            obj = object.__new__(PetAssistant)
            obj.config = {"latex": {"out_dir": td, "font_size": 20}}
            obj._say = lambda *a, **k: None
            r1 = obj._latex_command(r"\frac{1}{2}", mode="math")
            self.assertTrue(r1["ok"])
            self.assertTrue(Path(r1["result"]["out_path"]).is_file())
            r2 = obj._latex_command(r"\section{标题} 正文 $x^2$", mode="compile")
            self.assertTrue(r2["ok"])
            self.assertTrue(Path(r2["result"]["out_path"]).is_file())

    def test_agent_registry_latex_tools(self):
        from amika_ng.agent import build_registry
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = {"_config_path": str(root / "config.json"), "agent": {"workspace": str(root / "ws")},
                   "memory": {"db_path": str(root / "m.db")}, "latex": {"out_dir": str(root / "latex")}}
            reg = build_registry(cfg)
            self.assertIn("latex_math", reg.names())
            self.assertIn("latex_compile", reg.names())
            r = reg.get("latex_math").handler({"tex": r"\sqrt{2}", "out": str(root / "x.svg")})
            self.assertTrue(r["ok"])
            self.assertTrue((root / "x.svg").is_file())

    def test_effective_tier_downgrade_for_weak_hardware(self):
        hw_low = {"ram_total_mb": 2048, "vram_total_mb": 0, "numpy": True}
        self.assertEqual(sp.effective_tier("ultra", hw_low)["id"], sp.choose_tier(hw_low)["id"])
        self.assertNotEqual(sp.effective_tier("ultra", hw_low)["id"], "ultra")
        hw_no_np = {"ram_total_mb": 16384, "vram_total_mb": 8192, "numpy": False}
        self.assertEqual(sp.effective_tier("pro", hw_no_np)["id"], "lite")


class Integration021Tests(unittest.TestCase):
    def test_pet_assistant_pc_command(self):
        from amika_ng.pet_assistant import PetAssistant
        obj = object.__new__(PetAssistant)
        obj.config = {"system_control": {"enabled": True}}
        obj._say = lambda *a, **k: None
        res = obj._pc_command("")
        self.assertTrue(res["ok"])
        self.assertIn("电脑系统信息", res["text"])
        res2 = obj._pc_command("关机")
        self.assertFalse(res2["ok"])
        self.assertIn("确认", res2["text"])

    def test_agent_registry_registers_system_control(self):
        from amika_ng.agent import build_registry
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = {"_config_path": str(root / "config.json"),
                   "agent": {"workspace": str(root / "ws")},
                   "memory": {"db_path": str(root / "m.db")}}
            reg = build_registry(cfg)
            self.assertIn("system_control", reg.names())
            res = reg.get("system_control").handler({"action": "power", "params": {"op": "shutdown", "confirm": False}})
            self.assertFalse(res["ok"])

    def test_bootstrap_does_not_require_llama_or_gguf_when_super_enabled(self):
        from types import SimpleNamespace
        from amika_ng import bootstrap as bs
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = {
                "supermode": {"enabled": True, "tier": "standard", "store_dir": "data/supermodel"},
                "local": {"enabled": False, "model_dir": "models"},
                "providers": [{"name": "amika-super", "type": "amika_super", "enabled": True}],
            }
            (root / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
            hw = SimpleNamespace(cpu_threads=4, ram_total_mb=8192, ram_available_mb=4096,
                                 gpus=[], npus=[], best_gpu=lambda: None)
            comps = {c.id: c for c in bs.inspect_environment(root, config=cfg, hw=hw)}
            self.assertIn("supermode", comps)
            self.assertTrue(comps["supermode"].ok)
            self.assertNotIn("llama_cpp", comps)
            self.assertNotIn("gguf", comps)

    def test_version_and_files(self):
        from amika_ng import __version__
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")
        self.assertTrue((ROOT / "amika_ng" / "supermode.py").is_file())
        self.assertTrue((ROOT / "amika_ng" / "syscontrol.py").is_file())
        self.assertTrue((ROOT / "amika_ng" / "latex_engine.py").is_file())
        self.assertTrue((ROOT / "amika_ng" / "vision_engine.py").is_file())
        self.assertTrue((ROOT / "amika_ng" / "business_proactive.py").is_file())
        self.assertTrue((ROOT / "amika_ng" / "multilang.py").is_file())
        skills_dir = ROOT / "amika_ng" / "coding_skills_pack" / "skills" / "business"
        self.assertGreaterEqual(len(list(skills_dir.glob("*/SKILL.md"))), 8)


class MultiLangTests(unittest.TestCase):
    def test_detect_major_languages(self):
        from amika_ng import multilang as ml
        samples = {
            "zh": "你好，今天天气很好，我们去公园散步。",
            "en": "Hello, how are you today? I would like to buy two tickets.",
            "ru": "Привет! Как дела сегодня? Я хочу купить билет.",
            "ja": "こんにちは、今日はいい天気ですね。",
            "ko": "안녕하세요, 오늘 날씨가 좋네요.",
            "ar": "مرحبا، كيف حالك اليوم؟",
            "hi": "नमस्ते, आज आप कैसे हैं?",
            "th": "สวัสดีครับ วันนี้อากาศดีมาก",
            "fr": "Bonjour, comment allez-vous aujourd hui?",
            "de": "Guten Tag, wie geht es Ihnen heute?",
            "es": "Hola, ¿cómo estás hoy?",
            "uk": "Привіт, як справи сьогодні?",
        }
        for expected, text in samples.items():
            self.assertEqual(ml.detect_language(text), expected, f"{expected}: {text}")

    def test_stats_scripts_and_rtl(self):
        from amika_ng import multilang as ml
        st = ml.text_stats("你好世界。Hello world! Привет мир!")
        self.assertIn("Han", st["scripts"])
        self.assertIn("Latin", st["scripts"])
        self.assertIn("Cyrillic", st["scripts"])
        self.assertIn(st["language"], ("zh", "en", "ru"))
        self.assertEqual(ml.text_stats("你好世界。今天天气很好。")["language"], "zh")
        self.assertGreaterEqual(st["sentences"], 1)
        ar = ml.text_stats("مرحبا بك في المتجر")
        self.assertTrue(ar["is_rtl"])
        self.assertEqual(ar["language"], "ar")
        self.assertIn("Arabic", ar["scripts"])

    def test_tokenize_and_normalize(self):
        from amika_ng import multilang as ml
        toks = ml.tokenize("今天天气很好，我们去公园。")
        self.assertTrue(toks)
        offs = ml.tokenize_with_offsets("Hello 世界")
        self.assertTrue(all("start" in o and "end" in o for o in offs))
        self.assertEqual(ml.normalize_text("  Hello   World  "), "Hello World")

    def test_replies_and_greeting_multilingual(self):
        from amika_ng import multilang as ml
        self.assertTrue(ml.is_greeting("Hello", "en"))
        self.assertTrue(ml.is_greeting("Привет", "ru"))
        self.assertIn("Amika", ml.language_reply("Hello", "lite_intro"))
        self.assertIn("Amika", ml.language_reply("Привет", "lite_intro"))
        self.assertIn("14", ml.language_reply("2+3*4", "calc", r=14))
        prompt = ml.language_prompt("Привет, как дела?")
        self.assertIn("ru", prompt.lower()) if isinstance(prompt, str) else None

    def test_lite_supermode_answers_multilingual(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {"supermode": {"enabled": True, "tier": "lite", "engine": "lite",
                                 "store_dir": str(Path(td) / "sm")}, "vision": {}}
            backend = sp.SuperModelBackend("amika-super", cfg["supermode"], full_config=cfg)
            self.assertIn("Hello", backend.answer("Hello, how are you?")["text"])
            self.assertIn("Amika", backend.answer("Привет, как дела?")["text"])
            self.assertIn("Amika", backend.answer("こんにちは")["text"])
            self.assertIn("14", backend.answer("2+3*4")["text"])


class VisionEngineTests(unittest.TestCase):
    def test_four_image_kinds_classified(self):
        from amika_ng import vision_engine as ve
        with tempfile.TemporaryDirectory() as td:
            for kind in ("blank", "text", "drawing", "photo"):
                p = Path(td) / f"{kind}.png"
                p.write_bytes(ve.make_test_image(kind))
                res = ve.analyze_image(str(p))
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["classification"], kind, (kind, res.get("description")))
                self.assertEqual(res["format"], "PNG")
                self.assertGreater(res["confidence"], 0)
                self.assertIn("text_scripts", res)
                self.assertIn("ocr_available", res)
                self.assertTrue(ve.format_analysis(res))

    def test_missing_and_invalid_image_graceful(self):
        from amika_ng import vision_engine as ve
        res = ve.analyze_image("C:/not/exist/__none__.png")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("error"))
        self.assertIn("失败", ve.format_analysis(res))

    def test_bmp_and_gif_decoders(self):
        from amika_ng import vision_engine as ve
        from amika_ng.vision import ImageFrame
        with tempfile.TemporaryDirectory() as td:
            rgb = bytearray(24 * 16 * 3)
            for y in range(16):
                for x in range(24):
                    v = 255 if (x // 4 + y // 4) % 2 == 0 else 40
                    i = (y * 24 + x) * 3
                    rgb[i] = rgb[i + 1] = rgb[i + 2] = v
            frame = ImageFrame(24, 16, bytes(rgb))
            bmp = Path(td) / "a.bmp"
            frame.save_bmp(str(bmp))
            res = ve.analyze_image(str(bmp))
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["format"], "BMP")
            self.assertEqual((res["width"], res["height"]), (24, 16))

    def test_supermode_multimodal_chat(self):
        from amika_ng import vision_engine as ve
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "text.png"
            p.write_bytes(ve.make_test_image("text"))
            cfg = {"supermode": {"enabled": True, "tier": "lite", "engine": "lite",
                                 "store_dir": str(Path(td) / "sm")}, "vision": {}}
            backend = sp.SuperModelBackend("amika-super", cfg["supermode"], full_config=cfg)
            out = backend.chat([{"role": "user", "content": [
                {"type": "text", "text": "请识别这张图片"},
                {"type": "image_url", "image_url": {"url": str(p)}},
            ]}])
            self.assertTrue(out.raw.get("multimodal"))
            self.assertIn("图文识别", out.content)
            self.assertIn("文字", out.content)
            # OpenAI 旧式 image_url 字符串 + data URL 也应识别
            import base64
            b64 = base64.b64encode(p.read_bytes()).decode()
            out2 = backend.chat([{"role": "user", "content": [
                {"type": "text", "text": "看看"},
                {"type": "image_url", "image_url": f"data:image/png;base64,{b64}"},
            ]}])
            self.assertTrue(out2.raw.get("multimodal"))

    def test_vision_module_describe_uses_engine(self):
        from amika_ng import vision_engine as ve
        from amika_ng.vision import VisionModule
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "blank.png"
            p.write_bytes(ve.make_test_image("blank"))
            vm = VisionModule({"vision": {}})
            res = vm.describe(image_path=str(p))
            self.assertTrue(res["ok"])
            self.assertEqual(res["source"], "vision_engine")


class BusinessProactiveTests(unittest.TestCase):
    def _config(self, td: Path, **proactive):
        pcfg = {"enabled": True, "auto_restock": False, "low_stock_threshold": 5.0,
                "stale_customer_days": 21, "restock_cover_days": 14, "plan_dir": str(td / "proactive")}
        pcfg.update(proactive)
        return {"_config_path": str(td / "config.json"),
                "business": {"enabled": True, "ledger_path": str(td / "ledger.sqlite3"),
                             "currency": "¥", "proactive": pcfg}}

    def _seed(self, cfg):
        from amika_ng import business as biz
        led = biz.ledger_from_config(cfg)
        led.add_product("A1", "奶茶", price=18, unit_cost=6, stock=2)
        led.add_product("B2", "咖啡", price=20, unit_cost=18, stock=30)
        led.add_customer("王先生", phone="123", note="老客户")
        led.add_order("王先生", [("奶茶", 10)], order_date="2026-11-01", paid=False)
        led.record_expense(500, "原料", "进货")
        led.close()

    def test_scan_finds_opportunities_and_drafts(self):
        from amika_ng import business_proactive as bp
        with tempfile.TemporaryDirectory() as td:
            cfg = self._config(Path(td))
            self._seed(cfg)
            plan = bp.scan(cfg)
            self.assertTrue(plan["ok"])
            kinds = {o["kind"] for o in plan["opportunities"]}
            for k in ("inventory", "receivable", "pricing", "marketing", "customer"):
                self.assertIn(k, kinds)
            draft_kinds = {d["kind"] for d in plan["drafts"]}
            self.assertIn("receivable_reminder", draft_kinds)
            text = bp.format_plan(plan)
            self.assertIn("奶茶", text)
            self.assertIn("王先生", text)

    def test_cold_start_plan(self):
        from amika_ng import business_proactive as bp
        with tempfile.TemporaryDirectory() as td:
            cfg = self._config(Path(td))
            plan = bp.scan(cfg)
            self.assertTrue(plan["ok"])
            self.assertTrue(plan["opportunities"])
            self.assertIn(plan["opportunities"][0]["kind"], ("cold_start", "startup"))

    def test_daily_plan_writes_files_and_journal(self):
        from amika_ng import business_proactive as bp
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = self._config(root)
            self._seed(cfg)
            plan = bp.build_daily_plan(cfg, write=True)
            self.assertTrue(Path(plan["plan_path"]).is_file())
            self.assertTrue(plan.get("draft_files"))
            self.assertTrue(all(Path(p).is_file() for p in plan["draft_files"]))
            self.assertTrue((root / "proactive" / "journal.jsonl").is_file())
            self.assertIn(plan["plan_path"], bp.format_plan(plan))

    def test_autopilot_safety_gates(self):
        from amika_ng import business_proactive as bp, business as biz
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = self._config(root, auto_restock=True)
            self._seed(cfg)
            # 未确认：绝不补货
            p1 = bp.autopilot(cfg, execute=True, confirm=False, write=False)
            self.assertEqual(p1["executed"], [])
            self.assertTrue(any(not a["ok"] for a in p1["actions"] if a["action"] == "restock"))
            # 已确认且 auto_restock=true：补齐库存并记一笔进货支出
            p2 = bp.autopilot(cfg, execute=True, confirm=True, write=False)
            self.assertTrue(p2["executed"])
            led = biz.ledger_from_config(cfg)
            try:
                prod = led.get_product("A1")
                self.assertGreater(float(prod["stock"]), 2)
                expenses = led.list_transactions() if hasattr(led, "list_transactions") else []
                self.assertIsInstance(expenses, list)
            finally:
                led.close()

    def test_autopilot_blocked_when_auto_restock_false(self):
        from amika_ng import business_proactive as bp
        with tempfile.TemporaryDirectory() as td:
            cfg = self._config(Path(td), auto_restock=False)
            self._seed(cfg)
            p = bp.autopilot(cfg, execute=True, confirm=True, write=False)
            self.assertEqual(p["executed"], [])
            self.assertTrue(any("auto_restock" in str(a.get("error", "")) for a in p["actions"]))


class Integration021ExtraTests(unittest.TestCase):
    def test_agent_registry_registers_new_tools(self):
        from amika_ng.agent import build_registry
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = {"_config_path": str(root / "config.json"), "agent": {"workspace": str(root / "ws")},
                   "memory": {"db_path": str(root / "m.db")}}
            reg = build_registry(cfg)
            names = reg.names()
            for name in ("latex_math", "latex_compile", "system_control", "image_analyze", "business_proactive"):
                self.assertIn(name, names)

    def test_latex_multilingual_document(self):
        from amika_ng import latex_engine as le
        res = le.render_document_html("# 标题\n\n中文段落。\n\nПривет мир.\n\nمرحبا بالعالم\n\n$$\\frac{a}{b}$$",
                                      title="multi")
        self.assertIn("html", res)
        self.assertIn("scripts", res)
        for s in ("Han", "Cyrillic", "Arabic"):
            self.assertIn(s, res["scripts"])
        self.assertIn('dir="auto"', res["html"])
        self.assertIn("unicode-bidi", res["html"])

    def test_commercial_skill_pack_loaded(self):
        from amika_ng.coding_skills import CodingSkillsLibrary, CATEGORY_LABELS
        self.assertEqual(CATEGORY_LABELS.get("business"), "商业经营")
        reg = CodingSkillsLibrary()
        names = set(reg.names())
        for n in ("proactive-business-ops", "business-pricing-margin", "sales-prospecting",
                  "customer-followup-retention", "inventory-cashflow-control",
                  "business-plan-fundraising", "contract-negotiation", "marketing-growth"):
            self.assertIn(n, names)

    def test_cli_lang_command(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sample.txt"
            p.write_text("Привет, как дела? Hello!", encoding="utf-8")
            args = type("A", (), {"text": [], "inp": str(p), "json": True, "config": None})()
            rc = cli.cmd_lang(args)
            self.assertEqual(rc, 0)

    def test_cli_help_lists_new_commands(self):
        text = cli.build_parser().format_help()
        for cmd in ("latex", "lang", "vision", "business"):
            self.assertIn(cmd, text)


if __name__ == "__main__":
    unittest.main()