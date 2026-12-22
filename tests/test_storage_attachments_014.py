"""0.14.0：磁盘探测 / 空间不足自动换盘保存（storage）+ 文件上传（attachments）+ 面板上传按钮 + 附件解析组件自安装 自检。"""
from __future__ import annotations

import base64
import contextlib
import functools
import http.server
import inspect
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from amika_ng import attachments as att
from amika_ng import storage as st

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PchI7wAAAABJRU5ErkJggg==")


class _FakeRouter:
    def __init__(self):
        self.seen = []

    def chat(self, messages, **kw):
        self.seen.append(messages)
        return SimpleNamespace(content="这是助手的回复。", model="fake-model")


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


# ============================================================================ 磁盘探测 / 自动换盘
class StorageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        os.environ.pop("AMIKA_STORAGE_GUARD", None)

    def tearDown(self):
        os.environ.pop("AMIKA_STORAGE_GUARD", None)
        self._tmp.cleanup()

    def test_probe_disks_fields(self):
        disks = st.probe_disks()
        self.assertIsInstance(disks, list)
        self.assertGreaterEqual(len(disks), 1)
        for d in disks:
            for key in ("root", "total", "used", "free", "free_gb", "used_pct", "writable"):
                self.assertIn(key, d)
            self.assertGreaterEqual(d["free"], 0)
            self.assertLessEqual(d["free"], d["total"])
        # 带可写检测
        disks2 = st.probe_disks(check_writable=True)
        self.assertTrue(any(d.get("writable") is True for d in disks2))

    def test_enough_space_keeps_original_path(self):
        guard = st.StorageGuard({"storage": {"enabled": True, "min_free_gb": 0, "reserve_gb": 0}})
        target = self.tmp / "keep" / "sub"
        r = guard.ensure_dir(target, purpose="unit")
        self.assertFalse(r["relocated"])
        self.assertEqual(Path(r["path"]), target.resolve() if target.exists() else target)
        self.assertTrue(target.is_dir())
        rf = guard.ensure_file(self.tmp / "keep" / "a.txt", purpose="unit")
        self.assertFalse(rf["relocated"])
        self.assertTrue(str(rf["path"]).endswith("a.txt"))

    def test_insufficient_space_relocates_to_other_drive(self):
        disks = st.probe_disks()
        writable = [d for d in disks if d.get("writable") or d.get("free", 0) > 0]
        purpose = "amika_unit_" + uuid.uuid4().hex[:8]
        guard = st.StorageGuard({"storage": {"enabled": True, "fallback_root": "AmikaNGData"}},
                                min_free_bytes=10 ** 18, reserve_bytes=1024)
        pref = self.tmp / "need_relocate"
        r = guard.ensure_dir(pref, purpose=purpose)
        if len(disks) < 2:
            self.assertFalse(r["relocated"])
            self.assertEqual(r["reason"], "no_alternative_drive")
            return
        try:
            self.assertTrue(r["relocated"], r)
            self.assertEqual(r["reason"], "insufficient_space")
            self.assertNotEqual(st._root_of(r["path"]).lower(), st._root_of(pref).lower())
            self.assertIn("AmikaNGData", r["path"])
            self.assertIn(purpose, r["path"])
            self.assertTrue(Path(r["path"]).is_dir())
            for key in ("from", "disk", "source_free_gb"):
                self.assertIn(key, r)
            self.assertEqual(r["from"], str(pref.absolute()) if not pref.exists() else str(pref.resolve()))
            # ensure_file：换盘后保留文件名
            rf = guard.ensure_file(pref / "note.txt", purpose=purpose)
            self.assertTrue(rf["relocated"])
            self.assertTrue(str(rf["path"]).endswith("note.txt"))
            self.assertEqual(Path(rf["path"]).parent.name, purpose)
        finally:
            for root in {st._root_of(r["path"])} if isinstance(r, dict) else set():
                tgt = Path(root) / "AmikaNGData" / purpose
                shutil.rmtree(tgt, ignore_errors=True)

    def test_disabled_never_relocates(self):
        guard = st.StorageGuard({"storage": {"enabled": False}}, min_free_bytes=10 ** 18, reserve_bytes=1024)
        r = guard.ensure_dir(self.tmp / "disabled_dir", purpose="x")
        self.assertFalse(r["relocated"])
        guard2 = st.StorageGuard({}, min_free_bytes=10 ** 18, reserve_bytes=1024, enabled=False)
        self.assertFalse(guard2.enabled)
        # 环境变量可全局关闭
        os.environ["AMIKA_STORAGE_GUARD"] = "off"
        g3 = st.StorageGuard({}, min_free_bytes=10 ** 18)
        self.assertFalse(g3.enabled)

    def test_resolve_dir_and_file_with_tiny_threshold(self):
        cfg = {"storage": {"enabled": True, "min_free_gb": 0, "reserve_gb": 0}}
        d = st.resolve_dir(cfg, self.tmp / "rd", purpose="unit")
        self.assertEqual(Path(d), self.tmp / "rd")
        self.assertTrue(Path(d).is_dir())
        f = st.resolve_file(cfg, self.tmp / "rd" / "x.json", purpose="unit")
        self.assertTrue(str(f).endswith("x.json"))

    def test_storage_summary_and_root_of(self):
        s = st.storage_summary({"storage": {"min_free_gb": 3, "reserve_gb": 1, "fallback_root": "CustomRoot"}})
        self.assertEqual(s["min_free_gb"], 3)
        self.assertEqual(s["fallback_root"], "CustomRoot")
        self.assertTrue(s["disks"])
        if os.name == "nt":
            self.assertTrue(st._root_of("C:\\Windows").lower().startswith("c:"))
        self.assertTrue(st._same_drive("D:\\", "d:/"))

    def test_books_index_path_goes_through_storage_guard(self):
        # booklib 解析索引路径时调用 storage.resolve_file（禁用守卫时应原样返回）
        from amika_ng import booklib as bl
        cfg = {"_config_path": str(self.tmp / "config.json"),
               "storage": {"enabled": False},
               "books": {"index_path": str(self.tmp / "bidx" / "index.sqlite3")}}
        idx = bl.books_from_config(cfg)
        self.assertEqual(idx.path, (self.tmp / "bidx" / "index.sqlite3").resolve())


