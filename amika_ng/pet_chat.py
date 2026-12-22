"""龙女助手的原生 Win32 对话面板（纯 ctypes，零第三方依赖）。

在桌宠窗口同一线程/同一进程内创建普通顶层窗口：
  * 历史记录区（只读多行 EDIT）
  * 输入框（单行 EDIT，回车发送）
  * 按钮：发送 / 任务(工具 Agent) / 看屏幕 / 上传(文件/图片/文档) / 语音输入 / 清空
所有控件都运行在桌宠主消息循环里，不新开进程。
"""
from __future__ import annotations
from . import selfwin

import ctypes
import sys
import threading
from typing import Callable, Optional

WM_APP = 0x8000
WM_APP_APPEND = WM_APP + 21       # wParam 保留，lParam=要追加的文本（线程安全队列用）
WM_APP_BUSY = WM_APP + 22         # wParam=1/0 忙碌状态
WM_APP_SETINPUT = WM_APP + 23     # 写入输入框文本

ID_SEND = 101
ID_AGENT = 102
ID_LOOK = 103
ID_VOICE = 104
ID_CLEAR = 105
ID_UPLOAD = 106
ID_INPUT = 110


class ChatPanel:
    """由桌宠 UI 线程创建；线程安全方法（append/ask 等）可跨线程调用。"""

    def __init__(self, *, on_send: Optional[Callable[[str, str], None]] = None,
                 on_voice: Optional[Callable[[], None]] = None,
                 on_look: Optional[Callable[[], None]] = None,
                 on_upload: Optional[Callable[[], None]] = None,
                 on_clear: Optional[Callable[[], None]] = None,
                 title: str = "Amika · 龙女助手", width: int = 400, height: int = 560,
                 x: Optional[int] = None, y: Optional[int] = None):
        self.on_send = on_send
        self.on_voice = on_voice
        self.on_look = on_look
        self.on_upload = on_upload
        self.on_clear = on_clear
        self.title = title
        self.width = int(width)
        self.height = int(height)
        self.x = x
        self.y = y
        self.hwnd: Optional[int] = None
        self.history: Optional[int] = None
        self.input: Optional[int] = None
        self.status: Optional[int] = None
        self.buttons: dict = {}
        self._fonts: dict = {}
        self._wndproc_ref = None
        self._editproc_ref = None
        self._edit_old = None
        self._pending: list = []
        self._pending_busy: Optional[bool] = None
        self._pending_input: Optional[str] = None
        self._lock = threading.Lock()
        self._cls = f"AmikaPetChat_{id(self):x}"
        self._api = None

    # ------------------------------------------------------------------ 线程安全接口
    def append(self, text: str) -> None:
        if not text:
            return
        hwnd = self.hwnd
        if hwnd and sys.platform.startswith("win"):
            data = ctypes.create_unicode_buffer(str(text))
            selfwin.d("user32").SendMessageW(hwnd, WM_APP_APPEND, 0, ctypes.addressof(data))
        else:
            with self._lock:
                self._pending.append(str(text))

    def set_busy(self, busy: bool) -> None:
        hwnd = self.hwnd
        if hwnd and sys.platform.startswith("win"):
            selfwin.d("user32").PostMessageW(hwnd, WM_APP_BUSY, 1 if busy else 0, 0)
        else:
            with self._lock:
                self._pending_busy = bool(busy)

    def set_input(self, text: str) -> None:
        hwnd = self.hwnd
        if hwnd and sys.platform.startswith("win"):
            data = ctypes.create_unicode_buffer(str(text))
            selfwin.d("user32").SendMessageW(hwnd, WM_APP_SETINPUT, 0, ctypes.addressof(data))

    def show(self) -> None:  # pragma: no cover - GUI 路径
        if not self.hwnd:
            if not self.create():
                return
        api = self._api
        api["user32"].ShowWindow(self.hwnd, 5)  # SW_SHOW
        api["user32"].SetForegroundWindow(self.hwnd)
        self._repaint()

    def hide(self) -> None:  # pragma: no cover - GUI 路径
        if self.hwnd:
            self._api["user32"].ShowWindow(self.hwnd, 0)

    # ------------------------------------------------------------------ 创建窗口（须在桌宠 UI 线程）
    def create(self) -> bool:  # pragma: no cover - GUI 路径
        if not sys.platform.startswith("win"):
            return False
        if self.hwnd:
            return True
        from ctypes import wintypes
        user32 = selfwin.d("user32")
        gdi32 = selfwin.d("gdi32")
        kernel32 = selfwin.d("kernel32")
        LRESULT = ctypes.c_longlong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_long
        WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_longlong)
        H = ctypes.c_void_p
        I = ctypes.c_int
        U = ctypes.c_uint

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
                        ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
                        ("lpszClassName", wintypes.LPCWSTR)]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, U, ctypes.c_size_t, ctypes.c_longlong]
        user32.DefWindowProcW.restype = LRESULT
        user32.RegisterClassW.argtypes = [ctypes.c_void_p]
        user32.RegisterClassW.restype = ctypes.c_ushort
        user32.CreateWindowExW.argtypes = [U, wintypes.LPCWSTR, wintypes.LPCWSTR, U, I, I, I, I,
                                           wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.LoadCursorW.argtypes = [H, H]; user32.LoadCursorW.restype = H
        user32.LoadIconW.argtypes = [H, H]; user32.LoadIconW.restype = H
        user32.ShowWindow.argtypes = [wintypes.HWND, I]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.MoveWindow.argtypes = [wintypes.HWND, I, I, I, I, wintypes.BOOL]
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.SendMessageW.argtypes = [wintypes.HWND, U, ctypes.c_size_t, ctypes.c_void_p]
        user32.SendMessageW.restype = ctypes.c_longlong
        user32.PostMessageW.argtypes = [wintypes.HWND, U, ctypes.c_size_t, ctypes.c_longlong]
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, I]
        user32.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        user32.SetFocus.argtypes = [wintypes.HWND]
        user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, I, ctypes.c_void_p]
        user32.SetWindowLongPtrW.restype = ctypes.c_void_p
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, U, ctypes.c_size_t, ctypes.c_longlong]
        user32.CallWindowProcW.restype = LRESULT
        user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        user32.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
        user32.RedrawWindow.restype = wintypes.BOOL
        user32.GetSystemMetrics.argtypes = [I]
        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]; kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
        gdi32.CreateFontW.argtypes = [I, I, I, I, I, U, U, U, U, U, U, U, U, wintypes.LPCWSTR]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.GetStockObject.argtypes = [I]
        gdi32.GetStockObject.restype = H
        self._api = {"user32": user32, "gdi32": gdi32, "WNDPROC": WNDPROC}

        def wndproc(hwnd, msg, wparam, lparam):
            try:
                if msg == 0x0005:  # WM_SIZE
                    self._layout()
                    return 0
                if msg == 0x0138:  # WM_CTLCOLORSTATIC：白底标签
                    gdi32.SetBkColor(wintypes.HDC(int(wparam)), 0x00FFFFFF)
                    return int(gdi32.GetStockObject(0) or 0)
                if msg == 0x0111:  # WM_COMMAND
                    cid = int(wparam) & 0xFFFF
                    code = (int(wparam) >> 16) & 0xFFFF
                    if cid == ID_SEND and code in (0, 1):
                        self._submit("chat")
                    elif cid == ID_AGENT and code in (0, 1):
                        self._submit("agent")
                    elif cid == ID_LOOK and code in (0, 1):
                        if self.on_look:
                            self.on_look()
                    elif cid == ID_UPLOAD and code in (0, 1):
                        if self.on_upload:
                            self.on_upload()
                    elif cid == ID_VOICE and code in (0, 1):
                        if self.on_voice:
                            self.on_voice()
                    elif cid == ID_CLEAR and code in (0, 1):
                        self._clear()
                    return 0
                if msg == WM_APP_APPEND:
                    if lparam:
                        try:
                            self._append_ui(ctypes.wstring_at(int(lparam)))
                        except Exception:
                            pass
                    return 0
                if msg == WM_APP_BUSY:
                    self._set_busy_ui(bool(wparam))
                    return 0
                if msg == WM_APP_SETINPUT:
                    if lparam:
                        try:
                            user32.SetWindowTextW(self.input, ctypes.wstring_at(int(lparam)))
                        except Exception:
                            pass
                    return 0
                if msg == 0x0010:  # WM_CLOSE
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == 0x0002:  # WM_DESTROY
                    self.hwnd = None
                    return 0
            except Exception:
                pass
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.style = 0x0003  # CS_VREDRAW | CS_HREDRAW → 触发 WM_SIZE 重排
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(32512))
        wc.hIcon = user32.LoadIconW(None, ctypes.c_void_p(32512))
        gdi32.SetBkColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
        wc.hbrBackground = gdi32.GetStockObject(0)  # WHITE_BRUSH（白底）
        wc.lpszClassName = self._cls
        user32.RegisterClassW(ctypes.byref(wc))
        sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        x = int(self.x) if self.x is not None else max(0, sw - self.width - 420)
        y = int(self.y) if self.y is not None else max(0, (sh - self.height) // 2)
        # WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_MINIMIZEBOX | WS_CLIPCHILDREN
        style = 0x00C00000 | 0x00080000 | 0x00040000 | 0x00020000 | 0x02000000
        hwnd = user32.CreateWindowExW(0, self._cls, self.title, style, x, y, self.width, self.height,
                                      None, None, hinst, None)
        if not hwnd:
            return False
        self.hwnd = int(hwnd)
        f_ui = self._font(14, 400)
        # 历史区：WS_CHILD|WS_VISIBLE|WS_VSCROLL|ES_MULTILINE|ES_READONLY|ES_AUTOVSCROLL|ES_NOHIDESEL
        self.history = int(user32.CreateWindowExW(
            0x00000200, "EDIT", "", 0x50200804 | 0x0100, 0, 0, 10, 10, hwnd, None, hinst, None))
        # 输入框：WS_CHILD|WS_VISIBLE|ES_AUTOHSCROLL
        self.input = int(user32.CreateWindowExW(
            0x00000200, "EDIT", "", 0x50000080, 0, 0, 10, 10, hwnd, ID_INPUT, hinst, None))
        for name, label, cid in (("send", "发送", ID_SEND), ("agent", "任务", ID_AGENT), ("look", "看屏幕", ID_LOOK),
                                 ("upload", "上传", ID_UPLOAD), ("voice", "语音", ID_VOICE), ("clear", "清空", ID_CLEAR)):
            self.buttons[name] = int(user32.CreateWindowExW(
                0, "BUTTON", label, 0x50000000, 0, 0, 10, 10, hwnd, cid, hinst, None))
        self.status = int(user32.CreateWindowExW(
            0, "STATIC", "就绪 · 回车发送；「任务」= 工具 Agent 模式；「上传」= 传文件/图片/文档给助手", 0x50000000, 0, 0, 10, 10, hwnd, None, hinst, None))
        for ctl in [self.history, self.input, self.status] + list(self.buttons.values()):
            user32.SendMessageW(ctl, 0x0030, f_ui, ctypes.c_void_p(True))  # WM_SETFONT
        # 输入框子类化：回车提交
        self._editproc_ref = WNDPROC(self._edit_proc)
        self._edit_old = user32.SetWindowLongPtrW(self.input, -4, ctypes.cast(self._editproc_ref, ctypes.c_void_p))
        user32.ShowWindow(hwnd, 5)
        self._layout()
        with self._lock:
            pend, self._pending = self._pending, []
            busy, self._pending_busy = self._pending_busy, None
            pin, self._pending_input = self._pending_input, None
        for line in pend:
            self._append_ui(line)
        if pin:
            user32.SetWindowTextW(self.input, pin)
        if busy is not None:
            self._set_busy_ui(busy)
        self._repaint()
        return True

    def _font(self, size: int, weight: int = 400):
        key = (int(size), int(weight))
        f = self._fonts.get(key)
        if f is None:
            f = self._api["gdi32"].CreateFontW(-int(size), 0, 0, 0, int(weight), 0, 0, 0, 1, 0, 0, 4, 0, "Microsoft YaHei UI")
            self._fonts[key] = f
        return f

    def _edit_proc(self, hwnd, msg, wparam, lparam):  # pragma: no cover - GUI 路径
        if msg == 0x0100 and wparam == 0x0D:  # WM_KEYDOWN VK_RETURN
            self._submit("chat")
            return 0
        if msg == 0x0100 and wparam == 0x1B:  # ESC → 隐藏
            self.hide()
            return 0
        return self._api["user32"].CallWindowProcW(self._edit_old, hwnd, msg, wparam, lparam)

    def _layout(self) -> None:  # pragma: no cover - GUI 路径
        if not self.hwnd:
            return
        user32 = self._api["user32"]
        from ctypes import wintypes
        rc = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(rc))
        w, h = int(rc.right), int(rc.bottom)
        if w < 120 or h < 140:
            return
        m = 10
        in_h = 30
        btn_h = 30
        in_y = h - m - in_h                     # 输入框在最底行
        by = in_y - 6 - btn_h                   # 按钮行在输入框上方
        hist_y = m + 20                         # 顶部留出状态栏
        hist_h = max(30, by - 6 - hist_y)
        user32.MoveWindow(self.history, m, hist_y, w - 2 * m, hist_h, True)
        n = 6
        gap = 6
        bw = max(40, (w - 2 * m - gap * (n - 1)) // n)
        bx = m
        for name in ("send", "agent", "look", "upload", "voice", "clear"):
            user32.MoveWindow(self.buttons[name], bx, by, bw, btn_h, True)
            bx += bw + gap
        user32.MoveWindow(self.input, m, in_y, w - 2 * m, in_h, True)
        user32.MoveWindow(self.status, m, 4, w - 2 * m, 18, True)
        self._repaint()

    def _repaint(self) -> None:  # pragma: no cover - GUI 路径
        """强制立即重绘窗口及其全部子控件（避免桌宠定时器刷帧时子控件 COM 控件延迟绘制）。"""
        if not self.hwnd:
            return
        try:
            self._api["user32"].RedrawWindow(self.hwnd, None, None, 0x0001 | 0x0080 | 0x0100 | 0x0004)
        except Exception:
            pass

    def _append_ui(self, text: str) -> None:  # pragma: no cover - GUI 路径
        if not self.history:
            return
        user32 = self._api["user32"]
        text = str(text).replace("\r\n", "\n").replace("\n", "\r\n")
        if not text.endswith("\r\n"):
            text += "\r\n"
        n = int(user32.GetWindowTextLengthW(self.history))
        user32.SendMessageW(self.history, 0x00B1, n, ctypes.c_void_p(n))  # EM_SETSEL 光标到末尾
        buf = ctypes.create_unicode_buffer(text)
        user32.SendMessageW(self.history, 0x00C2, 0, ctypes.cast(buf, ctypes.c_void_p))  # EM_REPLACESEL
        user32.SendMessageW(self.history, 0x00B7, 0, ctypes.c_void_p(0))  # EM_SCROLLCARET
        self._repaint()

    def _set_busy_ui(self, busy: bool) -> None:  # pragma: no cover - GUI 路径
        if self.hwnd:
            self._api["user32"].EnableWindow(self.buttons.get("send", 0), not busy)

    def _current_input(self) -> str:  # pragma: no cover - GUI 路径
        if not self.input:
            return ""
        user32 = self._api["user32"]
        n = int(user32.GetWindowTextLengthW(self.input))
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.GetWindowTextW(self.input, buf, n + 2)
        return buf.value.strip()

    def _submit(self, mode: str) -> None:  # pragma: no cover - GUI 路径
        text = self._current_input()
        if not text:
            return
        self._api["user32"].SetWindowTextW(self.input, "")
        if mode == "agent":
            self._append_ui("🧑 你（任务）：" + text)
        else:
            self._append_ui("🧑 你：" + text)
        if self.on_send:
            try:
                self.on_send(text, mode)
            except Exception as exc:
                self._append_ui(f"[错误] {type(exc).__name__}: {exc}")

    def _clear(self) -> None:  # pragma: no cover - GUI 路径
        if self.history:
            self._api["user32"].SetWindowTextW(self.history, "")
        if self.on_clear:
            self.on_clear()