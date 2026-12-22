"""0.11.0：自研 AI 模型（amika_ng.selfmodel）+ 独立学术 / 独立科研（amika_ng.research）自检。"""
from __future__ import annotations

import contextlib
import csv
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import amika_ng  # noqa: F401  （先加载私有运行时，再导入 numpy）
import numpy as np

from amika_ng import __version__
from amika_ng.backends.base import BackendUnavailable, ChatResult
from amika_ng.config import DEFAULT_CONFIG
from amika_ng.selfmodel import (SelfLM, SelfModelBackend, SelfTokenizer, AmikaBrain, looks_coherent,
                                should_try_self)
from amika_ng.selfmodel import corpus as sm_corpus, evolve as ev, train as tr
from amika_ng.selfmodel.brain import last_user_text

TINY_MODEL = {"d_model": 16, "n_layers": 1, "n_heads": 2, "d_ff": 32, "max_seq": 48}


@contextlib.contextmanager
def _builtin_disabled():
    """临时禁用随程序附带的预训练模型回退（测试“未训练 → 不可用”路径用）。"""
    prev = os.environ.get("AMIKA_SELFMODEL_BUILTIN")
    os.environ["AMIKA_SELFMODEL_BUILTIN"] = ""
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("AMIKA_SELFMODEL_BUILTIN", None)
        else:
            os.environ["AMIKA_SELFMODEL_BUILTIN"] = prev


def _tiny_cfg(tmp, **sc_extra):
    sc = {
        "enabled": True, "mode": "complement", "store_dir": str(Path(tmp) / "selfmodel"),
        "collect_data": True, "auto_evolve": True, "auto_evolve_every": 10, "auto_evolve_steps": 10,
        "model": dict(TINY_MODEL),
        "train": {"batch": 4, "lr": 0.01, "merges": 30, "steps": 24, "seed": 7, "log_every": 100},
    }
    sc.update(sc_extra)
    return {"_config_path": str(Path(tmp) / "config.json"), "selfmodel": sc,
            "research": {"enabled": True, "store_dir": str(Path(tmp) / "research"),
                         "online_search": False, "max_sources": 2}}


class _FakeRouter:
    def __init__(self, content="你好呀，我是艾米卡～", model="fake-big-model"):
        self.content = content
        self.model = model
        self.seen = []

    def chat(self, messages, **kw):
        self.seen.append(messages)
        return SimpleNamespace(content=self.content, model=self.model)


class _FakeCompanion:
    def __init__(self):
        self.calls = []
        self.state = SimpleNamespace(set_expression=lambda e: self.calls.append(("expr", e)))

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
    def __init__(self):
        self.items = []

    def add_memory(self, content, **kw):
        self.items.append({"content": content, **kw})
        return len(self.items)

    def search(self, query, k=8, **kw):
        return [{"content": it["content"]} for it in self.items][:k]

    def close(self):
        pass


# ============================================================================ 分词器 / 模型
class TokenizerAndModelTests(unittest.TestCase):
    def test_tokenizer_roundtrip_and_save_load(self):
        tok = SelfTokenizer()
        texts = ["你好，我是艾米卡，一条银色的中国龙女。", "Привет! Как дела?", "Hello world, I am Amika."]
        tok.train(texts * 20, vocab_size=SelfTokenizer().base_vocab + 40, min_pair_count=1)
        self.assertGreater(tok.vocab_size, tok.base_vocab)
        for t in texts:
            ids = tok.encode(t)
            self.assertTrue(all(0 <= i < tok.vocab_size for i in ids))
            self.assertEqual(tok.decode(ids), t)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "tok.json"
            tok.save(p)
            tok2 = SelfTokenizer.load(p)
            self.assertEqual(tok2.vocab_size, tok.vocab_size)
            self.assertEqual(tok2.encode(texts[0]), tok.encode(texts[0]))

    def test_numeric_gradient_check(self):
        cfg = {"vocab_size": 13, "d_model": 8, "n_layers": 2, "n_heads": 2, "d_ff": 12, "max_seq": 16}
        m = SelfLM(cfg, seed=7, dtype=np.float64)
        rng = np.random.default_rng(3)
        ids = rng.integers(0, 13, size=(2, 6))
        tg = rng.integers(0, 13, size=(2, 6))
        tg[0, 0] = -100
        loss, grads = m.loss_and_grads(ids, tg)
        self.assertTrue(np.isfinite(loss) and loss > 0)
        worst = 0.0
        for name in m.params:
            flat = grads[name].ravel()
            for idx in rng.choice(flat.size, size=min(4, flat.size), replace=False):
                eps = 1e-6
                orig = m.params[name].copy()
                m.params[name].flat[idx] += eps
                lp, _ = m.loss_and_grads(ids, tg)
                m.params[name].flat[idx] = orig.flat[idx] - eps
                lm, _ = m.loss_and_grads(ids, tg)
                m.params[name] = orig
                num = (lp - lm) / (2 * eps)
                ana = float(flat[idx])
                worst = max(worst, abs(num - ana) / max(1e-8, abs(num) + abs(ana)))
        self.assertLess(worst, 1e-3)

    def test_kv_cache_matches_full_forward_and_sampling(self):
        m = SelfLM({"vocab_size": 33, "d_model": 12, "n_layers": 2, "n_heads": 2, "d_ff": 16, "max_seq": 24}, seed=1)
        prompt = [1, 2, 3, 4, 5, 6, 7, 8]
        full = m.forward(np.array([prompt]))
        cache = m._new_cache(1)
        m.forward(np.array([prompt[:4]]), cache=cache, start_pos=0)
        steps = []
        for i, tok in enumerate(prompt[4:]):
            lg = m.forward(np.array([[tok]]), cache=cache, start_pos=4 + i)
            steps.append(lg[0, -1])
        self.assertLess(float(np.max(np.abs(full[0, -len(steps):] - np.array(steps)))), 1e-4)
        # 贪心解码（temperature=0）确定性；KV cache 生成与全量重算一致
        g1 = m.generate([1, 2, 3, 4], max_new_tokens=6, temperature=0.0, top_k=1, seed=5)
        g2 = m.generate([1, 2, 3, 4], max_new_tokens=6, temperature=0.0, top_k=1, seed=9)
        self.assertEqual(g1["new_ids"], g2["new_ids"])
        self.assertEqual(len(g1["new_ids"]), 6)
        self.assertTrue(all(-1e4 < x <= 0.0 for x in g1["logprobs"]))
        self.assertTrue(any(x < 0.0 for x in g1["logprobs"]))
        # 存档往返
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "m.npz"
            m.save(p, extra_meta={"note": "unit"})
            m2 = SelfLM.load(p)
            self.assertEqual(m2.n_params, m.n_params)
            self.assertEqual(float(np.max(np.abs(m.forward(np.array([prompt])) - m2.forward(np.array([prompt]))))), 0.0)

    def test_selfmodel_is_original_numpy_implementation(self):
        base = Path(amika_ng.__file__).parent / "selfmodel"
        combined = "\n".join(p.read_text(encoding="utf-8") for p in sorted(base.glob("*.py")))
        self.assertIn("import numpy as np", combined)
        for forbidden in ("import torch", "from torch", "import transformers", "from transformers",
                          "import tensorflow", "import llama_cpp", "from llama_cpp", "import onnxruntime"):
            self.assertNotIn(forbidden, combined)


