# -*- coding: utf-8 -*-
"""T551 回归测试：journal_io 的并发写入、容错读取与坏行修复。

跑法：
    python -m pytest team/tests/test_journal_io.py -q
    python team/tests/test_journal_io.py          # 无 pytest 也能跑
"""
from __future__ import annotations

import json
import multiprocessing as mp
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import journal_io  # noqa: E402

PAYLOAD = "长文本" * 400  # 每行约 2.4KB，逼出多进程写交错


def _writer(path: str, worker: int, n: int) -> None:
    for i in range(n):
        journal_io.append(path, "t551_probe", worker=worker, seq=i, payload=PAYLOAD)


def test_concurrent_append_is_line_atomic():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "journal.jsonl"
        procs = [mp.Process(target=_writer, args=(str(p), w, 120)) for w in range(8)]
        for pr in procs:
            pr.start()
        for pr in procs:
            pr.join()
        st = journal_io.stats(p)
        assert st["bad"] == 0, f"出现坏行: {st['bad_samples'][:2]}"
        assert st["good"] == 8 * 120, st["good"]
        # 每行都必须是完整事件
        events = list(journal_io.iter_events(p))
        assert all(e.get("event") == "t551_probe" for e in events)
        assert {e["worker"] for e in events} == set(range(8))


def test_repair_drops_bad_lines_and_keeps_good():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "journal.jsonl"
        good = json.dumps({"ts": "2026-12-26T13:00:00", "event": "ok"}, ensure_ascii=False)
        p.write_bytes(
            (good + "\n").encode()
            + b'{"ts": "2026-12-26T13:00:01", "event": "half\n'
            + b'"}\n'
            + (good + "\n").encode()
        )
        before = journal_io.stats(p)
        assert before["bad"] == 2, before
        res = journal_io.repair(p)
        assert res["kept"] == 2 and res["dropped"] == 2, res
        after = journal_io.stats(p)
        assert after["bad"] == 0 and after["good"] == 2
        assert any(p.parent.glob(p.name + ".bad-*.log")), "坏行原文应留档"


def test_iter_events_tolerates_garbage():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "journal.jsonl"
        p.write_bytes(b'{"event":"a"}\n\xff\xfe not json\n{"event":"b"}\n')
        bad = []
        events = list(journal_io.iter_events(p, on_bad=lambda ln, raw: bad.append(ln)))
        assert [e["event"] for e in events] == ["a", "b"]
        assert bad == [2]


def test_append_falls_back_to_spill_then_merges():
    """主文件锁被占用时：append 必须落 spill（不丢），封口后 merge 回主文件。"""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "journal.jsonl"
        lock_path = p.with_name(p.name + ".lock")
        lfd = os.open(lock_path, os.O_CREAT | os.O_RDWR | journal_io._O_BINARY, 0o644)
        journal_io._lock_ex(lfd, 1)
        try:
            journal_io.append(p, "spill_probe", n=1)
            assert not p.exists(), "锁被占用时不应直写主文件"
            spills = list(p.parent.glob(p.name + ".spill.*.jsonl"))
            assert len(spills) == 1, spills
        finally:
            journal_io._unlock(lfd)
            os.close(lfd)

        # 把桶改成"上一分钟"，模拟已封口才允许合并
        old = (datetime.now() - timedelta(minutes=2)).strftime("%Y%m%d%H%M")
        spills[0].rename(p.with_name(f"{p.name}.spill.{os.getpid()}.{old}.jsonl"))
        res = journal_io.merge_spill(p)
        assert res["merged"] == 1 and res["buckets"] == 1, res
        assert not list(p.parent.glob(p.name + ".spill.*.jsonl")), "合并后桶应清空"
        events = list(journal_io.iter_events(p))
        assert [e["event"] for e in events] == ["spill_probe"]
        # 合并后的主文件必须仍是完好的单行
        st = journal_io.stats(p)
        assert st["bad"] == 0 and st["good"] == 1 and st["spill_pending"] == 0


def test_merge_does_not_lose_events_under_contention():
    """并发压测 + 强制锁抢占：最终总行数必须等于写入次数（零丢失）。"""
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "journal.jsonl"
        procs = [mp.Process(target=_writer, args=(str(p), w, 60)) for w in range(6)]
        for pr in procs:
            pr.start()
        # 期间反复抢锁 + 合并，制造真实竞争
        for _ in range(30):
            journal_io.merge_spill(p, older_than_minutes=-1)
        for pr in procs:
            pr.join()
        # 把所有桶名改成过期后统一合并
        old = (datetime.now() - timedelta(minutes=2)).strftime("%Y%m%d%H%M")
        for sp in list(p.parent.glob(p.name + ".spill.*.jsonl")):
            sp.rename(p.with_name(f"{p.name}.spill.{os.getpid()}.{old}.{sp.name}"))
        journal_io.merge_spill(p)
        st = journal_io.stats(p)
        assert st["bad"] == 0, st["bad_samples"][:2]
        assert st["good"] == 6 * 60, f"丢了事件：{st['good']} != {6 * 60}"
        assert st["spill_pending"] == 0


if __name__ == "__main__":
    test_concurrent_append_is_line_atomic()
    test_repair_drops_bad_lines_and_keeps_good()
    test_iter_events_tolerates_garbage()
    test_append_falls_back_to_spill_then_merges()
    test_merge_does_not_lose_events_under_contention()
    print("T551 全部测试通过")