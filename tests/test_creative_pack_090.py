import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import copy
import io
import json
import shutil
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stdout
from unittest import mock

from amika_ng import cad_viewer as cv
from amika_ng import cli
from amika_ng import coding_skills as cs
from amika_ng import design_studio as ds
from amika_ng import image_gen as ig
from amika_ng import inkos_story as st
from amika_ng import settings_ui
from amika_ng import voice_studio as vs
from amika_ng.config import DEFAULT_CONFIG, load_config


def make_cfg(tmp: Path, **overrides) -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["_config_path"] = str(tmp / "config.json")
    cfg["image_gen"]["provider"] = "mock"
    cfg["voice_studio"]["base_url"] = "http://127.0.0.1:1"
    cfg["voice_studio"]["timeout_s"] = 1
    cfg["cad_viewer"]["base_url"] = "http://127.0.0.1:1"
    cfg["cad_viewer"]["timeout_s"] = 1
    cfg["cad_viewer"]["repo_path"] = ""
    for sec, vals in overrides.items():
        cfg.setdefault(sec, {}).update(vals)
    return cfg


def sample_dxf(entities: str = "", layer: str = "WALL") -> str:
    lines: list[str] = []

    def p(*a):
        for x in a:
            lines.append(str(x))
    p(0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1015", 9, "$INSUNITS", 70, 4, 0, "ENDSEC")
    p(0, "SECTION", 2, "TABLES", 0, "TABLE", 2, "LAYER", 70, 2)
    p(0, "LAYER", 2, "0", 70, 0, 62, 7, 6, "CONTINUOUS")
    p(0, "LAYER", 2, layer, 70, 0, 62, 1, 6, "CONTINUOUS")
    p(0, "ENDTAB", 0, "ENDSEC")
    p(0, "SECTION", 2, "BLOCKS", 0, "BLOCK", 8, "0", 2, "DOOR", 70, 0, 10, 0, 20, 0, 30, 0, 3, "DOOR", 1, "",
      0, "LINE", 8, "0", 10, 0, 20, 0, 11, 900, 21, 0, 0, "ENDBLK", 0, "ENDSEC")
    p(0, "SECTION", 2, "ENTITIES")
    lines.append(entities)
    p(0, "ENDSEC", 0, "EOF")
    return "\n".join(lines)


SAMPLE_ENTITIES = "\n".join([
    "0", "LINE", "8", "WALL", "10", "0", "20", "0", "30", "0", "11", "3000", "21", "4000", "31", "0",
    "0", "CIRCLE", "8", "WALL", "10", "100", "20", "100", "30", "0", "40", "50",
    "0", "ARC", "8", "WALL", "10", "200", "20", "200", "30", "0", "40", "80", "50", "0", "51", "90",
    "0", "TEXT", "8", "0", "10", "10", "20", "20", "30", "0", "40", "2.5", "1", "WALL A",
    "0", "MTEXT", "8", "0", "10", "50", "20", "60", "30", "0", "40", "3", "1", "\\fSimSun;ROOM 101",
    "0", "INSERT", "8", "0", "2", "DOOR", "10", "100", "20", "200", "30", "0",
    "0", "INSERT", "8", "0", "2", "DOOR", "10", "500", "20", "200", "30", "0",
    "0", "LWPOLYLINE", "8", "WALL", "90", "4", "70", "1", "10", "0", "20", "0", "10", "1000", "20", "0",
    "10", "1000", "20", "1000", "10", "0", "20", "1000",
])


class CreativeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = make_cfg(self.tmp)

    def tearDown(self):
        self._tmp.cleanup()


class TestImageGen(CreativeCase):
    def test_mock_generate_batch_and_edit(self):
        res = ig.generate_images("一只在月光下的龙", count=2, size="256x256", config=self.cfg)
        self.assertEqual(res["provider"], "mock")
        self.assertEqual(len(res["images"]), 2)
        for row in res["images"]:
            path = Path(row["path"])
            self.assertTrue(path.is_file())
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertTrue(str(path).startswith(str(self.tmp)))
        batch = ig.generate_batch(["雪山", "海边"], config=self.cfg, size="128x128")
        self.assertEqual(batch["succeeded"], 2)
        self.assertEqual(len(batch["items"]), 2)
        edited = ig.edit_image("改成夜景", res["images"][0]["path"], config=self.cfg, size="128x128")
        self.assertEqual(len(edited["images"]), 1)
        self.assertTrue(Path(edited["images"][0]["path"]).is_file())
        stt = ig.status(self.cfg)
        self.assertTrue(stt["enabled"])
        self.assertEqual(stt["provider"], "mock")
        self.assertEqual(len(stt["providers_ready"]), len(stt["providers_ready"]))


class TestDesignStudio(CreativeCase):
    def test_scaffold_lint_guide_and_status(self):
        created = ds.scaffold_project("龙女官网", kind="web", width=1200, height=800, title="龙女", config=self.cfg)
        project = Path(created["project_dir"])
        self.assertTrue(project.is_dir())
        self.assertTrue((project / "index.html").is_file())
        self.assertTrue((project / "app.css").is_file())
        self.assertTrue((project / "project.json").is_file())
        lint = ds.lint_project("龙女官网", config=self.cfg)
        self.assertTrue(lint.get("ok"))
        bad = ds.lint_html("<!DOCTYPE html><html><body><img src=x><div></body></html>", kind="web")
        self.assertFalse(bad.get("ok"))
        self.assertTrue(bad.get("errors"))
        self.assertTrue(ds.lint_html("<!DOCTYPE html><html lang='zh'><head><title>t</title>"
                                     "<meta name='viewport' content='width=device-width'></head>"
                                     "<body><h1>龙女</h1></body></html>", kind="web").get("ok"))
        guide = ds.design_guide("web")
        self.assertTrue(guide)
        self.assertIn("--", ds.tokens_css())
        self.assertGreater(len(ds.list_frames()), 0)
        names = [p.get("name") for p in ds.list_projects(config=self.cfg)]
        self.assertIn("龙女官网", names)
        self.assertTrue(ds.status(self.cfg)["enabled"])


class TestVoiceStudio(CreativeCase):
    def test_profiles_roundtrip(self):
        self.assertEqual(vs.list_profiles(self.cfg), [])
        vs.add_profile("旁白", "voice-001", model="tts-1-hd", description="沉稳", config=self.cfg)
        rows = vs.list_profiles(self.cfg)
        self.assertEqual(rows[0]["name"], "旁白")
        self.assertEqual(vs.resolve_profile("旁白", self.cfg)["voice_id"], "voice-001")
        self.assertTrue(vs.remove_profile("旁白", self.cfg))
        self.assertIsNone(vs.resolve_profile("旁白", self.cfg))

    def test_local_fallback_synthesize_and_transcribe(self):
        def fake_local(text, lang, out_path, config, **kw):
            out = Path(out_path) if out_path else self.tmp / "local.wav"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"RIFF" + b"\x00" * 40)
            return {"ok": True, "backend": "local-native-tts", "audio": str(out), "text": text, "voice": "local"}
        with mock.patch.object(vs, "_local_synthesize", side_effect=fake_local):
            info = vs.synthesize("你好", backend="auto", config=self.cfg)
        self.assertEqual(info["backend"], "local-native-tts")
        self.assertTrue(Path(info["audio"]).is_file())
        self.assertIn("fallback_reason", info)

        def fake_asr(audio_path, *, language=None, config=None):
            return {"ok": True, "backend": "local-whisper-cpp", "text": "转写结果", "language": language or "auto"}
        with mock.patch.object(vs, "_local_transcribe", side_effect=fake_asr):
            tr = vs.transcribe(Path(info["audio"]), backend="auto", config=self.cfg)
        self.assertEqual(tr["text"], "转写结果")
        self.assertIn("fallback_reason", tr)

    def test_status_offline_is_safe(self):
        stt = vs.status(self.cfg)
        self.assertTrue(stt["enabled"])
        self.assertFalse(stt["backend"]["reachable"])
        self.assertIn("local", stt)


