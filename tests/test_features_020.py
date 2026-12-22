"""0.20.0：上网学习 + 自写代码（selfcode.py）测试。"""
from __future__ import annotations

import ast
import contextlib
import http.server
import io
import json
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path

from amika_ng import selfcode as sc

ROOT = Path(__file__).resolve().parents[1]


class _DocHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        raw = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path == "/doc.html":
            self._send(200, (
                "<html><head><title>Amika 学习样例</title></head><body>"
                "<h1>JSON 读写示例</h1><p>下面演示如何读取和保存 JSON 配置。</p>"
                "<pre><code class=\"language-python\">import json\n\n"
                "def load(path):\n    with open(path, encoding='utf-8') as f:\n        return json.load(f)\n"
                "</code></pre>"
                "<p>另一段：</p><pre class='language-bash'>echo hello</pre>"
                "</body></html>"))
            return
        if path == "/md.txt":
            self._send(200, ("# Markdown 教程\n\n说明文字。\n\n```python\n"
                             "def greet(name):\n    return f'hi {name}'\n```\n\n```bash\necho hi\n```\n"),
                       "text/plain; charset=utf-8")
            return
        if path == "/403":
            self._send(403, "forbidden", "text/plain")
            return
        self._send(404, "not found", "text/plain")


class SelfCodeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.cfg = {"selfcode": {"state_dir": str(self.t / "selfcode")}}
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _DocHandler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.tmp.cleanup()

    def test_public_url_guard_blocks_localhost_by_default(self):
        self.assertFalse(sc.is_public_url(self.base + "/doc.html"))
        self.assertTrue(sc.is_public_url(self.base + "/doc.html", allow_private=True))
        self.assertFalse(sc.is_public_url("file:///etc/passwd", allow_private=True))
        self.assertFalse(sc.is_public_url("ftp://example.com/x"))
        with self.assertRaises(sc.SelfCodeError):
            sc.fetch_url(self.base + "/doc.html")
        page = sc.fetch_url(self.base + "/doc.html", allow_private=True)
        self.assertTrue(page["ok"])
        self.assertIn("Amika 学习样例", page["text"])

    def test_extract_code_blocks_html_and_markdown(self):
        html = ("<html><body><p>demo</p><pre><code class=\"language-python\">print('你好')\n</code></pre>"
                "<pre class=\"language-bash\">echo hi</pre></body></html>")
        blocks = sc.extract_code_blocks(html, is_html=True)
        langs = [b["language"] for b in blocks]
        self.assertIn("python", langs)
        self.assertTrue(any("print('你好')" in b["code"] for b in blocks))
        md = "text\n\n```python\ndef f():\n    return 1\n```\n\n```js\nconsole.log(1)\n```\n"
        b2 = sc.extract_code_blocks(md, is_html=False)
        self.assertEqual(sorted(b["language"] for b in b2), ["javascript", "python"])
        self.assertEqual(sc.html_to_text("<h1>标题</h1><p>正文 &amp; 内容</p><script>x=1</script>"), "标题\n正文 & 内容")
        self.assertEqual(sc._title_of("<html><head><title> 标题 &amp; 测试 </title></head></html>"), "标题 & 测试")

    def test_learn_from_web_and_lesson_store(self):
        res = sc.learn_from_web(urls=[self.base + "/doc.html", self.base + "/md.txt"], config=self.cfg,
                                allow_private=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(res["sources"]), 2)
        self.assertGreaterEqual(res["code_blocks"], 3)
        lessons = sc.load_lessons(self.cfg)
        self.assertEqual(len(lessons), 2)
        self.assertTrue(any("Amika 学习样例" in l["title"] for l in lessons))
        py_blocks = [b for l in lessons for b in l["code_blocks"] if b["language"] == "python"]
        self.assertGreaterEqual(len(py_blocks), 2)
        found = sc.load_lessons(self.cfg, query="json 读写")
        self.assertTrue(found)
        # 重新学习同一 URL 不重复增加条目
        res2 = sc.learn_from_web(urls=[self.base + "/doc.html"], config=self.cfg, allow_private=True)
        self.assertTrue(res2["ok"])
        self.assertEqual(len(sc.load_lessons(self.cfg)), 2)
        # 某个 URL 失败但仍可学习另一个
        res3 = sc.learn_from_web(urls=[self.base + "/403" if False else self.base + "/missing.html", self.base + "/md.txt"],
                                 config=self.cfg, allow_private=True)
        self.assertTrue(res3["ok"])
        self.assertTrue(res3["errors"])

    def test_search_fallback_docs(self):
        fb = sc._doc_fallback("python json 写入", limit=3)
        self.assertTrue(fb)
        self.assertTrue(any("docs.python.org" in x["url"] for x in fb))
        res = sc.search_web("", limit=3)
        self.assertFalse(res["ok"])

    def test_compose_and_write_code_templates(self):
        src = sc.compose_code("写一个排序和去重工具", name="sort_dedupe")
        ast.parse(src)
        self.assertIn("def sort_items", src)
        self.assertIn("def dedupe_items", src)
        tpl = sc.compose_code("python json 配置读写工具", name="cfgjson")
        ast.parse(tpl)
        self.assertIn("def load_json", tpl)
        self.assertIn("def save_json", tpl)
        res = sc.write_code("写一个排序和去重工具", config=self.cfg, name="sort_dedupe", run_test=True)
        self.assertTrue(res["ok"], res)
        p = Path(res["path"])
        self.assertTrue(p.exists())
        self.assertEqual(p.parent, (self.t / "selfcode" / "generated").resolve() or p.parent)
        self.assertTrue(res["validated"])
        self.assertTrue(res["run"]["ok"], res["run"])
        ast.parse(p.read_text(encoding="utf-8"))
        self.assertIn("sort_items", res["functions"])
        # 重名自动递增
        res2 = sc.write_code("再写一个排序工具", config=self.cfg, name="sort_dedupe")
        self.assertTrue(res2["ok"])
        self.assertNotEqual(res["path"], res2["path"])
        # 其他语言
        sh = sc.write_code("打印 hello", config=self.cfg, name="hello", language="bash")
        self.assertTrue(sh["ok"])
        self.assertTrue(sh["code"].startswith("#!/usr/bin/env bash"))
        js = sc.write_code("打印 hello", config=self.cfg, name="hello_js", language="javascript")
        self.assertTrue(js["ok"])
        self.assertIn("function main", js["code"])
        # 目录穿越/奇怪名称被清洗
        odd = sc.write_code("打印 1", config=self.cfg, name="../../evil name!")
        self.assertTrue(odd["ok"])
        self.assertTrue(str(Path(odd["path"]).parent).endswith("generated"))

    def test_self_code_learning_then_writing(self):
        res = sc.self_code("http 服务 json 接口", urls=[self.base + "/doc.html"], config=self.cfg,
                           name="web_json", run_test=False, allow_private=True)
        self.assertTrue(res["ok"], res)
        self.assertIsNotNone(res["learned"])
        self.assertTrue(res["learned"]["ok"])
        self.assertIn("def serve", res["code"])
        self.assertIn("def load_json", res["code"])
        self.assertIn("参考学习来源", res["code"])
        self.assertIn(self.base + "/doc.html", res["code"])
        self.assertIn("以下为上网学习到的参考资料（注释，不参与执行）", res["code"])
        # 学到的陌生代码只以注释出现：保存后仍可编译
        ast.parse(Path(res["path"]).read_text(encoding="utf-8"))
        # 经验库已记录该网页
        self.assertTrue(sc.load_lessons(self.cfg, query="json"))

    def test_run_sandbox_limits_path(self):
        outside = self.t / "outside.py"
        outside.write_text("print('x')\n", encoding="utf-8")
        r = sc.run_sandbox(outside, config=self.cfg)
        self.assertFalse(r["ok"])
        self.assertIn("安全限制", r["error"])
        inside_res = sc.write_code("生成一个简单打印脚本", config=self.cfg, name="runme")
        # 往沙箱文件追加一个 main 打印
        p = Path(inside_res["path"])
        p.write_text("print('hello sandbox')\n", encoding="utf-8")
        ok = sc.run_sandbox(p, config=self.cfg, timeout=5)
        self.assertTrue(ok["ok"], ok)
        self.assertIn("hello sandbox", ok["stdout"])
        # 语法错误文件运行失败但不抛出
        bad = p.parent / "bad_syntax.py"
        bad.write_text("def broken(:\n", encoding="utf-8")
        rb = sc.run_sandbox(bad, config=self.cfg, timeout=5)
        self.assertFalse(rb["ok"])
        self.assertNotEqual(rb.get("returncode"), 0)

    def test_generated_list_summary_and_formats(self):
        sc.write_code("排序工具", config=self.cfg, name="s1")
        items = sc.list_generated(self.cfg)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["name"], "s1")
        sm = sc.summary(self.cfg)
        self.assertEqual(sm["generated"], 1)
        self.assertIn("排序工具", sc.format_generated(items))
        self.assertIn("上网学习", sc.format_learn({"ok": True, "sources": [{"title": "T", "url": "http://x", "chars": 10, "code_blocks": 1}], "code_blocks": 1}))
        self.assertIn("已自写模块", sc.format_write({"ok": True, "path": "a.py", "lines": 3, "functions": ["f"], "classes": []}))
        self.assertIn("失败", sc.format_learn({"ok": False, "error": "x"}))

    def test_cli_parser_has_selfcode(self):
        from amika_ng import cli as cli_mod
        args = cli_mod.build_parser().parse_args(["selfcode", "write", "写一个排序工具", "--run", "--json"])
        self.assertEqual(args.sc_action, "write")
        self.assertEqual(args.target, "写一个排序工具")
        self.assertTrue(args.run)
        self.assertTrue(args.json)
        args2 = cli_mod.build_parser().parse_args(["selfcode", "learn", "http://example.com/a.html"])
        self.assertEqual(args2.sc_action, "learn")
        self.assertEqual(args2.target, "http://example.com/a.html")


if __name__ == "__main__":
    unittest.main()