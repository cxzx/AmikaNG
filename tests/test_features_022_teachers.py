"""0.22.0 教师后端测试：Microsoft Copilot 模型选项蒸馏 + DeepSeek 网页版接入。"""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from amika_ng.backends import copilot_direct as cd
from amika_ng.backends import deepseek_pow as dp
from amika_ng.backends import deepseek_web as dw
from amika_ng.backends.base import BackendUnavailable, ChatResult
from amika_ng.selfmodel import distill as di
from amika_ng.selfmodel import teacher as tm

SAMPLE_CHALLENGE = {
    "algorithm": "DeepSeekHashV1",
    "challenge": "137790920b51f1247ee5defbdafc37a69bfaead6ace85358715592965396c943",
    "salt": "c3c3df94a0a803586dab",
    "difficulty": 144000,
    "expire_at": 1783681627181,
    "signature": "x",
}


class _Resp:
    def __init__(self, payload=None, lines=None, headers=None):
        self._payload = payload
        self._lines = lines
        self.headers = headers or {"Content-Type": "application/json"}
        self.closed = False
        if lines is not None:
            self.headers = headers or {"Content-Type": "text/event-stream"}

    def read(self):
        if isinstance(self._payload, bytes):
            return self._payload
        return json.dumps(self._payload, ensure_ascii=False).encode("utf-8")

    def __iter__(self):
        return iter(self._lines or [])

    def close(self):
        self.closed = True


class _MockDeepSeekServer:
    def __init__(self):
        self.calls = []
        prefix = "saltX_1783681627181_"
        self.nonce = 5
        self.key = prefix + str(self.nonce)
        self.challenge_hex = dp.deepseek_hash_v1(self.key.encode()).hex()
        self.reply = "这是网页版教师的回答。"

    def __call__(self, req, timeout):
        u = urlsplit(req.full_url)
        path = u.path
        body = json.loads((req.data or b"{}").decode("utf-8"))
        headers = {k.lower(): v for k, v in req.header_items()}
        self.calls.append({"path": path, "body": body, "headers": headers})
        if path == "/api/v0/chat_session/create":
            return _Resp({"code": 0, "data": {"biz_code": 0, "biz_data": {"chat_session": {"id": "sess-1"}}}})
        if path == "/api/v0/chat/create_pow_challenge":
            ch = {"algorithm": "DeepSeekHashV1", "challenge": self.challenge_hex,
                  "salt": "saltX", "difficulty": 20, "expire_at": 1783681627181, "signature": "sig"}
            return _Resp({"code": 0, "data": {"biz_code": 0, "biz_data": {"challenge": ch}}})
        if path == "/api/v0/chat/completion":
            lines = [
                b'event: ready\n',
                b'data: {"response_message_id": 42}\n',
                b'\n',
                ("data: " + json.dumps({"v": {"response": {"fragments": [
                    {"type": "THINK", "content": "先分析问题"},
                    {"type": "RESPONSE", "content": self.reply[:4]}]}}}) + "\n").encode("utf-8"),
                b'\n',
                ("data: " + json.dumps({"p": "response/fragments/-1/content", "v": self.reply[4:]}) + "\n").encode("utf-8"),
                b'\n',
                b'data: {"p":"response/status","v":"FINISHED"}\n',
                b'\n',
            ]
            return _Resp(lines=lines, headers={"Content-Type": "text/event-stream"})
        if path == "/api/v0/chat_session/delete":
            return _Resp({"code": 0, "data": {"biz_code": 0, "biz_data": {"ok": True}}})
        return _Resp({"code": 404, "msg": "unknown path " + path})


class PowTests(unittest.TestCase):
    def test_python_hash_matches_known_challenge(self):
        prefix = f"{SAMPLE_CHALLENGE['salt']}_{SAMPLE_CHALLENGE['expire_at']}_90859"
        self.assertEqual(dp.deepseek_hash_v1(prefix.encode()).hex(), SAMPLE_CHALLENGE["challenge"])

    def test_python_solver_low_difficulty(self):
        key = "abc_123_4"
        ch = {"algorithm": "DeepSeekHashV1", "challenge": dp.deepseek_hash_v1(key.encode()).hex(),
              "salt": "abc", "expire_at": 123, "difficulty": 10}
        self.assertEqual(dp.solve_pow_python(ch), 4)

    def test_node_solver_matches_known_answer(self):
        if not dp._node_bin():
            self.skipTest("Node.js 不可用")
        self.assertEqual(dp.solve_pow_node(SAMPLE_CHALLENGE), 90859)

    def test_bad_challenge_raises(self):
        with self.assertRaises(dp.PowError):
            dp.solve_pow_python({"algorithm": "SHA256", "challenge": "x", "salt": "s", "expire_at": 1, "difficulty": 1})


class DeepSeekWebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.srv = _MockDeepSeekServer()
        self.cfg = {"token": "tok-test", "pow_solver": "node", "timeout_s": 10}
        self.be = dw.DeepSeekWebBackend("deepseek-web", self.cfg, transport=self.srv)

    def tearDown(self):
        self.tmp.cleanup()

    def test_models_and_aliases(self):
        self.assertEqual(dw.normalize_web_model("deepseek-chat"), "deepseek-web-chat")
        self.assertEqual(dw.normalize_web_model("深度思考"), "deepseek-web-reasoner")
        info = dw.web_model_info("deepseek-reasoner")
        self.assertEqual(info["id"], "deepseek-web-reasoner")
        self.assertTrue(info["thinking"])
        self.assertTrue(self.be.owns_model("deepseek-web-reasoner"))
        self.assertTrue(self.be.owns_model("DeepSeek 网页版"))
        self.assertFalse(self.be.owns_model("gpt-6.2-sol"))

    def test_missing_token_raises(self):
        be = dw.DeepSeekWebBackend("deepseek-web", {"token": ""}, transport=self.srv)
        with mock.patch.dict(os.environ, {"DEEPSEEK_WEB_TOKEN": ""}, clear=False):
            self.assertFalse(be.token_present())
            with self.assertRaises(BackendUnavailable) as ctx:
                be.chat([{"role": "user", "content": "hi"}])
            self.assertIn("userToken", str(ctx.exception))

    def test_chat_flow_pow_sse_and_cleanup(self):
        res = self.be.chat([{"role": "system", "content": "你是老师"},
                            {"role": "user", "content": "请解释现金流"}], model="deepseek-web-chat")
        self.assertEqual(res.content, self.srv.reply)
        self.assertEqual(res.model, "deepseek-web-chat")
        self.assertFalse(res.raw["thinking_enabled"])
        self.assertFalse(res.raw["official_api"])
        self.assertIn("先分析问题", res.raw["thinking"])
        paths = [c["path"] for c in self.srv.calls]
        self.assertEqual(paths, ["/api/v0/chat_session/create", "/api/v0/chat/create_pow_challenge",
                                 "/api/v0/chat/completion", "/api/v0/chat_session/delete"])
        comp = self.srv.calls[2]
        self.assertEqual(comp["body"]["chat_session_id"], "sess-1")
        self.assertFalse(comp["body"]["thinking_enabled"])
        self.assertEqual(comp["body"]["model_type"], "default")
        self.assertIsNone(comp["body"]["parent_message_id"])
        self.assertIn("你是老师", comp["body"]["prompt"])
        self.assertIn("请解释现金流", comp["body"]["prompt"])
        self.assertEqual(comp["headers"]["authorization"], "Bearer tok-test")
        pow_payload = json.loads(base64.b64decode(comp["headers"]["x-ds-pow-response"]).decode("utf-8"))
        self.assertEqual(pow_payload["answer"], 5)
        self.assertEqual(pow_payload["target_path"], "/api/v0/chat/completion")
        self.assertEqual(pow_payload["algorithm"], "DeepSeekHashV1")
        self.assertEqual(self.srv.calls[0]["headers"]["authorization"], "Bearer tok-test")

    def test_reasoner_model_sets_thinking_enabled(self):
        res = self.be.chat([{"role": "user", "content": "为什么？"}], model="deepseek-reasoner")
        self.assertEqual(res.model, "deepseek-web-reasoner")
        self.assertTrue(res.raw["thinking_enabled"])
        self.assertTrue(self.srv.calls[2]["body"]["thinking_enabled"])

    def test_stream_chat_chunks(self):
        chunks = list(self.be.stream_chat([{"role": "user", "content": "hi"}], model="deepseek-web-chat"))
        self.assertTrue(chunks)
        merged = "".join(c.delta for c in chunks)
        self.assertEqual(merged, self.srv.reply)
        self.assertTrue(chunks[-1].done)

    def test_status_reports_pow_and_models(self):
        st = self.be.status()
        self.assertTrue(st["logged_in"])
        self.assertEqual(st["model"], "deepseek-web-chat")
        self.assertTrue(st["pow"]["python_fallback"])
        self.assertIn("deepseek-web-reasoner", st["models"])
        self.assertEqual(len(self.be.list_models()), 2)

    def test_business_error_envelope(self):
        def bad(req, timeout):
            return _Resp({"code": 40003, "msg": "invalid token"})
        be = dw.DeepSeekWebBackend("deepseek-web", self.cfg, transport=bad)
        with self.assertRaises(BackendUnavailable) as ctx:
            be.chat([{"role": "user", "content": "hi"}])
        self.assertIn("40003", str(ctx.exception))

    def test_sse_collector_shapes(self):
        c = dw._SseCollector()
        c.handle({"v": {"response": {"fragments": [{"type": "THINK", "content": "思考"}]}}})
        c.handle({"p": "response/thinking_content", "v": "，继续"})
        c.handle({"p": "response/fragments/-1/content", "v": "更多"})
        c.handle({"p": "response/fragments", "o": "APPEND", "v": [{"type": "RESPONSE", "content": "答案"}]})
        c.handle({"p": "response/fragments/-1/content", "v": "完整"})
        c.handle({"p": "response/status", "v": "FINISHED"})
        self.assertEqual(c.thinking(), "思考，继续更多")
        self.assertEqual(c.text(), "答案完整")
        self.assertEqual(c.finish_reason, "FINISHED")

    def test_router_recognizes_deepseek_web_provider(self):
        from amika_ng.router import ProviderRouter
        cfg = {"providers": [
            {"name": "amika-super", "type": "amika_super", "enabled": True},
            {"name": "deepseek-web", "type": "deepseek_web", "enabled": True, "token": "tok-test"},
        ]}
        router = ProviderRouter.from_config(cfg)
        try:
            names = [(getattr(b, "name", ""), getattr(b, "provider_type", "")) for b in router.backends]
            self.assertIn(("deepseek-web", "deepseek_web"), names)
            cands = router._candidates("deepseek-web-reasoner")
            self.assertTrue(cands)
            self.assertEqual(cands[0].provider_type, "deepseek_web")
        finally:
            router.close()


