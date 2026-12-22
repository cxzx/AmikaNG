"""繁简转换（零第三方依赖）：Windows 用系统 Win32 `LCMapStringW` 的 LCMAP_SIMPLIFIED_CHINESE。

whisper.cpp 识别中文时经常输出繁体字（我們 / 討論 / 報告 …），会让中文转写与译文不一致；
这里用系统自带映射做繁→简归一，非 Windows 或调用失败时原样返回。
"""
from __future__ import annotations
from .. import selfwin

_LCMAP_SIMPLIFIED_CHINESE = 0x02000000
_ZH_CN_LOCALE = 0x0804  # LOCALE_CHINESE (PRC)


def to_simplified(text: str) -> str:
    if not text:
        return text
    try:
        import ctypes
        kernel32 = selfwin.d("kernel32")  # type: ignore[attr-defined]
        src = str(text)
        size = kernel32.LCMapStringW(_ZH_CN_LOCALE, _LCMAP_SIMPLIFIED_CHINESE, src, len(src) + 1, None, 0)
        if not size:
            return src
        buf = ctypes.create_unicode_buffer(size + 1)
        kernel32.LCMapStringW(_ZH_CN_LOCALE, _LCMAP_SIMPLIFIED_CHINESE, src, len(src) + 1, buf, len(buf))
        return buf.value or src
    except Exception:
        return text


__all__ = ["to_simplified"]