"""兼容入口（2026-12-28 四库拆分）：源码已迁至 AmikaAssistant/amika_assistant/expression.state_machine.py。"""
import importlib as _importlib
import sys as _sys

_sys.modules[__name__] = _importlib.import_module("amika_assistant.expression.state_machine")