class TestInkosStory(CreativeCase):
    def test_full_story_workflow_with_mock_llm(self):
        calls = []
        outline_reply = "## 第1章 初遇\n龙女在雪夜醒来。\n\n## 第2章 风起\n龙女踏上旅途。\n"

        def fake_llm(config, messages, *, max_tokens=None, temperature=0.8):
            calls.append(messages[-1]["content"])
            joined = "\n".join(str(m.get("content") or "") for m in messages)
            if "你是一位严格的编辑" in joined or "审稿" in joined or "总分：" in joined:
                return "## 审稿意见\n- 总分：86/100\n- 结论：小修\n### 修改建议\n- 加强冲突\n"
            if len(calls) == 1:
                return outline_reply
            return "# 第1章 初遇\n\n雪夜里，银发的龙女睁开眼睛。\n\n" + "她走向山门。" * 30

        with mock.patch.object(st, "_call_llm", side_effect=fake_llm):
            created = st.create_project("龙女传奇", genre="仙侠", premise="银发龙女", target_chapters=2,
                                        config=self.cfg)
            self.assertTrue(Path(created["project_dir"]).is_dir())
            outline = st.plan_outline("龙女传奇", config=self.cfg)
            self.assertEqual(outline["chapters_detected"], 2)
            st.set_style_rules("龙女传奇", "克制、画面感", config=self.cfg)
            c1 = st.write_chapter("龙女传奇", config=self.cfg)
            self.assertEqual(c1["number"], 1)
            c2 = st.write_chapter("龙女传奇", config=self.cfg)
            self.assertEqual(c2["number"], 2)
            rev = st.review_chapter("龙女传奇", 1, config=self.cfg)
            self.assertEqual(rev["score"], 86)
            self.assertTrue(Path(rev["path"]).is_file())
            rew = st.rewrite_chapter("龙女传奇", 1, instructions="更紧凑", config=self.cfg)
            self.assertTrue(rew.get("ok"))
            self.assertTrue(any((Path(created["project_dir"]) / "chapters" / ".backup").glob("*.md")))
            latest = st.latest_review("龙女传奇", 1, config=self.cfg)
            self.assertIsNotNone(latest)
            exp_txt = st.export_story("龙女传奇", fmt="txt", config=self.cfg)
            exp_md = st.export_story("龙女传奇", fmt="md", include_outline=True, config=self.cfg)
            self.assertTrue(Path(exp_txt["path"]).is_file())
            self.assertIn("# 第1章", Path(exp_md["path"]).read_text(encoding="utf-8"))
            names = [p["name"] for p in st.list_projects(config=self.cfg)]
            self.assertIn("龙女传奇", names)
            status = st.status(self.cfg)
            self.assertGreaterEqual(status["project_count"], 1)
            ss = st.story_status("龙女传奇", config=self.cfg)
            self.assertTrue(ss.get("ok"))


