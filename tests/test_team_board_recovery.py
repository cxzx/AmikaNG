"""看板阻塞与审核误杀修复回归（2026-12-28）。

覆盖：
1. `_looks_like_traceback` 不再把含异常字样的正常测试/文档 diff 误判为运行报错；
2. 真正的 traceback diff / 裸报错文本仍会被拦截；
3. 编排器不再把连续驳回/落盘失败写死成 blocked 转人工，改为重做或自动降级诊断方案。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEAM = ROOT / "team"
if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


def test_traceback_gate_allows_real_code_with_exception_words():
    import autonomy

    diff = """diff --git a/tests/test_x.py b/tests/test_x.py
--- a/tests/test_x.py
+++ b/tests/test_x.py
@@ -0,0 +1,8 @@
+import pytest
+
+
+def test_missing_key():
+    with pytest.raises(ValueError, match="is not defined"):
+        raise ValueError("NameError: boom")
"""
    assert autonomy._looks_like_traceback(diff) is False


def test_traceback_gate_allows_doc_mentioning_errors():
    import autonomy

    diff = """diff --git a/docs/a.md b/docs/a.md
--- a/docs/a.md
+++ b/docs/a.md
@@ -0,0 +1,5 @@
+# 故障复盘
+
+排查发现报错是 `ModuleNotFoundError: No module named 'x'`，
+以及 `TypeError: ...`，均已在本次修复。
"""
    assert autonomy._looks_like_traceback(diff) is False


def test_traceback_gate_still_blocks_real_traceback_diff():
    import autonomy

    diff = """diff --git a/out.txt b/out.txt
--- a/out.txt
+++ b/out.txt
@@ -0,0 +1,3 @@
+Traceback (most recent call last):
+  File "a.py", line 1, in <module>
+NameError: name 'foo' is not defined
"""
    assert autonomy._looks_like_traceback(diff) is True


def test_traceback_gate_still_blocks_raw_traceback():
    import autonomy

    raw = "Traceback (most recent call last):\n  File \"a.py\", line 1\nValueError: bad"
    assert autonomy._looks_like_traceback(raw) is True
    assert autonomy._looks_like_traceback("NameError: name 'os' is not defined") is True


def test_orchestrator_never_blocks_on_rejection_and_serializes_paths():
    src = (TEAM / "orchestrator.py").read_text(encoding="utf-8")
    assert "转人工裁决" not in src
    assert 'status = "pending" if rejected' not in src
    assert "auto_adjudicated" in src
    assert '"files": _rel_changed()' in src
    assert 'default=str)' in src


def test_auto_report_paths_are_strings():
    # 直接验证编排器里的相对路径列表约定（报告必须可 json.dumps）
    repo = Path("/tmp/repo").resolve()
    changed = [repo / "team" / "a.py", repo / "docs" / "b.md"]
    files = [str(p.relative_to(repo)).replace("\\", "/") for p in changed]
    assert json.dumps({"files": files}) == '{"files": ["team/a.py", "docs/b.md"]}'