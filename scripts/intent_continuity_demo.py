# -*- coding: utf-8 -*-
"""intent_continuity_demo.py — 跨会话意图未竟续接引擎原型（0→1 首创，T437）。

不依赖角色扮演、不重放历史消息：把用户尚未完成的创作/推理/编程意图压缩为
可 JSON 持久化的任务状态（IntentTask），跨会话按状态恢复，并根据新输入
判断继续（RESUME）、暂停（PAUSE）或终止（TERMINATE）。

仅用 Python 标准库，独立可运行：
    python scripts/intent_continuity_demo.py

输出包含：INTENT_CAPTURED / INTENT_RESUMED / INTENT_PAUSED / INTENT_CLOSED / PASS
退出码 0 表示全部行为验证通过。
"""
from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import dataclass, field, asdict
from typing import List, Optional

# ---------------------------------------------------------------------------
# 状态定义
# ---------------------------------------------------------------------------

STATUS_ACTIVE = "ACTIVE"      # 已捕获，进行中
STATUS_PAUSED = "PAUSED"      # 显式暂停，等待恢复线索
STATUS_CLOSED = "CLOSED"      # 已完成或终止，不再自动恢复

# 决策动作
ACT_RESUME = "RESUME"
ACT_PAUSE = "PAUSE"
ACT_TERMINATE = "TERMINATE"
ACT_IDLE = "IDLE"

# 输入信号词表（最小原型：关键词匹配，不上模型）
CONTINUE_SIGNALS = ("继续", "接着", "接下来", "continue")
PAUSE_SIGNALS = ("先停", "暂停", "回头再说", "稍后再说", "pause")
TERMINATE_SIGNALS = ("放弃", "取消", "不做了", "换个话题", "终止")


@dataclass
class IntentTask:
    """一条未竟意图的完整可恢复状态。"""

    intent_id: str                      # 意图标识
    goal: str                           # 原始目标
    done_steps: List[str] = field(default_factory=list)      # 已完成步骤
    pending_steps: List[str] = field(default_factory=list)   # 未完成步骤
    clues: List[str] = field(default_factory=list)           # 恢复线索（关键词）
    status: str = STATUS_ACTIVE

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_json(cls, raw: str) -> "IntentTask":
        data = json.loads(raw)
        return cls(**data)


# ---------------------------------------------------------------------------
# 引擎：四个公开操作 capture / resume / pause / close + 决策 decide
# ---------------------------------------------------------------------------

class IntentContinuity:
    """跨会话意图续接引擎。每次实例化相当于一个新会话，状态只来自 JSON 文件。"""

    def __init__(self, store_path: str):
        self.store_path = store_path
        self.task: Optional[IntentTask] = None
        self._loaded = False

    # ---- 内部：持久化 ----

    def _load(self) -> Optional[IntentTask]:
        if self._loaded:
            return self.task
        self._loaded = True
        if os.path.exists(self.store_path):
            with open(self.store_path, "r", encoding="utf-8") as f:
                self.task = IntentTask.from_json(f.read())
        return self.task

    def _save(self) -> None:
        os.makedirs(os.path.dirname(self.store_path) or ".", exist_ok=True)
        with open(self.store_path, "w", encoding="utf-8") as f:
            f.write(self.task.to_json())

    # ---- 公开操作 1：捕获新意图 ----

    def capture(self, goal: str, steps: List[str], clues: List[str]) -> IntentTask:
        """捕获一条未竟意图：原始目标 + 步骤清单 + 恢复线索。"""
        self.task = IntentTask(
            intent_id="intent-" + uuid.uuid4().hex[:8],
            goal=goal,
            done_steps=[],
            pending_steps=list(steps),
            clues=list(clues),
            status=STATUS_ACTIVE,
        )
        self._save()
        return self.task

    # ---- 公开操作 2：跨会话恢复 ----

    def resume(self) -> Optional[IntentTask]:
        """从持久化状态恢复任务；CLOSED 的任务拒绝恢复。"""
        task = self._load()
        if task is None:
            return None
        if task.status == STATUS_CLOSED:
            return None
        task.status = STATUS_ACTIVE
        self._save()
        return task

    # ---- 公开操作 3：推进一步（会话内工作） ----

    def step_done(self, step: str) -> Optional[IntentTask]:
        """把一个未完成步骤标记为完成。"""
        if self.task is None or self.task.status == STATUS_CLOSED:
            return None
        if step in self.task.pending_steps:
            self.task.pending_steps.remove(step)
            self.task.done_steps.append(step)
        self._save()
        return self.task

    # ---- 公开操作 4：暂停 ----

    def pause(self) -> Optional[IntentTask]:
        """显式暂停：状态落盘为 PAUSED，等下次会话凭恢复线索续接。"""
        if self.task is None or self.task.status == STATUS_CLOSED:
            return None
        self.task.status = STATUS_PAUSED
        self._save()
        return self.task

    # ---- 公开操作 5：关闭 ----

    def close(self) -> Optional[IntentTask]:
        """关闭任务：CLOSED 后 resume() 不再自动恢复。"""
        if self.task is None:
            return None
        self.task.status = STATUS_CLOSED
        self._save()
        return self.task

    # ---- 决策：根据新输入判断继续/暂停/终止 ----

    def decide(self, new_input: str) -> str:
        """不重放历史消息，只看当前状态 + 新输入信号。"""
        task = self._load()
        if task is None or task.status == STATUS_CLOSED:
            return ACT_IDLE
        text = new_input.strip().lower()
        if any(s in text for s in TERMINATE_SIGNALS):
            return ACT_TERMINATE
        if any(s in text for s in PAUSE_SIGNALS):
            return ACT_PAUSE
        hit_clue = any(c.lower() in text for c in task.clues)
        if any(s in text for s in CONTINUE_SIGNALS) or hit_clue:
            return ACT_RESUME
        return ACT_IDLE


