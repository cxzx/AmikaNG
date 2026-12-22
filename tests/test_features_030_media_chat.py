"""0.30.0 自研会议、视频字幕同传、拟人日常聊天与自研 Windows 兼容层回归。"""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

import pytest

from amika_ng import selfmedia as sm
from amika_ng.selfchat import HumanLikeChat, HUMAN_STYLE_PROMPT, detect_lang
from amika_ng import selfwin


# --------------------------------------------------------------------------- 自研会议
def test_meeting_extractive_minutes_and_files(tmp_path):
    mt = sm.SelfMeeting("周会")
    mt.add_segment("今天讨论项目进度和发布计划。", start=0, end=3, speaker="张三")
    mt.add_segment("我们决定周五完成测试。", start=3, end=6, speaker="李四")
    mt.add_segment("我需要跟进客户反馈，下周一提交报告。", start=6, end=10, speaker="张三")
    mt.add_segment("目前的阻塞是预算不够，存在延期风险。", start=10, end=14, speaker="李四")
    m = mt.summarize()
    assert m["ok"] and m["engine"] == "amika-self-meeting"
    assert m["participants"] == ["张三", "李四"]
    assert m["segments"] == 4
    assert any("决定" in x for x in m["decisions"])
    assert any("跟进" in x or "提交" in x for x in m["action_items"])
    assert any("风险" in x or "阻塞" in x for x in m["risks"])
    assert m["summary"]
    md = mt.to_markdown()
    assert "# 周会" in md and "## 待办事项" in md and "- [ ]" in md
    res = mt.save(tmp_path, formats=("md", "json", "srt", "txt"))
    assert set(res["files"]) == {"md", "json", "srt", "txt"}
    data = json.loads(Path(res["files"]["json"]).read_text(encoding="utf-8"))
    assert data["minutes"]["title"] == "周会"
    assert "-->" in Path(res["files"]["srt"]).read_text(encoding="utf-8")


def test_meeting_wav_ingest_uses_injected_superbody(tmp_path):
    import math, struct, wave
    wav = tmp_path / "talk.wav"
    sr = 16000
    samples = [0.0] * 1600 + [0.4 * math.sin(2 * math.pi * 440 * i / sr) for i in range(8000)] + [0.0] * 2400
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(b"".join(struct.pack("<h", int(v * 32767)) for v in samples))

    class _Sb:
        def transcribe(self, path):
            return {"ok": True, "text": "我们决定下周完成发布。"}

    mt = sm.SelfMeeting("音频会")
    got = mt.ingest_wav(wav, superbody=_Sb(), speaker="发言者A")
    assert got["ok"] and got["segments_added"] >= 1
    assert mt.segments[0]["speaker"] == "发言者A"
    m = mt.summarize()
    assert any("决定" in x for x in m["decisions"])


# --------------------------------------------------------------------------- 字幕
def test_srt_vtt_ass_roundtrip_and_merge():
    cues = [{"start": 0.5, "end": 2.0, "text": "你好"},
            {"start": 2.4, "end": 4.0, "text": "谢谢"},
            {"start": 10.0, "end": 11.5, "text": "再见"}]
    srt = sm.build_srt(cues)
    assert "00:00:00,500 --> 00:00:02,000" in srt and "你好" in srt
    parsed = sm.parse_srt(srt)
    assert len(parsed) == 3 and abs(parsed[0]["start"] - 0.5) < 1e-6
    assert sm.build_vtt(cues).startswith("WEBVTT")
    ass = sm.build_ass(cues)
    assert "[V4+ Styles]" in ass and "Dialogue: 0" in ass
    merged = sm.merge_cues(cues, max_chars=20, max_gap=1.0)
    assert len(merged) == 2  # 前两条合并
    assert merged[0]["text"] == "你好 谢谢"
    shifted = sm.shift_cues(cues, 1.5)
    assert shifted[0]["start"] == 2.0


def test_translate_srt_file_and_streaming_session(tmp_path):
    srt = tmp_path / "in.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\n你好\n\n2\n00:00:02,000 --> 00:00:04,000\n谢谢\n",
                   encoding="utf-8")
    out = tmp_path / "out.srt"
    res = sm.translate_srt_file(srt, out, "en")
    assert res["ok"] and res["cues"] == 2 and res["format"] == "srt"
    text = out.read_text(encoding="utf-8")
    assert "Hello" in text and "Thank you" in text
    vtt = tmp_path / "out.vtt"
    res2 = sm.translate_srt_file(srt, vtt, "en", fmt="vtt")
    assert res2["format"] == "vtt" and vtt.read_text(encoding="utf-8").startswith("WEBVTT")

    seen = []
    sess = sm.LiveSubtitleSession("en", on_cue=seen.append)
    c1 = sess.feed("大家好", 0, 1.5)
    c2 = sess.feed("我们开始吧", 1.5, 3.0)
    c3 = sess.feed("完全未知的一句话", 3.0, 4.0)
    assert c1["text"] == "Hello everyone" and c2["text"] == "Let's begin"
    assert c3["translated"] is False and c3["text"] == "完全未知的一句话"
    assert len(seen) == 3 and "Hello everyone" in sess.srt()


