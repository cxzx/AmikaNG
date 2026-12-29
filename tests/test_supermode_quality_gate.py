# -*- coding: utf-8 -*-
"""超模后端严格质量门：确定性算术与退化输出兜底。"""
from amika_ng.supermode import _deterministic_math_reply, _reply_is_degenerate


def test_deterministic_math_replies():
    assert _deterministic_math_reply("1+1等于几？") == "1+1 = 2。"
    assert _deterministic_math_reply("(12+8)*3 等于多少") == "(12+8)*3 = 60。"
    assert _deterministic_math_reply("今年是哪一年？") is None


def test_degenerate_reply_gate():
    assert _reply_is_degenerate("")
    assert _reply_is_degenerate("一张     加 加 b交的 、看      、 的 加 加 к a 后")
    assert not _reply_is_degenerate("我是艾米卡，一条银色长发的小龙女，也是你桌面上的 AI 助手。")