class TestCadViewer(CreativeCase):
    def _files(self):
        a = self.tmp / "a.dxf"
        a.write_text(sample_dxf(SAMPLE_ENTITIES), encoding="utf-8")
        b = self.tmp / "b.dxf"
        b.write_text(sample_dxf(SAMPLE_ENTITIES.replace("11\n3000\n21\n4000", "11\n3100\n21\n4000")),
                      encoding="utf-8")
        return a, b

    def test_native_summary_layers_blocks_text_and_readout(self):
        a, _ = self._files()
        s = cv.summary(a, self.cfg)
        self.assertEqual(s["entities"]["total"], 8)
        self.assertEqual(s["entities"]["byType"]["INSERT"], 2)
        self.assertEqual(s["layers"]["total"], 2)
        self.assertEqual(s["blocks"]["total"], 1)
        self.assertEqual(s["text"]["total"], 2)
        self.assertEqual(s["version"], "AC1015")
        self.assertEqual(s["insunits"], 4)
        layers = cv.layers(a, include_all=True, config=self.cfg)
        self.assertEqual(layers["count"], 2)
        wall = [x for x in layers["layers"] if x["name"] == "WALL"][0]
        self.assertEqual(wall["entityCount"], 4)
        blocks = cv.blocks(a, config=self.cfg)["blocks"]
        self.assertEqual(blocks[0]["name"], "DOOR")
        self.assertEqual(blocks[0]["refCount"], 2)
        tx = cv.text_info(a, find="room", config=self.cfg)
        self.assertEqual(tx["matched"], 1)
        ro = cv.readout(a, limit=3, config=self.cfg)
        self.assertEqual(ro["entities"]["total"], 8)
        self.assertEqual(len(ro["entities"]["items"]), 3)
        self.assertTrue(ro["truncated"])
        stats = cv.get_stats(a, self.cfg)
        self.assertTrue(stats["ok"])

    def test_measure(self):
        self.assertEqual(cv.measure("distance", "0,0;3000,4000")["distance"], 5000.0)
        self.assertEqual(cv.measure("length", [[0, 0], [3, 4], [6, 8]])["total_length"], 10.0)
        area = cv.measure("area", [[0, 0], [1000, 0], [1000, 1000], [0, 1000]])
        self.assertEqual(area["area"], 1000000.0)
        self.assertEqual(area["perimeter"], 4000.0)
        angle = cv.measure("angle", "0,0;1,0;0,1")
        self.assertAlmostEqual(angle["angle_deg"], 45.0, places=3)
        radius = cv.measure("radius", [[100, 200], [300, 200], [200, 400]])
        self.assertAlmostEqual(radius["radius"], 125.0, places=3)
        self.assertEqual(radius["diameter"], 250.0)
        with self.assertRaises(cv.CADViewerError):
            cv.measure("distance", "0,0")

    def test_compare_export_and_open(self):
        a, b = self._files()
        cmp = cv.compare(a, b, self.cfg)
        self.assertEqual(cmp["summary"]["modified"], 1)
        self.assertEqual(cmp["summary"]["unchanged"], 7)
        change = cmp["changes"][0]
        self.assertEqual(change["type"], "LINE")
        self.assertEqual(change["layer"], "WALL")
        out_json = self.tmp / "out.json"
        out_svg = self.tmp / "out.svg"
        out_dxf = self.tmp / "out.dxf"
        rj = cv.export_drawing(a, "json", out=out_json, config=self.cfg)
        rs = cv.export_drawing(a, "svg", out=out_svg, config=self.cfg)
        rd = cv.export_drawing(a, "dxf", out=out_dxf, config=self.cfg)
        self.assertTrue(out_json.is_file() and rj["bytes"] > 0)
        svg = out_svg.read_text(encoding="utf-8")
        self.assertIn("<svg", svg)
        self.assertIn("<line", svg)
        self.assertIn("<text", svg)
        self.assertEqual(rd["bytes"], a.stat().st_size)
        with self.assertRaises(cv.CADViewerError):
            cv.export_drawing(a, "png", out=self.tmp / "x.png", config=self.cfg)
        opened = cv.open_drawing(a, self.cfg)
        self.assertEqual(opened["mode"], "static-preview")
        self.assertTrue(Path(opened["preview"]).is_file())

    def test_status_and_doctor_offline(self):
        stt = cv.status(self.cfg)
        self.assertTrue(stt["enabled"])
        self.assertTrue(stt["skill_exists"])
        self.assertTrue(stt["capabilities"]["native_dxf"])
        self.assertFalse(stt["capabilities"]["dwg"])
        self.assertIn("upstream_repo", stt["degraded"])
        doc = cv.doctor(self.cfg)
        self.assertTrue(doc["ok"])
        self.assertIn("service_reachable", doc["degraded"])

    def test_dwg_without_node_or_service_raises(self):
        p = self.tmp / "x.dwg"
        p.write_bytes(b"AC1027")
        cfg = make_cfg(self.tmp, cad_viewer={"repo_path": ""})
        with mock.patch.object(cv, "_node_available", return_value=False):
            with self.assertRaises(cv.CADViewerError):
                cv.summary(p, cfg)