class TrainedFixture(unittest.TestCase):
    """类级别训练一次极小模型（24 步）供后端/大脑/助手测试复用。"""

    tmp = None
    cfg = None

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="amika_sm_")
        cls.cfg = _tiny_cfg(cls.tmp)
        cls.summary = tr.train_from_config(cls.cfg, verbose=False)
        cls.dir = cls.cfg["selfmodel"]["store_dir"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _cfg(self):
        return json.loads(json.dumps(self.cfg))

    def test_train_writes_files_and_val_loss_finite(self):
        s = self.summary
        for key in ("model_path", "tokenizer_path", "params", "vocab_size", "val_loss", "train_loss"):
            self.assertIn(key, s)
        self.assertTrue(Path(s["model_path"]).is_file())
        self.assertTrue(Path(s["tokenizer_path"]).is_file())
        self.assertTrue(Path(self.dir, "meta.json").is_file())
        self.assertTrue(np.isfinite(s["val_loss"]))
        self.assertTrue(tr.model_exists(self._cfg()))
        self.assertLess(s["val_loss"], 12.0)
        m, tok = tr.load_model(self._cfg())
        self.assertEqual(tok.vocab_size, s["vocab_size"])
        self.assertEqual(m.n_params, s["params"])

    def test_backend_unavailable_without_model(self):
        with _builtin_disabled(), tempfile.TemporaryDirectory() as tmp:
            be = SelfModelBackend("amika", {"store_dir": tmp})
            st = be.status()
            self.assertFalse(st["loaded"])
            with self.assertRaises(BackendUnavailable):
                be.chat([{"role": "user", "content": "你好"}])

    def test_builtin_fallback_loads_pretrained(self):
        with tempfile.TemporaryDirectory() as tmp:
            bdir = Path(tmp) / "builtin"
            bdir.mkdir()
            for name in ("model.npz", "tokenizer.json", "meta.json"):
                shutil.copy2(Path(self.dir) / name, bdir / name)
            prev = os.environ.get("AMIKA_SELFMODEL_BUILTIN")
            os.environ["AMIKA_SELFMODEL_BUILTIN"] = str(bdir)
            try:
                store = Path(tmp) / "empty_store"
                be = SelfModelBackend("amika", {"store_dir": str(store), "max_new_tokens": 6})
                st = be.status()
                self.assertTrue(st["loaded"], st.get("last_error"))
                self.assertEqual(Path(st["loaded_from"]), bdir)
                self.assertTrue(tr.model_exists({"selfmodel": {"store_dir": str(store)}}))
                res = be.chat([{"role": "user", "content": "你好"}], max_tokens=6, temperature=0.0)
                self.assertTrue(res.content)
                be.close()
                # 续训会把内置模型复制进数据目录，后续进化写副本而不是改程序自带模型
                cfg = {"selfmodel": {"store_dir": str(store), "model": dict(TINY_MODEL)}}
                self.assertTrue(tr.seed_from_builtin(cfg))
                self.assertTrue((store / "model.npz").is_file())
                self.assertFalse(tr.seed_from_builtin(cfg))  # 已有模型时不覆盖
                be2 = SelfModelBackend("amika", {"store_dir": str(store), "max_new_tokens": 6})
                self.assertEqual(Path(be2.status()["loaded_from"]), store)
                be2.close()
            finally:
                if prev is None:
                    os.environ.pop("AMIKA_SELFMODEL_BUILTIN", None)
                else:
                    os.environ["AMIKA_SELFMODEL_BUILTIN"] = prev

    def test_backend_protocol_after_train(self):
        be = SelfModelBackend("amika", {"store_dir": self.dir, "max_new_tokens": 12}, full_config=self._cfg())
        st = be.status()
        self.assertTrue(st["loaded"], st.get("last_error"))
        self.assertEqual(st["type"], "amika_self")
        self.assertEqual(st["params"], self.summary["params"])
        models = be.list_models()
        self.assertTrue(any(m.get("id") == be.model_id for m in models))
        self.assertTrue(be.owns_model(be.model_id))
        self.assertTrue(be.owns_model("amika"))
        self.assertFalse(be.owns_model("gpt-4o"))
        info = be.model_info(be.model_id)
        self.assertEqual(info["status"]["params"], self.summary["params"])
        self.assertEqual(info["id"], be.model_id)
        self.assertIsNone(be.model_info("not-mine"))
        res = be.chat([{"role": "user", "content": "你好"}], max_tokens=8, temperature=0.0, seed=1)
        self.assertIsInstance(res, ChatResult)
        self.assertTrue(res.content)
        self.assertEqual(res.model, be.model_id)
        self.assertEqual(res.raw.get("source"), "amika_self")
        chunks = list(be.stream_chat([{"role": "user", "content": "你好"}], max_tokens=8, temperature=0.0, seed=1))
        self.assertTrue(chunks and chunks[-1].done)
        self.assertEqual("".join(c.delta for c in chunks if not c.done), res.content)
        out = be.answer("你好", max_new_tokens=6, temperature=0.0, seed=2)
        self.assertIn("text", out)
        self.assertIn("mean_logprob", out)
        be.close()

    def test_brain_modes(self):
        sc = self._cfg()["selfmodel"]
        # remote：永远走 router
        r = _FakeRouter()
        b = AmikaBrain(self._cfg(), router=r, backend=SelfModelBackend("amika", sc, full_config=self._cfg()))
        b.sc["mode"] = "remote"
        res = b.chat([{"role": "user", "content": "你好"}])
        self.assertEqual(res.content, r.content)
        self.assertEqual(len(r.seen), 1)

        # complement：复杂请求直接升级给 router
        r2 = _FakeRouter("这是大模型的回答")
        b2 = AmikaBrain(self._cfg(), router=r2, backend=SelfModelBackend("amika", sc, full_config=self._cfg()))
        res2 = b2.chat([{"role": "user", "content": "帮我写一段排序算法代码"}])
        self.assertEqual(res2.content, "这是大模型的回答")
        self.assertEqual(len(r2.seen), 1)
        self.assertGreaterEqual(b2.stats["calls"], 1)

        st = b2.status()
        self.assertEqual(st["mode"], "complement")
        self.assertTrue(st["self_ready"])
        self.assertIn("backend", st)
        b.backend.close()
        b2.backend.close()

    def test_brain_self_accept_and_escalate_with_stub(self):
        class _StubBackend(SelfModelBackend):
            def __init__(self, out):
                super().__init__("stub", {"store_dir": self_dir})
                self._out = out

            def status(self):
                return {"loaded": True, "params": 1, "model_id": "amika-tiny-1"}

            def answer(self, user_text, **kw):
                return dict(self._out)

        self_dir = tempfile.mkdtemp(prefix="amika_stub_")
        self.addCleanup(shutil.rmtree, self_dir, True)
        good = {"text": "我是艾米卡，一条银色的中国龙女，很高兴见到你。", "mean_logprob": -0.1, "tokens": 12,
                "latency_ms": 1, "finish": "stop"}
        cfg = {"_config_path": os.path.join(self_dir, "config.json"),
               "selfmodel": {"enabled": True, "mode": "own", "store_dir": self_dir, "upgrade_logprob": -0.55}}
        r = _FakeRouter("大模型兜底")
        b = AmikaBrain(cfg, router=r, backend=_StubBackend(good))
        res = b.chat([{"role": "user", "content": "你好呀"}])
        self.assertEqual(res.raw.get("source"), "amika_self")
        self.assertEqual(len(r.seen), 0)
        self.assertIn("艾米卡", res.content)

        bad = dict(good, text="asdkjqwoeiruqwoeiruqwoeiru", mean_logprob=-2.0)
        r2 = _FakeRouter("大模型兜底回答")
        b2 = AmikaBrain(cfg, router=r2, backend=_StubBackend(bad))
        res2 = b2.chat([{"role": "user", "content": "你好呀"}])
        self.assertEqual(res2.content, "大模型兜底回答")
        self.assertEqual(len(r2.seen), 1)
        self.assertGreaterEqual(b2.stats["escalated"], 1)
        logf = Path(self_dir) / "research_log.jsonl"
        self.assertTrue(logf.is_file())
        rec = json.loads(logf.read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(rec["user"], "你好呀")

        # 没有 router 时，低置信度但仍有文本 → 用自研文本兜底，不抛异常
        b3 = AmikaBrain(cfg, router=None, backend=_StubBackend(dict(good, mean_logprob=-3.0, text="嗯，我在呢，小主人。")))
        res3 = b3.chat([{"role": "user", "content": "在吗"}])
        self.assertEqual(res3.raw.get("source"), "amika_self")

        # 无 router 且输出为空 → BackendUnavailable
        b4 = AmikaBrain(cfg, router=None, backend=_StubBackend({"text": "", "mean_logprob": -9.0, "tokens": 0}))
        with self.assertRaises(BackendUnavailable):
            b4.chat([{"role": "user", "content": "在吗"}])

    def test_heuristics(self):
        self.assertTrue(should_try_self("你好"))
        self.assertTrue(should_try_self("在吗？"))
        self.assertFalse(should_try_self("帮我写一段 Python 代码"))
        self.assertFalse(should_try_self("翻译下面这段话"))
        self.assertFalse(should_try_self("x" * 200))
        self.assertFalse(should_try_self("123456789"))
        self.assertTrue(looks_coherent("我是艾米卡，一条银色的中国龙女。"))
        self.assertFalse(looks_coherent(""))
        self.assertFalse(looks_coherent("啊啊啊啊啊啊啊啊啊啊啊啊啊"))
        self.assertFalse(looks_coherent("x" * 420))
        lex = sm_corpus.build_lexicon()
        self.assertFalse(looks_coherent("qwrtypsdfghjkl zxcvbnmqwrty", lex))
        self.assertEqual(last_user_text([{"role": "system", "content": "s"}, {"role": "user", "content": "问题"},
                                         {"role": "assistant", "content": "a"}, {"role": "user", "content": "最后"}]),
                         "最后")

    def test_assistant_integration(self):
        from amika_ng.pet_assistant import PetAssistant

        class _SB:
            def __init__(self, text):
                self.text = text

            def chat(self, *a, **k):
                return {"ok": True, "text": self.text, "model": "fake-big-model", "source": "router",
                        "raw": {"source": "router"}, "multimodal": False, "modalities": [],
                        "memory_hits": [], "perception": None}

            def status(self):
                return {"enabled": True, "capabilities": []}

            def close(self):
                pass

        cfg = self._cfg()
        cfg["live2d"] = {"max_history": 4}
        cfg["pet"] = {"auto_speak": False}
        comp, r, mem = _FakeCompanion(), _FakeRouter("你好呀，小主人，我是艾米卡。"), _FakeMemory()
        a = PetAssistant(cfg, companion=comp, router=r, memory=mem, auto_speak=False,
                         superbody=_SB("你好呀，小主人，我是艾米卡。"))
        self.assertIsNotNone(a.brain)
        res = a.handle("你好")
        self.assertTrue(res["ok"])
        self.assertEqual(res["kind"], "chat")
        self.assertEqual(res["source"], "router")
        self.assertEqual(res["model"], "fake-big-model")
        conv = Path(self.dir) / "conversations.jsonl"
        self.assertTrue(conv.is_file())
        self.assertEqual(sm_corpus.count_conversations(conv), 1)
        st = a.handle("/brain")
        self.assertEqual(st["kind"], "status")
        self.assertIn("自研模型", st["text"])
        self.assertIn("selfmodel", a.status())
        evres = a.handle("/evolve status")
        self.assertTrue(evres["ok"])
        a.close()

        # 没有 selfmodel 段 → 旧行为不变（brain=None，直接 router）
        r2 = _FakeRouter("旧路径回答")
        a2 = PetAssistant({}, companion=_FakeCompanion(), router=r2, memory=_FakeMemory(), auto_speak=False,
                          superbody=_SB("旧路径回答"))
        self.assertIsNone(a2.brain)
        res2 = a2.handle("你好")
        self.assertEqual(res2["text"], "旧路径回答")
        self.assertEqual(a2.handle("/brain")["kind"], "status")
        a2.close()

    def test_assistant_research_commands(self):
        from amika_ng.pet_assistant import PetAssistant
        cfg = self._cfg()
        cfg["research"] = {"enabled": False}
        cfg["pet"] = {"auto_speak": False}
        a = PetAssistant(cfg, companion=_FakeCompanion(), router=_FakeRouter(), memory=_FakeMemory(), auto_speak=False)
        r1 = a.handle("/research 短视频对注意力的影响")
        self.assertEqual(r1["kind"], "research")
        self.assertIn("禁用", r1["text"])
        r2 = a.handle("/paper " + "这是一篇论文的摘要。本文提出了一种新方法，实验表明准确率提升了 5%。")
        self.assertEqual(r2["kind"], "paper")
        self.assertIn("论文精读", r2["text"])
        a.close()

    def test_auto_evolve_threshold(self):
        from amika_ng.pet_assistant import PetAssistant
        cfg = self._cfg()
        cfg["selfmodel"]["auto_evolve_every"] = 1
        cfg["selfmodel"]["auto_evolve_steps"] = 1
        cfg["pet"] = {"auto_speak": False}
        a = PetAssistant(cfg, companion=_FakeCompanion(), router=_FakeRouter(), memory=_FakeMemory(), auto_speak=False)
        a._collect_dialogue("今天天气怎么样", "今天喀山多云，气温零下五度。")
        th = a.maybe_auto_evolve()
        self.assertIsNotNone(th)
        th.join(timeout=120)
        state = Path(self.dir, "evolve_state.json")
        self.assertTrue(state.is_file())
        data = json.loads(state.read_text(encoding="utf-8"))
        self.assertIn(data.get("last_status"), ("promoted", "rolled_back"))
        a.close()


# ============================================================================ 自进化
class EvolveTests(unittest.TestCase):
    def test_evolve_data_promote_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _tiny_cfg(tmp)
            sd = Path(cfg["selfmodel"]["store_dir"])
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "model.npz").write_bytes(b"orig-model")
            (sd / "tokenizer.json").write_text("{}", encoding="utf-8")
            (sd / "meta.json").write_text(json.dumps({"val_loss": 1.0}), encoding="utf-8")

            def worse(config, **kw):
                (sd / "meta.json").write_text(json.dumps({"val_loss": 1.5}), encoding="utf-8")
                (sd / "model.npz").write_bytes(b"worse-candidate")
                return {"val_loss": 1.5, "pairs": 10, "collected_pairs": 0, "train_loss": 1.2, "params": 123}

            rec = ev.evolve_data(cfg, steps=3, verbose=False, trainer=worse)
            self.assertEqual(rec["status"], "rolled_back")
            self.assertEqual((sd / "model.npz").read_bytes(), b"orig-model")  # 回滚后权重还原
            self.assertEqual(rec["prev_val"], 1.0)
            self.assertEqual(rec["new_val"], 1.5)

            def better(config, **kw):
                (sd / "meta.json").write_text(json.dumps({"val_loss": 0.8}), encoding="utf-8")
                (sd / "model.npz").write_bytes(b"better-candidate")
                return {"val_loss": 0.8, "pairs": 10, "collected_pairs": 2, "train_loss": 0.7, "params": 123}

            rec2 = ev.evolve_data(cfg, steps=3, verbose=False, trainer=better)
            self.assertEqual(rec2["status"], "promoted")
            meta = json.loads((sd / "meta.json").read_text(encoding="utf-8"))
            self.assertAlmostEqual(meta["val_loss"], 0.8)
            hist = ev.read_history(sd)
            self.assertEqual([h["status"] for h in hist][-2:], ["rolled_back", "promoted"])

    def test_evolve_data_train_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _tiny_cfg(tmp)

            def boom(config, **kw):
                raise RuntimeError("boom")

            rec = ev.evolve_data(cfg, steps=1, verbose=False, trainer=boom)
            self.assertEqual(rec["status"], "train_error")
            self.assertIn("boom", rec["error"])

    def test_code_edit_validation_apply_and_proposal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "amika_ng").mkdir()
            (root / "amika_ng" / "demo.py").write_text("def f():\n    return 1\n", encoding="utf-8")
            (root / "README.md").write_text("readme\n", encoding="utf-8")
            (root / "tests").mkdir()
            (root / "tests" / "test_demo.py").write_text(
                "from pathlib import Path\n\n\ndef test_demo():\n    text = Path('amika_ng/demo.py').read_text(encoding='utf-8')\n"
                "    assert 'return 2' in text or 'return 1' in text\n", encoding="utf-8")
            facts = ev.collect_repo_facts(root)
            self.assertIsInstance(facts, dict)

            good = [{"file": "amika_ng/demo.py", "find": "return 1", "replace": "return 2"}]
            self.assertEqual(ev.validate_edits(root, good), [])
            bad_path = [{"file": "README.md", "find": "readme", "replace": "x"}]
            self.assertTrue(ev.validate_edits(root, bad_path))
            escape = [{"file": "amika_ng/../evil.py", "find": "a", "replace": "b"}]
            self.assertTrue(ev.validate_edits(root, escape))
            missing = [{"file": "amika_ng/demo.py", "find": "nope", "replace": "x"}]
            self.assertTrue(any("找不到" in e for e in ev.validate_edits(root, missing)))
            self.assertTrue(ev.validate_edits(root, []))

            proposal_json = json.dumps({"summary": "把返回值改成 2", "rationale": "测试",
                                        "edits": good}, ensure_ascii=False)
            router = _FakeRouter(proposal_json)
            cfg = _tiny_cfg(tmp, store_dir=str(root / "sm"))
            rec = ev.evolve_code(cfg, "把 f 的返回值改成 2", router=router, apply=False, test=False,
                                 store_dir=root / "sm", root=root, verbose=False)
            self.assertEqual(rec["status"], "proposed", rec)
            self.assertTrue(Path(rec["proposal_path"]).is_file())
            self.assertIn("return 1", (root / "amika_ng" / "demo.py").read_text(encoding="utf-8"))
            # 正式写回（apply=True, test=False）：备份后替换
            rec2 = ev.evolve_code(cfg, "把 f 的返回值改成 2", router=_FakeRouter(proposal_json), apply=True,
                                  test=False, store_dir=root / "sm", root=root, verbose=False)
            self.assertEqual(rec2["status"], "applied", rec2)
            self.assertIn("return 2", (root / "amika_ng" / "demo.py").read_text(encoding="utf-8"))
            self.assertTrue(Path(rec2["backup_dir"]).is_dir())
            # 非 JSON 输出 → invalid_output
            rec3 = ev.evolve_code(cfg, "随便", router=_FakeRouter("我不会输出 JSON"), apply=False, test=False,
                                  store_dir=root / "sm", root=root, verbose=False)
            self.assertEqual(rec3["status"], "invalid_output")

    def test_self_research_evolve_with_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _tiny_cfg(tmp, store_dir=str(Path(tmp) / "sm"))
            sd = Path(cfg["selfmodel"]["store_dir"])
            sd.mkdir(parents=True, exist_ok=True)
            (sd / "model.npz").write_bytes(b"m")
            (sd / "tokenizer.json").write_text("{}", encoding="utf-8")
            (sd / "meta.json").write_text(json.dumps({"val_loss": 1.0}), encoding="utf-8")
            rec_log = sd / "research_log.jsonl"
            with open(rec_log, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"user": "你好", "self_text": "???", "mean_logprob": -2.0, "reason": "low_confidence"},
                                    ensure_ascii=False) + "\n")
            study = amika_ng.research.self_study(cfg, store_dir=None, router=_FakeRouter("你好呀，我是艾米卡。"))
            self.assertEqual(study["failures"], 1)
            self.assertGreaterEqual(study["pairs"], 1)
            self.assertTrue(study["hypothesis"])
            self.assertTrue((sd / "conversations.jsonl").is_file())
            pairs = sm_corpus.load_conversations(sd / "conversations.jsonl")
            self.assertEqual(pairs[0], ("你好", "你好呀，我是艾米卡。"))
            rec = ev.self_research_evolve(cfg, router=None, steps=1, verbose=False)
            self.assertEqual(rec["kind"], "data")
            self.assertIn("self_research", rec)