# ============================================================================ 文件上传
class AttachmentsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = {"_config_path": str(self.tmp / "config.json"),
                    "storage": {"enabled": False},
                    "attachments": {"store_dir": str(self.tmp / "att"), "max_file_mb": 50, "max_text_chars": 6000}}
        self.sample = self.tmp / "sample"
        self.sample.mkdir()
        (self.sample / "note.txt").write_text("AmikaNG 上传测试：这是一段用于验证正文提取的文本。\n第二行内容。", encoding="utf-8")
        (self.sample / "data.json").write_text('{"k": "v", "num": 42}', encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_ingest_text_file_and_read(self):
        rec = att.ingest_file(self.cfg, self.sample / "note.txt")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["kind"], "document")
        self.assertGreater(rec["chars"], 10)
        aid = rec["id"]
        self.assertTrue(aid.startswith("att_"))
        self.assertIn("上传测试", rec["preview"])

    def test_read_list_get_remove(self):
        rec = att.ingest_file(self.cfg, self.sample / "note.txt")
        aid = rec["id"]
        text = att.read_text(self.cfg, aid)
        self.assertIn("上传测试", text)
        got = att.get_attachment(self.cfg, aid)
        self.assertEqual(got["id"], aid)
        items = att.list_attachments(self.cfg, limit=10)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], aid)
        ctx, used = att.build_context(self.cfg, [aid])
        self.assertIn("上传测试", ctx)
        self.assertEqual(len(used), 1)
        reply = att.format_reply(rec)
        self.assertIn("已上传文档", reply)
        self.assertTrue(att.remove_attachment(self.cfg, aid))
        self.assertFalse(att.remove_attachment(self.cfg, aid))
        self.assertEqual(att.list_attachments(self.cfg), [])
        self.assertIsNone(att.get_attachment(self.cfg, aid))

    def test_duplicate_detection_and_list_filter(self):
        r1 = att.ingest_file(self.cfg, self.sample / "note.txt")
        r2 = att.ingest_file(self.cfg, self.sample / "note.txt")
        self.assertTrue(r2.get("duplicate"))
        self.assertEqual(r1["id"], r2["id"])
        self.assertEqual(len(att.list_attachments(self.cfg)), 1)
        att.ingest_file(self.cfg, self.sample / "data.json")
        docs = att.list_attachments(self.cfg, kind="document")
        self.assertEqual(len(docs), 2)
        self.assertEqual(att.list_attachments(self.cfg, kind="image"), [])

    def test_ingest_png_image_dimensions(self):
        p = self.tmp / "pixel.png"
        p.write_bytes(PNG_1X1)
        rec = att.ingest_file(self.cfg, p)
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["kind"], "image")
        self.assertEqual((rec["width"], rec["height"]), (1, 1))
        self.assertIn("图片", rec["preview"])

    def test_ingest_unknown_binary_and_large_limit(self):
        b = self.tmp / "blob.bin"
        b.write_bytes(b"\x00\x01\x02" * 100)
        rec = att.ingest_file(self.cfg, b)
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["kind"], "other")
        small_cfg = dict(self.cfg)
        small_cfg["attachments"] = {**self.cfg["attachments"], "max_file_mb": 0.00001}
        r2 = att.ingest_file(small_cfg, self.sample / "note.txt")
        self.assertFalse(r2["ok"])
        self.assertIn("过大", r2["error"])

    def test_ingest_data_url_and_transcribe_hook(self):
        payload = base64.b64encode("内联文本内容 inline text".encode("utf-8")).decode()
        rec = att.ingest_url(self.cfg, f"data:text/plain;base64,{payload}", title="inline.txt")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["kind"], "document")
        self.assertIn("内联文本内容", att.read_text(self.cfg, rec["id"]))
        # 音频 + 转写钩子
        wav = self.tmp / "clip.wav"
        wav.write_bytes(b"RIFF" + b"\x00" * 60)
        r2 = att.ingest_file(self.cfg, wav, transcribe=lambda p: "这是音频转写结果。")
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["kind"], "audio")
        self.assertIn("音频转写", att.read_text(self.cfg, r2["id"]))

    def test_ingest_directory_and_dispatch(self):
        sub = self.sample / "sub"
        sub.mkdir()
        (sub / "extra.md").write_text("# 标题\n\n更多正文。", encoding="utf-8")
        r = att.ingest_directory(self.cfg, self.sample)
        self.assertTrue(r["ok"])
        self.assertEqual(r["count"], 3)
        self.assertEqual(r["failed"], 0)
        one = att.ingest(self.cfg, str(self.sample / "note.txt"))
        self.assertTrue(one["ok"])
        miss = att.ingest(self.cfg, str(self.tmp / "nope.txt"))
        self.assertFalse(miss["ok"])
        self.assertIn("找不到", miss["error"])
        # maybe_source 识别
        self.assertTrue(att.maybe_source(str(self.sample / "note.txt")))
        self.assertTrue(att.maybe_source("https://example.org/a.png"))
        self.assertFalse(att.maybe_source("请帮我总结一下这段话"))

    def test_cloud_share_link_rejected_with_hint(self):
        rec = att.ingest_url(self.cfg, "https://pan.baidu.com/s/1abcdefg")
        self.assertFalse(rec["ok"])
        self.assertTrue(rec["error"])
        rec2 = att.ingest(self.cfg, "https://pan.baidu.com/s/1abcdefg")
        self.assertFalse(rec2["ok"])

    def test_direct_http_link_download(self):
        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *a, **k):
                pass

        handler = functools.partial(Quiet, directory=str(self.sample))
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            port = srv.server_address[1]
            rec = att.ingest_url(self.cfg, f"http://127.0.0.1:{port}/note.txt")
            self.assertTrue(rec["ok"], rec)
            self.assertEqual(rec["kind"], "document")
            self.assertIn("上传测试", att.read_text(self.cfg, rec["id"]))
        finally:
            srv.shutdown()
            srv.server_close()

    def test_doctor_reports_and_auto_installs_missing(self):
        rep = att.doctor()
        self.assertEqual(rep["checked"], len(att.OPTIONAL_PARSERS))
        self.assertIn("ready", rep)
        self.assertEqual(rep["installed"], [])
        # 模拟：除 pypdf 外都可用；install=True 时应自动 pip 安装缺的 pypdf（stub 替换 pip_install）
        installed = {"docx": True, "pptx": True, "openpyxl": True}
        real_avail = att._module_available
        pip_calls = []

        def fake_avail(name):
            return name in installed

        def fake_pip(specs, **kw):
            pip_calls.extend(specs)
            installed[specs[0]] = True

        from amika_ng import bootstrap as bs
        real_pip = bs.pip_install
        att._module_available = fake_avail
        bs.pip_install = fake_pip
        try:
            rep2 = att.doctor(install=True)
            self.assertTrue(rep2["ready"], rep2)
            self.assertEqual(rep2["installed"], ["pypdf"])
            self.assertEqual(pip_calls, ["pypdf"])
            self.assertEqual(rep2["failed"], [])
        finally:
            att._module_available = real_avail
            bs.pip_install = real_pip