class TestCodingSkillsPack(CreativeCase):
    def test_bundled_skills_include_creative_categories(self):
        lib = cs.library_from_config({"coding_skills": {"enabled": True}})
        names = lib.names()
        self.assertGreaterEqual(len(names), 50)
        for expected in ("ui-design", "voicestudio", "install-dsh-image-gen", "inkos", "inkos-long-writing",
                         "find-skills", "NewbimAI-CADViewer-Skill"):
            self.assertIn(expected, names)
        for cat in ("design", "story", "voice", "image", "discovery", "cad"):
            self.assertIn(cat, lib.categories())
        self.assertTrue(lib.looks_like_coding("帮我看一下这张 DWG 图纸的图层"))
        self.assertTrue(lib.looks_like_coding("用 voicestudio 克隆一个旁白"))
        self.assertEqual(lib.search("CAD 图纸 dwg 图层", top_k=1)[0]["name"], "NewbimAI-CADViewer-Skill")

    def test_registry_search_parses_skills_sh_payload(self):
        payload = json.dumps({"searchType": "fuzzy", "skills": [
            {"id": "a/b/cad", "source": "a/b", "skillId": "cad", "name": "cad", "installs": 12},
            {"id": "a/b/pdf", "source": "a/b", "skillId": "pdf", "name": "pdf", "installs": 5},
        ]}).encode("utf-8")

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return payload

        with mock.patch("urllib.request.urlopen", return_value=Resp()) as m:
            res = cs.registry_search("cad", limit=1)
        self.assertEqual(res["count"], 1)
        self.assertEqual(res["results"][0]["skill_id"], "cad")
        self.assertIn("skills.sh/api/search", m.call_args[0][0].full_url)

    def test_install_skill_downloads_from_mock_github(self):
        tree = {"tree": [
            {"path": "skills/demo-skill/SKILL.md", "type": "blob"},
            {"path": "skills/demo-skill/refs/notes.md", "type": "blob"},
        ]}
        raw = {
            "https://api.github.com/repos/acme/skills/git/trees/HEAD?recursive=1": json.dumps(tree).encode("utf-8"),
            "https://raw.githubusercontent.com/acme/skills/HEAD/skills/demo-skill/SKILL.md":
                b"---\nname: demo-skill\ndescription: Demo skill for tests\n---\n\n# Demo\n",
            "https://raw.githubusercontent.com/acme/skills/HEAD/skills/demo-skill/refs/notes.md": b"notes",
        }

        def fake_get(url, *, timeout=20.0, max_bytes=2_000_000):
            if url not in raw:
                raise cs.CodingSkillsError("404 " + url)
            return raw[url]

        dest = self.tmp / "custom_skills"
        with mock.patch.object(cs, "_http_get", side_effect=fake_get):
            res = cs.install_skill("acme/skills", "demo-skill", dest=dest, config=self.cfg)
        self.assertTrue(res["installed"])
        self.assertTrue((dest / "demo-skill" / "SKILL.md").is_file())
        self.assertTrue((dest / "demo-skill" / "refs" / "notes.md").is_file())
        with mock.patch.object(cs, "_http_get", side_effect=fake_get):
            again = cs.install_skill("acme/skills", "demo-skill", dest=dest, config=self.cfg)
        self.assertFalse(again["installed"])