class TeacherTests(unittest.TestCase):
    def test_catalog_covers_copilot_options_and_deepseek_web(self):
        rows = tm.teacher_catalog()
        cop = [r["model"] for r in rows if r["provider"] == "copilot"]
        self.assertEqual(cop, ["auto", "claude-sonnet-5.5", "claude-opus-5.5", "claude-fable-5",
                               "gpt-6.2-sol", "gpt-6.1-sol"])
        ds = [r["model"] for r in rows if r["provider"] == "deepseek-web"]
        self.assertEqual(ds, ["deepseek-web-chat", "deepseek-web-reasoner"])

    def test_copilot_teacher_builds_all_models_and_thinking(self):
        for model in ("auto", "claude-sonnet-5.5", "claude-opus-5.5", "claude-fable-5",
                      "gpt-6.2-sol", "gpt-6.1-sol"):
            r, meta = tm.build_teacher({"providers": []}, "copilot", model=model)
            self.assertEqual(meta["provider"], "copilot")
            self.assertEqual(meta["model"], model)
            self.assertEqual(r.backend.model_choice, model)
            self.assertEqual(meta["model_label"], cd.model_info(model)["label"])
            self.assertIn("tone", meta)
            self.assertIn(meta["tone"], {m["tone"] for m in cd.COPILOT_MODELS})
        r, meta = tm.build_teacher({}, "copilot", model="claude-fable-5", thinking_level="max")
        self.assertEqual(meta["thinking_level"], "max")
        self.assertEqual(r.backend.thinking_level, "max")
        # 模型别名
        _, meta = tm.build_teacher({}, "copilot", model="Opus 5.5")
        self.assertEqual(meta["model"], "claude-opus-5.5")

    def test_copilot_teacher_invalid_model_and_thinking(self):
        with self.assertRaises(tm.TeacherError):
            tm.build_teacher({}, "copilot", model="not-a-model")
        with self.assertRaises(tm.TeacherError):
            tm.build_teacher({}, "copilot", model="claude-opus-5.5", thinking_level="max")
        with self.assertRaises(tm.TeacherError):
            tm.build_teacher({}, "copilot", model="claude-fable-5", thinking_level="ultra")

    def test_copilot_chat_model_override_reaches_routing(self):
        r, _ = tm.build_teacher({}, "copilot", model="auto")
        captured = {}
        def fake_run(prompt, on_delta=None, *, model_choice=None, thinking_level=None):
            captured.update(model=model_choice, thinking=thinking_level, prompt=prompt)
            return "ok"
        r.backend._run = fake_run
        res = r.chat([{"role": "user", "content": "hi"}], model="claude-opus-5.5")
        self.assertEqual(res.content, "ok")
        self.assertEqual(captured["model"], "claude-opus-5.5")
        self.assertEqual(res.model, "claude-opus-5.5")
        r.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(captured["model"], "auto")

    def test_deepseek_teacher_with_mock_transport(self):
        srv = _MockDeepSeekServer()
        r, meta = tm.build_teacher({}, "deepseek-web", model="deepseek-reasoner", transport=srv)
        self.assertEqual(meta["provider"], "deepseek-web")
        self.assertEqual(meta["model"], "deepseek-web-reasoner")
        self.assertFalse(meta["official_api"])
        # 直接通过后端注入的 transport 调用（pinned router 默认用 token 检查，会失败因为没有 token → 这里给 token）
        r.backend.cfg["token"] = "tok-test"
        res = r.chat([{"role": "user", "content": "解释定价"}])
        self.assertEqual(res.content, srv.reply)
        self.assertEqual(res.model, "deepseek-web-reasoner")

    def test_pinned_teacher_passes_model_and_thinking(self):
        class FakeBackend:
            provider_type = "fake"
            def __init__(self):
                self.calls = []
            def chat(self, messages, **kw):
                self.calls.append(kw)
                return ChatResult(content="ans", model="m", raw={})
        fb = FakeBackend()
        r = tm.PinnedTeacherRouter(fb, {"provider": "copilot", "model": "claude-opus-5.5", "thinking_level": "max"})
        out = r.chat([{"role": "user", "content": "q"}], model="gpt-6.2-sol")
        self.assertEqual(out.content, "ans")
        self.assertEqual(fb.calls[0]["model"], "gpt-6.2-sol")
        self.assertEqual(fb.calls[0]["thinking_level"], "max")


class DistillTeacherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sd = Path(self.tmp.name) / "store"
        self.sd.mkdir()
        self.cfg = {"selfmodel": {"store_dir": str(self.sd), "enabled": True}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_distill_with_teacher_provider_records_teacher(self):
        class FakeBackend:
            provider_type = "copilot"
            name = "copilot"
            def __init__(self):
                self.seen = []
            def chat(self, messages, **kw):
                self.seen.append((messages, kw))
                q = messages[-1]["content"]
                return ChatResult(content="完整可执行的教师回答：" + q[:80], model="claude-opus-5.5", raw={})
            def close(self):
                pass
        fb = FakeBackend()
        meta = {"provider": "copilot", "provider_label": "Microsoft Copilot（自研直连）",
                "model": "claude-opus-5.5", "model_label": "Claude Opus 5.5", "thinking_level": ""}
        pinned = tm.PinnedTeacherRouter(fb, meta)
        with mock.patch.object(tm, "build_teacher", return_value=(pinned, dict(meta))) as bt:
            rec = di.distill_data(self.cfg, synthesize_topics=["现金流管理"], pairs_per_topic=1,
                                  teacher_provider="copilot", model="claude-opus-5.5",
                                  dry_run=True)
        bt.assert_called_once()
        _, kwargs = bt.call_args
        self.assertEqual(kwargs["thinking_level"], None)
        self.assertEqual(rec["status"], "dry_run")
        self.assertEqual(rec["report"]["synthesized"], 1)
        self.assertEqual(rec["teacher"]["model"], "claude-opus-5.5")
        self.assertEqual(rec["report"]["teacher"]["model"], "claude-opus-5.5")
        self.assertEqual(fb.seen[0][1]["model"], "claude-opus-5.5")
        lines = "\n".join(di.distill_summary_lines(rec))
        self.assertIn("Claude Opus 5.5", lines)
        self.assertIn("Microsoft Copilot", lines)

    def test_distill_teacher_error_is_reported(self):
        with mock.patch.object(tm, "build_teacher", side_effect=tm.TeacherError("bad teacher")):
            with self.assertRaises(di.DistillError) as ctx:
                di.distill_data(self.cfg, synthesize_topics=["x"], teacher_provider="copilot", dry_run=True)
            self.assertIn("bad teacher", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()