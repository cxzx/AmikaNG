"""系统托盘控制端 —— 纯自研实现：只用 Python 标准库 + ctypes 调用 Win32 API（零第三方依赖）。

不使用 pystray / Pillow / pywin32：
  * 托盘图标与气泡菜单：Shell_NotifyIconW（NIF_MESSAGE | NIF_ICON | NIF_TIP）；
  * 菜单：CreatePopupMenu / AppendMenuW / TrackPopupMenu（原生 Windows 弹出菜单，含语言单选勾选）；
  * 图标：纯 Python 算法逐像素生成 32×32 预乘 BGRA 位图 → CreateIconIndirect（无需任何图片库）；
  * 消息循环：隐藏窗口 + GetMessageW / DispatchMessageW。

菜单项：打开字幕窗 / 开始或停止同传 / 设置… / 界面语言（简体中文·English·Русский）/ 退出。
非 Windows 平台抛出 TrayUnavailable。
"""
from __future__ import annotations
from . import selfwin

import ctypes
import sys
import threading
from typing import Callable, Optional

from .i18n import I18n, LOCALE_NAMES, SUPPORTED_LOCALES


class TrayUnavailable(Exception):
    pass


# ---------------------------------------------------------------------------- 常量
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_NULL = 0x0000
WM_APP = 0x8000
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04

MF_STRING = 0x0000
MF_POPUP = 0x0010
MF_CHECKED = 0x0008
MF_DEFAULT = 0x1000

TPM_RIGHTBUTTON = 0x0002
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100

ID_OPEN = 1001
ID_TOGGLE = 1002
ID_SETTINGS = 1003
ID_LANGUAGE = 1004
ID_QUIT = 1005
ID_COMPANION = 1006
ID_CHAT = 1007
ID_VOICE = 1008
ID_LOOK = 1009
ID_LANG_BASE = 2000
ID_TRAY_CALLBACK = WM_APP + 1


# ---------------------------------------------------------------------------- 自研图标绘制
def icon_pixels(size: int = 32) -> bytes:
    """纯 Python 生成托盘图标像素（32 位预乘 BGRA，自上而下）：蓝色圆形底 + 白色双眼 + 微笑弧线。"""
    size = int(size)
    px = bytearray(size * size * 4)
    c = size / 2.0
    radius = size * 0.44
    eye_dx, eye_dy, eye_r = 0.16 * size, 0.10 * size, 0.095 * size
    smile_cx, smile_cy, smile_r, smile_w = 0.0, 0.04 * size, 0.21 * size, 0.055 * size
    for y in range(size):
        for x in range(size):
            dx = x + 0.5 - c
            dy = y + 0.5 - c
            dist = (dx * dx + dy * dy) ** 0.5
            r = g = b = a = 0
            if dist <= radius + 0.75:
                a = int(round(255 * max(0.0, min(1.0, radius + 0.75 - dist))))
                r, g, b = 76, 141, 255
                white = ((dx + eye_dx) ** 2 + (dy + eye_dy) ** 2) ** 0.5 <= eye_r or \
                        ((dx - eye_dx) ** 2 + (dy - eye_dy) ** 2) ** 0.5 <= eye_r
                if not white and dy > smile_cy + 0.01 * size:
                    sd = ((dx - smile_cx) ** 2 + (dy - smile_cy) ** 2) ** 0.5
                    if abs(sd - smile_r) <= smile_w and abs(dx) <= smile_r * 0.95:
                        white = True
                if white:
                    r, g, b = 255, 255, 255
            i = (y * size + x) * 4
            px[i] = (b * a) // 255
            px[i + 1] = (g * a) // 255
            px[i + 2] = (r * a) // 255
            px[i + 3] = a
    return bytes(px)


