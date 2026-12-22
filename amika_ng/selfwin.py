"""Amika 自研 Windows 兼容层（0.30.0）：统一封装 Win32 DLL / 声音 / 注册表，业务模块不再直接依赖
`ctypes.windll`、`winreg`、`winsound` 或任何 pywin32/pystray/Pillow 第三方包。

* Windows 上通过标准库 ctypes 按需加载 DLL（纯 Python 接口，无编译扩展、无第三方包）；
* 非 Windows 或加载失败时返回空代理（调用返回 0/None），调用方按原有降级逻辑处理；
* 声音播放用 winmm PlaySoundW；注册表用标准库 winreg 的延迟导入包装。

边界：这不是重写 Windows 内核，只是把原本散落在各模块的直接 Win32 调用收口到自研兼容层，
消除隐式依赖并保证跨平台可导入/可测试。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Optional

SELFWIN_VERSION = "0.30.0-selfwin"
IS_WINDOWS = sys.platform.startswith("win") and os.name == "nt"

try:  # 标准库；非 Windows 不存在
    import ctypes as _ct
except Exception:  # pragma: no cover
    _ct = None

_DLL_CACHE: dict[str, Any] = {}


def available() -> bool:
    return bool(IS_WINDOWS and _ct is not None)


class _NullDll:
    """非 Windows / 缺 DLL 时的空代理：任意函数返回 0，属性继续返回空代理。"""

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: 0


class _DllProxy:
    """按需加载的 Win32 DLL 代理；Windows 下等价于 ctypes.WinDLL，但永不抛出导入期异常。"""

    def __init__(self, name: str, *, use_last_error: bool = False):
        self.name = str(name)
        self._dll: Any = None
        self._tried = False
        if available():
            try:
                self._dll = _ct.WinDLL(self.name, use_last_error=use_last_error)
            except Exception:
                self._dll = None
            self._tried = True

    @property
    def loaded(self) -> bool:
        return self._dll is not None

    def __getattr__(self, attr: str):
        if attr.startswith("__"):
            raise AttributeError(attr)
        if not self._tried and available() and _ct is not None:
            try:
                self._dll = _ct.WinDLL(self.name)
            except Exception:
                self._dll = None
            self._tried = True
        if self._dll is not None and hasattr(self._dll, attr):
            return getattr(self._dll, attr)
        return lambda *a, **k: 0


def load_dll(name: str, *, use_last_error: bool = False) -> _DllProxy:
    key = str(name).lower()
    if key not in _DLL_CACHE:
        _DLL_CACHE[key] = _DllProxy(str(name), use_last_error=use_last_error)
    return _DLL_CACHE[key]


def d(name: str, *, use_last_error: bool = False) -> _DllProxy:
    return load_dll(name, use_last_error=use_last_error)


def user32():
    return load_dll("user32")


def gdi32():
    return load_dll("gdi32")


def kernel32():
    return load_dll("kernel32")


def shell32():
    return load_dll("shell32")


def ole32():
    return load_dll("ole32")


def opengl32():
    return load_dll("opengl32")


def winmm():
    return load_dll("winmm")


def comdlg32():
    return load_dll("comdlg32")


def advapi32():
    return load_dll("advapi32")


def shcore():
    return load_dll("shcore")


def mfplat():
    return load_dll("mfplat")


def mfreadwrite():
    return load_dll("mfreadwrite")


def mf():
    return load_dll("mf")


# --------------------------------------------------------------------------- 自研声音兼容
_SND_SYNC = 0x0000
_SND_ASYNC = 0x0001
_SND_NODEFAULT = 0x0002
_SND_MEMORY = 0x0004
_SND_FILENAME = 0x20000


def play_sound(path: Optional[str | os.PathLike] = None, *, async_: bool = True,
               stop: bool = False, loop: bool = False) -> bool:
    """播放/停止 WAV 或系统提示音（替代 winsound.PlaySound）。

    path=None 且 stop=False 时播放默认提示音；非 Windows 返回 False。
    """
    if stop or path is None:
        if not available():
            return False
        try:
            # SND_PURGE 停止当前声音
            winmm().PlaySoundW(None, None, 0x0040)
            return True
        except Exception:
            return False
    p = str(path)
    if not available() or not Path(p).is_file():
        return False
    flags = _SND_FILENAME | _SND_NODEFAULT | (_SND_ASYNC if async_ else _SND_SYNC)
    if loop:
        flags |= 0x0008  # SND_LOOP
    try:
        winmm().PlaySoundW(p, None, flags)
        return True
    except Exception:
        return False


def stop_sound() -> bool:
    return play_sound(None, stop=True)


def beep(freq: int = 440, duration_ms: int = 200) -> bool:
    if not available():
        return False
    try:
        return bool(kernel32().Beep(int(freq), int(duration_ms)))
    except Exception:
        return False


# --------------------------------------------------------------------------- 自研注册表兼容
def winreg():
    """返回标准库 winreg（仅让业务模块通过本兼容层间接访问）；不可用时返回 None。"""
    if not IS_WINDOWS:
        return None
    try:
        import winreg as _wr
        return _wr
    except Exception:
        return None


def reg_open(root_name: str, path: str, *, write: bool = False):
    wr = winreg()
    if wr is None:
        return None
    roots = {"HKLM": wr.HKEY_LOCAL_MACHINE, "HKCU": wr.HKEY_CURRENT_USER, "HKCR": wr.HKEY_CLASSES_ROOT}
    root = roots.get(str(root_name).upper(), wr.HKEY_CURRENT_USER)
    access = (wr.KEY_READ | wr.KEY_WRITE) if write else wr.KEY_READ
    return wr.OpenKey(root, path, 0, access)


def reg_create(root_name: str, path: str):
    wr = winreg()
    if wr is None:
        return None
    roots = {"HKLM": wr.HKEY_LOCAL_MACHINE, "HKCU": wr.HKEY_CURRENT_USER, "HKCR": wr.HKEY_CLASSES_ROOT}
    root = roots.get(str(root_name).upper(), wr.HKEY_CURRENT_USER)
    return wr.CreateKeyEx(root, path, 0, wr.KEY_SET_VALUE)


def reg_close(key: Any) -> None:
    wr = winreg()
    if wr is None or key is None:
        return
    try:
        wr.CloseKey(key)
    except Exception:
        pass


def reg_query(key: Any, name: str = ""):
    wr = winreg()
    if wr is None or key is None:
        return None
    try:
        return wr.QueryValueEx(key, name)
    except Exception:
        return None


def reg_set(key: Any, name: str, value: Any) -> bool:
    wr = winreg()
    if wr is None or key is None:
        return False
    try:
        wr.SetValueEx(key, name, 0, wr.REG_SZ, str(value))
        return True
    except Exception:
        return False


def reg_delete_value(key: Any, name: str) -> bool:
    wr = winreg()
    if wr is None or key is None:
        return False
    try:
        wr.DeleteValue(key, name)
        return True
    except Exception:
        return False


def reg_enum_keys(key: Any):
    wr = winreg()
    if wr is None or key is None:
        return []
    out = []
    i = 0
    while True:
        try:
            out.append(wr.EnumKey(key, i))
            i += 1
        except OSError:
            break
    return out


def status() -> dict:
    return {"ok": True, "version": SELFWIN_VERSION, "platform": sys.platform,
            "windows_api": bool(IS_WINDOWS), "backend": "ctypes + stdlib (self-developed compat)",
            "third_party_win32": [], "non_windows_fallback": "null proxy / no-op",
            "loaded_dlls": sorted(k for k, v in _DLL_CACHE.items() if getattr(v, "loaded", False))}