"""0.13.0：教师蒸馏（selfmodel.distill）+ 5000 本书级本地书库（booklib）自检。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from amika_ng import booklib as bl
from amika_ng.selfmodel import corpus as corpus_mod
from amika_ng.selfmodel import distill as di
from amika_ng.selfmodel import evolve as ev
from amika_ng.selfmodel import train as tr


# ============================================================================ 教师数据解析
class DistillParseTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_jsonl_multiple_formats(self):
        p = self.tmp / "teacher.jsonl"
        rows = [
            {"messages": [{"role": "system", "content": "sys"},
                          {"role": "user", "content": "什么是梯度下降？"},
                          {"role": "assistant", "content": "梯度下降是一种沿负梯度方向迭代优化参数的算法。"},
                          {"role": "user", "content": "学习率太大会怎样？"},
                          {"role": "assistant", "content": "学习率过大会震荡甚至发散。"}]},
            {"user": "解释贝叶斯定理", "assistant": "贝叶斯定理描述条件概率的更新方式。"},
            {"instruction": "写一个二分查找", "input": "Python", "output": "def bsearch(a, x): ..."},
            {"prompt": "什么是量子纠缠", "response": "两粒子状态不可分离的量子关联现象。"},
            {"q": "TCP 三次握手", "a": "SYN → SYN-ACK → ACK 建立连接。"},
            {"messages": [{"role": "user", "content": [{"type": "text", "text": "多模态内容怎么解析？"}]},
                          {"role": "assistant", "content": [{"type": "text", "text": "把 parts 拼成纯文本即可。"}]}]},
        ]
        p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\nnot-json-line\n", encoding="utf-8")
        pairs = di.load_teacher_file(p)
        self.assertEqual(len(pairs), 7)  # 第一条含两轮
        self.assertEqual(pairs[0][0], "什么是梯度下降？")
        self.assertEqual(pairs[1][0], "学习率太大会怎样？")
        self.assertTrue(pairs[3][0].startswith("写一个二分查找") and "Python" in pairs[3][0])
        self.assertEqual(pairs[-1][1], "把 parts 拼成纯文本即可。")

    def test_json_sharegpt_and_list(self):
        p = self.tmp / "sharegpt.json"
        data = [{"conversations": [{"from": "human", "value": "你好"}, {"from": "gpt", "value": "你好，我是教师模型。"}]},
                {"conversations": [{"from": "human", "value": "1+1"}, {"from": "gpt", "value": "等于 2"}]}]
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        pairs = di.load_teacher_file(p)
        self.assertEqual(len(pairs), 2)
        self.assertEqual(pairs[0][1], "你好，我是教师模型。")
        # {"data": [...]} 嵌套
        p2 = self.tmp / "nested.json"
        p2.write_text(json.dumps({"data": [{"question": "问题一", "answer": "答案一内容"}, {"messages": data[0]["conversations"]}]}, ensure_ascii=False), encoding="utf-8")
        got = di.load_teacher_file(p2)
        self.assertGreaterEqual(len(got), 1)
        self.assertEqual(got[0][0], "问题一")

    def test_csv_with_and_without_header(self):
        p = self.tmp / "qa.csv"
        p.write_text("prompt,response\n什么是熵？,熵是系统无序度的度量。\n什么是焓？,焓是热力学状态函数。\n", encoding="utf-8")
        pairs = di.load_teacher_file(p)
        self.assertEqual(len(pairs), 2)
        self.assertEqual(pairs[1][0], "什么是焓？")
        p2 = self.tmp / "noheader.csv"
        p2.write_text("问题A,回答A至少四个字\n问题B,回答B至少四个字\n", encoding="utf-8")
        self.assertEqual(len(di.load_teacher_file(p2)), 2)

    def test_text_transcript(self):
        p = self.tmp / "chat.txt"
        p.write_text(
            "用户：请解释光合作用\n助手：光合作用是植物利用光能把二氧化碳和水合成有机物并释放氧气的过程。\n\n"
            "用户：它发生在哪里？\n助手：主要发生在叶绿体中。\n"
            "Q: What is gravity?\nA: Gravity is the force that attracts masses toward each other.\n",
            encoding="utf-8")
        pairs = di.load_teacher_file(p)
        self.assertEqual(len(pairs), 3)
        self.assertEqual(pairs[0][0], "请解释光合作用")
        self.assertIn("叶绿体", pairs[1][1])
        self.assertEqual(pairs[2][0], "What is gravity?")
        self.assertIn("Gravity", pairs[2][1])

    def test_directory_sources_and_missing(self):
        d = self.tmp / "teacher_dir"
        (d / "sub").mkdir(parents=True)
        (d / "a.jsonl").write_text(json.dumps({"user": "问A", "assistant": "答A内容足够长"}, ensure_ascii=False) + "\n", encoding="utf-8")
        (d / "sub" / "b.txt").write_text("用户：问B是什么？\n助手：答B内容也足够长。\n", encoding="utf-8")
        (d / "ignore.py").write_text("print('x')", encoding="utf-8")
        pairs, rep = di.load_teacher_sources([d, self.tmp / "missing.jsonl"])
        self.assertEqual(len(pairs), 2)
        self.assertEqual(rep["files"], 3)          # a.jsonl, b.txt, missing.jsonl
        self.assertEqual(rep["ok"], 2)
        self.assertEqual(len(rep["errors"]), 1)
        with self.assertRaises(di.DistillError):
            di.load_teacher_file(self.tmp / "nope.txt")

    def test_clean_pairs_filters(self):
        raw = [
            ("什么是AI", "AI 是人工智能。"),
            ("什么是AI", "AI 是人工智能。"),               # 重复
            ("x", "太短"),                                   # 问题过短
            ("这是一个正常问题", ""),                         # 空
            ("正常问题二", "抱歉，我无法协助完成这个请求。"),      # 拒答
            ("正常问题三", "I'm sorry, I can't help with that."),  # 拒答(英文)
            ("正常问题四", "A" * 20000),                       # 极端过长
        ]
        cleaned, st = di.clean_pairs(raw)
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned[0][0], "什么是AI")
        self.assertEqual(st["total"], 7)
        self.assertEqual(st["dropped_duplicate"], 1)
        self.assertEqual(st["dropped_empty"], 1)
        self.assertEqual(st["dropped_short"], 1)
        self.assertEqual(st["dropped_refusal"], 2)
        self.assertEqual(st["dropped_long"], 1)
        self.assertTrue(di.is_refusal("作为AI，我不能……"))
        self.assertFalse(di.is_refusal("人工智能可以用于教育。"))
        # 截断到上限
        cleaned2, _ = di.clean_pairs([("问" * 150, "答" * 500)], max_q=100, max_a=200)
        self.assertEqual(len(cleaned2[0][0]), 100)
        self.assertEqual(len(cleaned2[0][1]), 200)

    def test_split_pairs_deterministic(self):
        pairs = [(f"问题{i}", f"答案内容{i}") for i in range(200)]
        tr1, va1 = di.split_pairs(pairs, val_ratio=0.1, seed=7)
        tr2, va2 = di.split_pairs(pairs, val_ratio=0.1, seed=7)
        self.assertEqual(tr1, tr2)
        self.assertEqual(va1, va2)
        self.assertEqual(len(tr1) + len(va1), 200)
        self.assertGreater(len(va1), 0)
        self.assertLess(len(va1), 60)


# ============================================================================ 教师模型合成
class _Teacher:
    def __init__(self, content="这是一段来自教师模型的完整回答，内容准确可执行。"):
        self.content = content
        self.calls = []

    def chat(self, messages, **kw):
        self.calls.append((messages, kw))
        return SimpleNamespace(content=f"{self.content}（针对：{messages[-1]['content'][:12]}）")


class DistillSynthesizeTests(unittest.TestCase):
    def test_synthesize_pairs_via_router(self):
        t = _Teacher()
        pairs, errs = di.synthesize_pairs(t, ["量子计算", "梯度下降"], per_topic=3)
        self.assertEqual(errs, [])
        self.assertEqual(len(pairs), 6)
        self.assertEqual(len(t.calls), 6)
        styles = {p[0].split("「")[1].split("」")[0] for p in pairs}
        self.assertEqual(styles, {"量子计算", "梯度下降"})
        self.assertIn("max_tokens", t.calls[0][1])
        self.assertEqual(t.calls[0][1]["max_tokens"], 400)

    def test_synthesize_custom_styles_and_dict_response(self):
        class DictTeacher:
            def chat(self, messages, **kw):
                return {"choices": [{"message": {"content": "字典格式的教师回答内容"}}]}

        pairs, errs = di.synthesize_pairs(DictTeacher(), ["主题一"], per_topic=2,
                                         styles=[("单一风格", "请解释 {topic}")])
        self.assertEqual(errs, [])
        self.assertEqual(len(pairs), 2)
        self.assertTrue(all(p[0] == "请解释 主题一" for p in pairs))
        self.assertEqual(pairs[0][1], "字典格式的教师回答内容")

    def test_teacher_error_collected(self):
        class BadTeacher:
            def chat(self, messages, **kw):
                raise RuntimeError("boom")

        pairs, errs = di.synthesize_pairs(BadTeacher(), ["主题"], per_topic=1)
        self.assertEqual(pairs, [])
        self.assertEqual(len(errs), 1)
        self.assertIn("boom", errs[0])
        with self.assertRaises(di.DistillError):
            di.synthesize_pairs(None, ["主题"])


# ============================================================================ 蒸馏主流程（真实自研模型 + 假训练器）
class DistillPipelineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.sd = self.tmp / "sm"
        self.cfg = {"_config_path": str(self.tmp / "config.json"),
                    "selfmodel": {"store_dir": str(self.sd), "rollback_tolerance": 1e-3,
                                  "train": {"steps": 4, "batch": 2, "lr": 0.002, "log_every": 100}}}
        self.pairs_file = self.tmp / "teacher.jsonl"
        rows = [{"user": f"蒸馏问题 {i}：请解释概念 {i}", "assistant": f"蒸馏答案 {i}：这是教师模型给出的完整解释，用于增强自研小模型。"}
                for i in range(12)]
        self.pairs_file.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_dry_run_writes_nothing(self):
        rec = di.distill_data(self.cfg, sources=[self.pairs_file], dry_run=True)
        self.assertEqual(rec["status"], "dry_run")
        self.assertEqual(rec["report"]["loaded"], 12)
        self.assertEqual(rec["report"]["new_pairs"], 12)
        self.assertEqual(rec["added_pairs"], 0)
        self.assertFalse((self.sd / "conversations.jsonl").exists())
        self.assertFalse((self.sd / "model.npz").exists())
        self.assertTrue(di.distill_summary_lines(rec))

    def test_no_data_when_all_duplicates_or_empty(self):
        rec = di.distill_data(self.cfg, sources=[self.tmp / "missing.jsonl"], dry_run=False)
        self.assertEqual(rec["status"], "no_data")
        self.assertIn("没有可用", rec.get("message", ""))
        self.assertTrue(rec["report"]["errors"])
        # 已有语料去重
        rec1 = di.distill_data(self.cfg, sources=[self.pairs_file], dry_run=True)
        self.assertEqual(rec1["report"]["new_pairs"], 12)
        corpus_mod.collect_dialogue(self.sd / "conversations.jsonl", "蒸馏问题 0：请解释概念 0", "蒸馏答案 0：这是教师模型给出的完整解释，用于增强自研小模型。", source="test")
        rec2 = di.distill_data(self.cfg, sources=[self.pairs_file], dry_run=True)
        self.assertEqual(rec2["report"]["new_pairs"], 11)
        self.assertEqual(rec2["report"]["dropped_against_store"], 1)

    def test_distill_with_fake_trainer_promotes_and_records(self):
        calls = []

        def fake_trainer(cfg, **kw):
            calls.append(kw)
            return {"val_loss": 0.001, "train_loss": 0.01, "params": 117568, "pairs": 50}

        rec = di.distill_data(self.cfg, sources=[self.pairs_file], steps=7, trainer=fake_trainer, verbose=False)
        self.assertEqual(rec["status"], "promoted")
        self.assertEqual(rec["added_pairs"], 12)
        self.assertEqual(rec["new_val"], 0.001)
        self.assertEqual(calls[0]["steps"], 7)
        self.assertEqual(corpus_mod.count_conversations(self.sd / "conversations.jsonl"), 12)
        lines = (self.sd / "conversations.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(lines[0])["source"], "distill:file")
        hist = ev.read_history(self.sd, limit=5)
        self.assertEqual(hist[-1]["kind"], "distill")
        self.assertEqual(hist[-1]["status"], "promoted")
        backups = [d for d in (self.sd / "backups").iterdir() if d.is_dir() and d.name.startswith("distill-")]
        self.assertTrue(backups)

    def test_distill_with_synthesis_and_max_pairs(self):
        t = _Teacher()
        rec = di.distill_data(self.cfg, synthesize_topics=["线性代数", "概率论"], router=t, pairs_per_topic=2,
                              dry_run=True, max_new_pairs=3)
        self.assertEqual(rec["status"], "dry_run")
        self.assertEqual(rec["synthesized"], 4)
        self.assertEqual(rec["report"]["new_pairs"], 3)   # max_new_pairs 截断
        self.assertEqual(len(t.calls), 4)
        # 无 router 时记录错误但不崩
        rec2 = di.distill_data(self.cfg, synthesize_topics=["主题"], router=None, dry_run=True)
        self.assertEqual(rec2["synthesized"], 0)
        self.assertTrue(any("router" in e for e in rec2["report"]["errors"]))

    def test_rollback_when_val_worse(self):
        # 先让本地有一份真实模型（从内置种子复制）
        tr.seed_from_builtin(self.cfg)
        self.assertTrue((self.sd / "model.npz").is_file())
        before = (self.sd / "model.npz").read_bytes()

        def worse_trainer(cfg, **kw):
            (self.sd / "model.npz").write_bytes(b"corrupted-candidate")
            return {"val_loss": 99.0, "train_loss": 9.0}

        rec = di.distill_data(self.cfg, sources=[self.pairs_file], steps=5, trainer=worse_trainer)
        self.assertEqual(rec["status"], "rolled_back")
        self.assertEqual((self.sd / "model.npz").read_bytes(), before)
        self.assertEqual(ev.read_history(self.sd, limit=3)[-1]["status"], "rolled_back")

    def test_train_error_restores_backup(self):
        tr.seed_from_builtin(self.cfg)
        before = (self.sd / "model.npz").read_bytes()

        def bad_trainer(cfg, **kw):
            (self.sd / "model.npz").write_bytes(b"half-written")
            raise RuntimeError("oom")

        rec = di.distill_data(self.cfg, sources=[self.pairs_file], steps=5, trainer=bad_trainer)
        self.assertEqual(rec["status"], "train_error")
        self.assertIn("oom", rec["error"])
        self.assertEqual((self.sd / "model.npz").read_bytes(), before)

    def test_real_training_integration(self):
        if not tr.model_exists(self.cfg):
            self.skipTest("无内置预训练模型可续训")
        rec = di.distill_data(self.cfg, sources=[self.pairs_file], steps=3, verbose=False)
        self.assertIn(rec["status"], ("promoted", "rolled_back"))
        self.assertEqual(rec["added_pairs"], 12)
        meta = json.loads((self.sd / "meta.json").read_text(encoding="utf-8"))
        self.assertTrue(meta.get("val_loss") is not None)
        self.assertEqual(corpus_mod.count_conversations(self.sd / "conversations.jsonl"), 12)
        # 模型仍可加载推理
        _, tok = tr.load_model(self.cfg)
        self.assertGreater(tok.vocab_size, 260)


# ============================================================================ 书库索引
QUANTUM = ("量子计算导论\n\n第一章 量子比特\n量子比特是量子计算的基本信息单元，可以处于 0 和 1 的叠加态。"
           "量子纠缠让两个量子比特产生关联，量子门对叠加态进行幺正变换。Shor 算法能在多项式时间分解大整数。\n\n"
           "第二章 退相干\n退相干来自环境噪声，需要量子纠错码保护逻辑量子比特。")
COOKING = ("家常菜谱\n\n第一章 红烧肉\n红烧肉需要五花肉、冰糖、生抽和老抽，小火慢炖四十分钟，收汁后色泽红亮。\n\n"
           "第二章 番茄炒蛋\n番茄炒蛋先炒鸡蛋再炒番茄，加少许盐和糖提鲜。")
GARDEN = ("园艺手册\n\n第一章 月季修剪\n月季在冬季休眠期重剪，保留壮枝，春季施有机肥可以促进开花。\n\n"
          "第二章 多肉养护\n多肉植物喜欢充足光照和透气颗粒土，浇水遵循干透浇透原则。")


class BookLibTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.books_dir = self.tmp / "books"
        self.books_dir.mkdir()
        (self.books_dir / "01_quantum.txt").write_text(QUANTUM, encoding="utf-8")
        (self.books_dir / "02_cooking.md").write_text("# " + COOKING, encoding="utf-8")
        (self.books_dir / "03_garden.txt").write_text(GARDEN, encoding="utf-8")
        (self.books_dir / "ignore.xyz").write_text("not a book", encoding="utf-8")
        self.index = bl.BookIndex(self.tmp / "idx" / "index.sqlite3", chunk_size=180, chunk_overlap=30, top_k=3)

    def tearDown(self):
        self._tmp.cleanup()

    def test_add_directory_incremental_and_stats(self):
        s1 = self.index.add_directory(self.books_dir)
        self.assertEqual(s1["found"], 3)             # ignore.xyz 被忽略
        self.assertEqual(s1["added"], 3)
        self.assertEqual(s1["skipped"], 0)
        self.assertEqual(s1["total_books"], 3)
        self.assertGreaterEqual(s1["total_chunks"], 3)
        s2 = self.index.add_directory(self.books_dir)
        self.assertEqual(s2["added"], 0)
        self.assertEqual(s2["skipped"], 3)
        # 新增一本 → 只导入新的
        (self.books_dir / "04_extra.txt").write_text("机器学习基础：监督学习使用带标签数据训练模型，无监督学习发现数据结构。", encoding="utf-8")
        s3 = self.index.add_directory(self.books_dir)
        self.assertEqual(s3["added"], 1)
        self.assertEqual(s3["skipped"], 3)
        self.assertEqual(s3["total_books"], 4)
        # 修改一本 → 重新导入（替换旧数据，不新增书）
        p = self.books_dir / "03_garden.txt"
        p.write_text(GARDEN + "\n\n第三章 堆肥\n厨余堆肥需要碳氮比平衡并定期翻堆。", encoding="utf-8")
        os.utime(p, (time.time() + 5, time.time() + 5))
        s4 = self.index.add_directory(self.books_dir)
        self.assertEqual(s4["added"], 1)
        self.assertEqual(s4["skipped"], 3)
        self.assertEqual(s4["total_books"], 4)
        st = self.index.stats()
        self.assertEqual(st["books"], 4)
        self.assertGreater(st["postings"], 0)
        self.assertGreater(st["terms"], 0)
        self.assertEqual(st["capacity_target_books"], 5000)
        self.assertGreater(st["projected_postings_at_target"], st["postings"])
        self.assertAlmostEqual(st["index_size_mb"] >= 0, True)
        books = self.index.list_books()
        self.assertEqual(len(books), 4)
        titles = {b["title"] for b in books}
        self.assertIn("01_quantum", titles)

    def test_search_returns_matching_book_with_fields(self):
        self.index.add_directory(self.books_dir)
        rs = self.index.search("量子纠缠 量子比特", top_k=3)
        self.assertTrue(rs)
        top = rs[0]
        self.assertEqual(top["title"], "01_quantum")
        for key in ("score", "bm25", "vector", "doc_id", "title", "chunk_id", "chunk_index", "text", "section", "page"):
            self.assertIn(key, top)
        self.assertGreater(top["score"], 0)
        self.assertIn("量子", top["text"])
        self.assertEqual(len(self.index.search("红烧肉 冰糖", top_k=1)), 1)
        self.assertEqual(self.index.search("红烧肉 冰糖", top_k=1)[0]["title"], "02_cooking")
        self.assertEqual(self.index.search("月季 修剪", top_k=1)[0]["title"], "03_garden")
        self.assertEqual(self.index.search("完全不存在的外星词汇xyzzy"), [])
        self.assertEqual(self.index.search(""), [])
        # 停用词组成的查询不崩
        self.assertIsInstance(self.index.search("的 了 是"), list)

    def test_answer_offline_extractive_with_citations(self):
        self.index.add_directory(self.books_dir)
        out = bl.answer("量子纠缠和量子比特有什么关系？", self.index, llm=None)
        self.assertEqual(out["mode"], "extractive")
        self.assertTrue(out["citations"])
        self.assertEqual(out["citations"][0]["title"], "01_quantum")
        self.assertIn("01_quantum", out["books"])
        self.assertTrue(out["answer"])
        # 空索引
        empty = bl.BookIndex(self.tmp / "empty_idx.sqlite3")
        out2 = bl.answer("任何问题", empty)
        self.assertEqual(out2["mode"], "empty")
        with self.assertRaises(bl.BookError):
            bl.answer("", self.index)

    def test_answer_with_llm_callable(self):
        self.index.add_directory(self.books_dir)
        seen = {}

        def fake_llm(messages, model=None, max_tokens=None):
            seen["messages"] = messages
            return "根据书籍片段，量子比特可以处于叠加态 [1]。"

        out = bl.answer("什么是量子比特", self.index, llm=fake_llm)
        self.assertEqual(out["mode"], "llm")
        self.assertIn("[1]", out["answer"])
        self.assertIn("01_quantum", seen["messages"][1]["content"])

    def test_remove_and_add_text_replacement(self):
        self.index.add_directory(self.books_dir)
        books = {b["title"]: b for b in self.index.list_books()}
        qid = books["01_quantum"]["book_id"]
        self.assertTrue(self.index.remove_book(qid))
        self.assertFalse(self.index.remove_book(qid))
        self.assertEqual(self.index.stats()["books"], 2)
        self.assertTrue(all(r["title"] != "01_quantum" for r in self.index.search("量子比特", top_k=5)))
        # 同 source 的 add_text 覆盖而非重复
        r1 = self.index.add_text("第一版内容：古希腊哲学讨论苏格拉底与柏拉图。", "哲学笔记", source="note:philosophy")
        r2 = self.index.add_text("第二版内容：古希腊哲学还讨论亚里士多德的形式逻辑。", "哲学笔记", source="note:philosophy")
        self.assertEqual(r1["book_id"], r2["book_id"])
        self.assertEqual(self.index.stats()["books"], 3)
        hit = self.index.search("亚里士多德 形式逻辑", top_k=1)
        self.assertEqual(hit[0]["doc_id"], r2["book_id"])
        with self.assertRaises(bl.BookError):
            self.index.add_text("   ", "空书")
        with self.assertRaises(bl.BookError):
            self.index.add_file(self.tmp / "no_such.pdf")

    def test_add_file_with_title_and_books_from_config(self):
        rec = self.index.add_file(self.books_dir / "01_quantum.txt", title="量子计算（覆盖标题）")
        self.assertEqual(rec["title"], "量子计算（覆盖标题）")
        self.assertEqual(self.index.stats()["books"], 1)
        cfg = {"_config_path": str(self.tmp / "config.json"),
               "books": {"index_path": str(self.tmp / "cfg_idx" / "index.sqlite3"), "chunk_size": 200, "top_k": 2}}
        idx2 = bl.books_from_config(cfg)
        self.assertEqual(idx2.path, (self.tmp / "cfg_idx" / "index.sqlite3").resolve())
        self.assertEqual(idx2.top_k, 2)
        self.assertEqual(bl.books_cfg(cfg)["capacity_target_books"], 5000)

    def test_scale_many_books_two_stage_retrieval(self):
        # 60 本小书（6 个主题各 10 本），验证倒排粗筛 + 块精排能找到唯一关键词对应书
        d = self.tmp / "scale"
        d.mkdir()
        topics = ["量子", "烹饪", "园艺", "天文", "音乐", "地理"]
        for i in range(60):
            t = topics[i % len(topics)]
            text = f"{t}专题第{i}册。\n" + "。".join(f"{t}知识条目{i}_{j}描述{('关于' + t + '的内容')}" for j in range(25)) + "。"
            if i == 37:
                text += "\n特别章节：齐柏林飞艇的独特密码词条孔雀石共振。"
            (d / f"book_{i:03d}.txt").write_text(text, encoding="utf-8")
        idx = bl.BookIndex(self.tmp / "scale_idx.sqlite3", chunk_size=200, chunk_overlap=30, candidates=6)
        s = idx.add_directory(d)
        self.assertEqual(s["added"], 60)
        self.assertEqual(idx.stats()["books"], 60)
        t0 = time.time()
        rs = idx.search("孔雀石共振 齐柏林飞艇", top_k=3)
        elapsed = time.time() - t0
        self.assertTrue(rs)
        self.assertEqual(rs[0]["title"], "book_037")
        self.assertLess(elapsed, 5.0)


# ============================================================================ CLI
class Cli013Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.books_dir = self.tmp / "books"
        self.books_dir.mkdir()
        (self.books_dir / "quantum.txt").write_text(QUANTUM, encoding="utf-8")
        (self.books_dir / "cooking.txt").write_text(COOKING, encoding="utf-8")
        self.cfg = self.tmp / "config.json"
        self.cfg.write_text(json.dumps({
            "_config_path": str(self.cfg),
            "books": {"index_path": str(self.tmp / "idx" / "index.sqlite3"), "chunk_size": 200, "top_k": 3},
            "selfmodel": {"store_dir": str(self.tmp / "sm"), "train": {"steps": 3, "batch": 2, "lr": 0.002, "log_every": 100}},
        }, ensure_ascii=False), encoding="utf-8")
        self.pairs = self.tmp / "teacher.jsonl"
        rows = [{"user": f"CLI 蒸馏问题 {i}", "assistant": f"CLI 蒸馏答案 {i}：教师模型提供的详细解释内容。"} for i in range(6)]
        self.pairs.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")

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
        self.assertEqual(parser.parse_args(["selfmodel", "distill"]).sm_action, "distill")
        a = parser.parse_args(["selfmodel", "distill", "--file", "x.jsonl", "--topics", "a,b", "--pairs", "2", "--dry-run"])
        self.assertTrue(a.dry_run)
        self.assertEqual(a.pairs, 2)
        for act in ("add", "import", "search", "ask", "stats", "list", "remove"):
            self.assertEqual(parser.parse_args(["books", act]).bk_action, act)
        with self.assertRaises(SystemExit):
            parser.parse_args(["books", "nope"])

    def test_books_cli_flow(self):
        rc, out = self._run(["books", "stats", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["books"], 0)
        rc, out = self._run(["books", "add", str(self.books_dir), "--json"])
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual(d["added"], 2)
        self.assertEqual(d["total_books"], 2)
        rc, out = self._run(["books", "search", "量子比特 叠加态", "--top", "2", "--json"])
        self.assertEqual(rc, 0)
        rs = json.loads(out)["results"]
        self.assertTrue(rs)
        self.assertEqual(rs[0]["title"], "quantum")
        rc, out = self._run(["books", "ask", "量子比特是什么？", "--no-llm", "--json"])
        self.assertEqual(rc, 0)
        a = json.loads(out)
        self.assertEqual(a["mode"], "extractive")
        self.assertTrue(a["citations"])
        rc, out = self._run(["books", "list", "--json"])
        self.assertEqual(len(json.loads(out)["books"]), 2)
        bid = json.loads(out)["books"][0]["book_id"]
        rc, out = self._run(["books", "remove", bid, "--json"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["removed"])
        rc, out = self._run(["books", "stats"])
        self.assertEqual(rc, 0)
        self.assertIn("书库", out)
        rc, out = self._run(["books", "search"])
        self.assertEqual(rc, 1)
        self.assertIn("错误", out)

    def test_selfmodel_distill_cli_dry_run_and_real(self):
        rc, out = self._run(["selfmodel", "distill"])
        self.assertEqual(rc, 1)
        self.assertIn("错误", out)
        rc, out = self._run(["selfmodel", "distill", "--file", str(self.pairs), "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        rec = json.loads(out)
        self.assertEqual(rec["status"], "dry_run")
        self.assertEqual(rec["report"]["new_pairs"], 6)
        self.assertFalse((self.tmp / "sm" / "conversations.jsonl").exists())
        # 非 json 文本输出
        rc, out = self._run(["selfmodel", "distill", "--file", str(self.pairs), "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("dry_run", out)
        self.assertIn("蒸馏", out)
        # 真实续训（若环境有内置模型则完成训练；否则返回 train_error 或 no_data 均不算崩溃）
        if tr.model_exists({"_config_path": str(self.tmp / "x.json"), "selfmodel": {"store_dir": str(self.tmp / "sm2")}}):
            rc, out = self._run(["selfmodel", "distill", "--file", str(self.pairs), "--steps", "3", "--json"])
            self.assertEqual(rc, 0)
            rec2 = json.loads(out)
            self.assertIn(rec2["status"], ("promoted", "rolled_back"))
            self.assertEqual(rec2["added_pairs"], 6)

    def test_selfmodel_distill_cli_topics_without_router(self):
        # --topics 但 --no-router：不合成、无数据 → no_data；不应崩溃
        rc, out = self._run(["selfmodel", "distill", "--topics", "主题一,主题二", "--no-router", "--dry-run", "--json"])
        self.assertEqual(rc, 0)
        rec = json.loads(out)
        self.assertEqual(rec["status"], "dry_run")
        self.assertEqual(rec["synthesized"], 0)


if __name__ == "__main__":
    unittest.main()