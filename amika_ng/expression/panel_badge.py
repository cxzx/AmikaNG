"""表情指示条：根据内部状态返回可展示的 badge 信息。

纯标准库，无第三方依赖、无网络。
"""

from __future__ import annotations

from typing import Dict

# 五态定义：state -> badge 信息
_STATES: Dict[str, Dict[str, str]] = {
    "CALM":    {"label": "平静", "color": "#7F8C9B", "emoji": "😐"},
    "CURIOUS": {"label": "好奇", "color": "#3B88C3", "emoji": "🤔"},
    "HAPPY":   {"label": "开心", "color": "#2FBF71", "emoji": "😊"},
    "SAD":     {"label": "难过", "color": "#5E6C9A", "emoji": "😢"},
    "ANGRY":   {"label": "生气", "color": "#C0392B", "emoji": "😠"},
}

_DEFAULT_STATE = "CALM"


def expression_badge(state: str) -> Dict[str, str]:
    """根据 ExpressionState 五态返回 badge dict(label,color,emoji)。

    未知状态（含 None、空串、大小写不符）一律回退 CALM。
    """
    key = (state or "").upper() if isinstance(state, str) else ""
    return dict(_STATES.get(key, _STATES[_DEFAULT_STATE]))