def test_phrase_translator_supported_languages_and_passthrough():
    tr = sm.SelfPhraseTranslator()
    assert tr.translate("谢谢", "ru")["text"] == "Спасибо"
    assert tr.translate("谢谢", "ja")["text"] == "ありがとう"
    assert tr.translate("thank you", "zh-CN")["text"] == "谢谢"
    same = tr.translate("已经是目标语言", "zh-CN")
    assert same["passthrough"] is True and same["coverage"] == 1.0
    unknown = tr.translate("量子色动力学是研究强相互作用的学科", "en")
    assert unknown["translated"] is False and unknown["coverage"] == 0.0
    assert sm.media_status()["external_dependencies"] == []


# --------------------------------------------------------------------------- 拟人聊天
def test_human_chat_greeting_name_emotion_and_joke():
    chat = HumanLikeChat(seed=3)
    r = chat.reply("你好")
    assert r["ok"] and r["intent"] == "greeting" and r["text"]
    r = chat.reply("我叫小明，很高兴认识你")
    assert chat.user_name == "小明" and "小明" in r["text"]
    r = chat.reply("你好呀")
    assert "小明" in r["text"]  # 记得名字
    r = chat.reply("今天好累啊")
    assert r["intent"] == "emotion_tired" and r["text"]
    r = chat.reply("讲个笑话")
    assert r["intent"] == "joke" and r["text"]
    r = chat.reply("谢谢你")
    assert r["intent"] == "thanks"
    assert len(chat.history) <= chat.history_limit
    assert chat.status()["turns"] == 6


def test_human_chat_english_russian_and_unknown():
    chat = HumanLikeChat()
    assert detect_lang("hello there") == "en"
    assert detect_lang("привет") == "ru"
    en = chat.reply("Hello, my name is Alex")
    assert en["lang"] == "en" and "Alex" in en["text"]
    ru = chat.reply("Привет")
    assert ru["lang"] == "ru" and ru["text"]
    open_q = HumanLikeChat().reply("请证明黎曼猜想")
    assert open_q["intent"] == "open" and open_q["text"]
    called = []
    def brain(text, hist):
        called.append(text)
        return "这是超模型的回答"
    chat2 = HumanLikeChat(brain=brain)
    got = chat2.reply("你怎么看量子纠缠？")
    assert called and got["text"] == "这是超模型的回答"
    assert HUMAN_STYLE_PROMPT and "日常聊天" in HUMAN_STYLE_PROMPT


# --------------------------------------------------------------------------- 自研 Windows 兼容层
def test_selfwin_status_and_noop_fallbacks(tmp_path):
    st = selfwin.status()
    assert st["ok"] and st["version"] == selfwin.SELFWIN_VERSION
    assert st["third_party_win32"] == []
    assert selfwin.play_sound(tmp_path / "nope.wav") is False
    assert selfwin.stop_sound() in (True, False)
    assert selfwin.reg_query(None, "x") is None
    assert selfwin.reg_enum_keys(None) == []
    if selfwin.available():
        pid = selfwin.d("kernel32").GetCurrentProcessId()
        assert int(pid) > 0
    # 空代理永不在导入期抛出
    proxy = selfwin._NullDll()
    assert proxy.Anything(1, 2) == 0


