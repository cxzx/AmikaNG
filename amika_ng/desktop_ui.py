"""AmikaNG 龙女 AI 助手 · 自研桌面界面（0.43.0）。

设计目标（参考主流桌面 AI 助手的公开交互范式，独立实现，不复制任何第三方代码/素材；产品始终是 AmikaNG 龙女 AI 助手）：
  * 左侧导航栏：新建对话 / 对话 / 智能家居 / 设置 / 最近会话
  * 中间聊天主区：欢迎页、建议卡片、消息流、文件上传、语音输入、对话/任务模式
  * 设置页：并入同一界面（AI 接口 / 龙女侧载 / 语音与同传 / 自研超模 / 关于）
  * 东方青龙（龙女）AI 形象默认隐藏，需要时从右侧滑出（懒加载 canvas 与立绘，关闭即停渲染）

`DesktopShell` 用本机 Edge/Chrome 的 `--app=` 无边框应用窗口加载 AmikaNG 自研 Web UI（纯标准库 HTTP 服务），
不引入 Electron / WebView2 SDK 等第三方依赖；没有可用浏览器时回退系统默认浏览器。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Optional


def shell_path() -> Path:
    return Path(__file__).resolve().parent / "assets" / "desktop" / "index.html"


def render_html(version: str) -> str:
    """读取自研 Copilot 壳模板并注入版本号。"""
    raw = shell_path().read_text(encoding="utf-8")
    return raw.replace("__VERSION__", str(version))


def _browser_candidates() -> list[str]:
    cands: list[str] = []
    if sys.platform.startswith("win"):
        roots = [
            os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
            os.environ.get("LOCALAPPDATA"),
        ]
        rels = [
            r"Microsoft\Edge\Application\msedge.exe",
            r"Google\Chrome\Application\chrome.exe",
            r"Chromium\Application\chrome.exe",
        ]
        for root in roots:
            if not root:
                continue
            for rel in rels:
                cands.append(os.path.join(root, rel))
        for name in ("msedge.exe", "chrome.exe", "chromium.exe"):
            hit = shutil.which(name)
            if hit:
                cands.append(hit)
    elif sys.platform == "darwin":
        cands += [
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        for name in ("microsoft-edge", "microsoft-edge-stable", "google-chrome", "google-chrome-stable",
                     "chromium", "chromium-browser"):
            hit = shutil.which(name)
            if hit:
                cands.append(hit)
    return cands


def find_app_browser() -> Optional[str]:
    for path in _browser_candidates():
        if path and os.path.isfile(path):
            return path
    return None


def build_window_command(url: str, *, width: int = 1320, height: int = 860,
                         profile_dir: Optional[str] = None, browser: Optional[str] = None) -> Optional[list[str]]:
    """构造 `--app=` 独立应用窗口命令（不执行）；无可用浏览器时返回 None。"""
    exe = browser or find_app_browser()
    if not exe:
        return None
    profile = profile_dir or str(Path.cwd() / "data" / "desktop_ui_profile")
    return [
        exe,
        f"--app={url}",
        f"--window-size={int(width)},{int(height)}",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=msEdgeSidebarV2,msEdgeHubApps",
        "--disable-background-mode",
    ]


def launch_window(url: str, *, width: int = 1320, height: int = 860,
                  profile_dir: Optional[str] = None, dry_run: bool = False):
    """启动无边框应用窗口；返回 Popen（回退默认浏览器时返回 None）。"""
    cmd = build_window_command(url, width=width, height=height, profile_dir=profile_dir)
    if dry_run:
        return cmd  # type: ignore[return-value]
    if cmd:
        try:
            flags = 0
            if sys.platform.startswith("win"):
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    stdin=subprocess.DEVNULL, creationflags=flags)
        except Exception:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return None


class DesktopShell:
    """AmikaNG 龙女 AI 助手桌面界面：本地 HTTP 服务 + 应用窗口。"""

    def __init__(self, config: Optional[dict] = None, config_path: Optional[str] = None, *,
                 host: str = "127.0.0.1", port: int = 0, token: str = "", page: str = "chat",
                 width: int = 1320, height: int = 860, no_window: bool = False,
                 browser: Optional[str] = None, profile_dir: Optional[str] = None):
        from . import webui

        self.host = host or "127.0.0.1"
        self.token = str(token or uuid.uuid4().hex[:12])
        self.page = page if page in ("chat", "home", "settings") else "chat"
        self.width, self.height = int(width), int(height)
        self.no_window = bool(no_window)
        self.browser = browser
        self.profile_dir = profile_dir
        self.server = webui.create_server(config, self.host, int(port), token=self.token,
                                          config_path=config_path)
        self.port = int(self.server.server_address[1])
        self.url = self._build_url()
        self.proc = None
        self._thread: Optional[threading.Thread] = None
        self._stopped = threading.Event()

    def _build_url(self) -> str:
        host = "127.0.0.1" if self.host in ("0.0.0.0", "::", "") else self.host
        q = f"token={self.token}&view={self.page}&shell=desktop"
        return f"http://{host}:{self.port}/?{q}"

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self.server.serve_forever,
                                            kwargs={"poll_interval": 0.2},
                                            name="amika-desktop-web", daemon=True)
            self._thread.start()

    def open_window(self):
        if self.no_window:
            return None
        cmd = build_window_command(self.url, width=self.width, height=self.height,
                                   profile_dir=self.profile_dir, browser=self.browser)
        if cmd:
            try:
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if sys.platform.startswith("win") else 0
                self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                             stdin=subprocess.DEVNULL, creationflags=flags)
                return self.proc
            except Exception:
                self.proc = None
        try:
            webbrowser.open(self.url)
        except Exception:
            pass
        return None

    def shutdown(self) -> None:
        if self._stopped.is_set():
            return
        self._stopped.set()
        try:
            self.server.shutdown()
        except Exception:
            pass
        try:
            self.server.server_close()
        except Exception:
            pass
        if self._thread is not None:
            self._thread.join(timeout=2)

    def run(self) -> int:
        self.start()
        print(f"AmikaNG 龙女 AI 助手已启动：{self.url}", flush=True)
        print("  龙女形象主入口 / 聊天与设置按需侧载展开 / 可随时收起；按 Ctrl+C 退出", flush=True)
        proc = self.open_window()
        try:
            if proc is not None:
                while proc.poll() is None:
                    time.sleep(0.3)
            else:
                while True:
                    time.sleep(0.5)
        except KeyboardInterrupt:
            try:
                if proc is not None and proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
        finally:
            self.shutdown()
        return 0


def run_desktop_shell(config: Optional[dict] = None, config_path: Optional[str] = None, *,
                page: str = "chat", host: str = "127.0.0.1", port: int = 0, token: str = "",
                width: int = 1320, height: int = 860, no_window: bool = False,
                browser: Optional[str] = None, profile_dir: Optional[str] = None) -> int:
    """启动 AmikaNG 龙女 AI 助手桌面界面并阻塞直到窗口关闭 / Ctrl+C。"""
    desk = DesktopShell(config, config_path, host=host, port=port, token=token, page=page,
                          width=width, height=height, no_window=no_window, browser=browser,
                          profile_dir=profile_dir)
    return desk.run()


def open_desktop_nonblocking(config: Optional[dict] = None, config_path: Optional[str] = None, *,
                             page: str = "chat", host: str = "127.0.0.1", port: int = 0,
                             token: str = "", width: int = 1320, height: int = 860,
                             no_window: bool = False, browser: Optional[str] = None,
                             profile_dir: Optional[str] = None) -> Optional[DesktopShell]:
    """非阻塞启动 AmikaNG 龙女 AI 助手（设置入口 / 从托盘唤起）；失败返回 None。"""
    try:
        desk = DesktopShell(config, config_path, host=host, port=port, token=token, page=page,
                              width=width, height=height, no_window=no_window, browser=browser,
                              profile_dir=profile_dir)
        desk.start()
        desk.open_window()
        return desk
    except Exception:
        return None