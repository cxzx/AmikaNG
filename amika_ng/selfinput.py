"""Amika 自研电脑输入（0.30.0）：向当前前台窗口输入文字、快捷键、鼠标点击与滚轮。

* 纯标准库 ctypes（经 selfwin 兼容层），不依赖 pyautogui / pynput / pywin32；
* 中文等非 ASCII 文本默认走“剪贴板 + Ctrl+V”（可恢复原剪贴板），短英文走 SendInput Unicode；
* 非 Windows 返回明确失败，不静默假装输入成功。

边界：只能操作当前会话可见的前台窗口；无法向管理员提权窗口/UAC 安全桌面输入；输入前请自行让目标
窗口获得焦点；涉及自动输入的能力默认需要用户确认。
"""
from __future__ import annotations

import ctypes
import time
from typing import Optional

from . import selfwin

INPUT_VERSION = "0.30.0-selfinput"

VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11,
    "control": 0x11, "alt": 0x12, "menu": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B,
    "escape": 0x1B, "space": 0x20, "pageup": 0x21, "pagedown": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "insert": 0x2D, "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "cmd": 0x5B, "meta": 0x5B, "numlock": 0x90, "scrolllock": 0x91,
    "printscreen": 0x2C, "prtsc": 0x2C, "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "playpause": 0xB3, "nexttrack": 0xB0, "prevtrack": 0xB1,
}
for _i in range(1, 25):
    VK[f"f{_i}"] = 0x6F + _i  # F1=0x70
for _ch in "0123456789":
    VK[_ch] = ord(_ch)
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK[_ch] = ord(_ch.upper())

_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_KEYEVENTF_EXTENDEDKEY = 0x0001
_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
_MOUSEEVENTF_WHEEL = 0x0800
_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", _ULONG_PTR)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", _ULONG_PTR)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort), ("wParamH", ctypes.c_ushort)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    inp = _INPUT()
    inp.type = 1  # INPUT_KEYBOARD
    inp.u.ki = _KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _send_input(inp: _INPUT) -> bool:
    n = selfwin.user32().SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
    return bool(n)


def _send_key_event(vk: int, up: bool = False) -> bool:
    flags = _KEYEVENTF_KEYUP if up else 0
    if vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x90, 0x2C, 0xAF, 0xAE, 0xAD, 0xB3, 0xB0, 0xB1):
        flags |= _KEYEVENTF_EXTENDEDKEY
    return _send_input(_key_input(vk=vk, flags=flags))


def _vk(name: str) -> Optional[int]:
    s = str(name or "").strip().lower()
    if not s:
        return None
    if s in VK:
        return VK[s]
    if len(s) == 1:
        return ord(s.upper())
    return None


def parse_combo(combo: str) -> list[int]:
    """把 "ctrl+shift+esc" / "alt+f4" 解析成虚拟键列表（按顺序）。"""
    parts = [p.strip() for p in str(combo or "").replace("-", "+").split("+") if p.strip()]
    out = [v for v in (_vk(p) for p in parts) if v is not None]
    if not out:
        raise ValueError(f"无法识别的按键：{combo!r}")
    return out


def _set_pointer_restypes() -> None:
    try:
        k32 = selfwin.kernel32()
        k32.GlobalAlloc.restype = ctypes.c_void_p
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [ctypes.c_void_p]
        k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        u32 = selfwin.user32()
        u32.GetClipboardData.restype = ctypes.c_void_p
        u32.GetClipboardData.argtypes = [ctypes.c_uint]
        u32.SetClipboardData.restype = ctypes.c_void_p
        u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
        u32.OpenClipboard.argtypes = [ctypes.c_void_p]
    except Exception:
        pass


def get_clipboard() -> str:
    if not selfwin.available():
        return ""
    _set_pointer_restypes()
    u32, k32 = selfwin.user32(), selfwin.kernel32()
    try:
        if not u32.OpenClipboard(None):
            return ""
        try:
            h = u32.GetClipboardData(13)  # CF_UNICODETEXT
            if not h:
                return ""
            ptr = k32.GlobalLock(h)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr)
            finally:
                k32.GlobalUnlock(h)
        finally:
            u32.CloseClipboard()
    except Exception:
        return ""


def set_clipboard(text: str) -> bool:
    if not selfwin.available():
        return False
    _set_pointer_restypes()
    u32, k32 = selfwin.user32(), selfwin.kernel32()
    data = ctypes.create_unicode_buffer(str(text or ""))
    size = ctypes.sizeof(data)
    try:
        if not u32.OpenClipboard(None):
            return False
        try:
            u32.EmptyClipboard()
            h = k32.GlobalAlloc(0x0002, size)  # GMEM_MOVEABLE
            if not h:
                return False
            ptr = k32.GlobalLock(h)
            if not ptr:
                return False
            ctypes.memmove(ptr, data, size)
            k32.GlobalUnlock(h)
            if not u32.SetClipboardData(13, h):
                return False
            return True
        finally:
            u32.CloseClipboard()
    except Exception:
        return False


def press_key(key: str, *, repeat: int = 1, interval_ms: int = 0) -> dict:
    if not selfwin.available():
        return {"ok": False, "engine": "amika-self-input", "error": "仅支持 Windows 桌面输入"}
    try:
        vks = parse_combo(key)
    except ValueError as exc:
        return {"ok": False, "engine": "amika-self-input", "error": str(exc)}
    n = max(1, int(repeat))
    for _ in range(n):
        for vk in vks:
            _send_key_event(vk, up=False)
        for vk in reversed(vks):
            _send_key_event(vk, up=True)
        if interval_ms > 0:
            time.sleep(interval_ms / 1000.0)
    return {"ok": True, "engine": "amika-self-input", "key": key, "repeat": n}


