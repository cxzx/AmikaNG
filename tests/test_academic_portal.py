"""学术资源门户 API（academic_portal.py）离线单元测试：不联网，全部走 FakeHttp。

覆盖：结果解析 / QueryJson / 多线路登录回退 / 入口 GO_URL 解析 / 检索 + 缓存落盘 /
站点失效时读缓存与 OpenAlex 兜底 / 语料 JSONL 去重 / 凭据本机保存 / cmd_portal 冒烟。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import amika_ng.academic_portal as ap

ROW = (
    '<table class="result-table-list"><tbody>'
    '<tr><th></th><th>题名</th><th>作者</th></tr>'
    '<tr><td class="seq"><input class="cbItem" type="checkbox" value="x">1</input></td>'
    '<td class="name"><a class="fz14" target=\'_blank\'href="https://kns.cnki.net/kcms2/article/abstract?v=abc==&amp;x=1">'
    '压力性损伤分期中人工智能评估模型的研究进展</a><B class="marktip">网络首发</B></td>'
    "<td class='author'><a class=\"KnowledgeNetLink\" href=\"https://kns.cnki.net/author?v=1\">吴虹</a>"
    '<a class="KnowledgeNetLink" href="https://kns.cnki.net/author?v=2">顾双双</a></td>'
    '<td class="source">生物医学工程与临床</td><td class="date">2026-12-22 17:05</td>'
    '<td class="data">期刊</td><td class="quote">3</td><td class="download">128</td>'
    '<td class="operat">下载 原版阅读</td></tr></tbody></table>'
    '<em>384,592</em>'
)

OPENALEX_JSON = {
    "meta": {"count": 2},
    "results": [{
        "display_name": "Deep learning for NLP",
        "authorships": [{"author": {"display_name": "Alice"}}, {"author": {"display_name": "Bob"}}],
        "primary_location": {"source": {"display_name": "Journal of AI"}, "landing_page_url": "https://openalex.org/W1"},
        "publication_date": "2024-05-01", "cited_by_count": 12, "doi": "https://doi.org/10.1/x",
    }],
}


class FakeHttp:
    """可编排的假 HTTP 会话：按 URL 片段路由，可切换 down 模拟站点失效。"""

    def __init__(self, base="http://175.27.157.42"):
        self.base = base
        self.down = False
        self.calls: list[str] = []

    def request(self, url, data=None, headers=None):
        self.calls.append(url)
        if self.down and not url.startswith(ap.OPENALEX_API):
            raise ConnectionResetError("site down")
        if url.startswith("http://dead.invalid"):
            raise ConnectionResetError("dead host")
        if url.endswith("/login"):
            ok = data is not None and b"username=card" in data and b"password=pwd" in data
            body = ("登录成功" if ok else "密码错误").encode("utf-8")
            return {"status": 200, "url": self.base + "/login", "headers": {}, "body": body}
        if url.endswith("/dbItem/1"):
            body = "<script>var GO_URL = 'http://82.157.23.222:5888/setdomain?do=175&t=1';</script>".encode("utf-8")
            return {"status": 200, "url": url, "headers": {}, "body": body}
        if url.endswith("/dbItem/5"):
            return {"status": 200, "url": url, "headers": {}, "body": b"logout"}
        if "/setdomain" in url:
            return {"status": 200, "url": "http://82.157.23.222:5888/kns8s/defaultresult/index", "headers": {}, "body": b"ok"}
        if "/kns8s/brief/grid" in url:
            return {"status": 200, "url": url, "headers": {}, "body": ROW.encode("utf-8")}
        if url.startswith(ap.OPENALEX_API):
            return {"status": 200, "url": url, "headers": {}, "body": json.dumps(OPENALEX_JSON).encode("utf-8")}
        return {"status": 404, "url": url, "headers": {}, "body": b""}


class AcademicPortalTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._env = {k: os.environ.get(k) for k in ("AMIKA_PORTAL_CACHE", "AMIKA_PORTAL_CONFIG", "AMIKA_PORTAL_CARD",
                                                     "AMIKA_PORTAL_PWD", "AMIKA_PORTAL_BASE")}
        os.environ["AMIKA_PORTAL_CACHE"] = str(Path(self.td.name) / "cache")
        for k in ("AMIKA_PORTAL_CONFIG", "AMIKA_PORTAL_CARD", "AMIKA_PORTAL_PWD", "AMIKA_PORTAL_BASE"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def _portal(self, http=None):
        return ap.AcademicPortal(card="card", password="pwd", base_url="http://175.27.157.42",
                                 http=http or FakeHttp())

    def test_parse_grid(self):
        total, rows = ap.parse_grid(ROW)
        self.assertEqual(total, 384592)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["title"], "压力性损伤分期中人工智能评估模型的研究进展")
        self.assertEqual(r["authors"], ["吴虹", "顾双双"])
        self.assertEqual(r["source"], "生物医学工程与临床")
        self.assertEqual(r["date"], "2026-12-22 17:05")
        self.assertEqual(r["db"], "期刊")
        self.assertEqual(r["cited"], "3")
        self.assertEqual(r["downloads"], "128")
        self.assertEqual(r["link"], "https://kns.cnki.net/kcms2/article/abstract?v=abc==&x=1")
        self.assertFalse(r["wrapped"])

    def test_query_json_uses_toprank(self):
        qj = json.loads(ap.build_query_json("深度学习"))
        item = qj["QNode"]["QGroup"][0]["Items"][0]
        self.assertEqual(item["Field"], "SU")
        self.assertEqual(item["Operator"], "TOPRANK")
        self.assertEqual(item["Value"], "深度学习")

    def test_login_falls_back_across_lines(self):
        http = FakeHttp()
        p = ap.AcademicPortal(card="card", password="pwd", http=http)
        p.candidates = ["http://dead.invalid", "http://175.27.157.42"]
        self.assertTrue(p.login())
        self.assertEqual(p.base_url, "http://175.27.157.42")

    def test_login_bad_credentials_raises(self):
        p = ap.AcademicPortal(card="card", password="WRONG", base_url="http://175.27.157.42", http=FakeHttp())
        with self.assertRaises(ap.PortalError):
            p.login()

    def test_search_online_then_cache_and_offline(self):
        http = FakeHttp()
        p = self._portal(http)
        data = p.search("深度学习", page=1, size=20)
        self.assertEqual(data["source"], "portal")
        self.assertEqual(data["total"], 384592)
        self.assertEqual(data["results"][0]["title"], "压力性损伤分期中人工智能评估模型的研究进展")
        # 站点失效：读缓存并标 stale
        http.down = True
        p2 = self._portal(http)
        data2 = p2.search("深度学习", page=1, size=20)
        self.assertEqual(data2["source"], "cache")
        self.assertTrue(data2.get("stale"))
        # 离线模式
        p3 = self._portal(http)
        data3 = p3.search("深度学习", page=1, size=20, offline=True)
        self.assertEqual(data3["source"], "cache")
        self.assertEqual(len(data3["results"]), 1)
        with self.assertRaises(ap.PortalError):
            p3.search("没查过的词", offline=True)

    def test_openalex_fallback_when_site_down(self):
        http = FakeHttp()
        http.down = True
        p = self._portal(http)
        data = p.search("deep learning", page=1, size=20, allow_fallback=True)
        self.assertEqual(data["source"], "openalex")
        self.assertEqual(data["total"], 2)
        r = data["results"][0]
        self.assertEqual(r["title"], "Deep learning for NLP")
        self.assertEqual(r["authors"], ["Alice", "Bob"])
        self.assertEqual(r["source"], "Journal of AI")
        self.assertEqual(r["link"], "https://doi.org/10.1/x")

    def test_corpus_jsonl_dedup(self):
        out = Path(self.td.name) / "corpus.jsonl"
        rows = ap.parse_grid(ROW)[1]
        self.assertEqual(ap.to_corpus_jsonl(rows, out, query="深度学习"), 1)
        self.assertEqual(ap.to_corpus_jsonl(rows, out, query="深度学习"), 0)
        rec = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["title"], rows[0]["title"])
        self.assertEqual(rec["authors"], ["吴虹", "顾双双"])

    def test_save_and_load_credentials_local_only(self):
        cfg = Path(self.td.name) / "cred.json"
        p = ap.save_credentials("card", "pwd", path=cfg)
        self.assertTrue(p.exists())
        card, pwd = ap.load_credentials(path=cfg)
        self.assertEqual((card, pwd), ("card", "pwd"))
        os.environ["AMIKA_PORTAL_CARD"] = "envcard"
        os.environ["AMIKA_PORTAL_PWD"] = "envpwd"
        self.assertEqual(ap.load_credentials(path=cfg), ("envcard", "envpwd"))

    def test_cmd_portal_offline_and_usage(self):
        out = Path(self.td.name) / "c.jsonl"
        http = FakeHttp()
        p = self._portal(http)
        p.search("深度学习")  # 先落盘缓存
        ns = SimpleNamespace(query=[], page=1, size=20, json=False, save_jsonl=None, source="portal",
                             offline=True, base=None, save_cred=None)
        self.assertEqual(ap.cmd_portal(ns), 2)
        ns.query = ["深度学习"]
        ns.save_jsonl = str(out)
        ns.json = True
        self.assertEqual(ap.cmd_portal(ns), 0)
        self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()