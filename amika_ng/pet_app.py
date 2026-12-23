"""AmikaNG 桌宠主程序（单进程 · 单实例）。

以 3D 龙女桌宠窗口为程序主界面，把 AmikaNG 的全部能力并入同一进程、同一消息循环：
  * 桌宠窗口（live2d.Live2DCompanion，OpenGL 3D / 软件 3D / 2D 兜底）
  * AI 助手对话面板（pet_chat.ChatPanel：聊天 / 工具 Agent / 看屏幕 / 上传 / 语音输入 / 清空）
  * 助手内核（pet_assistant.PetAssistant：对话、Agent 工具、记忆、视觉、语音输入、TTS 口型）
  * 大脑网关（gateway.create_server，线程内运行，与助手共享同一个 ProviderRouter）
  * 系统托盘（tray.TrayApp，同进程原生 Win32 托盘）
  * 设置中心（settings_ui.run_settings_ui，同进程线程内 Tk 窗口，不拉起子进程）

单实例：CreateMutexW 命名互斥体；重复启动时唤起已有龙女窗口并立即退出，系统中始终只有一个 AmikaNG 进程。
"""
from __future__ import annotations
from . import selfwin

import ctypes
import os
import sys
import threading
import time
from typing import Optional

from .live2d import PET_WINDOW_CLASS, WM_REQUEST_CHAT, WM_REQUEST_FOREGROUND, Live2DCompanion

MUTEX_NAME = "Local\\AmikaNG.Pet.MainProgram.SingleInstance"
ERROR_ALREADY_EXISTS = 183


class SingleInstance:
    """Windows 命名互斥体实现的单实例锁。"""

    def __init__(self, name: str = MUTEX_NAME):
        self.name = name
        self.handle = None
        self.already_running = False
        self._k32 = None

    def acquire(self) -> bool:
        if not sys.platform.startswith("win"):
            return True
        try:
            # 专用 use_last_error=True 实例：selfwin 的 DLL 缓存按名字复用、不保证
            # use_last_error 标志，共享实例会让 get_last_error 读到别的调用的错误码，
            # 导致"已运行"误判（第二实例误启动）。
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            h = k32.CreateMutexW(None, False, self.name)
            err = ctypes.get_last_error()
            if not h:
                return True  # 无法创建互斥体时不阻断启动
            if err == ERROR_ALREADY_EXISTS:
                k32.CloseHandle(h)
                self.already_running = True
                return False
            self.handle = h
            self._k32 = k32
            return True
        except Exception:
            return True

    def release(self) -> None:
        try:
            if self.handle and self._k32 is not None:
                self._k32.CloseHandle(self.handle)
        except Exception:
            pass
        self.handle = None


def activate_existing() -> bool:
    """唤起已存在的龙女桌宠窗口（前置 + 打开对话面板）。"""
    if not sys.platform.startswith("win"):
        return False
    try:
        u = selfwin.d("user32")
        u.FindWindowW.restype = ctypes.c_void_p
        u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_longlong]
        hwnd = u.FindWindowW(PET_WINDOW_CLASS, None)
        if not hwnd:
            return False
        u.ShowWindow(hwnd, 4)
        u.SetForegroundWindow(hwnd)
        u.PostMessageW(hwnd, WM_REQUEST_FOREGROUND, 0, 0)
        u.PostMessageW(hwnd, WM_REQUEST_CHAT, 0, 0)
        return True
    except Exception:
        return False


