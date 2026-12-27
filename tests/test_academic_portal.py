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


CROSSREF_JSON = {
    "message": {"total-results": 12345, "items": [{
        "title": ["Attention Is All You Need"], "author": [{"given": "Ashish", "family": "Vaswani"}],
        "container-title": ["NeurIPS"], "published": {"date-parts": [[2017, 6, 12]]},
        "is-referenced-by-count": 99999, "DOI": "10.5555/attention",
    }]},
}

ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
  <opensearch:totalResults>77</opensearch:totalResults>
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <title>Attention Is All You Need</title>
    <published>2017-06-12T17:57:34Z</published>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
  </entry>
</feed>"""


class FakeHttp:
    """可编排的假 HTTP 会话：按 URL 片段路由，可切换 down 模拟站点失效。"""

    def __init__(self, base="http://175.27.157.42"):
        self.base = base
        self.down = False
        self.down_public: set = set()
        self.calls: list[str] = []

    def request(self, url, data=None, headers=None):
        self.calls.append(url)
        is_public = url.startswith((ap.OPENALEX_API, ap.CROSSREF_API, ap.ARXIV_API))
        if self.down and not is_public:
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
            if "openalex" in self.down_public:
                raise ConnectionResetError("openalex down")
            return {"status": 200, "url": url, "headers": {}, "body": json.dumps(OPENALEX_JSON).encode("utf-8")}
        if url.startswith(ap.CROSSREF_API):
            if "crossref" in self.down_public:
                raise ConnectionResetError("crossref down")
            return {"status": 200, "url": url, "headers": {}, "body": json.dumps(CROSSREF_JSON).encode("utf-8")}
        if url.startswith(ap.ARXIV_API):
            if "arxiv" in self.down_public:
                raise ConnectionResetError("arxiv down")
            return {"status": 200, "url": url, "headers": {}, "body": ARXIV_XML.encode("utf-8")}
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

class PortalHardeningTests(unittest.TestCase):
    """第二轮加固：公共源链(Crossref/arXiv) + 本地语料离线检索 + 批量采集 harvest。"""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._env = {k: os.environ.get(k) for k in ("AMIKA_PORTAL_CACHE", "AMIKA_PORTAL_CONFIG", "AMIKA_PORTAL_CARD",
                                                     "AMIKA_PORTAL_PWD", "AMIKA_PORTAL_BASE", "AMIKA_PORTAL_CORPUS",
                                                     "AMIKA_PORTAL_CORPUS_FILE")}
        os.environ["AMIKA_PORTAL_CACHE"] = str(Path(self.td.name) / "cache")
        os.environ["AMIKA_PORTAL_CORPUS_FILE"] = str(Path(self.td.name) / "corpus" / "papers.jsonl")
        for k in ("AMIKA_PORTAL_CONFIG", "AMIKA_PORTAL_CARD", "AMIKA_PORTAL_PWD", "AMIKA_PORTAL_BASE",
                  "AMIKA_PORTAL_CORPUS"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def test_crossref_search(self):
        d = ap.crossref_search("attention", page=1, size=20, http=FakeHttp())
        self.assertEqual(d["source"], "crossref")
        self.assertEqual(d["total"], 12345)
        r = d["results"][0]
        self.assertEqual(r["title"], "Attention Is All You Need")
        self.assertEqual(r["authors"], ["Ashish Vaswani"])
        self.assertEqual(r["source"], "NeurIPS")
        self.assertEqual(r["date"], "2017-6-12")
        self.assertEqual(r["link"], "https://doi.org/10.5555/attention")

    def test_arxiv_search(self):
        d = ap.arxiv_search("attention", page=1, size=20, http=FakeHttp())
        self.assertEqual(d["source"], "arxiv")
        self.assertEqual(d["total"], 77)
        r = d["results"][0]
        self.assertEqual(r["title"], "Attention Is All You Need")
        self.assertEqual(r["authors"], ["Ashish Vaswani", "Noam Shazeer"])
        self.assertEqual(r["date"], "2017-06-12")
        self.assertTrue(r["link"].startswith("http://arxiv.org/abs/"))

    def test_fallback_chain_order_and_exhaustion(self):
        http = FakeHttp()
        http.down = True
        http.down_public = {"openalex"}
        p = ap.AcademicPortal(card="card", password="pwd", base_url="http://175.27.157.42", http=http)
        d = p.search("attention", allow_fallback=True)
        self.assertEqual(d["source"], "crossref")
        # 全部公共源都挂 → 明确报错
        http.down_public = {"openalex", "crossref", "arxiv"}
        with self.assertRaises(ap.PortalError):
            p.search("attention", allow_fallback=True)

    def test_search_corpus_offline(self):
        corpus = Path(os.environ["AMIKA_PORTAL_CORPUS_FILE"])
        corpus.parent.mkdir(parents=True, exist_ok=True)
        rows = [
            {"title": "深度学习在医学图像中的应用", "authors": ["张三"], "venue": "计算机学报", "date": "2024", "link": "https://a/1", "db": "期刊"},
            {"title": "强化学习综述", "authors": ["李四"], "venue": "软件学报", "date": "2023", "link": "https://a/2", "db": "期刊"},
        ]
        corpus.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        self.assertIn(corpus, [Path(x).resolve() for x in ap.corpus_files()])
        d = ap.search_corpus("深度学习")
        self.assertEqual(d["source"], "corpus")
        self.assertEqual(d["total"], 1)
        self.assertEqual(d["results"][0]["title"], "深度学习在医学图像中的应用")
        self.assertEqual(d["results"][0]["link"], "https://a/1")
        self.assertEqual(ap.search_corpus("不存在的词xyz")["total"], 0)

    def test_harvest_multipage_dedup(self):
        http = FakeHttp()
        out = Path(self.td.name) / "out.jsonl"
        portal = ap.AcademicPortal(card="card", password="pwd", base_url="http://175.27.157.42", http=http)
        stats = ap.harvest("深度学习", pages=2, size=1, corpus_path=out, portal=portal, sleep=0)
        self.assertEqual(stats["pages"], 2)
        self.assertEqual(stats["fetched"], 2)
        self.assertEqual(stats["added"], 1)  # 同一条链接去重
        self.assertEqual(stats["source"], "portal")
        self.assertEqual(len(out.read_text(encoding="utf-8").splitlines()), 1)
        # 站点挂了 + 公共源兜底：采集走 openalex
        http.down = True
        out2 = Path(self.td.name) / "out2.jsonl"
        stats2 = ap.harvest("deep learning", pages=1, size=20, corpus_path=out2, portal=portal, sleep=0)
        self.assertEqual(stats2["source"], "openalex")
        self.assertEqual(stats2["added"], 1)

    def test_cmd_portal_corpus_and_pages(self):
        corpus = Path(os.environ["AMIKA_PORTAL_CORPUS_FILE"])
        corpus.parent.mkdir(parents=True, exist_ok=True)
        corpus.write_text(json.dumps({"title": "深度学习导论", "authors": ["王五"], "venue": "教程"}, ensure_ascii=False) + "\n", encoding="utf-8")
        ns = SimpleNamespace(query=["深度学习"], page=1, size=20, pages=1, json=True, save_jsonl=None, source="corpus",
                             offline=False, base=None, save_cred=None, corpus=None)
        self.assertEqual(ap.cmd_portal(ns), 0)
        # pages>1 → 批量采集（这里门户不可达会报错/回退；用 openalex 以外的 corpus 不适用，改为验证 pages 参数分支不崩）
        ns2 = SimpleNamespace(query=["深度学习"], page=1, size=1, pages=2, json=True, save_jsonl=None, source="portal",
                              offline=False, base="http://127.0.0.1:9", save_cred=None, corpus=str(Path(self.td.name) / "h.jsonl"))
        rc = ap.cmd_portal(ns2)
        self.assertIn(rc, (0, 1))


class _FakeHttp:
    """最小 HttpSession 替身：按 url 返回预置响应。"""

    def __init__(self, table):
        self.table = table
        self.calls = []

    def request(self, url, headers=None, method="GET", data=None):
        self.calls.append(url)
        for frag, resp in self.table.items():
            if frag in url:
                return resp
        return {"status": 404, "body": b"{}", "headers": {}}


class UnpaywallTests(unittest.TestCase):
    def test_unpaywall_picks_best_oa_and_license(self):
        body = json.dumps({"is_oa": True, "title": "A Paper",
                           "best_oa_location": {"url_for_pdf": "https://repo.example/x.pdf",
                                                "url": "https://repo.example/x",
                                                "license": "cc-by", "host_type": "repository"}}).encode()
        http = _FakeHttp({"api.unpaywall.org": {"status": 200, "body": body, "headers": {}}})
        oa = ap.unpaywall_oa("https://doi.org/10.1/ABC", http=http)
        self.assertTrue(oa["is_oa"])
        self.assertEqual(oa["best_url"], "https://repo.example/x.pdf")
        self.assertEqual(oa["license"], "cc-by")
        # DOI 前缀被剥掉、按原样拼进路径（斜杠不做编码）
        self.assertIn("/v2/10.1/ABC", http.calls[0])

    def test_unpaywall_404_means_not_indexed(self):
        http = _FakeHttp({"api.unpaywall.org": {"status": 404, "body": b"{}", "headers": {}}})
        oa = ap.unpaywall_oa("10.9999/none", http=http)
        self.assertFalse(oa["is_oa"])
        self.assertEqual(oa["note"], "DOI 未收录")

    def test_unpaywall_422_explains_email_requirement(self):
        http = _FakeHttp({"api.unpaywall.org": {"status": 422,
                                               "body": b'{"message":"Please use your own email address"}',
                                               "headers": {}}})
        with self.assertRaises(ap.PortalError) as ctx:
            ap.unpaywall_oa("10.1/x", http=http)
        self.assertIn("422", str(ctx.exception))

    def test_oa_html_text_strips_markup_and_reads_pdf(self):
        html = ("<html><head><style>.a{color:red}</style></head><body><nav>menu</nav>"
                "<h1>标题</h1><p>正文段落 &amp; 结论。</p><script>var x=1</script></body></html>").encode()
        http = _FakeHttp({"repo.example/page": {"status": 200, "body": html,
                                               "headers": {"content-type": "text/html; charset=utf-8"}},
                          "repo.example/x.pdf": {"status": 200, "body": b"%PDF-1.4 broken",
                                                "headers": {"content-type": "application/pdf"}}})
        art = ap.oa_html_text("https://repo.example/page", http=http)
        self.assertGreater(art["chars"], 5)
        self.assertEqual(art["kind"], "html")
        self.assertIn("正文段落 & 结论", art["text"])
        self.assertNotIn("color:red", art["text"])
        self.assertNotIn("var x=1", art["text"])

        # 2026-12-28：PDF 不再跳过——Unpaywall 给的 OA 位置大多直接是 PDF，
        # 所以这里改走 pdf_text 抽字；抽不出正文时返回空串 + 说明，不抛异常。
        pdf = ap.oa_html_text("https://repo.example/x.pdf", http=http)
        self.assertEqual(pdf["kind"], "pdf")
        self.assertEqual(pdf["chars"], 0)
        self.assertIn("PDF", pdf["note"])

        # 抓取失败仍然是显式错误，不静默当空
        empty = _FakeHttp({"repo.example/y": {"status": 404, "body": b"", "headers": {}}})
        with self.assertRaises(ap.PortalError):
            ap.oa_html_text("https://repo.example/y", http=empty)
