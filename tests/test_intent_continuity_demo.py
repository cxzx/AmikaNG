# -*- coding: utf-8 -*-
"""T437：意图未竟续接引擎行为测试（标准库 unittest，同进程多实例模拟跨会话）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from intent_continuity_demo import (  # noqa: E402
    IntentContinuity, IntentTask,
    STATUS_ACTIVE, STATUS_PAUSED, STATUS_CLOSED,
    ACT_RESUME, ACT_PAUSE, ACT_TERMINATE, ACT_IDLE,
)

GOAL = "写一个脚本"
STEPS = ["s1", "s2", "s3"]
CLUES = ["脚本", "龙女"]


class IntentContinuityTest(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        os.remove(self.path)  # 让引擎从零开始

    def tearDown(self):
        if os.path.exists(self.path):
            os.remove(self.path)

    def test_capture_persists_json(self):
        eng = IntentContinuity(self.path)
        task = eng.capture(GOAL, STEPS, CLUES)
        self.assertEqual(task.status, STATUS_ACTIVE)
        self.assertEqual(task.pending_steps, STEPS)
        raw = json.loads(open(self.path, encoding="utf-8").read())
        self.assertEqual(raw["goal"], GOAL)

    def test_pause_and_cross_session_resume(self):
        # 会话 1：捕获 → 做一步 → 暂停
        e1 = IntentContinuity(self.path)
        e1.capture(GOAL, STEPS, CLUES)
        e1.step_done("s1")
        e1.pause()
        # 会话 2：新实例，仅靠 JSON 恢复
        e2 = IntentContinuity(self.path)
        task = e2.resume()
        self.assertIsNotNone(task)
        self.assertEqual(task.done_steps, ["s1"])
        self.assertEqual(task.pending_steps, ["s2", "s3"])
        self.assertEqual(task.status, STATUS_ACTIVE)

    def test_close_blocks_resume_and_decide(self):
        e1 = IntentContinuity(self.path)
        e1.capture(GOAL, STEPS, CLUES)
        e1.close()
        e2 = IntentContinuity(self.path)
        self.assertIsNone(e2.resume())
        self.assertEqual(e2.decide("继续写脚本"), ACT_IDLE)

    def test_decide_signals(self):
        e = IntentContinuity(self.path)
        e.capture(GOAL, STEPS, CLUES)
        self.assertEqual(e.decide("我们继续吧"), ACT_RESUME)
        self.assertEqual(e.decide("那个龙女脚本怎么样了"), ACT_RESUME)  # 恢复线索命中
        self.assertEqual(e.decide("先停一下"), ACT_PAUSE)
        self.assertEqual(e.decide("取消吧不做了"), ACT_TERMINATE)
        self.assertEqual(e.decide("今天天气不错"), ACT_IDLE)

    def test_decision_ignores_history_replay(self):
        """决策只看状态+新输入：同一条输入在 CLOSED 前后结论不同。"""
        e = IntentContinuity(self.path)
        e.capture(GOAL, STEPS, CLUES)
        self.assertEqual(e.decide("继续"), ACT_RESUME)
        e.close()
        self.assertEqual(e.decide("继续"), ACT_IDLE)


if __name__ == "__main__":
    unittest.main()
