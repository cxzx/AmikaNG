# -*- coding: utf-8 -*-
"""超长文能力测试：切块重叠、检索、预算、防中段丢失、持久化、深度扫描自测。"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.model_governance.long_context import (  # noqa: E402
    LongContextStore, allocate_context_budget, chunk_text, estimate_tokens,
    evaluate_long_context, extractive_compress, rope_scaling_plan,
)


class LongContextTests(unittest.TestCase):
    def test_chunk_overlap_and_bounds(self):
        text = "\n".join(f"第{i}段：青龙模型长文测试内容，包含事件编号 E{i:04d}。" for i in range(60))
        chunks = chunk_text(text, max_chars=180, overlap_chars=40)
        self.assertGreater(len(chunks), 3)
        for c in chunks:
            self.assertLessEqual(len(c["text"]), 180)
            self.assertEqual(c["id"][0], "c")
        # 相邻块应有重叠字符/连续覆盖
        self.assertTrue(any(chunks[i]["end"] > chunks[i + 1]["start"] for i in range(len(chunks) - 1)))
        self.assertEqual(chunks[0]["start"], 0)
        self.assertGreaterEqual(chunks[-1]["end"], len(text) - 80)

    def test_needle_head_middle_tail_and_budget(self):
        paras = [f"普通日志 {i}：系统运行正常。" for i in range(80)]
        paras[0] = "关键：编号 QL-7001 的审批人是林青。"
        paras[40] = "关键：编号 QL-7002 的审批人是周岚。"
        paras[79] = "关键：编号 QL-7003 的审批人是陈墨。"
        st = LongContextStore(max_chars=200, overlap_chars=40)
        st.add_document("doc1", "\n".join(paras), title="长文")
        for code, name in (("QL-7001", "林青"), ("QL-7002", "周岚"), ("QL-7003", "陈墨")):
            res = st.build_context(f"{code} 审批人是谁", max_chars=260, k=3)
            self.assertIn(name, res["context"], msg=f"{code} not found")
            self.assertLessEqual(res["chars"], 260)
            self.assertTrue(res["context"].startswith("【超长文检索上下文】"))
            self.assertTrue(res["selected"])
            self.assertIn("[c", res["context"])

    def test_middle_order_places_relevant_at_ends(self):
        st = LongContextStore()
        hits = [{"id": f"c{i:04d}", "index": i, "text": "x", "score": 1.0 - i * 0.1} for i in range(5)]
        ordered = st._middle_order(hits)
        self.assertEqual(ordered[0]["id"], "c0000")
        self.assertEqual(ordered[-1]["id"], "c0001")
        self.assertEqual(len(ordered), 5)

    def test_compression_keeps_relevant_sentence(self):
        text = "无关内容一。无关内容二。" * 20 + "结论：审批人林青负责 QL-9001。"
        out = extractive_compress("QL-9001 审批人", text, 120)
        self.assertIn("林青", out)
        self.assertLessEqual(len(out), 120)

    def test_persistence_and_budget(self):
        with TemporaryDirectory() as td:
            st = LongContextStore(max_chars=120, overlap_chars=20)
            st.add_document("a", "第一段内容。\n" * 10 + "秘密编号 Z-42 在最后。", title="A")
            p = Path(td) / "store.json"
            st.save(p)
            st2 = LongContextStore.load(p)
            self.assertEqual(st2.stats()["chunks"], st.stats()["chunks"])
            self.assertIn("秘密编号 Z-42", st2.build_context("Z-42", max_chars=200)["context"])
        b = allocate_context_budget(model_max_seq=1024, query="这段长文说了什么", reserve_answer_tokens=128)
        self.assertTrue(b["fits"])
        self.assertGreater(b["chunk_budget_tokens"], 0)
        self.assertLess(b["chunk_budget_tokens"], 1024)
        self.assertEqual(rope_scaling_plan(1024, 4096)["rope_factor"], 4.0)
        self.assertGreater(estimate_tokens("青龙模型 long context"), 0)

    def test_depth_scan_self_eval(self):
        rep = evaluate_long_context()
        self.assertTrue(rep["passed"], msg=str([c for c in rep["cases"] if not c["hit"]]))
        self.assertEqual(rep["recall"], 1.0)
        self.assertEqual(len(rep["cases"]), 5)
        self.assertTrue(all(c["within_budget"] for c in rep["cases"]))
        self.assertIn("not_public_benchmark", rep["scope"])

    def test_torch_backbone_rope_factor_forward(self):
        spec = importlib.util.spec_from_file_location("ts", ROOT / "experiments" / "torch_selflm.py")
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        import torch
        lm = mod.TorchLM(V=64, d=16, L=1, ff=32, heads=4, max_seq=8, rope_factor=4.0)
        out = lm(torch.randint(0, 64, (1, 24)))
        self.assertEqual(tuple(out.shape), (1, 24, 64))
        self.assertTrue(bool(torch.isfinite(out).all()))


if __name__ == "__main__":
    unittest.main()