class PetApp:
    """桌宠主程序：单一进程承载桌宠 + AI 助手 + 网关 + 托盘 + 设置。"""

    def __init__(self, config: dict, config_path=None, *, serve_gateway: bool = True, start_tray: bool = True,
                 enable_chat: bool = True, auto_speak: Optional[bool] = None, instance: Optional[SingleInstance] = None):
        self.config = config or {}
        self.config_path = config_path
        self.serve_gateway = bool(serve_gateway)
        self.start_tray = bool(start_tray)
        self.enable_chat = bool(enable_chat)
        self.auto_speak = auto_speak
        self.instance = instance or SingleInstance()
        self.companion: Optional[Live2DCompanion] = None
        self.assistant = None
        self.chat = None
        self.tray = None
        self.server = None
        self.router = None
        self._busy = threading.Event()
        self._chat_lock = threading.Lock()
        self._quit_event = threading.Event()
        self._settings_lock = threading.Lock()
        self._shutdown_done = False

    # ------------------------------------------------------------------ 主流程
    def run(self) -> int:
        from . import __version__
        if not self.instance.acquire():
            activate_existing()
            print(f"AmikaNG {__version__} 龙女助手已在运行（单进程单实例），已切回现有窗口。", flush=True)
            return 0
        code = 0
        try:
            self._start_backend()
            self.companion = Live2DCompanion(
                self.config, title="Amika 龙女助手",
                on_chat=self._open_chat_ui, on_settings=self.open_settings, on_look=self.look_screen,
                on_voice=self.voice_input, on_quit=self.quit, on_pet=None)
            if self.assistant is not None:
                self.assistant.companion = self.companion
            if not self.companion.start(timeout=10.0):
                err = (self.companion.status() or {}).get("error")
                print(f"[错误] 龙女桌宠主窗口启动失败：{err}", file=sys.stderr, flush=True)
                return 2
            st = self.companion.status()
            rend = st.get("renderer") or {}
            print(f"AmikaNG {__version__} 龙女助手已启动（单进程 pid={_pid()}）", flush=True)
            print(f"  主界面: 3D 龙女桌宠 [{rend.get('engine') or st.get('style')}] "
                  f"{rend.get('gl_renderer') or ''} {st.get('width')}x{st.get('height')} @ {st.get('fps')}fps", flush=True)
            print("  交互: 左键拖动 / 单击摸头 / Ctrl+拖动旋转视角 / 滚轮缩放 / 双击或右键打开 AI 助手对话", flush=True)
            if self.serve_gateway and self.server is not None:
                host = str((self.config.get("server") or {}).get("host") or "127.0.0.1")
                port = int((self.config.get("server") or {}).get("port") or 5800)
                print(f"  大脑网关: http://{host}:{port}  （同进程线程运行）", flush=True)
            sys.stdout.flush()
            if self.start_tray:
                self._start_tray()
            while not self._quit_event.is_set() and self.companion is not None and self.companion.hwnd:
                self._quit_event.wait(0.3)
        finally:
            self._shutdown()
            self.instance.release()
        return code

    def _start_backend(self) -> None:  # pragma: no cover - 依赖本机模型后端
        from .pet_assistant import PetAssistant
        self.assistant = PetAssistant(self.config, router=None, auto_speak=self.auto_speak)
        self.assistant.on_realtime_result = self._on_realtime_result
        try:
            from .hardware import detect_hardware
            from .router import ProviderRouter
            self.router = ProviderRouter.from_config(self.config, hardware=detect_hardware())
            self.assistant._router = self.router
            self.assistant._owns_router = True
        except Exception as exc:
            self.router = None
            print(f"[警告] AI 后端初始化失败（稍后按需重试）：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return
        if not self.serve_gateway:
            return
        try:
            from .gateway import create_server
            host = str((self.config.get("server") or {}).get("host") or "127.0.0.1")
            port = int((self.config.get("server") or {}).get("port") or 5800)
            self.server = create_server(self.router, host, port, self.config)
            threading.Thread(target=self.server.serve_forever, name="amika-gateway", daemon=True).start()
        except Exception as exc:
            self.server = None
            print(f"[警告] 大脑网关未能启动（{type(exc).__name__}: {exc}），桌宠助手继续运行", file=sys.stderr, flush=True)

    def _start_tray(self) -> None:  # pragma: no cover - GUI 路径
        try:
            from .i18n import I18n
            from .tray import TrayApp
            i18n = I18n((self.config.get("ui") or {}).get("locale", "auto"))
            self.tray = TrayApp(i18n=i18n, on_open=self.open_chat, on_companion=self.toggle_pet,
                                on_settings=self.open_settings, on_quit=self.quit, on_chat=self.open_chat,
                                on_look=self.look_screen, on_voice=self.voice_input)
            self.tray.companion_running = True
            threading.Thread(target=self.tray.run, name="amika-tray", daemon=True).start()
        except Exception as exc:
            self.tray = None
            print(f"[警告] 托盘图标未启动：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)

    def _shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._quit_event.set()
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            if self.companion is not None:
                self.companion.stop(timeout=2.0)
        except Exception:
            pass
        try:
            if self.server is not None:
                self.server.shutdown()
                self.server.server_close()
        except Exception:
            pass
        if self.router is not None:
            try:
                self.router.close()
            except Exception:
                pass
            if self.assistant is not None:
                self.assistant._router = None
        if self.assistant is not None:
            try:
                self.assistant.close()
            except Exception:
                pass

    def quit(self) -> None:
        """任意线程可调用：退出主程序。"""
        self._quit_event.set()
        try:
            if self.tray is not None:
                self.tray.stop()
        except Exception:
            pass
        try:
            if self.companion is not None and self.companion.hwnd:
                self.companion.stop(timeout=0.8)
        except Exception:
            pass

    # ------------------------------------------------------------------ 对话面板（UI 线程内创建）
    def open_chat(self) -> None:
        """打开 AI 助手对话面板（任意线程可调用）。"""
        comp = self.companion
        if not self.enable_chat or comp is None:
            return
        if threading.current_thread() is getattr(comp, "_thread", None):
            self._open_chat_ui()
        else:
            comp.request_chat()

    def _open_chat_ui(self) -> None:  # 仅桌宠 UI 线程调用
        if not self.enable_chat:
            return
        try:
            with self._chat_lock:
                chat = self.chat
                first = chat is None
                if first:
                    from .pet_chat import ChatPanel
                    chat = ChatPanel(on_send=self._on_chat_send, on_voice=self.voice_input, on_look=self.look_screen,
                                     on_upload=self.upload_file, on_clear=self._on_chat_clear,
                                     width=420, height=580)
                    self.chat = chat
                chat.show()
                if first:
                    chat.append("🌸 艾米卡：你好呀，我是你的龙女助手～")
                    chat.append("可以和我聊天、让我做事（任务=工具 Agent）、看屏幕、上传文件（图片/文档/音视频，或直接发网盘直链）、语音输入，或者直接说「跳个舞」「坐下」让我做动作。")
        except Exception as exc:
            print(f"[警告] 打开对话面板失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)

    def _chat_append(self, text: str) -> None:
        chat = self.chat
        if chat is not None:
            try:
                chat.append(text)
            except Exception:
                pass

    def _on_realtime_result(self, res: dict) -> None:
        """实时语音每轮结果写进聊天面板（后台线程回调）。"""
        try:
            if not isinstance(res, dict):
                return
            tr = str(res.get("transcript") or "").strip()
            if tr:
                self._chat_append("🎤 听到：" + tr)
            if res.get("ok"):
                asr = res.get("asr") or {}
                if asr.get("backend"):
                    self._chat_append(f"  识别链路：{asr.get('backend')} / {asr.get('engine') or ''}")
                reply = str(res.get("text") or "").strip()
                if reply:
                    self._chat_append("🌸 艾米卡：" + reply)
            else:
                self._chat_append("🎤 " + str(res.get("text") or "语音交互未成功"))
        except Exception:
            pass

    def _chat_busy(self, busy: bool) -> None:
        chat = self.chat
        if chat is not None:
            try:
                chat.set_busy(busy)
            except Exception:
                pass

    def _on_chat_clear(self) -> None:
        if self.assistant is not None:
            try:
                self.assistant.clear_history()
            except Exception:
                pass

    # ------------------------------------------------------------------ 文件上传（对话面板「上传」按钮）
    def upload_file(self) -> None:  # 桌宠 UI 线程
        """点击「上传」：弹出系统文件选择框（可多选），把选中的文件交给助手收进附件库并注入对话。"""
        if self.assistant is None:
            self._chat_append("[错误] 助手尚未初始化")
            return
        paths = self._pick_upload_files()
        if not paths:
            return
        names = [os.path.basename(p) for p in paths]
        shown = "、".join(names[:4]) + ("…" if len(names) > 4 else "")
        self._chat_append(f"📎 已选择 {len(paths)} 个文件：{shown}")
        threading.Thread(target=self._upload_worker, args=(paths,), name="amika-pet-upload", daemon=True).start()

    def _pick_upload_files(self) -> list:  # pragma: no cover - GUI 路径
        """Win32 原生多选文件对话框（getopenfilenamew，纯 ctypes）。"""
        if not sys.platform.startswith("win"):
            return []
        try:
            import ctypes
            from ctypes import wintypes
            comdlg32 = selfwin.d("comdlg32")
            MAX_PATH_CHARS = 65536
            buf = ctypes.create_unicode_buffer(MAX_PATH_CHARS)

            class OPENFILENAMEW(ctypes.Structure):
                _fields_ = [
                    ("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
                    ("lpstrFilter", wintypes.LPCWSTR), ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
                    ("nFilterIndex", wintypes.DWORD), ("lpstrFile", wintypes.LPWSTR), ("nMaxFile", wintypes.DWORD),
                    ("lpstrFileTitle", wintypes.LPWSTR), ("nMaxFileTitle", wintypes.DWORD),
                    ("lpstrInitialDir", wintypes.LPCWSTR), ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
                    ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD), ("lpstrDefExt", wintypes.LPCWSTR),
                    ("lCustData", ctypes.c_void_p), ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR),
                    ("pvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD), ("FlagsEx", wintypes.DWORD),
                ]

            ofn = OPENFILENAMEW()
            ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
            ofn.hwndOwner = self.chat.hwnd if self.chat is not None else None
            ofn.lpstrFilter = (
                "所有支持的格式\0*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif;*.svg;*.pdf;*.docx;*.xlsx;*.pptx;*.txt;*.md;"
                "*.csv;*.json;*.html;*.epub;*.mp3;*.wav;*.m4a;*.flac;*.ogg;*.mp4;*.mkv;*.mov;*.webm;*.zip;*.rar;*.7z\0"
                "图片 (*.png;*.jpg;*.webp;*.gif;*.bmp)\0*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.gif\0"
                "文档 (*.pdf;*.docx;*.xlsx;*.pptx;*.txt;*.md;*.epub)\0*.pdf;*.docx;*.xlsx;*.pptx;*.txt;*.md;*.epub;*.csv;*.json\0"
                "所有文件 (*.*)\0*.*\0\0")
            ofn.nFilterIndex = 1
            ofn.lpstrFile = ctypes.cast(buf, wintypes.LPWSTR)
            ofn.nMaxFile = MAX_PATH_CHARS
            ofn.lpstrTitle = "选择要上传给 Amika 的文件（可按住 Ctrl 多选）"
            ofn.Flags = 0x00080000 | 0x00000008 | 0x00001000 | 0x00000200  # EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST | ALLOWMULTISELECT
            comdlg32.GetOpenFileNameW.argtypes = [ctypes.c_void_p]
            comdlg32.GetOpenFileNameW.restype = wintypes.BOOL
            if not comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
                return []
            raw = buf[:]
            parts = [p for p in raw.split("\x00") if p]
            if not parts:
                return []
            if len(parts) == 1:
                return [parts[0]]
            folder = parts[0]
            return [os.path.join(folder, name) for name in parts[1:]]
        except Exception as exc:
            self._chat_append(f"[错误] 打开文件选择框失败：{type(exc).__name__}: {exc}")
            return []

    def _upload_worker(self, paths: list) -> None:  # 后台线程
        if self.assistant is None:
            return
        for p in paths:
            try:
                res = self.assistant.handle(f"/上传 {p}", "chat")
                reply = str(res.get("text") or "")
                if reply:
                    self._chat_append("🌸 艾米卡：" + reply)
            except Exception as exc:
                self._chat_append(f"[错误] 上传失败 {os.path.basename(str(p))}：{type(exc).__name__}: {exc}")

    def _on_chat_send(self, text: str, mode: str = "chat") -> None:  # 桌宠 UI 线程
        if self.assistant is None:
            self._chat_append("[错误] 助手尚未初始化")
            return
        if self._busy.is_set():
            self._chat_append("（我还在处理上一个请求，稍等一下～）")
            return
        self._busy.set()
        self._chat_busy(True)
        if self.companion is not None:
            self.companion.set_state("thinking")
        threading.Thread(target=self._answer_worker, args=(str(text), str(mode or "chat")),
                         name="amika-pet-assistant", daemon=True).start()

    def _answer_worker(self, text: str, mode: str) -> None:  # 后台线程
        reply = ""
        kind = ""
        try:
            res = self.assistant.handle(text, mode)
            reply = str(res.get("text") or "")
            kind = str(res.get("kind") or "")
            tools = res.get("tools_used") or []
            if tools:
                self._chat_append("🔧 调用工具：" + "、".join(str(t) for t in tools))
        except Exception as exc:
            reply = f"出错了：{type(exc).__name__}: {exc}"
            kind = "error"
        finally:
            self._busy.clear()
            self._chat_busy(False)
        if reply:
            self._chat_append("🌸 艾米卡：" + reply)
            if kind == "chat":
                try:  # 对话数据攒够阈值后，后台自动续训自研模型（数据自进化）
                    self.assistant.maybe_auto_evolve()
                except Exception:
                    pass
            if self.auto_speak is not False and kind in ("chat", "agent", "look", "recall"):
                auto = self.auto_speak if self.auto_speak is not None else getattr(self.assistant, "auto_speak", True)
                if auto:
                    self.assistant.speak(reply)

    # ------------------------------------------------------------------ 语音输入 / 看屏幕（任意线程调用）
    def voice_input(self) -> None:
        if self.assistant is None:
            return
        if self._busy.is_set():
            self._chat_append("（我还在忙，稍等再说话～）")
            return
        self._busy.set()
        self._chat_busy(True)
        self.open_chat_safe()
        threading.Thread(target=self._voice_worker, name="amika-pet-voice", daemon=True).start()

    def open_chat_safe(self) -> None:
        """后台线程安全地确保对话面板存在（用于语音/看屏幕时显示结果）。"""
        comp = self.companion
        if comp is not None and self.chat is None:
            comp.request_chat()

    def _voice_worker(self) -> None:  # 后台线程
        comp = self.companion
        try:
            if comp is not None:
                comp.set_state("listening")
                comp.say("我在听～请说…", duration=2.5)
            # 半双工打断：用户再次按语音时立即停止当前播报（barge-in）
            try:
                self.assistant.stop_speaking()
            except Exception:
                pass
            secs = float((self.config.get("live2d") or {}).get("voice_seconds") or 5.0)
            self._chat_append(f"🎤 正在聆听（约 {secs:.0f} 秒，麦克风已开启增强）…")
            text = self.assistant.record_and_transcribe(secs)
            self._chat_append("🎤 听到：" + text)
            if comp is not None:
                comp.set_state("thinking")
            res = self.assistant.handle(text, "chat")
            reply = str(res.get("text") or "")
            kind = str(res.get("kind") or "")
            tools = res.get("tools_used") or []
            if tools:
                self._chat_append("🔧 调用工具：" + "、".join(str(t) for t in tools))
            if reply:
                self._chat_append("🌸 艾米卡：" + reply)
                if kind in ("chat", "agent", "look", "recall") and getattr(self.assistant, "auto_speak", True):
                    self.assistant.speak(reply)
        except Exception as exc:
            self._chat_append(f"🎤 语音输入失败：{type(exc).__name__}: {exc}")
            if comp is not None:
                comp.set_state("error")
                comp.set_expression("sad")
                comp.do_action("shake")
                time.sleep(0.05)
                comp.set_state("idle")
        finally:
            self._busy.clear()
            self._chat_busy(False)

    def look_screen(self) -> None:
        if self.assistant is None:
            return
        if self._busy.is_set():
            self._chat_append("（我还在忙，等我看完手头的事～）")
            return
        self._busy.set()
        self._chat_busy(True)
        self.open_chat_safe()
        threading.Thread(target=self._look_worker, name="amika-pet-look", daemon=True).start()

    def _look_worker(self) -> None:  # 后台线程
        try:
            self._chat_append("👀 我看一眼屏幕…")
            res = self.assistant.handle("看下屏幕", "chat")
            reply = str(res.get("text") or "")
            if reply:
                self._chat_append("🌸 艾米卡：" + reply)
                if getattr(self.assistant, "auto_speak", True):
                    self.assistant.speak(reply)
        except Exception as exc:
            self._chat_append(f"👀 看屏幕失败：{type(exc).__name__}: {exc}")
        finally:
            self._busy.clear()
            self._chat_busy(False)

    # ------------------------------------------------------------------ 设置 / 显示切换
    def open_settings(self) -> None:
        """打开设置：0.43.0 起优先打开 AmikaNG 龙女 AI 助手的设置页；不可用时回退 Tk 设置中心。"""
        try:
            from . import desktop_ui
            desk = desktop_ui.open_desktop_nonblocking(
                self.config, self.config_path, page="settings")
            if desk is not None:
                return
        except Exception:
            pass
        if not self._settings_lock.acquire(blocking=False):
            return

        def _run():
            try:
                from .settings_ui import run_settings_ui
                run_settings_ui(root_dir=None, config_path=self.config_path)
            except Exception as exc:
                print(f"[警告] 设置中心打开失败：{type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            finally:
                self._settings_lock.release()
                # 设置可能改了 live2d 参数：重新读取配置并同步到桌宠
                try:
                    from .config import load_config
                    cfg = load_config(self.config_path) if self.config_path else load_config()
                    l2 = cfg.get("live2d") or {}
                    if self.companion is not None:
                        self.companion.roam_enabled = bool(l2.get("roam", True))
                        self.companion.state.auto_actions = bool(l2.get("auto_actions", True))
                except Exception:
                    pass
        threading.Thread(target=_run, name="amika-settings", daemon=True).start()

    def toggle_pet(self) -> None:
        comp = self.companion
        if comp is None:
            return
        comp.toggle_visible()
        if self.tray is not None:
            try:
                self.tray.companion_running = bool(comp.state.visible)
                self.tray.refresh()
            except Exception:
                pass


def _pid() -> int:
    try:
        import os
        return os.getpid()
    except Exception:
        return 0


def run_pet_main(config: dict, config_path=None, **kw) -> int:  # pragma: no cover - GUI 入口
    return PetApp(config, config_path, **kw).run()