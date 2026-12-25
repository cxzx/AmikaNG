"""Mem0 式记忆固化（ADD/UPDATE/DELETE/NOOP）最小实现。

思想来源：Mem0 (arXiv:2504.19413)——对话结束后异步提取事实，
与既有记忆比对后增量维护，替代无限追加。
证据等级：机制 B（设计采纳）；论文 +26%/-91% p95 等 ROI 数字为 C 级，
未本地复测，不作为立项依据。

用法（长庚在网关回复完成后异步调用）：
    from amika_ng.memory_consolidation import Consolidator
    cons = Consolidator(memory, llm_call=my_llm_fn)
    cons.consolidate(messages)   # 非阻塞：内部起线程
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any, Callable, Optional

log = logging.getLogger("amika_ng.memory_consolidation")

# LLM 输出中的 JSON 提取（与 agent.py 同思路，独立实现避免循环依赖）
_JSON_RE = re.compile(r"\{.*\}", re.S)


class ConsolidationError(Exception):
    pass


def _extract_json(text: str) -> Optional[dict]:
    if not text:
        return None
    m = _JSON_RE.search(str(text))
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


_PROMPT = """你是记忆固化器。从下面的对话里提取需要长期记住的用户事实，
并与既有记忆比对，输出一个 JSON：
{"ops": [{"op": "ADD|UPDATE|DELETE|NOOP", "fact": "...", "old": "...", "new": "..."}]}
规则：
- 只保留稳定事实/偏好，丢弃寒暄、临时性内容
- 与既有记忆矛盾 -> UPDATE（old=旧内容, new=新内容）
- 既有记忆已失效 -> DELETE（old=旧内容）
- 无新增 -> {"ops": []}
输出只含 JSON。

既有记忆：
{existing}

对话：
{dialogue}"""


class Consolidator:
    """对话后异步固化。llm_call(prompt) -> str 由调用方注入（网关的模型客户端）。"""

    def __init__(self, memory: Any, llm_call: Callable[[str], str],
                 *, interval: float = 30.0, max_turns: int = 20):
        self.memory = memory
        self.llm_call = llm_call
        self.interval = max(5.0, float(interval))
        self.max_turns = max(2, int(max_turns))
        self.enabled = True
        self.stats = {"runs": 0, "add": 0, "update": 0, "delete": 0, "noop": 0, "errors": 0}

    # -------------------------------------------------------------- 主入口
    def consolidate(self, messages: list[dict]) -> Optional[threading.Thread]:
        """非阻塞固化：起后台线程，返回 Thread（同步场景可 join）。"""
        if not self.enabled or not isinstance(messages, list) or len(messages) < 2:
            return None
        thread = threading.Thread(target=self._run, args=(messages,), daemon=True,
                                  name="memory-consolidation")
        thread.start()
        return thread

    def consolidate_sync(self, messages: list[dict]) -> dict:
        return self._run(messages)

    # -------------------------------------------------------------- 内部
    def _run(self, messages: list[dict]) -> dict:
        try:
            result = self._consolidate_now(messages)
            self.stats["runs"] += 1
            return result
        except Exception as exc:
            self.stats["errors"] += 1
            log.warning("记忆固化失败: %s", exc)
            return {"ops": []}

    def _dialogue_text(self, messages: list[dict]) -> str:
        lines = []
        for m in messages[-self.max_turns * 2:]:
            if not isinstance(m, dict):
                continue
            role = str(m.get("role") or "").strip()
            content = str(m.get("content") or "").strip()
            if role and content:
                lines.append(f"{role}: {content[:500]}")
        return "\n".join(lines)

    def _existing_block(self, query: str) -> str:
        try:
            hits = self.memory.search(query, k=10)
            return "\n".join(f"- {h.get('content', '')}" for h in (hits or [])) or "（无）"
        except Exception:
            return "（无）"

    def _consolidate_now(self, messages: list[dict]) -> dict:
        dialogue = self._dialogue_text(messages)
        if not dialogue:
            return {"ops": []}
        # 用最后一条用户消息做既有记忆召回锚点
        last_user = ""
        for m in reversed(messages):
            if isinstance(m, dict) and m.get("role") == "user":
                last_user = str(m.get("content") or "")[:200]
                break
        prompt = _PROMPT.format(existing=self._existing_block(last_user), dialogue=dialogue)
        raw = self.llm_call(prompt)
        parsed = _extract_json(raw)
        if parsed is None:
            raise ConsolidationError("LLM 输出无法解析为 JSON")
        ops = parsed.get("ops")
        if not isinstance(ops, list):
            raise ConsolidationError("ops 不是列表")
        applied = {"ops": []}
        for op in ops[:8]:  # 单轮上限 8 条，防爆量
            if not isinstance(op, dict):
                continue
            kind = str(op.get("op") or "NOOP").upper()
            if kind not in ("ADD", "UPDATE", "DELETE", "NOOP"):
                continue
            handled = self._apply(kind, op)
            if handled:
                applied["ops"].append({"op": kind, **{k: v for k, v in op.items() if k != "op"}})
                self.stats[kind.lower()] = self.stats.get(kind.lower(), 0) + 1
        return applied

    def _apply(self, kind: str, op: dict) -> bool:
        fact = str(op.get("new") or op.get("fact") or "").strip()
        old = str(op.get("old") or "").strip()
        if kind in ("ADD", "UPDATE"):
            if not fact or len(fact) < 3:
                return False
            self._write(fact)
            if kind == "UPDATE" and old:
                self._delete(old)
            return True
        if kind == "DELETE":
            if old:
                self._delete(old)
            return bool(old)
        return True  # NOOP 记账

    def _write(self, fact: str) -> None:
        store = self.memory.store()
        store.add(title="固化事实", content=fact, kind="fact",
                  source="consolidation") if hasattr(store, "add") else None

    def _delete(self, old: str) -> None:
        try:
            store = self.memory.store()
            if hasattr(store, "delete_by_content"):
                store.delete_by_content(old)
            else:
                log.warning("memory_store 缺 delete_by_content，DELETE 降级为忽略")
        except Exception as exc:
            log.warning("记忆删除失败: %s", exc)