# ---------------------------------------------------------------------------
# 演示：一条编程任务跨三次会话
# ---------------------------------------------------------------------------

GOAL = "给 Amika 桌宠写一个龙女表情图集生成脚本"
STEPS = [
    "step1: 定义表情事件到口型参数的映射表",
    "step2: 实现 SVG 脸谱渲染函数",
    "step3: 输出 PNG 图集并做一致性检查",
]
CLUES = ["表情图集", "龙女", "口型参数"]

REPORT: List[str] = []


def _report(line: str) -> None:
    REPORT.append(line)
    print(line)


def run_session(store_path: str, session_no: int, inputs: List[str]) -> None:
    """每个会话新建引擎实例：状态只来自 JSON，不共享内存。"""
    _report("")
    _report("=" * 62)
    _report("会话 %d 开始（新实例，状态仅来自 %s）" % (session_no, os.path.basename(store_path)))
    _report("=" * 62)
    engine = IntentContinuity(store_path)

    if session_no == 1:
        task = engine.capture(GOAL, STEPS, CLUES)
        _report("INTENT_CAPTURED id=%s goal=%s" % (task.intent_id, task.goal))
        _report("  目标: %s" % task.goal)
        _report("  未完成步骤: %s" % " | ".join(task.pending_steps))
        # 会话1：做掉 step1，然后用户说先停
        engine.step_done(STEPS[0])
        _report("  本会话推进: %s" % STEPS[0])
        for text in inputs:
            act = engine.decide(text)
            _report("  decide(%r) -> %s" % (text, act))
            if act == ACT_PAUSE:
                engine.pause()
                _report("INTENT_PAUSED done=%d pending=%d status=%s"
                        % (len(task.done_steps), len(task.pending_steps), task.status))
        return

    # 会话 2 / 3：先恢复
    act = engine.decide(inputs[0])
    task = engine.resume()
    if task is None:
        _report("  resume() -> None（任务已关闭或不存在）")
        for text in inputs:
            _report("  decide(%r) -> %s" % (text, engine.decide(text)))
        return
    _report("INTENT_RESUMED id=%s status=%s" % (task.intent_id, task.status))
    _report("  恢复后目标: %s" % task.goal)
    _report("  已完成步骤: %s" % " | ".join(task.done_steps))
    _report("  剩余步骤: %s" % " | ".join(task.pending_steps))
    _report("  decide(%r) -> %s（凭恢复线索命中）" % (inputs[0], act))

    for text in inputs[1:]:
        a = engine.decide(text)
        _report("  decide(%r) -> %s" % (text, a))
        if a == ACT_PAUSE:
            engine.pause()
            _report("INTENT_PAUSED done=%d pending=%d status=%s"
                    % (len(task.done_steps), len(task.pending_steps), task.status))
        elif a == ACT_TERMINATE:
            engine.close()
            _report("INTENT_CLOSED reason=terminate status=%s" % task.status)
            return

    # 会话默认推进全部剩余步骤（演示正常做完的情形在会话 3）
    if session_no == 3:
        while task.pending_steps:
            s = task.pending_steps[0]
            engine.step_done(s)
            _report("  本会话推进: %s" % s)
        engine.close()
        _report("INTENT_CLOSED reason=all_steps_done status=%s" % task.status)


def main() -> int:
    tmpdir = tempfile.mkdtemp(prefix="intent_continuity_")
    store = os.path.join(tmpdir, "intent_state.json")

    _report("意图续接引擎原型 — 跨三次会话演示")
    _report("状态文件: %s" % store)

    # 会话 1：捕获 → 推进一步 → 用户喊停
    run_session(store, 1, ["这个先停一下，我回头再说"])
    # 会话 2：凭恢复线索恢复 → 推进一步 → 又暂停
    run_session(store, 2, ["我们继续搞那个表情图集吧", "先停一下"])
    # 会话 3：恢复 → 做完 → 关闭 → 验证 CLOSE 后不再恢复
    run_session(store, 3, ["接着上次的说说龙女口型参数"])
    # 会话 4（验证会话）：CLOSED 后 decide=IDLE、resume=None
    engine = IntentContinuity(store)
    assert engine.resume() is None, "CLOSED 任务不应可恢复"
    assert engine.decide("继续表情图集") == ACT_IDLE, "CLOSED 后应 IDLE"
    task = IntentTask.from_json(open(store, "r", encoding="utf-8").read())
    _report("")
    _report("=" * 62)
    _report("终态校验: status=%s done=%d pending=%d"
            % (task.status, len(task.done_steps), len(task.pending_steps)))
    _report("  全部已完成: %s" % " | ".join(task.done_steps))
    _report("  剩余为空: %s" % (task.pending_steps == []))
    _report("  CLOSED 后 resume() -> None: PASS")
    _report("  CLOSED 后 decide -> IDLE: PASS")

    # 验收标记
    need = ("INTENT_CAPTURED", "INTENT_RESUMED", "INTENT_PAUSED",
            "INTENT_CLOSED")
    joined = "\n".join(REPORT)
    for tag in need:
        assert tag in joined, "缺少验收标记 %s" % tag
        _report("验收标记 %s: PASS" % tag)
    assert task.status == STATUS_CLOSED
    assert not task.pending_steps
    assert len(task.done_steps) == len(STEPS)
    _report("PASS")
    print()
    print("PASS — 全部行为验证通过，退出码 0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
