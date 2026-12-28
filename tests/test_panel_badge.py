"""panel_badge.expression_badge 的单元测试。纯标准库。"""

import sys
import os
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from amika_ng.expression.panel_badge import expression_badge


class TestExpressionBadge(unittest.TestCase):
    def test_calm(self):
        badge = expression_badge("CALM")
        self.assertEqual(badge, {"label": "平静", "color": "#7F8C9B", "emoji": "😐"})

    def test_curious(self):
        badge = expression_badge("CURIOUS")
        self.assertEqual(badge, {"label": "好奇", "color": "#3B88C3", "emoji": "🤔"})

    def test_happy(self):
        badge = expression_badge("HAPPY")
        self.assertEqual(badge, {"label": "开心", "color": "#2FBF71", "emoji": "😊"})

    def test_sad(self):
        badge = expression_badge("SAD")
        self.assertEqual(badge, {"label": "难过", "color": "#5E6C9A", "emoji": "😢"})

    def test_angry(self):
        badge = expression_badge("ANGRY")
        self.assertEqual(badge, {"label": "生气", "color": "#C0392B", "emoji": "😠"})

    def test_unknown_falls_back_to_calm(self):
        badge = expression_badge("WHATEVER")
        self.assertEqual(badge, {"label": "平静", "color": "#7F8C9B", "emoji": "😐"})

    def test_none_and_empty_fall_back(self):
        calm = {"label": "平静", "color": "#7F8C9B", "emoji": "😐"}
        self.assertEqual(expression_badge(None), calm)
        self.assertEqual(expression_badge(""), calm)

    def test_lowercase_normalizes(self):
        badge = expression_badge("happy")
        self.assertEqual(badge, {"label": "开心", "color": "#2FBF71", "emoji": "😊"})


if __name__ == "__main__":
    unittest.main()
