"""兼容入口：优先 AmikaAssistant 私有实现；Linux/缺失时提供只读最小桩。"""
import importlib as _importlib
import sys as _sys

try:
    _sys.modules[__name__] = _importlib.import_module("amika_assistant.selfwin")
except Exception:  # pragma: no cover
    import ctypes
    import sys as _sys2

    def available():
        return _sys2.platform.startswith("win")

    def d(name):
        return getattr(ctypes, str(name), None)

    def user32():
        return d("user32")

    def kernel32():
        return d("kernel32")

    def gdi32():
        return d("gdi32")

    def reg_open(*_a, **_k):
        return None

    def reg_close(*_a, **_k):
        return None

    def reg_enum_keys(*_a, **_k):
        return []

    def reg_query(*_a, **_k):
        return None
