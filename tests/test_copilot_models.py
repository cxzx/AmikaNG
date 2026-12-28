"""Office Copilot 模型选择器对齐（copilot_direct 模型目录 + 设置界面 + CLI）单元测试。

截图里的选项：自动、Claude Sonnet 5.5、Claude Opus 5.5、Claude Fable 5、GPT-6.2 Sol、GPT-6.1 Sol。
覆盖：目录/别名归一、chat 帧 tone 与 thinkingLevel、URL scenario/licenseType 路由、
后端打到线上的帧与 URL、状态输出、设置表单读写、CLI `copilot use`。
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from amika_ng.backends import copilot_direct as cd
from amika_ng.backends import copilot_edge as ce
from amika_ng.backends.copilot_direct import (
    CopilotDirectBackend,
    build_chat_url,
    chat_frame,
    copilot_model_list,
    copilot_status,
    encode_record,
    model_info,
    normalize_model_id,
    resolve_model_routing,
)


class FakeWebSocket:
    def __init__(self, frames=None):
        self.frames = list(frames or [])
        self.sent = []
        self.closed = False
        self.url = ""

    def send_text(self, text):
        self.sent.append(text)

    def recv_text(self, timeout=None):
        if self.frames:
            frame = self.frames.pop(0)
            if isinstance(frame, BaseException):
                raise frame
            return frame
        raise cd.WsClosed(1000, "done")

    def close(self):
        self.closed = True


def make_ws_factory(steps):
    it = iter(list(steps))
    calls = []

    def factory(url):
        calls.append(url)
        step = next(it)
        if isinstance(step, BaseException):
            raise step
        step.url = url
        return step

    factory.calls = calls
    return factory


def save_token(root):
    cd.save_token(root, {
        "access_token": "tok-1", "refresh_token": "ref-1", "oid": "oid-12345678",
        "account": "user@outlook.com", "client_id": cd.BROKER_CLIENT_ID,
        "expires_at": time.time() + 3600, "saved_at": time.time(),
    })


OK_FRAMES = [
    encode_record({"type": 1, "target": "update", "arguments": [{"writeAtCursor": "好的"}]}),
    encode_record({"type": 2, "item": {"conversationId": "c1", "result": {"value": "Success"},
                                      "messages": [{"author": "bot", "text": "好的", "messageType": "Chat"}]}}),
    encode_record({"type": 3, "invocationId": "0"}),
]


class CatalogTests(unittest.TestCase):
    def test_catalog_matches_office_copilot_picker(self):
        rows = copilot_model_list()
        self.assertEqual([m["id"] for m in rows],
                         ["auto", "claude-sonnet-5.5", "claude-opus-5.5", "claude-fable-5",
                          "gpt-6.2-sol", "gpt-6.1-sol"])
        self.assertEqual([m["label"] for m in rows],
                         ["自动", "Claude Sonnet 5.5", "Claude Opus 5.5", "Claude Fable 5",
                          "GPT-6.2 Sol", "GPT-6.1 Sol"])
        by_id = {m["id"]: m for m in rows}
        self.assertEqual(by_id["claude-sonnet-5.5"]["vendor"], "Anthropic")
        self.assertEqual(by_id["claude-opus-5.5"]["vendor"], "Anthropic")
        self.assertEqual(by_id["claude-fable-5"]["vendor"], "Anthropic")
        self.assertEqual(by_id["gpt-6.2-sol"]["vendor"], "OpenAI")
        self.assertEqual(by_id["gpt-6.1-sol"]["vendor"], "OpenAI")
        self.assertTrue(by_id["claude-fable-5"]["credits"])
        self.assertEqual(by_id["claude-sonnet-5.5"]["tone"], "Claude_Sonnet_Reasoning")
        self.assertEqual(by_id["claude-opus-5.5"]["tone"], "Claude_Opus")
        self.assertEqual(by_id["claude-fable-5"]["tone"], "Claude_Fable")
        self.assertEqual(by_id["gpt-6.2-sol"]["tone"], "Gpt_62_Sol_Reasoning")
        self.assertEqual(by_id["gpt-6.1-sol"]["tone"], "Gpt_61_Sol_Reasoning")

    def test_normalize_aliases(self):
        cases = {
            "Claude Sonnet 5.5": "claude-sonnet-5.5",
            "sonnet-5.5": "claude-sonnet-5.5",
            "claude_opus_5.5": "claude-opus-5.5",
            "Claude Opus 5.5": "claude-opus-5.5",
            "claude-fable-5.1": "claude-fable-5",
            "Claude Fable 5": "claude-fable-5",
            "gpt-6.2-sol": "gpt-6.2-sol",
            "GPT-6.2 Sol": "gpt-6.2-sol",
            "gpt-6.1-sol": "gpt-6.1-sol",
            "GPT 6.1 Sol": "gpt-6.1-sol",
            "copilot": "auto",
            "自动": "auto",
            "": "auto",
            None: "auto",
            "完全不认识的模型": "auto",
        }
        for raw, expected in cases.items():
            self.assertEqual(normalize_model_id(raw), expected, msg=f"{raw!r}")

    def test_routing_per_model(self):
        auto = resolve_model_routing("auto")
        self.assertEqual(auto["tone"], "Magic")
        self.assertEqual(auto["scenario"], "OfficeWebFreeConsumerCopilot")
        self.assertEqual(auto["license_type"], "Free")
        self.assertEqual(auto["thinking_level"], "")

        sonnet = resolve_model_routing("claude-sonnet-5.5")
        self.assertEqual((sonnet["tone"], sonnet["scenario"], sonnet["license_type"]),
                         ("Claude_Sonnet_Reasoning", "OfficeWebPremiumConsumerCopilot", "Premium"))
        opus = resolve_model_routing("claude-opus-5.5")
        self.assertEqual((opus["tone"], opus["scenario"], opus["license_type"]),
                         ("Claude_Opus", "OfficeWebPremiumConsumerCopilot", "Premium"))
        gpt62 = resolve_model_routing("gpt-6.2-sol")
        self.assertEqual((gpt62["tone"], gpt62["scenario"], gpt62["license_type"]),
                         ("Gpt_62_Sol_Reasoning", "OfficeWebPremiumConsumerCopilot", "Premium"))
        fable = resolve_model_routing("claude-fable-5")
        self.assertEqual((fable["tone"], fable["scenario"], fable["license_type"]),
                         ("Claude_Fable", "OfficeWebPremiumConsumerCopilot", "Premium"))
        self.assertEqual(fable["thinking_level"], "high")
        gpt61 = resolve_model_routing("gpt-6.1-sol")
        self.assertEqual((gpt61["tone"], gpt61["scenario"], gpt61["license_type"]),
                         ("Gpt_61_Sol_Reasoning", "OfficeWebPremiumConsumerCopilot", "Premium"))

    def test_explicit_override_wins(self):
        r = resolve_model_routing("claude-opus-5.5", scenario="OfficeWebIncludedCopilot",
                                  license_type="Starter", thinking_level="max")
        self.assertEqual((r["scenario"], r["license_type"], r["thinking_level"]),
                         ("OfficeWebIncludedCopilot", "Starter", ""))
        r2 = resolve_model_routing("claude-fable-5", thinking_level="max")
        self.assertEqual(r2["thinking_level"], "max")
        self.assertEqual(resolve_model_routing("claude-fable-5", thinking_level="bogus")["thinking_level"], "high")


class FrameTests(unittest.TestCase):
    def test_chat_frame_tone_and_thinking_level(self):
        base = chat_frame("hi", "req", "sess", True)["arguments"][0]
        self.assertEqual(base["tone"], "Magic")
        self.assertNotIn("thinkingLevel", base)

        sonnet = chat_frame("hi", "req", "sess", True, model="claude-sonnet-5.5")["arguments"][0]
        self.assertEqual(sonnet["tone"], "Claude_Sonnet_Reasoning")
        self.assertNotIn("thinkingLevel", sonnet)

        fable = chat_frame("hi", "req", "sess", True, model="claude-fable-5")["arguments"][0]
        self.assertEqual(fable["tone"], "Claude_Fable")
        self.assertEqual(fable["thinkingLevel"], "high")
        fable_max = chat_frame("hi", "req", "sess", True, model="claude-fable-5",
                               thinking_level="max")["arguments"][0]
        self.assertEqual(fable_max["thinkingLevel"], "max")
        # GPT 模型没有思考强度字段
        gpt = chat_frame("hi", "req", "sess", True, model="gpt-6.2-sol", thinking_level="max")["arguments"][0]
        self.assertEqual(gpt["tone"], "Gpt_62_Sol_Reasoning")
        self.assertNotIn("thinkingLevel", gpt)

    def test_chat_url_scenario_and_license(self):
        def q(model):
            url = build_chat_url("t", "oid", "conv", "req", "sess", **model)
            return parse_qs(urlparse(url).query)

        self.assertEqual(q({})["scenario"], ["OfficeWebFreeConsumerCopilot"])
        self.assertEqual(q({})["licenseType"], ["Free"])
        self.assertEqual(q({"scenario": "OfficeWebPaidCopilot", "license_type": "Premium"})["scenario"],
                         ["OfficeWebPaidCopilot"])
        self.assertEqual(q({"scenario": "OfficeWebPaidCopilot", "license_type": "Premium"})["licenseType"],
                         ["Premium"])


class BackendTests(unittest.TestCase):
    def test_backend_uses_selected_model_on_wire(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_token(tmp)
            ws = FakeWebSocket(list(OK_FRAMES))
            factory = make_ws_factory([ws])
            backend = CopilotDirectBackend("copilot", {"name": "copilot", "type": "copilot",
                                                       "model": "claude-opus-5.5"}, root=tmp, ws_factory=factory)
            res = backend.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(res.content, "好的")
            self.assertEqual(res.model, "claude-opus-5.5")
            self.assertEqual(res.raw["tone"], "Claude_Opus")
            qs = parse_qs(urlparse(factory.calls[0]).query)
            self.assertEqual(qs["scenario"], ["OfficeWebPremiumConsumerCopilot"])
            self.assertEqual(qs["licenseType"], ["Premium"])
            chat = json.loads(ws.sent[2].rstrip("\x1e"))["arguments"][0]
            self.assertEqual(chat["tone"], "Claude_Opus")
            self.assertNotIn("thinkingLevel", chat)

    def test_backend_default_stays_auto_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_token(tmp)
            ws = FakeWebSocket(list(OK_FRAMES))
            factory = make_ws_factory([ws])
            backend = CopilotDirectBackend("copilot", {"name": "copilot"}, root=tmp, ws_factory=factory)
            res = backend.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(res.model, "copilot")
            qs = parse_qs(urlparse(factory.calls[0]).query)
            self.assertEqual(qs["scenario"], ["OfficeWebFreeConsumerCopilot"])
            self.assertEqual(qs["licenseType"], ["Free"])
            chat = json.loads(ws.sent[2].rstrip("\x1e"))["arguments"][0]
            self.assertEqual(chat["tone"], "Magic")

    def test_backend_fable_sends_thinking_level(self):
        with tempfile.TemporaryDirectory() as tmp:
            save_token(tmp)
            ws = FakeWebSocket(list(OK_FRAMES))
            factory = make_ws_factory([ws])
            backend = CopilotDirectBackend("copilot", {"name": "copilot", "model": "claude-fable-5",
                                                       "thinking_level": "max"}, root=tmp, ws_factory=factory)
            res = backend.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(res.model, "claude-fable-5")
            qs = parse_qs(urlparse(factory.calls[0]).query)
            self.assertEqual(qs["scenario"], ["OfficeWebPremiumConsumerCopilot"])
            self.assertEqual(qs["licenseType"], ["Premium"])
            chat = json.loads(ws.sent[2].rstrip("\x1e"))["arguments"][0]
            self.assertEqual(chat["tone"], "Claude_Fable")
            self.assertEqual(chat["thinkingLevel"], "max")

    def test_status_reports_model(self):
        cfg = {"providers": [{"name": "copilot", "type": "copilot", "model": "GPT-6.2 Sol"}]}
        info = copilot_status(None, cfg)
        self.assertEqual(info["model"], "gpt-6.2-sol")
        self.assertEqual(info["model_label"], "GPT-6.2 Sol")
        self.assertEqual(info["model_tone"], "Gpt_62_Sol_Reasoning")
        info0 = copilot_status(None, {})
        self.assertEqual(info0["model"], "auto")
        self.assertEqual(info0["model_label"], "自动")

    def test_edge_shim_exposes_new_helpers(self):
        self.assertEqual(ce.normalize_model_id("Claude Fable 5"), "claude-fable-5")
        self.assertEqual(len(ce.copilot_model_list()), 6)
        self.assertEqual(ce.model_info("gpt-6.1-sol")["tone"], "Gpt_61_Sol_Reasoning")


class SettingsFormTests(unittest.TestCase):
    def test_form_from_config_and_apply_form_roundtrip(self):
        from amika_ng.settings_ui import apply_form, form_from_config, _copilot_model_options, copilot_model_summary
        opts = _copilot_model_options()
        self.assertEqual([mid for _, mid in opts],
                         ["auto", "claude-sonnet-5.5", "claude-opus-5.5", "claude-fable-5",
                          "gpt-6.2-sol", "gpt-6.1-sol"])
        self.assertIn("任务的最佳模型", opts[0][0])
        self.assertIn("使用点数", opts[3][0])
        self.assertIn("Claude_Opus", copilot_model_summary("claude-opus-5.5"))

        cfg = {"providers": [
            {"name": "local", "type": "local_llama", "enabled": True},
            {"name": "copilot", "type": "copilot", "enabled": True, "model": "claude-fable-5",
             "thinking_level": "max", "account": "a@outlook.com"},
        ]}
        form = form_from_config(cfg)
        self.assertEqual(form["copilot_model"], "claude-fable-5")
        self.assertEqual(form["copilot_thinking"], "max")

        cfg2 = json.loads(json.dumps(cfg))
        form2 = dict(form)
        form2["copilot_model"] = "claude-opus-5.5"
        apply_form(cfg2, form2)
        cop = next(p for p in cfg2["providers"] if p.get("name") == "copilot")
        self.assertEqual(cop["model"], "claude-opus-5.5")
        self.assertNotIn("thinking_level", cop)  # Opus 不支持思考强度，不应保留 Fable 的旧值

        cfg3 = json.loads(json.dumps(cfg))
        form3 = dict(form)
        form3["copilot_model"] = "claude-fable-5"
        form3["copilot_thinking"] = "max"
        apply_form(cfg3, form3)
        cop3 = next(p for p in cfg3["providers"] if p.get("name") == "copilot")
        self.assertEqual(cop3["model"], "claude-fable-5")
        self.assertEqual(cop3["thinking_level"], "max")

        cfg4 = json.loads(json.dumps(cfg))
        form4 = dict(form)
        form4["copilot_model"] = "gpt-6.2-sol"
        apply_form(cfg4, form4)
        cop4 = next(p for p in cfg4["providers"] if p.get("name") == "copilot")
        self.assertEqual(cop4["model"], "gpt-6.2-sol")


class CliTests(unittest.TestCase):
    def test_copilot_use_updates_config(self):
        from amika_ng import cli
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text(json.dumps({
                "providers": [{"name": "copilot", "type": "copilot", "enabled": True}],
            }, ensure_ascii=False), encoding="utf-8")
            ns = type("NS", (), {"action": "use", "message": ["Claude", "Opus", "5.5"], "config": str(cfg_path),
                                 "json": False, "model": None})()
            self.assertEqual(cli.cmd_copilot(ns), 0)
            saved = json.loads(cfg_path.read_text(encoding="utf-8"))
            cop = next(p for p in saved["providers"] if p.get("name") == "copilot")
            self.assertEqual(cop["model"], "claude-opus-5.5")

            ns2 = type("NS", (), {"action": "use", "message": ["瞎写的模型"], "config": str(cfg_path),
                                  "json": False, "model": None})()
            self.assertEqual(cli.cmd_copilot(ns2), 2)
            self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["providers"][0]["model"],
                             "claude-opus-5.5")

            ns3 = type("NS", (), {"action": "models", "message": [], "config": str(cfg_path),
                                  "json": False, "model": None})()
            self.assertEqual(cli.cmd_copilot(ns3), 0)

            ns4 = type("NS", (), {"action": "use", "message": ["自动"], "config": str(cfg_path),
                                  "json": False, "model": None})()
            self.assertEqual(cli.cmd_copilot(ns4), 0)
            self.assertEqual(json.loads(cfg_path.read_text(encoding="utf-8"))["providers"][0]["model"], "auto")


if __name__ == "__main__":
    unittest.main()