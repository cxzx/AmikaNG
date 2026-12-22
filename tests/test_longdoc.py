"""0.7.1 长文处理模块自检：导入/分块/检索/RAG 问答/分段摘要/长文写作/上下文切换。"""
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from amika_ng import longdoc as ld


class FakeChat:
    def __init__(self, content):
        self.content = content


class FakeLLM:
    def __init__(self, reply=None):
        self.calls = []
        self.reply = reply

    def __call__(self, messages, model=None, max_tokens=None):
        self.calls.append({"messages": messages, "model": model, "max_tokens": max_tokens})
        if callable(self.reply):
            return FakeChat(self.reply(messages))
        return FakeChat(self.reply or "这是依据片段生成的回答 [1]。")


class LongDocTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amika_longdoc_"))
        self.store = ld.LongDocStore(self.tmp / "store", chunk_size=300, chunk_overlap=60)
        self.docx_path = self.tmp / "paper.docx"
        with zipfile.ZipFile(self.docx_path, "w") as zf:
            zf.writestr("word/document.xml", """<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
<w:p><w:r><w:t>第一章 引言</w:t></w:r></w:p>
<w:p><w:r><w:t>龙女桌宠采用 numpy 软件渲染，不依赖第三方引擎。</w:t></w:r></w:p>
<w:p><w:r><w:t>长文模块通过分块与 BM25 检索支持整本书问答。</w:t></w:r></w:p>
</w:body></w:document>""")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tokenize_and_estimate(self):
        toks = ld.tokenize("LongDoc 长文处理")
        self.assertIn("longdoc", toks)
        self.assertIn("长文", toks)
        self.assertIn("文处", toks)
        self.assertGreater(ld.estimate_tokens("这是一段中文 text"), 2)

    def test_split_text_overlap_and_pages(self):
        text = "第一章 总论\n\n" + ("人工智能正在改变世界。" * 30) + "\f第二章 方法\n\n" + ("检索增强生成需要分块。" * 30)
        chunks = ld.split_text(text, "doc_x", chunk_size=200, overlap=40)
        self.assertGreater(len(chunks), 3)
        self.assertTrue(any(c.page == 2 for c in chunks))
        self.assertTrue(any(c.section for c in chunks))
        # 相邻块有重叠（后块起点在前块结束之前）
        self.assertLess(chunks[1].start, chunks[0].end)

    def test_load_formats(self):
        txt = self.tmp / "a.md"
        txt.write_text("# 标题\n\n正文内容", encoding="utf-8")
        self.assertEqual(ld.load_document(txt)["text"], "# 标题\n\n正文内容")
        html = self.tmp / "a.html"
        html.write_text("<html><script>bad()</script><body><h1>标题</h1><p>段落一</p><p>段落二</p></body></html>", encoding="utf-8")
        htext = ld.load_document(html)["text"]
        self.assertIn("段落一", htext)
        self.assertNotIn("bad()", htext)
        doc = ld.load_document(self.docx_path)
        self.assertIn("第一章 引言", doc["text"])
        self.assertIn("numpy 软件渲染", doc["text"])
        pdf = self.tmp / "a.pdf"
        pdf.write_bytes(b"%PDF-1.4\n1 0 obj<<>>stream\nBT (Hello LongDoc PDF) Tj ET\nendstream\nendobj\n%%EOF")
        self.assertIn("Hello LongDoc", ld.load_document(pdf)["text"])

    def test_import_persist_list_remove_and_search(self):
        meta = self.store.import_file(self.docx_path, title="龙女论文")
        self.assertEqual(meta["title"], "龙女论文")
        self.assertEqual(len(self.store.list_docs()), 1)
        self.assertEqual(self.store.get_doc(meta["doc_id"])["chunk_count"], meta["chunk_count"])
        hits = self.store.search("BM25 检索 整本书", top_k=2)
        self.assertTrue(hits)
        self.assertIn("BM25", hits[0]["text"])
        self.assertEqual(hits[0]["title"], "龙女论文")
        # 新 store 实例也能读取持久化索引
        store2 = ld.LongDocStore(self.tmp / "store")
        self.assertTrue(store2.search("软件渲染"))
        self.assertTrue(self.store.remove_doc(meta["doc_id"]))
        self.assertFalse(self.store.list_docs())

    def test_answer_llm_and_extractive_fallback(self):
        self.store.import_file(self.docx_path)
        llm = FakeLLM("龙女桌宠用 numpy 软件渲染 [1]。")
        res = ld.answer("龙女桌宠用什么渲染？", self.store, llm=llm, top_k=2)
        self.assertEqual(res["mode"], "llm")
        self.assertTrue(res["citations"])
        self.assertIn("【文档片段】", llm.calls[0]["messages"][1]["content"])
        self.assertIn("[1]", res["answer"])
        # LLM 抛错时回退抽取式
        def boom(messages, model=None, max_tokens=None):
            raise RuntimeError("offline")
        res2 = ld.answer("龙女桌宠用什么渲染？", self.store, llm=boom, top_k=2)
        self.assertEqual(res2["mode"], "extractive")
        self.assertIn("渲染", res2["answer"])
        self.assertIn("warning", res2)
        res3 = ld.answer("火星殖民计划", self.store, llm=None)
        self.assertIn(res3["mode"], ("extractive", "empty"))

    def test_summarize_map_reduce(self):
        big = self.tmp / "book.txt"
        big.write_text("\n\n".join(f"第{i}段：" + ("长文分块摘要测试内容。" * 40) for i in range(1, 8)), encoding="utf-8")
        meta = self.store.import_file(big, chunk_size=400, overlap=40)
        self.assertGreater(meta["chunk_count"], 2)
        # 抽取式
        ex = ld.summarize(meta["doc_id"], self.store, llm=None, max_chars=500)
        self.assertEqual(ex["mode"], "extractive")
        self.assertTrue(ex["summary"].strip())
        # LLM map-reduce：每段摘要 + 合并调用
        llm = FakeLLM("分段摘要要点。")
        res = ld.summarize(meta["doc_id"], self.store, llm=llm, max_chars=500, group_chars=500)
        self.assertEqual(res["mode"], "llm")
        self.assertGreaterEqual(len(llm.calls), 2)
        self.assertIn("分段摘要", res["summary"])

    def test_write_document_outline_sections_and_fallback(self):
        self.store.import_file(self.docx_path)
        def reply(messages):
            sys = messages[0]["content"]
            if "只输出 JSON" in sys:
                return '{"title":"龙女","sections":[{"title":"背景","points":["桌面伙伴"]},{"title":"实现","points":["numpy"]},{"title":"结论","points":["交付"]}]}'
            return "这是生成的小节正文，引用资料 [1]。"
        llm = FakeLLM(reply)
        out = ld.write_document("龙女长文", llm=llm, store=self.store, sections=3, target_chars=900)
        self.assertEqual(out["mode"], "llm")
        self.assertEqual(len(out["sections"]), 3)
        self.assertEqual(out["sections"][0]["title"], "背景")
        self.assertIn("# 龙女长文", out["markdown"])
        self.assertIn("## 2. 实现", out["markdown"])
        # 无 LLM 也有完整大纲与兜底正文
        fb = ld.write_document("离线主题", llm=None, sections=2, target_chars=400)
        self.assertEqual(fb["mode"], "fallback")
        self.assertEqual(len(fb["sections"]), 2)
        self.assertTrue(fb["markdown"].strip())

    def test_context_switch_policy(self):
        cfg = {"longdoc": {"context_switch_tokens": 50, "long_context_model": "qwen-long"}}
        short = [{"role": "user", "content": "你好"}]
        p1 = ld.choose_model_for_messages(short, cfg, current_model="local")
        self.assertFalse(p1["switched"])
        self.assertEqual(p1["model"], "local")
        long_msgs = [{"role": "user", "content": "很长的内容" * 200}]
        p2 = ld.choose_model_for_messages(long_msgs, cfg, current_model="local")
        self.assertTrue(p2["switched"])
        self.assertEqual(p2["model"], "qwen-long")

        class FakeRouter:
            def __init__(self):
                self.models = []
            def chat(self, messages, model=None, **kw):
                self.models.append(model)
                if model == "qwen-long":
                    return FakeChat("远端回答")
                return FakeChat("本地回答")
        r = FakeRouter()
        res, plan = ld.chat_with_long_context(r, long_msgs, cfg, model="local")
        self.assertEqual(res.content, "远端回答")
        self.assertTrue(plan["switched"])
        # 远端失败时回退原模型
        class FailRouter:
            def chat(self, messages, model=None, **kw):
                if model == "qwen-long":
                    raise RuntimeError("no remote")
                return FakeChat("本地兜底")
        res2, _ = ld.chat_with_long_context(FailRouter(), long_msgs, cfg, model="local")
        self.assertEqual(res2.content, "本地兜底")


class LongDocIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amika_longdoc_int_"))
        self.cfg = {
            "longdoc": {"store_dir": str(self.tmp / "store"), "chunk_size": 200, "chunk_overlap": 40},
            "agent": {"workspace": str(self.tmp / "ws")},
        }
        ws = self.tmp / "ws"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "note.txt").write_text("长文库支持带引用问答与分段摘要。Amiga 龙女桌宠会跳舞。", encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_agent_tools_cover_longdoc_pipeline(self):
        from amika_ng.agent import build_registry
        reg = build_registry(self.cfg, router=None)
        for name in ("longdoc_status", "longdoc_import", "longdoc_search", "longdoc_ask",
                     "longdoc_summarize", "longdoc_write"):
            self.assertIn(name, reg)
        res = reg.get("longdoc_import").handler({"path": "note.txt", "title": "笔记"})
        self.assertTrue(res["ok"], res)
        doc_id = res["doc_id"]
        st = reg.get("longdoc_status").handler({})
        self.assertEqual(st["doc_count"], 1)
        hits = reg.get("longdoc_search").handler({"query": "引用问答", "top_k": 2})
        self.assertGreaterEqual(hits["count"], 1)
        ans = reg.get("longdoc_ask").handler({"question": "长文库支持什么？", "doc_id": doc_id, "top_k": 2})
        self.assertTrue(ans["ok"])
        self.assertTrue(ans.get("answer"))
        sm = reg.get("longdoc_summarize").handler({"doc_id": doc_id, "max_chars": 300})
        self.assertTrue(sm["ok"])
        wr = reg.get("longdoc_write").handler({"topic": "龙女", "sections": 2, "target_chars": 300,
                                                "out_path": "out.md"})
        self.assertTrue(wr["ok"])
        self.assertTrue((self.tmp / "ws" / "out.md").is_file())
        self.assertIn("# 龙女", (self.tmp / "ws" / "out.md").read_text(encoding="utf-8"))
        # 工作区外路径仍被拒绝
        bad = reg.get("longdoc_import").handler({"path": "../outside.txt"})
        self.assertFalse(bad["ok"])

    def test_settings_form_roundtrip_longdoc(self):
        from amika_ng.settings_ui import form_from_config, apply_form
        cfg = {"longdoc": {"chunk_size": 900, "chunk_overlap": 150, "top_k": 5,
                           "max_context_chars": 6000, "context_switch_tokens": 6000,
                           "long_context_model": "qwen-long"}}
        form = form_from_config(cfg)
        self.assertEqual(form["longdoc_chunk_size"], 900)
        self.assertEqual(form["longdoc_model"], "qwen-long")
        self.assertEqual(form["longdoc_retrieval_mode"], "hybrid")
        form.update({"longdoc_chunk_size": "1200", "longdoc_chunk_overlap": "200",
                     "longdoc_top_k": "8", "longdoc_max_context": "8000",
                     "longdoc_switch_tokens": "12000", "longdoc_model": " gpt-4.1 ",
                     "longdoc_retrieval_mode": "vector", "longdoc_vector_weight": "1.7"})
        apply_form(cfg, form)
        self.assertEqual(cfg["longdoc"]["chunk_size"], 1200)
        self.assertEqual(cfg["longdoc"]["chunk_overlap"], 200)
        self.assertEqual(cfg["longdoc"]["top_k"], 8)
        self.assertEqual(cfg["longdoc"]["max_context_chars"], 8000)
        self.assertEqual(cfg["longdoc"]["context_switch_tokens"], 12000)
        self.assertEqual(cfg["longdoc"]["long_context_model"], "gpt-4.1")
        self.assertEqual(cfg["longdoc"]["retrieval_mode"], "vector")
        self.assertEqual(cfg["longdoc"]["vector_weight"], 1.0)
        # 越界输入被夹紧
        form.update({"longdoc_top_k": "999", "longdoc_chunk_size": "1"})
        apply_form(cfg, form)
        self.assertEqual(cfg["longdoc"]["top_k"], 20)
        self.assertEqual(cfg["longdoc"]["chunk_size"], 120)


class HybridRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="amika_hybrid_"))
        (self.tmp / "a.txt").write_text("龙女桌宠使用 numpy 软件渲染，并在透明窗口中绘制。\n\n食谱：番茄炒蛋需要鸡蛋和番茄，加盐翻炒。", encoding="utf-8")
        self.store = ld.LongDocStore(self.tmp / "store")
        self.meta = self.store.import_file(self.tmp / "a.txt")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_modes_and_scores(self):
        for mode in ("hybrid", "bm25", "vector"):
            hits = self.store.search("软件渲染 龙女", top_k=2, mode=mode)
            self.assertTrue(hits, mode)
            self.assertEqual(hits[0]["retrieval_mode"], mode)
            self.assertIn("bm25", hits[0])
            self.assertIn("vector", hits[0])
        vh = self.store.search("龙女桌宠 渲染", top_k=2, mode="vector")
        self.assertGreater(vh[0]["vector"], 0)
        # 向量模式对无关内容不应把食谱排第一
        self.assertIn("渲染", vh[0]["text"])
        # 配置构建 store 时读取 retrieval_mode / vector_weight
        cfg = {"longdoc": {"store_dir": str(self.tmp / "store"), "retrieval_mode": "bm25", "vector_weight": 0.5}}
        st2 = ld.store_from_config(cfg)
        self.assertEqual(st2.retrieval_mode, "bm25")
        self.assertAlmostEqual(st2.vector_weight, 0.5)
        self.assertEqual(st2.search("渲染", top_k=1)[0]["retrieval_mode"], "bm25")

    def test_answer_respects_mode(self):
        res = ld.answer("龙女桌宠用什么渲染？", self.store, llm=None, top_k=2, mode="vector")
        self.assertIn("渲染", res["answer"])
        self.assertTrue(res["citations"])


if __name__ == "__main__":
    unittest.main()
