"""原生置顶双语字幕窗（tkinter，标准库，无浏览器 / WebView 依赖）。

用法（必须在主线程创建并 run）：
    win = SubtitleWindow(i18n=i18n)
    win.push({"type": "segment", "source_text": "...", "translated_text": "...", ...})  # 任意线程可调
    win.run()

窗口无边框、半透明、始终置顶；左键拖动移动；右键菜单退出。
"""
from __future__ import annotations

import queue
import sys
import threading
from typing import Optional

from ..i18n import I18n


class SubtitleUnavailable(Exception):
    """tkinter 不可用或无法创建窗口。"""


class SubtitleWindow:
    def __init__(self, *, i18n: Optional[I18n] = None, width: int = 980, height: int = 150,
                 alpha: float = 0.85, font_size: int = 22, duration_ms: int = 8000,
                 topmost: bool = True, on_close=None):
        self.i18n = i18n or I18n("auto")
        self.width = int(width)
        self.height = int(height)
        self.alpha = max(0.2, min(1.0, float(alpha)))
        self.font_size = int(font_size)
        self.duration_ms = int(duration_ms)
        self.topmost = bool(topmost)
        self.on_close = on_close
        self._queue: "queue.Queue[dict]" = queue.Queue()
        self._hide_job = None
        self._closed = False
        self._on_close_fired = False
        self._drag = {"x": 0, "y": 0}
        self._status_fg = "#8fa3c8"

        try:
            import tkinter as tk
        except Exception as exc:  # pragma: no cover - 取决于 Python 安装
            raise SubtitleUnavailable(f"当前 Python 没有 tkinter：{exc}") from exc
        self._tk = tk
        try:
            root = tk.Tk()
        except Exception as exc:
            raise SubtitleUnavailable(f"无法创建字幕窗口：{exc}") from exc
        self.root = root
        root.title("AmikaNG")
        root.overrideredirect(True)
        root.configure(bg="#0f1420")
        if self.topmost:
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
        try:
            root.attributes("-alpha", self.alpha)
        except Exception:
            pass

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        x = max(0, (sw - self.width) // 2)
        y = max(60, sh - self.height - 90)
        root.geometry(f"{self.width}x{self.height}+{x}+{y}")

        self._bg = "#0f1420"
        frame = tk.Frame(root, bg=self._bg, highlightthickness=1, highlightbackground="#2f4a7a")
        frame.pack(fill="both", expand=True)
        self.frame = frame

        top = tk.Frame(frame, bg=self._bg)
        top.pack(fill="x", padx=14, pady=(8, 0))
        self.status_var = tk.StringVar(value=self.i18n.t("subtitle.ready"))
        self.status_label = tk.Label(top, textvariable=self.status_var, bg=self._bg, fg=self._status_fg,
                                     font=self._font(size=10), anchor="w")
        self.status_label.pack(side="left")
        self.hint_var = tk.StringVar(value=self.i18n.t("subtitle.hint"))
        self.hint_label = tk.Label(top, textvariable=self.hint_var, bg=self._bg, fg="#5f7091",
                                   font=self._font(size=9), anchor="e")
        self.hint_label.pack(side="right")

        self.source_var = tk.StringVar(value="")
        self.translation_var = tk.StringVar(value="")
        wrap = max(200, self.width - 44)
        self.source_label = tk.Label(frame, textvariable=self.source_var, bg=self._bg, fg="#a9c1ea",
                                     font=self._font(size=max(10, self.font_size - 9)), anchor="w",
                                     justify="left", wraplength=wrap)
        self.source_label.pack(fill="x", padx=18, pady=(4, 0))
        self.translation_label = tk.Label(frame, textvariable=self.translation_var, bg=self._bg,
                                          fg="#ffffff", font=self._font(size=self.font_size, weight="bold"),
                                          anchor="w", justify="left", wraplength=wrap)
        self.translation_label.pack(fill="x", padx=18, pady=(2, 4))

        for widget in (root, frame, top, self.status_label, self.hint_label, self.source_label,
                       self.translation_label):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)
            widget.bind("<ButtonRelease-1>", self._drag_end)
            widget.bind("<Button-3>", self._popup_menu)

        self.menu = tk.Menu(root, tearoff=0)
        self.menu.add_command(label=self.i18n.t("subtitle.quit"), command=self.close)
        self._poll_job = root.after(80, self._poll)

    # ------------------------------------------------------------------ 字体 / 拖动 / 菜单
    def _font(self, size: int = 12, weight: str = "normal"):
        family = "Microsoft YaHei UI" if sys.platform.startswith("win") else "Sans"
        return (family, int(size), weight)

    def _drag_start(self, event) -> None:
        self._drag["x"] = event.x_root - self.root.winfo_x()
        self._drag["y"] = event.y_root - self.root.winfo_y()

    def _drag_move(self, event) -> None:
        x = event.x_root - self._drag["x"]
        y = event.y_root - self._drag["y"]
        self.root.geometry(f"+{x}+{y}")

    def _drag_end(self, _event) -> None:
        pass

    def _popup_menu(self, event) -> None:
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                self.menu.grab_release()
            except Exception:
                pass

    # ------------------------------------------------------------------ 线程安全接口
    def push(self, event: dict) -> None:
        """任意线程可调用：把事件放入队列，由 Tk 主线程渲染。"""
        if not self._closed and isinstance(event, dict):
            self._queue.put(event)

    def show(self) -> None:
        self.push({"type": "show"})

    def close(self) -> None:
        self.push({"type": "close"})

    # ------------------------------------------------------------------ 主线程渲染
    def _poll(self) -> None:
        if self._closed:
            return
        try:
            while True:
                event = self._queue.get_nowait()
                self._handle(event)
        except queue.Empty:
            pass
        except Exception:
            pass
        if not self._closed:
            self._poll_job = self.root.after(80, self._poll)

    def _set_status(self, text: str, fg: Optional[str] = None) -> None:
        self.status_var.set(text)
        self.status_label.configure(fg=fg or self._status_fg)

    def _restart_hide_timer(self) -> None:
        if self._hide_job is not None:
            try:
                self.root.after_cancel(self._hide_job)
            except Exception:
                pass
            self._hide_job = None
        if self.duration_ms > 0:
            self._hide_job = self.root.after(self.duration_ms, self._auto_hide)

    def _auto_hide(self) -> None:
        self._hide_job = None
        if self._closed:
            return
        self.source_var.set("")
        self.translation_var.set("")

    def _handle(self, event: dict) -> None:
        kind = str(event.get("type") or "")
        if kind == "segment":
            speaker = str(event.get("speaker") or "")
            status = self.i18n.t("subtitle.listening")
            if speaker:
                status = f"{status} · {speaker}"
            self._set_status(status)
            src = str(event.get("source_text") or "")
            dst = str(event.get("translated_text") or "")
            if not dst:
                dst = src
            if event.get("uncertain"):
                dst = "⚠ " + dst
            self.source_var.set(src)
            self.translation_var.set(dst)
            try:
                self.root.geometry(f"{self.width}x{self.height}")
            except Exception:
                pass
            self._restart_hide_timer()
        elif kind == "processing":
            speaker = str(event.get("speaker") or "")
            text = self.i18n.t("subtitle.processing")
            self._set_status(f"{text} · {speaker}" if speaker else text)
        elif kind == "status":
            self._set_status(str(event.get("message") or ""))
        elif kind == "warning":
            self._set_status(str(event.get("message") or ""), fg="#ffcf6b")
        elif kind == "error":
            self._set_status(str(event.get("message") or ""), fg="#ff7b72")
        elif kind == "done":
            count = event.get("segments")
            try:
                text = self.i18n.t("interpret.done", count=int(count)) if count is not None \
                    else self.i18n.t("interpret.finished")
            except Exception:
                text = str(event.get("message") or "")
            self._set_status(text, fg="#7ee787")
            self._restart_hide_timer()
        elif kind == "language":
            self.hint_var.set(self.i18n.t("subtitle.hint"))
            self.menu.delete(0, "end")
            self.menu.add_command(label=self.i18n.t("subtitle.quit"), command=self.close)
            if not self.status_var.get() or self.status_var.get() == self.i18n.t("subtitle.ready"):
                self._set_status(self.i18n.t("subtitle.ready"))
        elif kind == "show":
            self._show_window()
        elif kind == "close":
            self._destroy()

    def _show_window(self) -> None:
        try:
            self.root.deiconify()
            self.root.lift()
            if self.topmost:
                self.root.attributes("-topmost", True)
        except Exception:
            pass

    def _destroy(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._hide_job is not None:
                self.root.after_cancel(self._hide_job)
            if self._poll_job is not None:
                self.root.after_cancel(self._poll_job)
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass
        self._invoke_on_close()

    def _invoke_on_close(self) -> None:
        if self._on_close_fired:
            return
        self._on_close_fired = True
        if self.on_close:
            try:
                threading.Thread(target=self.on_close, name="amika-subtitle-close", daemon=True).start()
            except Exception:
                pass

    # ------------------------------------------------------------------ 运行
    def run(self) -> None:
        """主线程进入 Tk 事件循环，直到 close() / 右键退出。"""
        try:
            self.root.mainloop()
        except KeyboardInterrupt:
            pass
        finally:
            if not self._closed:
                self._closed = True
                self._invoke_on_close()

    @property
    def closed(self) -> bool:
        return self._closed