# ============================================================================ 独立科研
class ResearchStatsTests(unittest.TestCase):
    def test_describe_and_ttests(self):
        d = amika_ng.research.describe([1, 2, 3, 4, 5])
        self.assertAlmostEqual(d["mean"], 3.0)
        r = amika_ng.research.welch_ttest([10, 12, 11, 13, 9], [8, 7, 9, 6, 8])
        self.assertEqual(r["test"], "welch_t")
        self.assertLess(r["p"], 0.05)
        self.assertGreater(r["cohen_d"], 0.8)
        r0 = amika_ng.research.welch_ttest([1, 2, 3, 4, 5], [2, 1, 3, 4, 5])
        self.assertGreater(r0["p"], 0.05)
        ps = amika_ng.research.paired_ttest([10, 12, 11, 13, 9], [8, 9, 10, 11, 9])
        self.assertEqual(ps["test"], "paired_t")

    def test_anova_chi_corr_ols(self):
        a = amika_ng.research.anova_oneway([1, 2, 3], [10, 11, 12], [20, 21, 22])
        self.assertLess(a["p"], 0.01)
        c = amika_ng.research.chi_square([[20, 5], [5, 20]])
        self.assertLess(c["p"], 0.01)
        x = list(range(1, 11))
        y = [2 * i + 1 for i in x]
        pe = amika_ng.research.pearson(x, y)
        self.assertGreater(pe["r"], 0.99)
        sp = amika_ng.research.spearman(x, y)
        self.assertGreater(sp["rho"], 0.99)
        o = amika_ng.research.ols(x, y)
        coefs = {c["name"]: c["coef"] for c in o["coefficients"]}
        self.assertAlmostEqual(coefs["x1"], 2.0, places=5)
        self.assertAlmostEqual(coefs["intercept"], 1.0, places=5)
        self.assertGreater(o["r_squared"], 0.99)

    def test_power_and_ci(self):
        p = amika_ng.research.power_analysis(0.5)
        self.assertEqual(p["n_per_group"], 63)
        self.assertEqual(p["n_total"], 126)
        ci = amika_ng.research.bootstrap_ci([1, 2, 3, 4, 5, 6], n_boot=200)
        self.assertLessEqual(ci["ci_low"], ci["ci_high"])
        self.assertTrue(ci["ci_low"] <= ci["estimate"] <= ci["ci_high"])
        txt = amika_ng.research.interpret_p(0.001)
        self.assertIsInstance(txt, str)
        self.assertIn("显著", txt)


class ResearchWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="amika_rs_")
        self.cfg = {"_config_path": os.path.join(self.tmp, "config.json"),
                    "research": {"enabled": True, "store_dir": os.path.join(self.tmp, "research"),
                                 "online_search": False, "max_sources": 2, "default_alpha": 0.05,
                                 "default_power": 0.8}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_search(self, query, limit=5, online=True):
        return [
            {"title": "Short video use and attention in university students", "authors": ["John Doe", "Ann Roe"],
             "year": 2023, "venue": "Journal of Media Psychology", "url": "https://example.org/a",
             "abstract": "We randomly assigned 120 university students to short-video or reading conditions. "
                         "The short-video group showed significantly lower sustained attention scores (p<0.01). "
                         "Results suggest that excessive short-video use impairs attention."},
            {"title": "A meta-analysis of digital media multitasking", "authors": ["Kate Smith"], "year": 2021,
             "venue": "Psychological Bulletin", "url": "https://example.org/b",
             "abstract": "Meta-analysis of 45 studies (N=12000) found a small negative correlation between media "
                         "multitasking and attention control."},
        ][:limit]

    def test_project_store_and_summary(self):
        proj = amika_ng.research.create_project(self.cfg, title="短视频与注意力", question="短视频使用是否影响注意力？", field="心理学")
        self.assertTrue(proj.id)
        s = proj.add_source("测试文献", authors=["Doe, J."], year=2024, venue="J")
        self.assertTrue(s["id"].startswith("S"))
        c = proj.add_claim("短视频降低持续注意", support=[s["id"]])
        h = proj.add_hypothesis("短视频使用时长与注意力负相关")
        proj.add_experiment({"design_type": "correlational", "summary": "x"})
        proj.record_analysis({"test": "pearson", "r": -0.3, "p": 0.01}, title="相关")
        proj.add_report(str(Path(self.tmp) / "r.md"))
        proj.save()
        loaded = amika_ng.research.load_project(self.cfg, proj.id)
        self.assertEqual(len(loaded.sources), 1)
        self.assertEqual(len(loaded.hypotheses), 1)
        self.assertEqual(len(loaded.analyses), 1)
        self.assertEqual(len(loaded.reports), 1)
        self.assertEqual(loaded.summary()["sources"], 1)
        rows = amika_ng.research.list_projects(self.cfg)
        self.assertTrue(any(r["id"] == proj.id for r in rows))

    def test_literature_offline_injection_and_citations(self):
        res = amika_ng.research.search_literature("short video attention", limit=2, online=False, search_fn=self._fake_search)
        self.assertEqual(len(res["results"]), 2)
        cite = amika_ng.research.format_citation(res["results"][0])
        self.assertIn("Doe", cite)
        self.assertIn("2023", cite)
        self.assertIn("@", amika_ng.research.bibtex(res["results"][0]))
        refs = amika_ng.research.references_markdown(res["results"])
        self.assertIn("Doe", refs)
        self.assertIn("Smith", refs)
        # 离线且无 search_fn：不抛异常，results 为空
        empty = amika_ng.research.search_literature("anything", limit=2, online=False)
        self.assertIsInstance(empty.get("results"), list)
        self.assertEqual(len(empty["results"]), 0)

    def test_paper_analysis_and_compare(self):
        text = ("Abstract\nWe propose a novel method for attention assessment using eye tracking. "
                "We evaluate on a dataset of 300 students and show that accuracy improves by 5% over baselines. "
                "However, our study is limited by a small sample and a single university.\n"
                "1 Introduction\nAttention is important. Prior work has studied media multitasking.\n"
                "2 Method\nWe use a transformer model trained on eye-tracking data.\n"
                "3 Results\nOur method significantly improves accuracy (p<0.01).\n"
                "4 Conclusion\nWe conclude that eye tracking helps assess attention.\n")
        an = amika_ng.research.analyze_paper(text, title="Eye tracking attention", router=None, use_llm=False)
        self.assertIn("summary", an)
        self.assertTrue(an["summary"])
        self.assertIn("sections", an)
        self.assertTrue(an.get("keywords"))
        ans = amika_ng.research.compare_sources([
            {"id": "S1", "title": "A", "year": 2020, "analysis": {"method": "实验", "findings": ["f1"]}},
            {"id": "S2", "title": "B", "year": 2022, "analysis": {"method": "调查", "findings": ["f2"]}},
        ])
        self.assertIn("S1", ans)

    def test_design_and_sharpen(self):
        scope = amika_ng.research.sharpen_question("短视频使用时长对大学生注意力的影响", field="心理学")
        self.assertIn("type", scope)
        self.assertTrue(scope.get("keywords"))
        plan = amika_ng.research.design_experiment("短视频使用时长对大学生注意力的影响", "短视频使用时长与注意力负相关", router=None)
        self.assertIn("design_type", plan)
        md = amika_ng.research.design_to_markdown(plan)
        self.assertIn("实验", md)
        self.assertGreater(len(md), 100)

    def test_data_analysis_csv(self):
        p = Path(self.tmp) / "data.csv"
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["group", "score"])
            for v in (10, 11, 12, 13, 9):
                w.writerow(["a", v])
            for v in (5, 6, 7, 8, 6):
                w.writerow(["b", v])
            for v in (15, 16, 17, 14, 18):
                w.writerow(["c", v])
        res = amika_ng.research.analyze_and_record(self.cfg, project_id=None, data_path=str(p),
                                                   group_col="group", value_col="score", test="anova")
        self.assertEqual(res["n_rows"], 15)
        self.assertTrue(res["results"])
        self.assertIn("p", json.dumps(res["results"][0], default=str))
        self.assertTrue(res["lines"])

    def test_run_research_cycle_offline(self):
        res = amika_ng.research.pipeline.run_research_cycle(
            self.cfg, "短视频使用时长对大学生注意力的影响", title="短视频与注意力", router=None,
            search_fn=self._fake_search, verbose=False)
        self.assertTrue(res["project_id"])
        self.assertEqual(res["sources_total"], 2)
        self.assertGreaterEqual(res["hypotheses"], 1)
        self.assertTrue(res["experiment_id"])
        self.assertTrue(Path(res["report_path"]).is_file())
        md = res["report_markdown"]
        self.assertIn("摘要", md)
        self.assertIn("参考文献", md)
        proj = amika_ng.research.load_project(self.cfg, res["project_id"])
        self.assertEqual(proj.data["round"], 1)
        report = amika_ng.research.build_report(proj)
        review = amika_ng.research.peer_review(report)
        self.assertIn("score", review)
        self.assertIn("verdict", review)
        self.assertIn("issues", review)
        self.assertTrue(amika_ng.research.outline_paper("短视频与注意力"))
        # 第二轮在同一个项目上继续（沿用 project_id）
        res2 = amika_ng.research.pipeline.run_research_cycle(
            self.cfg, project_id=res["project_id"], router=None, search_fn=self._fake_search, verbose=False)
        self.assertEqual(res2["round"], 2)
        self.assertEqual(res2["sources_added"], 2)

    def test_research_brief(self):
        brief = amika_ng.research.pipeline.research_brief(self.cfg, "远程办公与工作满意度", online=False)
        self.assertIsInstance(brief, str)
        self.assertTrue(brief.strip())


