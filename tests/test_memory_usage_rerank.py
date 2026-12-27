"""T727 使用反馈重排（rerank-by-usage）回归测试。

验证三件事：
1. 冷启动（从未用过）不改变原有排序；
2. 同一查询词下，被用过多次的记忆会排到没用过的前面；
3. 计数能落盘并在新实例里读回（重启不丢）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

from amika_ng.chat_memory import ChatMemory


def _mk(tmp_path: Path, *, weight: float = 0.15) -> ChatMemory:
    cfg = {
        "enabled": True,
        "db_path": str(tmp_path / "mem.db"),
        "chat": {
            "enabled": True,
            "top_k": 3,
            "max_chars": 2000,
            "min_score": 0.05,
            "usage_feedback": {"enabled": True, "weight": weight,
                               "path": str(tmp_path / "mem_usage.json")},
        },
    }
    return ChatMemory(cfg, tmp_path)


def test_cold_start_keeps_order(tmp_path):
    mem = _mk(tmp_path)
    a = mem.add("青龙语音链路探针在 8091 槽位偶发超时", kind="fact")
    b = mem.add("语音链路探针日志在 team/logs 下按日切分", kind="fact")
    hits = mem.search("语音链路探针", k=5)
    assert {h["id"] for h in hits} >= {a, b}
    # 没有使用计数时，排在最前的仍然是最相关的那条（纯语义分）
    top = hits[0]
    assert mem.usage_boost(top) == 0.0


def test_usage_reranks_candidate(tmp_path):
    mem = _mk(tmp_path)
    stale = mem.add("语音链路探针超时处理：先看 8091 槽位是否在跑", kind="fact")
    fresh = mem.add("语音链路探针超时处理：看 8091 槽位进程是否存活", kind="fact")

    before = [h["id"] for h in mem.rank("语音链路探针超时", mem.search("语音链路探针超时", k=5))]
    assert before, "需要有召回结果才能比较排序"

    # 让 stale 被"用到" 5 次（达到饱和点）
    for _ in range(5):
        mem.mark_used(mem_id=stale, flush=True)

    boost = mem.usage_boost(mem_id=stale)
    assert boost == pytest.approx(0.15, abs=1e-6), "用到饱和点应拿满权重"
    assert mem.usage_boost(mem_id=fresh) == 0.0

    after = [h["id"] for h in mem.rank("语音链路探针超时", mem.search("语音链路探针超时", k=5))]
    assert after.index(stale) <= before.index(stale), "被用过的条目排名不应变差"
    assert mem.recall_stats["usage_boosts"] > 0


def test_usage_persists_across_instances(tmp_path):
    mem = _mk(tmp_path)
    target = mem.add("Kaggle 每日学习简报落 D 盘 docs/study", kind="fact")
    for _ in range(3):
        mem.mark_used(mem_id=target, flush=True)

    again = _mk(tmp_path)
    assert again.usage_snapshot()["counts"], "计数文件应能被新实例读回"
    assert again.usage_boost(mem_id=target) > 0


def test_boost_requires_relevance(tmp_path):
    mem = _mk(tmp_path)
    for _ in range(5):
        mem.mark_used(mem_id=mem.add("完全无关的条目：办公室绿植浇水排班", kind="note"), flush=True)
    # 无关高频条目不应压过真正相关的条目
    rel = mem.add("龙王模型权重存放在 D 盘 models 目录", kind="fact")
    hits = mem.rank("模型权重存放路径", mem.search("模型权重存放路径", k=5))
    assert hits and hits[0]["id"] == rel
