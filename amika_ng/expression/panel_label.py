"""表情指示条中文标签数据源。

把 ExpressionState 五态（CALM / CURIOUS / HAPPY / CONFUSED / CARING）映射成
前端展示用的中文标签。纯函数：无 IO、无网络、无第三方依赖、不改动入参；
未知状态一律返回空字符串 ""，由调用方决定兜底展示。

入参兼容：
- str：'CALM'、'calm' 等（忽略首尾空白与大小写）
- ExpressionState 枚举成员
- 任意带 name 属性（枚举式）或 value 属性（字符串）的对象
"""
from __future__ import annotations

from typing import Any

__all__ = ["expression_label", "EXPRESSION_LABEL_TABLE"]

# 中文标签为前端面板默认口径，最终以视觉/文案侧确认值为准（待核实 @青岚）。
EXPRESSION_LABEL_TABLE = {
    "CALM": "平静",
    "CURIOUS": "好奇",
    "HAPPY": "开心",
    "CONFUSED": "困惑",
    "CARING": "关切",
}


def _state_key(state: Any) -> str:
    """把入参归一化为大写状态名，无法识别时返回空串。"""
    if isinstance(state, str):
        return state.strip().upper()
    name = getattr(state, "name", None)
    if isinstance(name, str):
        return name.strip().upper()
    value = getattr(state, "value", None)
    if isinstance(value, str):
        return value.strip().upper()
    return ""


def expression_label(state: Any) -> str:
    """返回状态对应的中文标签；未知状态返回 ""。"""
    return EXPRESSION_LABEL_TABLE.get(_state_key(state), "")