# ============================================================================ CLI / 设置 / 配置
class CliSettingsConfigTests(unittest.TestCase):
    def test_version_and_default_config(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split(".")[:2]), (0, 11))
        self.assertIn("selfmodel", DEFAULT_CONFIG)
        self.assertIn("research", DEFAULT_CONFIG)
        sm = DEFAULT_CONFIG["selfmodel"]
        for k in ("enabled", "mode", "store_dir", "collect_data", "auto_evolve", "auto_evolve_every",
                  "auto_evolve_steps", "upgrade_logprob", "model", "train"):
            self.assertIn(k, sm)
        self.assertEqual(sm["mode"], "complement")
        self.assertIn("steps", sm["train"])
        self.assertIn("n_layers", sm["model"])
        rs = DEFAULT_CONFIG["research"]
        for k in ("enabled", "store_dir", "max_sources", "online_search", "default_alpha", "default_power"):
            self.assertIn(k, rs)

    def test_cli_parser(self):
        from amika_ng import cli as cli_mod
        parser = cli_mod.build_parser()
        a = parser.parse_args(["selfmodel", "status", "--json"])
        self.assertEqual(a.command, "selfmodel")
        self.assertEqual(a.sm_action, "status")
        self.assertTrue(a.json)
        a = parser.parse_args(["selfmodel", "chat", "你好", "--raw", "--greedy"])
        self.assertEqual(a.sm_action, "chat")
        self.assertEqual(a.text, ["你好"])
        self.assertTrue(a.raw and a.greedy)
        a = parser.parse_args(["selfmodel", "evolve-code", "增加功能", "--apply", "--test"])
        self.assertTrue(a.apply and a.test)
        a = parser.parse_args(["research", "run", "研究问题", "--offline", "--no-router"])
        self.assertEqual(a.res_action, "run")
        self.assertTrue(a.offline and a.no_router)
        a = parser.parse_args(["research", "stats", "--a", "1,2", "--b", "3,4"])
        self.assertEqual(a.res_action, "stats")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                parser.parse_args(["selfmodel", "nope"])

    def test_cli_selfmodel_status_and_research_stats(self):
        from amika_ng import cli as cli_mod
        with _builtin_disabled(), tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"_config_path": str(cfg_path),
                                            "selfmodel": {"store_dir": str(Path(tmp) / "sm")},
                                            "research": {"store_dir": str(Path(tmp) / "rs")}}), encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_mod.main(["selfmodel", "status", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            data = json.loads(buf.getvalue())
            self.assertIn("backend", data)
            self.assertFalse(data["self_ready"])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_mod.main(["research", "stats", "--a", "10,12,11,13,9", "--b", "8,7,9,6,8",
                                   "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertIn("Welch", buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_mod.main(["research", "stats", "--test", "power", "--effect", "0.5", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertIn("63", buf.getvalue())

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_mod.main(["research", "status", "--json", "--config", str(cfg_path)])
            self.assertEqual(rc, 0)
            self.assertIn("projects", json.loads(buf.getvalue()))

            # 自研模型未训练时 chat --raw 返回非 0 且给出错误
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                rc = cli_mod.main(["selfmodel", "chat", "你好", "--raw", "--config", str(cfg_path)])
            self.assertNotEqual(rc, 0)

    def test_cli_research_run_offline(self):
        from amika_ng import cli as cli_mod
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({"_config_path": str(cfg_path),
                                            "research": {"store_dir": str(Path(tmp) / "rs"), "online_search": False}}),
                                encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli_mod.main(["research", "run", "远程办公对工作满意度的影响", "--offline", "--no-router",
                                   "--json", "--config", str(cfg_path)])
            self.assertEqual(rc, 0, buf.getvalue())
            data = json.loads(buf.getvalue())
            self.assertTrue(data["project_id"])
            self.assertTrue(Path(data["report_path"]).is_file())

    def test_settings_form_roundtrip(self):
        from amika_ng.settings_ui import form_from_config, apply_form
        cfg = {}
        form = form_from_config(cfg)
        self.assertEqual(form["selfmodel_mode"], "complement")
        self.assertTrue(form["selfmodel_enabled"])
        self.assertTrue(form["research_enabled"])
        form.update({
            "selfmodel_enabled": True, "selfmodel_mode": "own", "selfmodel_collect": False,
            "selfmodel_auto_evolve": False, "selfmodel_auto_evolve_every": "25",
            "selfmodel_auto_evolve_steps": "77", "selfmodel_upgrade_logprob": "-0.4",
            "selfmodel_store_dir": " data/sm2 ",
            "research_enabled": True, "research_online_search": False, "research_max_sources": "9",
            "research_alpha": "0.01", "research_power": "0.9", "research_store_dir": "data/rs2",
        })
        out = apply_form({}, form)
        self.assertEqual(out["selfmodel"]["mode"], "own")
        self.assertFalse(out["selfmodel"]["collect_data"])
        self.assertFalse(out["selfmodel"]["auto_evolve"])
        self.assertEqual(out["selfmodel"]["auto_evolve_every"], 25)
        self.assertEqual(out["selfmodel"]["auto_evolve_steps"], 77)
        self.assertAlmostEqual(out["selfmodel"]["upgrade_logprob"], -0.4)
        self.assertEqual(out["selfmodel"]["store_dir"], "data/sm2")
        self.assertFalse(out["research"]["online_search"])
        self.assertEqual(out["research"]["max_sources"], 9)
        self.assertAlmostEqual(out["research"]["default_alpha"], 0.01)
        self.assertAlmostEqual(out["research"]["default_power"], 0.9)
        self.assertEqual(out["research"]["store_dir"], "data/rs2")
        form2 = form_from_config(out)
        self.assertEqual(form2["selfmodel_mode"], "own")
        self.assertEqual(form2["selfmodel_auto_evolve_every"], 25)
        self.assertEqual(form2["research_max_sources"], 9)
        # 非法输入被收敛到合法范围
        out2 = apply_form({}, {"selfmodel_mode": "weird", "research_max_sources": "9999",
                               "research_alpha": "9", "research_power": "0.1",
                               "selfmodel_auto_evolve_every": "abc"})
        self.assertEqual(out2["selfmodel"]["mode"], "complement")
        self.assertEqual(out2["research"]["max_sources"], 50)
        self.assertLessEqual(out2["research"]["default_alpha"], 0.2)
        self.assertGreaterEqual(out2["research"]["default_power"], 0.5)

    def test_router_autowires_selfmodel_only_when_configured(self):
        from amika_ng.hardware import HardwareProfile
        from amika_ng.router import ProviderRouter
        hw = HardwareProfile(cpu_threads=4, ram_total_mb=8000, ram_available_mb=6000, gpus=[], npus=[])
        with tempfile.TemporaryDirectory() as tmp:
            base = {"_config_path": os.path.join(tmp, "config.json"), "local": {"enabled": False},
                    "providers": [{"name": "local", "type": "local_llama"},
                                  {"name": "copilot", "type": "copilot", "enabled": True, "url": "https://copilot.com/"}]}
            r0 = ProviderRouter.from_config(dict(base), hardware=hw)
            self.assertEqual(len(r0.backends), 1)  # 没配 selfmodel 段 → 不自动追加
            cfg = dict(base, selfmodel={"enabled": True, "mode": "complement", "store_dir": os.path.join(tmp, "sm")})
            r1 = ProviderRouter.from_config(cfg, hardware=hw)
            self.assertEqual([getattr(b, "provider_type", "") for b in r1.backends],
                             ["copilot", "amika_self"])
            cfg_own = dict(cfg, selfmodel={"enabled": True, "mode": "own", "store_dir": os.path.join(tmp, "sm")})
            r2 = ProviderRouter.from_config(cfg_own, hardware=hw)
            self.assertEqual(getattr(r2.backends[0], "provider_type", ""), "amika_self")
            cfg_explicit = dict(cfg, providers=base["providers"] + [{"name": "amika", "type": "amika_self"}])
            r3 = ProviderRouter.from_config(cfg_explicit, hardware=hw)
            self.assertEqual(sum(1 for b in r3.backends if getattr(b, "provider_type", "") == "amika_self"), 1)
            cfg_off = dict(cfg, selfmodel={"enabled": False, "store_dir": os.path.join(tmp, "sm")})
            r4 = ProviderRouter.from_config(cfg_off, hardware=hw)
            self.assertEqual(len(r4.backends), 1)


if __name__ == "__main__":
    unittest.main()