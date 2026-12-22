"""正文级自研采集测试：PDF 解析（内置 + pypdf 自动）、OA 候选、抓取边界、正文问答、采集入库与训练并入。

全部离线：PDF 用测试内现场构造的最小 PDF（FlateDecode 压缩流），HTTP 用 FakeHttp 路由。
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zlib
from pathlib import Path

import amika_ng.paper_fulltext as pf
from amika_ng.selfmodel import training_data as td
from amika_ng.selfmodel import train as tr


def _make_pdf(lines: list[str]) -> bytes:
    """构造一个最小但结构完整的单页 PDF（内容流 FlateDecode 压缩，Tj/T* 文本算子）。"""
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 12 Tf 72 760 Td 14 TL\n" + "\n".join(f"({esc(x)}) Tj T*" for x in lines) + "\nET"
    raw = zlib.compress(content.encode("latin-1", "replace"))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R /Resources << /Font << /F1 4 0 R >> >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(raw)).encode() + b" /Filter /FlateDecode >>\nstream\n" + raw + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


ABSTRACT = ("Abstract: This paper studies self-supervised learning for small language models. "
            "We propose a compact training pipeline that learns from open-access papers and improves "
            "downstream question answering accuracy by a clear margin. Experiments on three benchmarks "
            "show consistent gains over strong baselines.")
BODY = ("1 Introduction " + "Language models require large corpora and careful optimization. " * 6
        + " Our method combines distilled supervision with curriculum replay for stability. " * 6)
PDF = _make_pdf([ABSTRACT, "", BODY, "", ("2 Method " + "We train a small transformer with gradient clipping. " * 8)])


class FakeHttp:
    def __init__(self, routes=None):
        self.routes = routes or {}
        self.calls = []

    def request(self, url, data=None, headers=None):
        self.calls.append(url)
        for k, v in self.routes.items():
            if k in url:
                status, body = v
                return {"status": status, "url": url, "headers": {}, "body": body}
        return {"status": 404, "url": url, "headers": {}, "body": b"not found"}


class PaperFulltextTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._env = {k: os.environ.get(k) for k in ("AMIKA_DATA_ROOT", "AMIKA_SELFMODEL_STORE", "AMIKA_FULLTEXT_QA_OUT")}
        for k in ("AMIKA_DATA_ROOT", "AMIKA_SELFMODEL_STORE", "AMIKA_FULLTEXT_QA_OUT"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    # ---------- PDF 解析
    def test_extract_pdf_text_builtin_and_auto(self):
        builtin = pf._builtin_pdf_text(PDF)
        self.assertIn("Abstract", builtin)
        self.assertIn("self-supervised learning", builtin)
        auto = pf.extract_pdf_text(PDF)
        self.assertIn("self-supervised learning", auto)
        self.assertGreater(len(auto), 300)
        self.assertEqual(pf.extract_pdf_text(b"<html>not pdf</html>"), "")

    def test_literal_escape_handling(self):
        self.assertEqual(pf._decode_pdf_literal(rb"a\(b\)c\\d"), "a(b)c\\d")

    # ---------- 候选与抓取边界
    def test_fulltext_candidates(self):
        http = FakeHttp()
        self.assertEqual(pf.fulltext_candidates({"title": "x", "link": "https://arxiv.org/abs/2401.01234v2"}, http),
                         ["https://arxiv.org/pdf/2401.01234v2"])
        self.assertEqual(pf.fulltext_candidates({"title": "x", "link": "http://175.27.157.42/doDownload?url=abc"}, http), [])
        self.assertEqual(pf.fulltext_candidates({"title": "x", "pdf_url": "https://a.org/x.pdf"}, http), ["https://a.org/x.pdf"])
        oa = json.dumps({"best_oa_location": {"pdf_url": "https://oa.org/p.pdf"},
                         "open_access": {"oa_url": "https://oa.org/p.pdf"}, "locations": []}).encode()
        http2 = FakeHttp({"openalex.org/works/https://doi.org/10.1234/abc": (200, oa)})
        cands = pf.fulltext_candidates({"title": "x", "doi": "https://doi.org/10.1234/abc", "link": "https://doi.org/10.1234/abc"}, http2)
        self.assertIn("https://oa.org/p.pdf", cands)

    def test_fetch_pdf_rejects_html_and_oversize(self):
        http = FakeHttp({"html": (200, b"<html>login required</html>"), "big": (200, b"%PDF-1.4" + b"0" * 4000)})
        r = pf.fetch_pdf("https://x.org/html", http=http)
        self.assertFalse(r["ok"])
        self.assertIn("不是 PDF", r["error"])
        r2 = pf.fetch_pdf("https://x.org/big", http=http, max_bytes=1000)
        self.assertFalse(r2["ok"])
        self.assertIn("大小上限", r2["error"])
        self.assertFalse(pf.fetch_pdf("file:///etc/passwd", http=http)["ok"])

    # ---------- 分段与问答
    def test_chunk_and_fulltext_to_qa(self):
        text = pf.extract_pdf_text(PDF)
        chunks = pf.chunk_text(text)
        self.assertTrue(chunks)
        self.assertTrue(all(len(c) >= 40 for c in chunks))
        qa = pf.fulltext_to_qa(text, {"title": "自研小模型论文", "link": "https://arxiv.org/abs/2401.01234"}, max_pairs=5)
        self.assertTrue(qa)
        self.assertEqual(qa[0]["kind"], "abstract")
        self.assertIn("自研小模型论文", qa[0]["user"])
        self.assertIn("self-supervised", qa[0]["assistant"])
        conts = [x for x in qa if x["kind"] == "continuation"]
        self.assertLessEqual(len(conts), 5)
        self.assertTrue(all("续写" in x["user"] and x["source"] == "paper_fulltext" for x in conts))

    # ---------- 采集入库 + 训练并入
    def test_harvest_fulltext_and_training_merge(self):
        store = Path(self.td.name) / "store"
        os.environ["AMIKA_SELFMODEL_STORE"] = str(store)
        http = FakeHttp({"arxiv.org/pdf": (200, PDF)})
        recs = [
            {"title": "Open Access Paper", "link": "https://arxiv.org/abs/2401.01234", "authors": ["A"]},
            {"title": "CNKI Signed Paper", "link": "http://175.27.157.42/doDownload?url=xyz&ddata=1|CAPJ|t"},
        ]
        stats = pf.harvest_fulltext(recs, out_dir=Path(self.td.name) / "txt", max_papers=3, http=http)
        self.assertEqual(stats["downloaded"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertGreater(stats["pairs"], 0)
        out = Path(stats["pairs_out"])
        self.assertEqual(out, store / "paper_corpus" / "fulltext_pairs.jsonl")
        lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), stats["pairs"])
        self.assertTrue(list((Path(self.td.name) / "txt").glob("*.txt")))
        # 再跑一次不重复累加
        stats2 = pf.harvest_fulltext(recs[:1], out_dir=Path(self.td.name) / "txt", max_papers=1, http=http)
        self.assertEqual(stats2["pairs"], 0)
        # training_data 并入
        pairs = td.collect_text_pairs(store_dir=store, include_builtin=False, include_conversations=False,
                                      include_web=False)
        self.assertGreaterEqual(len(pairs), len(lines))
        self.assertTrue(any("续写" in u for u, _ in pairs))
        summ = td.text_data_summary(store_dir=store)
        self.assertEqual(summ["fulltext_pairs"], len(lines))
        self.assertIn("fulltext_file", summ)
        # 训练主入口并入（5 元组：pairs, n_conv, n_paper, n_fulltext, n_ext）
        p2, n_conv, n_paper, n_ft, n_ext = tr.collect_train_pairs(
            {"dir": store, "conversations": store / "c.jsonl"}, use_extended=False)
        self.assertEqual(n_conv, 0)
        self.assertEqual(n_paper, 0)
        self.assertEqual(n_ft, len(lines))
        self.assertTrue(any("续写" in u for u, _ in p2))


if __name__ == "__main__":
    unittest.main()