# ============================================================================ 助手 / 面板上传接线
class AssistantUploadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg_path = self.tmp / "config.json"
        self.cfg = {"_config_path": str(self.cfg_path), "storage": {"enabled": False},
                    "selfmodel": {"enabled": False},
                    "attachments": {"store_dir": str(self.tmp / "att")},
                    "live2d": {"max_history": 6}}
        self.f = self.tmp / "报告.txt"
        self.f.write_text("季度报告：营收增长 18%，主要来自海外市场。", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _assistant(self):
        from amika_ng.pet_assistant import PetAssistant

        class _SuperBody:
            def __init__(self):
                self.contexts = []

            def chat(self, text, **kw):
                self.contexts.append(str(kw.get("context") or ""))
                return {"ok": True, "text": "已总结", "source": "amika-human-chat", "model": "human-chat"}

        router = _FakeRouter()
        sb = _SuperBody()
        a = PetAssistant(self.cfg, companion=_FakeCompanion(), router=router, memory=_FakeMemory(),
                         auto_speak=False, superbody=sb)
        return a, router, sb

    def test_upload_command_and_chat_context_injection(self):
        a, router, sb = self._assistant()
        res = a.handle("/上传 " + str(self.f))
        self.assertTrue(res["ok"])
        self.assertEqual(res["kind"], "upload")
        self.assertIn("已上传文档", res["text"])
        self.assertTrue(res.get("attachments"))
        # 之后的对话自动带入附件正文（系统消息里出现附件内容）
        a.handle("请总结一下")
        self.assertTrue(sb.contexts)
        self.assertIn("营收增长 18%", sb.contexts[-1])
        # 清空历史同时清空附件上下文
        a.clear_history()
        self.assertEqual(a._attachments, [])

    def test_bare_path_message_auto_uploads(self):
        a, _, _ = self._assistant()
        res = a.handle(str(self.f))
        self.assertEqual(res["kind"], "upload")
        self.assertTrue(res["ok"])

    def test_upload_usage_without_args(self):
        a, _, _ = self._assistant()
        res = a.handle("/上传")
        self.assertFalse(res["ok"])
        self.assertIn("用法", res["text"])

    def test_chat_panel_has_upload_button_and_app_wiring(self):
        from amika_ng import pet_chat, pet_app
        self.assertEqual(pet_chat.ID_UPLOAD, 106)
        src = inspect.getsource(pet_chat)
        self.assertIn('("upload", "上传", ID_UPLOAD)', src)
        self.assertIn("ID_UPLOAD", src)
        chat = pet_chat.ChatPanel(on_upload=lambda: None)
        self.assertIsNotNone(chat.on_upload)
        src_app = inspect.getsource(pet_app)
        self.assertIn("on_upload=self.upload_file", src_app)
        self.assertTrue(hasattr(pet_app, "PetApp")) if hasattr(pet_app, "PetApp") else None
        for name in ("upload_file", "_pick_upload_files", "_upload_worker"):
            self.assertIn(f"def {name}", src_app)
        self.assertIn("GetOpenFileNameW", src_app)


# ============================================================================ CLI
class Cli014Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.f = self.tmp / "手册.txt"
        self.f.write_text("AmikaNG CLI 上传测试正文。", encoding="utf-8")
        self.cfg = self.tmp / "config.json"
        self.cfg.write_text(json.dumps({
            "_config_path": str(self.cfg),
            "storage": {"enabled": True, "min_free_gb": 0, "reserve_gb": 0},
            "attachments": {"store_dir": str(self.tmp / "att")},
        }, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _run(self, argv):
        from amika_ng import cli as cli_mod
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            rc = cli_mod.main(argv + ["--config", str(self.cfg)])
        return rc, buf.getvalue()

    def test_parser_choices(self):
        from amika_ng import cli as cli_mod
        parser = cli_mod.build_parser()
        for act in ("add", "import", "list", "text", "remove", "doctor"):
            self.assertEqual(parser.parse_args(["attach", act]).at_action, act)
        a = parser.parse_args(["attach", "doctor", "--install"])
        self.assertTrue(a.install)
        for act in ("probe", "status", "ensure"):
            self.assertEqual(parser.parse_args(["storage", act]).st_action, act)

    def test_attach_cli_flow(self):
        rc, out = self._run(["attach", "add", str(self.f), "--json"])
        self.assertEqual(rc, 0, out)
        rec = json.loads(out)
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["kind"], "document")
        aid = rec["id"]
        rc, out = self._run(["attach", "list", "--json"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(json.loads(out)["attachments"]), 1)
        rc, out = self._run(["attach", "text", aid, "--json"])
        self.assertEqual(rc, 0, out)
        self.assertIn("CLI 上传测试正文", json.loads(out)["text"])
        rc, out = self._run(["attach", "remove", aid, "--json"])
        self.assertEqual(rc, 0, out)
        self.assertTrue(json.loads(out)["removed"])
        rc, out = self._run(["attach", "add"])
        self.assertEqual(rc, 1)
        rc, out = self._run(["attach", "list"])
        self.assertEqual(rc, 0)
        self.assertIn("附件库", out)
        rc, out = self._run(["attach", "doctor", "--json"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["checked"], 4)

    def test_storage_cli_probe_and_ensure(self):
        rc, out = self._run(["storage", "probe", "--json"])
        self.assertEqual(rc, 0, out)
        data = json.loads(out)
        self.assertTrue(data["disks"])
        self.assertEqual(data["min_free_gb"], 0)
        rc, out = self._run(["storage", "probe"])
        self.assertEqual(rc, 0)
        self.assertIn("磁盘探测", out)
        target = self.tmp / "chk_dir"
        rc, out = self._run(["storage", "ensure", str(target), "--purpose", "unit", "--json"])
        self.assertEqual(rc, 0, out)
        res = json.loads(out)
        self.assertIn("path", res)
        self.assertIn("relocated", res)
        self.assertFalse(res["relocated"])
        self.assertTrue(target.is_dir())
        rc, out = self._run(["storage", "ensure"])
        self.assertEqual(rc, 1)
        rc, out = self._run(["storage", "ensure", str(target)])
        self.assertEqual(rc, 0)
        self.assertIn("实际保存", out)


if __name__ == "__main__":
    unittest.main()