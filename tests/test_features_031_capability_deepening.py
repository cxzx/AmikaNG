# -*- coding: utf-8 -*-
import importlib.util
import json
from pathlib import Path

from amika_ng.selfmodel import distill
from amika_ng.selfmodel.capabilities import CAPABILITY_SPECS

ROOT = Path(__file__).resolve().parents[1]


def _load_builder():
    path = ROOT / "scripts" / "curriculum_capability_deepening.py"
    spec = importlib.util.spec_from_file_location("capability_deepening", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def test_capability_specs_cover_96_unique_entries():
    names = [s["name"] for s in CAPABILITY_SPECS]
    assert len(names) >= 96
    assert len(names) == len(set(names))
    # 0.31.0 的 96 项基础能力必须全部保留（0.33.0 增补到 134 项）
    for base in ("memory.list", "vision.image", "voice.speak", "chat.human", "storage.lowspec"):
        assert base in names


def test_deepening_pairs_clean_and_tool_calls_valid():
    mod = _load_builder()
    raw = mod.build_pairs()
    assert len(raw) == 78
    cleaned, stats = distill.clean_pairs([(p["user"], p["assistant"]) for p in raw], max_q=120, max_a=300)
    assert len(cleaned) == 78 and stats["dropped_refusal"] == 0
    for p in raw[:36]:
        call = json.loads(p["assistant"])
        assert call.get("tool") and isinstance(call.get("args"), dict)
    keywords = ("摄像头", "CAD", "音色", "口型", "SWOT", "AMSC1", "OCR", "字幕", "像人一样")
    text = "\n".join(p["user"] + p["assistant"] for p in raw)
    for kw in keywords:
        assert kw in text


def test_independent_hub_auto_binds_supermodel():
    from amika_ng.selfmodel.capabilities import CapabilityDispatcher

    hub = CapabilityDispatcher({})
    status = hub.status()
    assert status["superbody_bound"] is True
    assert status["superbody_source"] == "auto"
    for name, args in (
        ("ui.surfaces", {}),
        ("storage.status", {}),
        ("native.ooxml_status", {}),
        ("native.wakeword_status", {}),
        ("chat.human", {"text": "你好", "local_only": True}),
    ):
        result = hub.invoke(name, args)
        assert result["ok"], result


def test_deepening_pairs_are_in_training_store():
    conv = ROOT / "data" / "supermodel" / "conversations.jsonl"
    rows = [json.loads(line) for line in conv.read_text(encoding="utf-8").splitlines() if line.strip()]
    matched = [r for r in rows if r.get("source") == "curriculum:capability-deepening"]
    assert len(matched) == 78
    report = json.loads((ROOT / "data" / "supermodel" / "capability_deepening_031.json").read_text(encoding="utf-8"))
    assert report["cleaned_pairs"] == 78 and report["appended_web_pairs"] == 78