def test_no_direct_win32_or_thirdparty_dependencies_in_source():
    root = Path(__file__).resolve().parents[1] / "amika_ng"
    forbidden_roots = {"win32api", "win32gui", "win32con", "win32com", "win32process", "win32service",
                       "pywin", "pywintypes", "pythoncom", "comtypes", "pywinauto", "pystray",
                       "winsound", "winreg", "_winreg"}
    offenders = []
    for p in root.rglob("*.py"):
        if p.name == "selfwin.py":
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    if a.name.split(".")[0] in forbidden_roots or a.name.startswith("PIL"):
                        offenders.append((str(p.relative_to(root)), node.lineno, a.name))
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.split(".")[0] in forbidden_roots or node.module.startswith("PIL"):
                    offenders.append((str(p.relative_to(root)), node.lineno, node.module))
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute):
                # ctypes.windll / ctypes.WinDLL
                try:
                    chain = ast.unparse(node).split(".")[:3]
                except Exception:
                    chain = []
                if chain[:2] == ["ctypes", "windll"] or chain[:2] == ["ctypes", "WinDLL"]:
                    offenders.append((str(p.relative_to(root)), node.lineno, ast.unparse(node)))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                try:
                    if ast.unparse(node.func).startswith("ctypes.WinDLL"):
                        offenders.append((str(p.relative_to(root)), node.lineno, "ctypes.WinDLL"))
                except Exception:
                    pass
    assert offenders == [], offenders
    req = (root.parent / "requirements-local.txt").read_text(encoding="utf-8")
    active = [ln for ln in req.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert not any("pystray" in ln.lower() or "pillow" in ln.lower() for ln in active)


# --------------------------------------------------------------------------- 接入 SuperBody / 能力中枢
class _Brain:
    def chat(self, messages, **kw):
        class R:
            content = "嗯，我在听。"
            model = "fake"
            raw = {"source": "fake"}
        return R()


def test_superbody_small_talk_meeting_subtitles_and_hub(tmp_path):
    from amika_ng.superbody import SuperMultimodal
    cfg = {"superbody": {"enabled": True, "human_chat": True, "brain": "self",
                         "asr_backend": "self", "tts_backend": "self", "memory_enabled": False},
           "memory": {"enabled": False}, "selfmodel": {"enabled": False},
           "interpret": {"tts": {"enabled": False}}, "voicebank": {"dir": str(tmp_path / "voices")}}
    sb = SuperMultimodal(cfg, brain=_Brain())
    local = sb.small_talk("你好", local_only=True)
    assert local["ok"] and local["engine"] == "amika-human-chat"
    remote = sb.small_talk("今天有点累")
    assert remote["ok"] and remote["human"] is True
    mt = sb.meeting_minutes("我们决定周五发布。我需要完成测试报告。", title="项目会")
    assert mt["ok"] and "markdown" in mt and any("决定" in x for x in mt["decisions"])
    srt = tmp_path / "x.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\n你好\n", encoding="utf-8")
    out = tmp_path / "x_en.srt"
    tr = sb.video_subtitles(srt_path=srt, out_path=out, target_lang="en")
    assert tr["ok"] and "Hello" in out.read_text(encoding="utf-8")
    st = sb.hub.status()
    assert st["total"] == st["available"] and st["total"] >= 96
    assert "自研媒体与聊天" in st["categories"]
    assert {"input.type", "input.key", "input.click", "input.clipboard"} <= set(st["names"])
    # hub chat.human 本地直达
    got = sb.hub.invoke("chat.human", {"text": "谢谢"}, confirm=False)
    assert got["ok"], got
    res = got.get("result") or got
    assert res.get("ok") and res.get("text")


def test_selfinput_combo_status_and_nonwindows_fallback(monkeypatch):
    from amika_ng import selfinput as si
    assert si.parse_combo("ctrl+shift+esc") == [0x11, 0x10, 0x1B]
    assert si.parse_combo("alt+f4") == [0x12, 0x73]
    with pytest.raises(ValueError):
        si.parse_combo("不存在的键")
    st = si.status()
    assert st["ok"] and st["engine"] == "amika-self-input" and st["external_dependencies"] == []
    assert si.type_text("")["ok"] is False
    monkeypatch.setattr(si.selfwin, "available", lambda: False)
    for r in (si.type_text("hello"), si.press_key("enter"), si.click(10, 20), si.scroll(1)):
        assert r["ok"] is False and "Windows" in r["error"]
    assert si.get_clipboard() == "" and si.set_clipboard("x") is False


def test_selfinput_windows_clipboard_and_unicode(monkeypatch):
    from amika_ng import selfinput as si
    if not si.selfwin.available():
        pytest.skip("非 Windows 环境，跳过真实剪贴板测试")
    before = si.get_clipboard()
    try:
        assert si.set_clipboard("AmikaNG-自研中文输入-テスト") is True
        assert si.get_clipboard() == "AmikaNG-自研中文输入-テスト"
    finally:
        si.set_clipboard(before)
    # 不真的向当前前台窗口打字：替换 SendInput/keybd_event 发送函数做行为验证
    sent = []
    monkeypatch.setattr(si, "_send_key_event", lambda vk, up=False: sent.append(("vk", vk, up)) or True)
    monkeypatch.setattr(si, "_send_input", lambda inp: sent.append(("inp", inp.u.ki.wScan, inp.u.ki.dwFlags)) or True)
    res = si.type_text("ab\n中", method="unicode")
    assert res["ok"] and res["method"] == "unicode" and res["chars"] == 4
    assert sent