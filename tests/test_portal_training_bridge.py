"""论文语料 → 自研模型训练问答桥接测试：portal_to_qa / export_training_jsonl / training_data 并入。

全部离线：不联网、只写临时目录。
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import amika_ng.academic_portal as ap
from amika_ng.selfmodel import training_data as td

RECS = [
    {"title": "深度学习在医学图像中的应用", "authors": ["张三", "李四"], "venue": "计算机学报", "date": "2024-05-01",
     "db": "期刊", "link": "https://kns.cnki.net/a1", "query": "深度学习"},
    {"title": "医学图像分割综述", "authors": ["王五"], "venue": "软件学报", "date": "2023-01-02",
     "db": "期刊", "link": "https://kns.cnki.net/a2", "query": "深度学习"},
    {"title": "无作者条目", "authors": [], "venue": "", "date": "", "db": "", "link": "", "query": ""},
]


class PortalTrainingBridgeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self._env = {k: os.environ.get(k) for k in ("AMIKA_DATA_ROOT", "AMIKA_SELFMODEL_STORE", "AMIKA_PORTAL_CORPUS",
                                                     "AMIKA_PORTAL_CORPUS_FILE")}
        for k in ("AMIKA_DATA_ROOT", "AMIKA_SELFMODEL_STORE", "AMIKA_PORTAL_CORPUS", "AMIKA_PORTAL_CORPUS_FILE"):
            os.environ.pop(k, None)

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.td.cleanup()

    def test_portal_to_qa(self):
        qa = ap.portal_to_qa(RECS)
        # 3 条单篇事实对 + 1 条按 query 聚合的推荐对（需 >=2 条）
        self.assertEqual(len(qa), 4)
        first = qa[0]
        self.assertIn("深度学习在医学图像中的应用", first["user"])
        self.assertIn("张三、李四", first["assistant"])
        self.assertIn("《计算机学报》", first["assistant"])
        self.assertIn("2024-05-01", first["assistant"])
        self.assertIn("https://kns.cnki.net/a1", first["assistant"])
        self.assertIn("作者不详", qa[2]["assistant"])
        rec = qa[3]
        self.assertEqual(rec["user"], "与“深度学习”相关的论文有哪些？")
        self.assertIn("深度学习在医学图像中的应用", rec["assistant"])
        self.assertIn("医学图像分割综述", rec["assistant"])

    def test_export_training_jsonl_and_training_data_merge(self):
        corpus = Path(self.td.name) / "papers.jsonl"
        corpus.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in RECS), encoding="utf-8")
        store = Path(self.td.name) / "store"
        os.environ["AMIKA_SELFMODEL_STORE"] = str(store)
        out = store / "paper_corpus" / "paper_pairs.jsonl"
        st = ap.export_training_jsonl(corpus, None)
        self.assertEqual(st["out"], str(out))
        self.assertEqual(st["records"], 3)
        self.assertEqual(st["pairs"], 4)
        lines = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 4)
        self.assertTrue(all("user" in r and "assistant" in r for r in lines))
        # 训练数据汇总并入（含 include_papers 开关）
        pairs = td.collect_text_pairs(store_dir=store, include_builtin=False, include_conversations=False,
                                      include_web=False)
        self.assertEqual(len(pairs), 4)
        self.assertIn("医学图像分割综述", pairs[1][0])
        pairs_no = td.collect_text_pairs(store_dir=store, include_builtin=False, include_conversations=False,
                                         include_web=False, include_papers=False)
        self.assertEqual(len(pairs_no), 0)
        summ = td.text_data_summary(store_dir=store)
        self.assertEqual(summ["paper_pairs"], 4)
        self.assertIn("paper_file", summ)

    def test_train_pairs_include_paper_qa(self):
        from amika_ng.selfmodel import train as tr
        import inspect
        store = Path(self.td.name) / "store2"
        corpus = Path(self.td.name) / "papers2.jsonl"
        corpus.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in RECS), encoding="utf-8")
        ap.export_training_jsonl(corpus, store / "paper_corpus" / "paper_pairs.jsonl")
        paths = {"dir": store, "conversations": store / "conversations.jsonl"}
        pairs, n_conv, n_paper, n_fulltext, n_ext = tr.collect_train_pairs(paths, use_extended=False)
        self.assertEqual(n_paper, 4)
        self.assertEqual(n_conv, 0)
        paper_qs = [u for u, _ in pairs if "论文《" in u or "相关的论文有哪些" in u]
        self.assertEqual(len(paper_qs), 4)
        self.assertTrue(any("医学图像分割综述" in u for u, _ in pairs))
        # 空库时不影响：论文问答为 0、仍有种子语料
        empty = Path(self.td.name) / "empty"
        pairs2, _, n_paper2, _, _ = tr.collect_train_pairs({"dir": empty, "conversations": empty / "c.jsonl"},
                                                           use_extended=False)
        self.assertEqual(n_paper2, 0)
        self.assertGreater(len(pairs2), 0)
        # train_from_config 必须走 collect_train_pairs，保证论文问答真的进训练主入口
        self.assertIn("collect_train_pairs(", inspect.getsource(tr.train_from_config))

    def test_export_accepts_portal_records_with_source_field(self):
        corpus = Path(self.td.name) / "p2.jsonl"
        corpus.write_text(json.dumps({"title": "T1", "authors": ["A"], "source": "某期刊", "date": "2025",
                                      "link": "https://x/1"}, ensure_ascii=False) + "\n", encoding="utf-8")
        out = Path(self.td.name) / "qa.jsonl"
        st = ap.export_training_jsonl(corpus, out)
        self.assertEqual(st["pairs"], 1)
        rec = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
        self.assertIn("《某期刊》", rec["assistant"])


if __name__ == "__main__":
    unittest.main()