class TestGatewayCreative(CreativeCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp2 = tempfile.TemporaryDirectory()
        cls.tmp2 = Path(cls._tmp2.name)
        cls.gw_cfg = make_cfg(cls.tmp2)
        from amika_ng.gateway import create_server
        cls.server = create_server(object(), "127.0.0.1", 0, cls.gw_cfg)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.a = cls.tmp2 / "a.dxf"
        cls.a.write_text(sample_dxf(SAMPLE_ENTITIES), encoding="utf-8")
        cls.b = cls.tmp2 / "b.dxf"
        cls.b.write_text(sample_dxf(SAMPLE_ENTITIES.replace("11\n3000\n21\n4000", "11\n3100\n21\n4000")),
                          encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmp2.cleanup()

    def url(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def post(self, path, body):
        req = urllib.request.Request(self.url(path), data=json.dumps(body).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get(self, path):
        with urllib.request.urlopen(self.url(path), timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_root_and_creative_status(self):
        root = self.get("/")
        self.assertIn("POST /v1/cad/summary", root.get("endpoints", []))
        stt = self.get("/v1/creative/status")
        self.assertTrue(stt["ok"])
        for mod in ("voice_studio", "image_gen", "design_studio", "story", "cad_viewer"):
            self.assertIn(mod, stt["modules"])

    def test_cad_routes(self):
        self.assertTrue(self.get("/v1/cad/status")["enabled"])
        s = self.post("/v1/cad/summary", {"path": str(self.a), "action": "summary"})
        self.assertEqual(s["entities"]["total"], 8)
        l = self.post("/v1/cad/summary", {"path": str(self.a), "action": "layers"})
        self.assertEqual(l["count"], 2)
        m = self.post("/v1/cad/measure", {"kind": "distance", "points": "0,0;3,4"})
        self.assertEqual(m["distance"], 5.0)
        cmp = self.post("/v1/cad/compare", {"base": str(self.a), "target": str(self.b)})
        self.assertEqual(cmp["summary"]["modified"], 1)
        out = self.tmp2 / "gw_out.svg"
        ex = self.post("/v1/cad/export", {"path": str(self.a), "format": "svg", "out": str(out)})
        self.assertTrue(out.is_file() and ex["bytes"] > 0)
        op = self.post("/v1/cad/open", {"path": str(self.a)})
        self.assertEqual(op["mode"], "static-preview")

    def test_image_and_design_routes(self):
        img = self.post("/v1/images/generations", {"prompt": "龙女", "n": 1, "size": "128x128"})
        self.assertEqual(len(img["data"]), 1)
        self.assertTrue(img["data"][0].get("b64_json"))
        edited = self.post("/v1/images/edits", {"prompt": "夜景", "image": img["data"][0]["b64_json"],
                                                "size": "128x128"})
        self.assertEqual(len(edited["data"]), 1)
        sc = self.post("/v1/design/scaffold", {"name": "网关设计", "kind": "poster", "width": 800, "height": 1200})
        self.assertTrue(Path(sc["project_dir"]).is_dir())
        lint = self.post("/v1/design/lint", {"html": "<!DOCTYPE html><html><body><h1>hi</h1></body></html>"})
        self.assertIn("ok", lint)

    def test_audio_routes_validation(self):
        v = self.get("/v1/audio/voices")
        self.assertIn("data", v)
        req = urllib.request.Request(self.url("/v1/audio/speech"), data=json.dumps({}).encode("utf-8"),
                                     method="POST", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=15)
        self.assertEqual(ctx.exception.code, 400)


class TestAgentCliSettings(CreativeCase):
    def test_agent_registry_has_creative_tools(self):
        from amika_ng import agent
        reg = agent.build_registry(self.cfg)
        for name in ("skill_registry_search", "skill_install", "creative_status", "image_generate",
                     "image_generate_batch", "image_edit", "voice_speak", "voice_transcribe", "design_guide",
                     "design_scaffold", "design_lint", "story_list", "story_create", "story_outline",
                     "story_write", "story_review", "story_rewrite", "story_export",
                     "cad_status", "cad_read", "cad_measure", "cad_compare", "cad_export"):
            self.assertIsNotNone(reg.get(name), name)
        self.assertEqual(reg.get("cad_measure").handler({"kind": "distance", "points": "0,0;3,4"})["distance"], 5.0)
        img = reg.get("image_generate").handler({"prompt": "龙", "size": "128x128"})
        self.assertTrue(img.get("ok", True) and img.get("images"))

    def test_cli_cad_commands(self):
        a = self.tmp / "a.dxf"
        a.write_text(sample_dxf(SAMPLE_ENTITIES), encoding="utf-8")
        cfgfile = self.tmp / "config.json"
        cfgfile.write_text(json.dumps({k: v for k, v in self.cfg.items() if not k.startswith("_")},
                                      ensure_ascii=False), encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["cad", "measure", "distance", "0,0;3,4", "--json", "--config", str(cfgfile)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["distance"], 5.0)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["cad", "summary", str(a), "--json", "--config", str(cfgfile)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["entities"]["total"], 8)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["cad", "status", "--config", str(cfgfile)])
        self.assertEqual(rc, 0)
        self.assertIn("CAD", buf.getvalue())

    def test_settings_form_roundtrip_and_locales(self):
        form = settings_ui.form_from_config(self.cfg)
        for key in ("image_gen_enabled", "image_gen_provider", "voice_studio_base_url",
                    "design_studio_default_kind", "story_workspace", "cad_enabled", "cad_base_url",
                    "cad_repo_path", "cad_output_dir"):
            self.assertIn(key, form)
        form.update({"image_gen_provider": "comfyui", "voice_studio_default_voice": "nova",
                     "design_studio_default_kind": "poster", "story_workspace": "data/novel",
                     "story_target_chars": "99999", "cad_enabled": False,
                     "cad_base_url": "http://127.0.0.1:4010", "cad_repo_path": "C:/CADViewer",
                     "cad_output_dir": "data/cadout"})
        out = settings_ui.apply_form(self.cfg, form)
        self.assertEqual(out["image_gen"]["provider"], "comfyui")
        self.assertEqual(out["voice_studio"]["default_voice"], "nova")
        self.assertEqual(out["design_studio"]["default_kind"], "poster")
        self.assertEqual(out["story"]["workspace"], "data/novel")
        self.assertEqual(out["story"]["target_chars"], 10000)
        self.assertFalse(out["cad_viewer"]["enabled"])
        self.assertEqual(out["cad_viewer"]["base_url"], "http://127.0.0.1:4010")
        self.assertEqual(out["cad_viewer"]["repo_path"], "C:/CADViewer")
        # 三语 locales 均包含 0.9.0 创作相关 key
        for loc in ("zh-CN", "en-US", "ru-RU"):
            data = json.loads((ROOT / "amika_ng" / "locales" / f"{loc}.json").read_text(encoding="utf-8"))
            m = data["ui_text"]
            for k in ("创作 · 0.9", "启用图像生成", "启用语音工作室", "启用设计工作台", "启用故事创作",
                      "启用 CAD 图纸模块", "刷新创作能力状态"):
                self.assertIn(k, m, f"{loc}: {k}")


if __name__ == "__main__":
    unittest.main()