def _type_unicode(text: str, interval_ms: int = 0) -> None:
    for ch in text:
        if ch == "\n":
            _send_key_event(0x0D, False); _send_key_event(0x0D, True)
        elif ch == "\t":
            _send_key_event(0x09, False); _send_key_event(0x09, True)
        elif ch == "\r":
            continue
        else:
            # UTF-16 代理对逐 code unit 发送
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                unit = int.from_bytes(data[i:i + 2], "little")
                _send_input(_key_input(scan=unit, flags=_KEYEVENTF_UNICODE))
                _send_input(_key_input(scan=unit, flags=_KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP))
        if interval_ms > 0:
            time.sleep(interval_ms / 1000.0)


def type_text(text: str, *, method: str = "auto", interval_ms: int = 0,
              restore_clipboard: bool = True) -> dict:
    """向当前前台窗口输入文本。method: auto / unicode / clipboard。"""
    raw = str(text or "")
    if not raw:
        return {"ok": False, "engine": "amika-self-input", "error": "要输入的文字为空"}
    if not selfwin.available():
        return {"ok": False, "engine": "amika-self-input", "error": "仅支持 Windows 桌面输入"}
    m = str(method or "auto").lower()
    use_clip = (m == "clipboard") or (m == "auto" and (len(raw) > 24 or any(ord(c) > 127 for c in raw)))
    if use_clip:
        old = get_clipboard() if restore_clipboard else ""
        if set_clipboard(raw):
            time.sleep(0.05)
            sent = press_key("ctrl+v")
            time.sleep(0.08)
            if restore_clipboard:
                try:
                    set_clipboard(old)
                except Exception:
                    pass
            if sent.get("ok"):
                return {"ok": True, "engine": "amika-self-input", "method": "clipboard",
                        "chars": len(raw)}
        # 剪贴板不可用时退回 Unicode 逐字输入
    try:
        _type_unicode(raw, interval_ms=max(0, int(interval_ms)))
    except Exception as exc:
        return {"ok": False, "engine": "amika-self-input", "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "engine": "amika-self-input", "method": "unicode", "chars": len(raw)}


_BUTTONS = {
    "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
    "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
    "middle": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
}


def click(x: Optional[int] = None, y: Optional[int] = None, *, button: str = "left",
          clicks: int = 1, interval_ms: int = 60) -> dict:
    if not selfwin.available():
        return {"ok": False, "engine": "amika-self-input", "error": "仅支持 Windows 桌面输入"}
    btn = _BUTTONS.get(str(button or "left").lower())
    if not btn:
        return {"ok": False, "engine": "amika-self-input", "error": f"不支持的鼠标键：{button}"}
    u32 = selfwin.user32()
    if x is not None and y is not None:
        try:
            u32.SetCursorPos(int(x), int(y))
            time.sleep(0.03)
        except Exception:
            pass
    for i in range(max(1, int(clicks))):
        u32.mouse_event(btn[0], 0, 0, 0, 0)
        time.sleep(0.01)
        u32.mouse_event(btn[1], 0, 0, 0, 0)
        if i + 1 < int(clicks):
            time.sleep(max(0, int(interval_ms)) / 1000.0)
    return {"ok": True, "engine": "amika-self-input", "button": button, "clicks": max(1, int(clicks)),
            "position": [x, y] if x is not None and y is not None else None}


def scroll(amount: int) -> dict:
    if not selfwin.available():
        return {"ok": False, "engine": "amika-self-input", "error": "仅支持 Windows 桌面输入"}
    selfwin.user32().mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, int(amount) * 120, 0)
    return {"ok": True, "engine": "amika-self-input", "notches": int(amount)}


def cursor_position() -> Optional[list[int]]:
    if not selfwin.available():
        return None

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = POINT()
    try:
        selfwin.user32().GetCursorPos(ctypes.byref(pt))
        return [int(pt.x), int(pt.y)]
    except Exception:
        return None


def status() -> dict:
    return {"ok": True, "version": INPUT_VERSION, "engine": "amika-self-input",
            "windows_api": bool(selfwin.available()), "methods": ["type", "key", "click", "scroll", "clipboard"],
            "external_dependencies": [],
            "boundary": "只向前台窗口输入；管理员/UAC 安全桌面不可输入；含关键字/非 ASCII 默认走剪贴板粘贴"}


def main(argv: Optional[list[str]] = None) -> int:
    import argparse
    import json
    ap = argparse.ArgumentParser(description="Amika 自研电脑输入")
    sub = ap.add_subparsers(dest="action", required=True)
    t = sub.add_parser("type"); t.add_argument("text"); t.add_argument("--method", default="auto"); t.add_argument("--interval-ms", type=int, default=0)
    k = sub.add_parser("key"); k.add_argument("key"); k.add_argument("--repeat", type=int, default=1)
    c = sub.add_parser("click"); c.add_argument("x", type=int, nargs="?"); c.add_argument("y", type=int, nargs="?")
    c.add_argument("--button", default="left"); c.add_argument("--clicks", type=int, default=1)
    sub.add_parser("clipboard")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    if args.action == "type":
        res = type_text(args.text, method=args.method, interval_ms=args.interval_ms)
    elif args.action == "key":
        res = press_key(args.key, repeat=args.repeat)
    elif args.action == "click":
        res = click(args.x, args.y, button=args.button, clicks=args.clicks)
    elif args.action == "clipboard":
        res = {"ok": True, "engine": "amika-self-input", "text": get_clipboard()}
    else:
        res = status()
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())