# ---------------------------------------------------------------------------- Win32 结构体
if sys.platform == "win32":
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", _GUID), ("hBalloonIcon", wintypes.HICON),
        ]

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT), ("lpfnWndProc", ctypes.c_void_p), ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                    ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                    ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                    ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]

    _WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class _Win32:
    """集中声明本模块用到的 Win32 原型（显式 restype/argtypes，避免 64 位句柄被截断）。"""

    def __init__(self) -> None:
        from ctypes import wintypes
        u = selfwin.d("user32")
        s = selfwin.d("shell32")
        k = selfwin.d("kernel32")
        g = selfwin.d("gdi32")
        self.u, self.s, self.k, self.g = u, s, k, g

        HANDLE, PVOID, PDWORD = wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p
        k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        k.GetModuleHandleW.restype = PVOID
        u.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
        u.RegisterClassW.restype = wintypes.ATOM
        u.UnregisterClassW.argtypes = [ctypes.c_wchar_p, PVOID]
        u.UnregisterClassW.restype = wintypes.BOOL
        u.CreateWindowExW.argtypes = [wintypes.DWORD, ctypes.c_wchar_p, ctypes.c_wchar_p, wintypes.DWORD,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      PVOID, PVOID, PVOID, PVOID]
        u.CreateWindowExW.restype = PVOID
        u.DefWindowProcW.argtypes = [PVOID, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = ctypes.c_ssize_t
        u.DestroyWindow.argtypes = [PVOID]
        u.ShowWindow.argtypes = [PVOID, ctypes.c_int]
        u.PostMessageW.argtypes = [PVOID, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.GetMessageW.argtypes = [PVOID, PVOID, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [PVOID]
        u.DispatchMessageW.argtypes = [PVOID]
        u.DispatchMessageW.restype = ctypes.c_ssize_t
        u.LoadCursorW.argtypes = [PVOID, PVOID]
        u.LoadCursorW.restype = PVOID
        u.CreatePopupMenu.restype = PVOID
        u.AppendMenuW.argtypes = [PVOID, wintypes.UINT, ctypes.c_size_t, ctypes.c_wchar_p]
        u.AppendMenuW.restype = wintypes.BOOL
        u.TrackPopupMenu.argtypes = [PVOID, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, PVOID, PVOID]
        u.TrackPopupMenu.restype = wintypes.UINT
        u.DestroyMenu.argtypes = [PVOID]
        u.DestroyMenu.restype = wintypes.BOOL
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.GetCursorPos.restype = wintypes.BOOL
        u.SetForegroundWindow.argtypes = [PVOID]
        u.GetDC.argtypes = [PVOID]
        u.GetDC.restype = PVOID
        u.ReleaseDC.argtypes = [PVOID, PVOID]
        u.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
        u.CreateIconIndirect.restype = PVOID
        u.DestroyIcon.argtypes = [PVOID]
        u.DestroyIcon.restype = wintypes.BOOL

        s.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        s.Shell_NotifyIconW.restype = wintypes.BOOL

        g.CreateDIBSection.argtypes = [PVOID, PVOID, wintypes.UINT,
                                       ctypes.POINTER(ctypes.c_void_p), PVOID, wintypes.DWORD]
        g.CreateDIBSection.restype = PVOID
        g.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, PVOID]
        g.CreateBitmap.restype = PVOID
        g.DeleteObject.argtypes = [PVOID]
        g.DeleteObject.restype = wintypes.BOOL

    def make_hicon(self, size: int = 32):
        """用 GDI 位图和自研像素数据生成 HICON（失败返回 None）。"""
        from ctypes import wintypes
        hdc = self.u.GetDC(None)
        try:
            bmi = BITMAPINFO()
            hdr = bmi.bmiHeader
            hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            hdr.biWidth = size
            hdr.biHeight = -size          # 负数 = 自上而下
            hdr.biPlanes = 1
            hdr.biBitCount = 32
            hdr.biCompression = 0         # BI_RGB
            bits = ctypes.c_void_p()
            hbm_color = self.g.CreateDIBSection(hdc, ctypes.cast(ctypes.byref(bmi), ctypes.c_void_p), 0, ctypes.byref(bits), None, 0)
            if not hbm_color or not bits:
                return None
            data = icon_pixels(size)
            ctypes.memmove(bits, data, len(data))
            row_bytes = ((size + 15) // 16) * 2
            hbm_mask = self.g.CreateBitmap(size, size, 1, 1, ctypes.c_char_p(b"\x00" * (row_bytes * size)))
            info = ICONINFO(True, 0, 0, hbm_mask, hbm_color)
            hicon = self.u.CreateIconIndirect(ctypes.byref(info))
            self.g.DeleteObject(hbm_mask)
            self.g.DeleteObject(hbm_color)
            return hicon or None
        finally:
            self.u.ReleaseDC(None, hdc)


# ---------------------------------------------------------------------------- 托盘应用
class TrayApp:
    def __init__(self, *, i18n: I18n, on_open: Optional[Callable[[], None]] = None,
                 on_start: Optional[Callable[[], None]] = None,
                 on_stop: Optional[Callable[[], None]] = None,
                 on_language: Optional[Callable[[str], None]] = None,
                 on_settings: Optional[Callable[[], None]] = None,
                 on_companion: Optional[Callable[[], None]] = None,
                 on_chat: Optional[Callable[[], None]] = None,
                 on_voice: Optional[Callable[[], None]] = None,
                 on_look: Optional[Callable[[], None]] = None,
                 on_quit: Optional[Callable[[], None]] = None):
        self.i18n = i18n
        self.on_open = on_open
        self.on_start = on_start
        self.on_stop = on_stop
        self.on_language = on_language
        self.on_settings = on_settings
        self.on_companion = on_companion
        self.on_chat = on_chat
        self.on_voice = on_voice
        self.on_look = on_look
        self.companion_running = False
        self.on_quit = on_quit
        self.running = False
        self._icon = None                 # 运行后指向自身，兼容 cli 里 `tray._icon.stop()` 的清理写法
        self._api: Optional[_Win32] = None
        self._hwnd = None
        self._hicon = None
        self._nid = None
        self._class_name = f"AmikaNG.Tray.{id(self):x}"
        self._wndproc_ref = None
        self._ready = threading.Event()
        self._add_failed = False

    # ------------------------------------------------------------------ 动作
    def _open(self, *_a) -> None:
        if self.on_open:
            self.on_open()

    def _settings(self, *_a) -> None:
        if self.on_settings:
            self.on_settings()

    def _companion(self, *_a) -> None:
        if self.on_companion:
            self.on_companion()

    def _chat(self, *_a) -> None:
        if self.on_chat:
            self.on_chat()

    def _voice(self, *_a) -> None:
        if self.on_voice:
            self.on_voice()

    def _look(self, *_a) -> None:
        if self.on_look:
            self.on_look()

    def _toggle(self, *_a) -> None:
        self.running = not self.running
        if self.running:
            if self.on_start:
                self.on_start()
        else:
            if self.on_stop:
                self.on_stop()
        self.refresh()

    def _language_action(self, code: str):
        def handler(*_a) -> None:
            self.i18n.set_locale(code)
            if self.on_language:
                self.on_language(code)
            self.refresh()
        return handler

    def _quit(self, *_a) -> None:
        if self.on_quit:
            self.on_quit()
        self.stop()

    def stop(self) -> None:
        """请求退出消息循环（任意线程可调用）。"""
        hwnd = self._hwnd
        api = self._api
        if hwnd and api is not None:
            try:
                api.u.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:
                pass

    # ------------------------------------------------------------------ 菜单（纯数据，便于测试）
    def menu_spec(self) -> list[dict]:
        items = [
            {"id": ID_OPEN, "label": self.i18n.t("tray.open"), "default": True},
            {"id": ID_TOGGLE, "label": self.i18n.t("tray.stop_interpret") if self.running
                else self.i18n.t("tray.start_interpret")},
            {"id": ID_SETTINGS, "label": self.i18n.t("tray.settings")},
            {"id": ID_COMPANION, "label": self.i18n.t("tray.companion") if self.i18n.t("tray.companion") != "tray.companion" else "龙女桌宠（显示/隐藏）"},
            {"id": ID_LANGUAGE, "label": self.i18n.t("tray.language"), "children": [
                {"id": ID_LANG_BASE + i, "code": code, "label": LOCALE_NAMES.get(code, code),
                 "checked": self.i18n.locale == code}
                for i, code in enumerate(SUPPORTED_LOCALES)
            ]},
            {"id": ID_QUIT, "label": self.i18n.t("tray.quit")},
        ]
        # 桌宠主程序模式：托盘里加入 AI 助手入口
        if self.on_chat is not None:
            items.insert(1, {"id": ID_CHAT, "label": "龙女助手对话（打开 AI 对话面板）"})
        if self.on_voice is not None:
            items.insert(2, {"id": ID_VOICE, "label": "语音输入（听我说）"})
        if self.on_look is not None:
            items.insert(3, {"id": ID_LOOK, "label": "看屏幕（视觉）"})
        return items

    def build_menu(self) -> list[dict]:
        """校验原生托盘可用并返回菜单描述（cli 在启动前调用以捕获 TrayUnavailable）。"""
        if sys.platform != "win32":
            raise TrayUnavailable("原生托盘（自研 Win32 实现）仅支持 Windows；其他平台可用 --no-subtitle 仅终端输出")
        return self.menu_spec()

    def _handle_command(self, cmd: int) -> None:
        if cmd == ID_OPEN:
            self._open()
        elif cmd == ID_TOGGLE:
            self._toggle()
        elif cmd == ID_SETTINGS:
            self._settings()
        elif cmd == ID_COMPANION:
            self._companion()
        elif cmd == ID_CHAT:
            self._chat()
        elif cmd == ID_VOICE:
            self._voice()
        elif cmd == ID_LOOK:
            self._look()
        elif cmd == ID_QUIT:
            self._quit()
        elif ID_LANG_BASE <= cmd < ID_LANG_BASE + len(SUPPORTED_LOCALES):
            self._language_action(SUPPORTED_LOCALES[cmd - ID_LANG_BASE])()

    def _show_menu(self) -> None:
        api = self._api
        hmenu = api.u.CreatePopupMenu()
        if not hmenu:
            return
        try:
            for item in self.menu_spec():
                flags = MF_STRING | (MF_DEFAULT if item.get("default") else 0)
                children = item.get("children")
                if children:
                    sub = api.u.CreatePopupMenu()
                    for ch in children:
                        cflags = MF_STRING | (MF_CHECKED if ch.get("checked") else 0)
                        api.u.AppendMenuW(sub, cflags, ch["id"], ch["label"])
                    api.u.AppendMenuW(hmenu, MF_POPUP, sub, item["label"])
                else:
                    api.u.AppendMenuW(hmenu, flags, item["id"], item["label"])
            pt = wintypes_point()
            api.u.GetCursorPos(ctypes.byref(pt))
            api.u.SetForegroundWindow(self._hwnd)
            cmd = api.u.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                                       pt.x, pt.y, 0, self._hwnd, None)
            api.u.PostMessageW(self._hwnd, WM_NULL, 0, 0)
        finally:
            api.u.DestroyMenu(hmenu)
        if cmd:
            self._handle_command(int(cmd))

    def _tip(self) -> str:
        base = self.i18n.t("tray.tooltip")
        return (base + " · " + self.i18n.t("tray.stop_interpret"))[:127] if self.running else base[:127]

    def refresh(self) -> None:
        """更新托盘提示（开始/停止同传后调用）。"""
        api, nid = self._api, self._nid
        if api is None or nid is None or not self._hwnd:
            return
        try:
            nid.uFlags = NIF_TIP | NIF_ICON
            nid.szTip = self._tip()
            api.s.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        except Exception:
            pass

    # ------------------------------------------------------------------ 消息循环
    def _wndproc(self, hwnd, msg, wparam, lparam):
        api = self._api
        try:
            if msg == ID_TRAY_CALLBACK:
                ev = int(lparam) & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._open()
                elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu()
                return 0
            if msg == WM_CLOSE:
                api.u.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                api.u.PostQuitMessage(0)
                return 0
        except Exception:
            pass
        return api.u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self) -> None:
        if sys.platform != "win32":
            raise TrayUnavailable("原生托盘（自研 Win32 实现）仅支持 Windows；其他平台可用 --no-subtitle 仅终端输出")
        api = _Win32()
        self._api = api
        hinst = api.k.GetModuleHandleW(None)
        proc = _WNDPROC(self._wndproc)
        self._wndproc_ref = proc
        wc = WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = ctypes.cast(proc, ctypes.c_void_p)
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = hinst
        wc.hIcon = 0
        wc.hCursor = api.u.LoadCursorW(None, ctypes.c_void_p(32512))   # IDC_ARROW
        wc.hbrBackground = 0
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        if not api.u.RegisterClassW(ctypes.byref(wc)):
            self._add_failed = True
            self._ready.set()
            raise TrayUnavailable("托盘窗口类注册失败（RegisterClassW）")
        hwnd = api.u.CreateWindowExW(0, self._class_name, "AmikaNG Tray", 0, 0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            api.u.UnregisterClassW(self._class_name, hinst)
            self._add_failed = True
            self._ready.set()
            raise TrayUnavailable("托盘隐藏窗口创建失败（CreateWindowExW）")
        self._hwnd = hwnd
        self._hicon = api.make_hicon(32)

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = ID_TRAY_CALLBACK
        nid.hIcon = self._hicon or 0
        nid.szTip = self._tip()
        if not api.s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            api.u.DestroyWindow(hwnd)
            api.u.UnregisterClassW(self._class_name, hinst)
            self._add_failed = True
            self._ready.set()
            raise TrayUnavailable("系统托盘图标添加失败（Shell_NotifyIconW）")
        self._nid = nid
        self._icon = self
        self._ready.set()
        try:
            msg = wintypes_msg()
            while True:
                r = api.u.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0 or r == -1:
                    break
                api.u.TranslateMessage(ctypes.byref(msg))
                api.u.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                api.s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            except Exception:
                pass
            if self._hicon:
                try:
                    api.u.DestroyIcon(self._hicon)
                except Exception:
                    pass
            try:
                api.u.UnregisterClassW(self._class_name, hinst)
            except Exception:
                pass
            self._icon = None
            self._nid = None
            self._hwnd = None

    def wait_ready(self, timeout: float = 10.0) -> bool:
        """等待托盘图标注册完成（测试或启动协调用）。"""
        return self._ready.wait(timeout)


if sys.platform == "win32":
    def wintypes_point():
        return wintypes.POINT()

    def wintypes_msg():
        return wintypes.MSG()
else:  # pragma: no cover - 非 Windows 占位
    def wintypes_point():
        raise TrayUnavailable("仅 Windows 支持原生托盘")

    def wintypes_msg():
        raise TrayUnavailable("仅 Windows 支持原生托盘")