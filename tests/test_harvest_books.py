

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from harvest_books import split_passages, strip_gutenberg_boilerplate  # noqa: E402


def test_strip_boilerplate_keeps_body_only():
    raw = ("The Project Gutenberg eBook of X\n\n*** START OF THE PROJECT GUTENBERG EBOOK X ***\n"
           "正文开始了。第二句。\n*** END OF THE PROJECT GUTENBERG EBOOK X ***\n版权声明")
    body = strip_gutenberg_boilerplate(raw)
    assert body.startswith("正文开始了")
    assert "版权声明" not in body


def test_split_passages_groups_by_sentence_and_respects_cap():
    text = "这是一个很长的句子，用来测试切段是否按句号走。" * 60
    parts = split_passages(text, 3000)
    assert parts, "应该切出至少一段"
    assert all(200 <= len(p) <= 900 for p in parts)
    assert sum(len(p) for p in parts) <= 3000 + 900


def test_split_passages_drops_too_short_tail():
    assert split_passages("短句。", 3000) == []
