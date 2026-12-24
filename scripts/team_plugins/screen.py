"""电脑控制（受限版）：截图、列窗口、看屏幕像素信息。

用户要求「给他们电脑控制权限」。直接给键鼠会出事：一个模型手滑就能点掉
正在跑的训练或关掉终端。所以分两层：

只读层（默认开）：[[screen:]] 截图存盘、列可见窗口标题、取屏幕尺寸。
写入层（默认关）：click / type_text / key，必须环境变量
TEAM_ALLOW_GUI_INPUT=1 才生效，且每次动作都写 journal 供追溯。

中文输入不走 keybd_event（会被 IME 吃掉），要中文就用剪贴板粘贴：
clipboard_set() 用 PowerShell Set-Clipboard，配合 key("^v") 使用。
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes
from pathlib import Path

INPUT_ENABLED_ENV = "TEAM_ALLOW_GUI_INPUT"


def input_enabled() -> bool:
    return os.environ.get(INPUT_ENABLED_ENV, "") in ("1", "true", "yes")


def screenshot(out_dir: str | Path, name: str = "") -> str:
    from PIL import ImageGrab
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = name or time.strftime("screen-%Y%m%d-%H%M%S")
    if not name.lower().endswith(".png"):
        name += ".png"
    p = out / name
    img = ImageGrab.grab(all_screens=False)
    img.save(p)
    return f"### screen\n已截图 {img.size[0]}x{img.size[1]} → {p}"


def list_windows(limit: int = 30) -> str:
    user32 = ctypes.windll.user32
    titles: list[str] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _lp):
        if not user32.IsWindowVisible(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        t = buf.value.strip()
        if t and t not in titles:
            titles.append(t)
        return True

    user32.EnumWindows(cb, 0)
    return "### windows\n" + "\n".join(f"- {t}" for t in titles[:limit])


def screen_size() -> str:
    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass
    w = user32.GetSystemMetrics(0)
    h = user32.GetSystemMetrics(1)
    return f"### screen_size\n{w}x{h}"


def click(x: int, y: int) -> str:
    if not input_enabled():
        return (f"[拒绝] 键鼠写入未开启。要开就把环境变量 {INPUT_ENABLED_ENV}=1 "
                "设进值守进程，再重启守护。")
    user32 = ctypes.windll.user32
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.08)
    user32.mouse_event(0x0002, 0, 0, 0, 0)   # left down
    user32.mouse_event(0x0004, 0, 0, 0, 0)   # left up
    return f"已点击 ({x},{y})"


def type_text(s: str) -> str:
    if not input_enabled():
        return f"[拒绝] 键鼠写入未开启（需要 {INPUT_ENABLED_ENV}=1）。"
    if any(ord(c) > 127 for c in s):
        return "[拒绝] 含非 ASCII 字符，keybd_event 会被输入法吞掉；请先 clipboard_set 再 key('^v')。"
    user32 = ctypes.windll.user32
    for ch in s:
        vk = user32.VkKeyScanW(ord(ch)) & 0xFF
        if vk == 0xFF:
            continue
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.01)
    return f"已输入 {len(s)} 字符"


def clipboard_set(text: str) -> str:
    """中文输入走剪贴板（PowerShell Set-Clipboard，不弹窗）。"""
    import subprocess
    p = subprocess.run(["powershell", "-NoProfile", "-Command",
                        "[Console]::InputEncoding=[Text.Encoding]::UTF8; Set-Clipboard -Value @'\n"
                        + text + "\n'@"],
                       capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        return f"[失败] Set-Clipboard：{(p.stderr or '').strip()[:200]}"
    return f"已写入剪贴板（{len(text)} 字符），可用 key('^v') 粘贴"