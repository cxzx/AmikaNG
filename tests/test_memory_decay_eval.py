# -*- coding: utf-8 -*-
"""T215 脚手架回归测试：只测本脚本自身行为，不触碰 amika_ng。"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "experiments"))

from memory_decay_eval import (  # noqa: E402
    QAItem, decay_weight, load_memory, load_qa, parse_ts, retrieve, run_eval,
)


def test_decay_weight_monotonic():
    now = datetime.now(timezone.utc)
    fresh = decay_weight(now, 30.0, now)
    old = decay_weight(now - timedelta(days=60), 30.0, now)
    none = decay_weight(None, 30.0, now)
    assert fresh == 1.0
    assert 0.0 < old < 0.5
    assert none == 1.0  # 无时间戳保守不衰减


def test_retrieve_off_vs_on(tmp_path):
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=90)).isoformat()
    mem = [{"text": "语音断连 麦克风 修复", "timestamp": old},
           {"text": "语音断连 蓝牙 噪声", "timestamp": now.isoformat()},
           {"text": "无关条目", "timestamp": None}]
    item = QAItem(qid="1", question="语音断连怎么修", keywords=["语音断连"])
    off = retrieve(mem, item, use_decay=False, half_life=30, top_k=2, min_w=0.0)
    on = retrieve(mem, item, use_decay=True, half_life=30, top_k=2, min_w=0.2)
    assert len(off) == 2
    # 90 天条目权重 0.5^3≈0.125 < 0.2，被过滤；新条目保留且排前
    assert len(on) == 1
    assert on[0]["weight"] > 0.5


def test_io_roundtrip(tmp_path):
    mp = tmp_path / "m.jsonl"
    qp = tmp_path / "qa.jsonl"
    mp.write_text(json.dumps({"text": "指标 口径 A", "timestamp": None}) + "\n"
                  + "not-json-line\n", encoding="utf-8")
    qp.write_text(json.dumps({"qid": "x", "question": "q", "keywords": ["指标"]}) + "\n",
                  encoding="utf-8")
    mem = load_memory(mp)   # 1 条有效 + 1 条坏行被跳过
    qa = load_qa(qp)
    assert len(mem) == 1
    res = run_eval(mem, qa, use_decay=True, half_life=30, top_k=5, min_w=0.0)
    assert res["n_hit"] == 1 and res["hit_rate"] == 1.0


def test_missing_file_exit_code(tmp_path):
    import memory_decay_eval as mde
    rc = mde.main(["--memory", str(tmp_path / "nope.jsonl"),
                   "--qa", str(tmp_path / "nope2.jsonl"),
                   "--report", str(tmp_path / "r.md")])
    assert rc == 2
