# -*- coding: utf-8 -*-
"""T392: amika_ng/memory_consolidation.py 单测（按真实 Consolidator API 重写）。

覆盖：
- ADD / UPDATE / DELETE / NOOP 四分支的 store 副作用与 applied 记账
- ops 上限 8、非 dict op 与未知 op 跳过
- 坏 JSON / ops 非列表 -> ConsolidationError 被 _run 捕获（errors+1, runs 不变）
- 异步：daemon 线程执行；守卫条件（<2 条消息）返回 None 且不触发 llm
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import time

_MODULE_PATH = (
    pathlib.Path(__file__).resolve().parents[1] / "amika_ng" / "memory_consolidation.py"
)

_spec = importlib.util.spec_from_file_location("memory_consolidation_under_test", _MODULE_PATH)
mc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mc)


class FakeStore:
    """对应源码调用：store.add(title=..., content=..., kind=..., source=...)"""

    def __init__(self):
        self.rows = []      # 记录 content
        self.deleted = []   # 记录 delete_by_content 的入参

    def add(self, **kwargs):
        self.rows.append(kwargs.get("content", ""))

    def delete_by_content(self, old):
        self.deleted.append(old)
        return True


class FakeMemory:
    """Consolidator 用到 memory.search（召回）与 memory.store()（读写）。"""

    def __init__(self):
        self.store_obj = FakeStore()
        self.search_calls = 0

    def search(self, query, k=10):
        self.search_calls += 1
        return []

    def store(self):
        return self.store_obj


class FakeLLM:
    def __init__(self, ops):
        self.ops = ops
        self.calls = 0

    def __call__(self, prompt):
        self.calls += 1
        return json.dumps({"ops": self.ops}, ensure_ascii=False)


def _make(ops):
    mem = FakeMemory()
    llm = FakeLLM(ops)
    cons = mc.Consolidator(mem, llm_call=llm)
    return cons, mem, llm


def _messages(n=3):
    return [{"role": "user" if i % 2 == 0 else "assistant",
             "content": f"消息{i}"} for i in range(n)]


# ---------- ADD ----------

def test_add_with_fact_writes_store():
    cons, mem, _ = _make([{"op": "ADD", "fact": "用户偏好深色主题"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.rows == ["用户偏好深色主题"]
    assert result == {"ops": [{"op": "ADD", "fact": "用户偏好深色主题"}]}
    assert cons.stats["add"] == 1


def test_add_short_fact_no_write():
    # fact 长度 <3 不落库、不记账
    cons, mem, _ = _make([{"op": "ADD", "fact": "ab"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.rows == []
    assert result == {"ops": []}
    assert cons.stats["add"] == 0


# ---------- UPDATE ----------

def test_update_with_old_writes_and_deletes():
    cons, mem, _ = _make([
        {"op": "UPDATE", "new": "新地址在上海", "old": "旧地址在北京"},
    ])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.rows == ["新地址在上海"]
    assert mem.store_obj.deleted == ["旧地址在北京"]
    assert cons.stats["update"] == 1
    assert result["ops"][0]["op"] == "UPDATE"


def test_update_without_old_only_writes():
    cons, mem, _ = _make([{"op": "UPDATE", "fact": "只写不删的更新"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.rows == ["只写不删的更新"]
    assert mem.store_obj.deleted == []
    assert cons.stats["update"] == 1


# ---------- DELETE ----------

def test_delete_with_old_deletes():
    cons, mem, _ = _make([{"op": "DELETE", "old": "过时事实"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.deleted == ["过时事实"]
    assert mem.store_obj.rows == []
    assert cons.stats["delete"] == 1
    assert result["ops"] == [{"op": "DELETE", "old": "过时事实"}]


def test_delete_without_old_noop_side_effect():
    cons, mem, _ = _make([{"op": "DELETE", "reason": "无 old"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.deleted == []
    assert result == {"ops": []}
    assert cons.stats["delete"] == 0


# ---------- NOOP / 非法项 ----------

def test_noop_only_records():
    cons, mem, _ = _make([{"op": "NOOP", "reason": "无需变更"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.writes if False else True  # FakeStore 无 writes 字段，用 rows/deleted 判定
    assert mem.store_obj.rows == [] and mem.store_obj.deleted == []
    assert result == {"ops": [{"op": "NOOP", "reason": "无需变更"}]}
    assert cons.stats["noop"] == 1


def test_unknown_op_skipped():
    cons, mem, _ = _make([{"op": "PURGE", "fact": "未知操作"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.rows == [] and mem.store_obj.deleted == []
    assert result == {"ops": []}


def test_non_dict_op_skipped():
    cons, mem, _ = _make(["不是字典", {"op": "ADD", "fact": "合法事实没问题"}])
    result = cons.consolidate_sync(_messages())
    assert mem.store_obj.rows == ["合法事实没问题"]
    assert len(result["ops"]) == 1


def test_ops_cap_eight():
    ops = [{"op": "ADD", "fact": f"事实编号{i}xx"} for i in range(10)]
    cons, mem, _ = _make(ops)
    result = cons.consolidate_sync(_messages())
    assert len(mem.store_obj.rows) == 8
    assert len(result["ops"]) == 8


# ---------- 错误路径 ----------

def test_bad_json_counts_error():
    class BadLLM:
        def __call__(self, prompt):
            return "这不是JSON"

    cons, mem, _ = _make([])
    cons.llm_call = BadLLM()
    result = cons.consolidate_sync(_messages())
    assert result == {"ops": []}
    assert cons.stats["errors"] == 1
    assert cons.stats["runs"] == 0


def test_ops_not_list_counts_error():
    class ListlessLLM:
        def __call__(self, prompt):
            return json.dumps({"ops": "不是列表"})

    cons, mem, _ = _make([])
    cons.llm_call = ListlessLLM()
    result = cons.consolidate_sync(_messages())
    assert result == {"ops": []}
    assert cons.stats["errors"] == 1
    assert cons.stats["runs"] == 0


# ---------- 异步与守卫 ----------

def test_consolidate_async_runs_in_thread():
    cons, mem, _ = _make([{"op": "ADD", "fact": "异步事实没问题"}])
    thread = cons.consolidate(_messages())
    assert isinstance(thread, type(threading_module().Thread))
    assert thread.daemon is True
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert mem.store_obj.rows == ["异步事实没问题"]


def test_consolidate_guard_short_messages_returns_none():
    cons, mem, llm = _make([])
    assert cons.consolidate(_messages(1)) is None   # 只有 1 条
    assert cons.consolidate([]) is None             # 空列表
    assert cons.consolidate("不是列表") is None      # 非列表
    assert llm.calls == 0
    assert mem.store_obj.rows == []


def test_consolidate_disabled_returns_none():
    cons, mem, llm = _make([{"op": "ADD", "fact": "禁用后不执行"}])
    cons.enabled = False
    assert cons.consolidate(_messages()) is None
    assert llm.calls == 0


# ---------- 工具 ----------

def threading_module():
    import threading
    return threading


def test_extract_json_helpers():
    assert mc._extract_json('前缀 {"ops": []} 后缀') == {"ops": []}
    assert mc._extract_json("没有任何大括号") is None
    assert mc._extract_json("") is None
    assert mc._extract_json("{[1,2]}") is None  # 非 dict
