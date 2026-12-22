"""pytest 全局入口：先导入 amika_ng 挂载程序目录 runtime/pydeps，再收集测试模块。

测试模块（如 test_capture.py）可能在 import amika_ng 之前直接 import numpy；
提前挂载可保证这类顶层导入也来自程序目录，避免测试收集顺序影响依赖来源结果。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import amika_ng  # noqa: E402,F401  （导入即触发 runtime/pydeps 挂载）