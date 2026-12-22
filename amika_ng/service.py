"""把 AmikaNG 写入 Windows 后台进程（自研，仅标准库 + ctypes，无 pywin32 / 第三方依赖）。

两种形态：
  1. Windows 系统服务 ``AmikaNG``（需要管理员）：原生 SCM 服务，开机即启动（无需登录），后台常驻
     大脑网关（OpenAI / Ollama 兼容，127.0.0.1:5800），失败自动重启。
     - 服务入口：``python -m amika_ng service run``（由 SCM 调用 StartServiceCtrlDispatcherW 驱动）
     - 管理：``service install / uninstall / start / stop / status``（调用系统自带 sc.exe）
  2. 当前用户登录自启动（无需管理员）：写入注册表 ``HKCU\\...\\Run``，登录后以 pythonw 静默启动
     ``amika_ng run``（托盘 + 大脑网关 + 实时同传常驻后台）。
     - 管理：``service install-autostart / uninstall-autostart``

安装程序安装结束时自动调用 ``service install-autostart``：管理员环境下注册系统服务，否则自动
回退为当前用户登录自启动，保证程序成为 Windows 后台常驻进程。
"""
from __future__ import annotations
from . import selfwin

import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional

SERVICE_NAME = "AmikaNG"
DISPLAY_NAME = "AmikaNG 本地 AI 助手（大脑网关）"
DESCRIPTION = ("AmikaNG 本地优先 AI 助手：后台常驻运行大脑网关（OpenAI / Ollama 兼容，127.0.0.1:5800），"
               "供任意 OpenAI / Ollama 兼容客户端调用；内置自研 NumPy 主核与 Amika-Super 模型。")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE = "AmikaNG"
SERVICE_LAUNCHER = "AmikaNG-Service.py"
BACKGROUND_LAUNCHER = "AmikaNG-Background.pyw"

# ---------------------------------------------------------------- Win32 常量
SERVICE_WIN32_OWN_PROCESS = 0x10
SERVICE_AUTO_START = 0x2
SERVICE_ERROR_NORMAL = 0x1
SERVICE_CONTROL_STOP = 0x1
SERVICE_CONTROL_INTERROGATE = 0x4
SERVICE_CONTROL_SHUTDOWN = 0x5
SERVICE_STOPPED = 0x1
SERVICE_START_PENDING = 0x2
SERVICE_STOP_PENDING = 0x3
SERVICE_RUNNING = 0x4
SERVICE_ACCEPT_STOP = 0x1
SERVICE_ACCEPT_SHUTDOWN = 0x4
STATE_LABELS = {SERVICE_STOPPED: "STOPPED", SERVICE_START_PENDING: "START_PENDING",
                SERVICE_STOP_PENDING: "STOP_PENDING", SERVICE_RUNNING: "RUNNING"}


def app_root() -> Path:
    return Path(__file__).resolve().parents[1]


def is_windows() -> bool:
    return os.name == "nt"


def is_admin() -> bool:
    if not is_windows():
        return False
    try:
        return bool(selfwin.d("shell32").IsUserAnAdmin())
    except Exception:
        return False


def _creation_no_window() -> int:
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0)) if is_windows() else 0


def _run(cmd: list[str], timeout: float = 60.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              encoding="mbcs" if is_windows() else "utf-8", errors="replace",
                              creationflags=_creation_no_window())
        return proc.returncode, ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------- 启动器脚本
def service_launcher_source() -> str:
    return (
        '"""AmikaNG Windows 服务入口脚本（安装程序自动生成，由 SCM 通过 python 调用）。"""\n'
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "os.chdir(str(ROOT))\n"
        "if str(ROOT) not in sys.path:\n"
        "    sys.path.insert(0, str(ROOT))\n"
        "os.environ.setdefault(\"AMIKA_NG_CONFIG\", str(ROOT / \"config.json\"))\n"
        "\n"
        "from amika_ng.service import run_service\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    run_service()\n"
    )


def background_launcher_source() -> str:
    return (
        '"""AmikaNG 当前用户登录后台启动入口（pythonw 静默运行：托盘 + 大脑网关 + 实时同传）。"""\n'
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        "\n"
        "ROOT = Path(__file__).resolve().parent\n"
        "os.chdir(str(ROOT))\n"
        "if str(ROOT) not in sys.path:\n"
        "    sys.path.insert(0, str(ROOT))\n"
        "os.environ.setdefault(\"AMIKA_NG_CONFIG\", str(ROOT / \"config.json\"))\n"
        "\n"
        "from amika_ng.cli import main\n"
        "\n"
        "if __name__ == \"__main__\":\n"
        "    sys.argv = [\"amika_ng\", \"run\"]\n"
        "    raise SystemExit(main([\"run\"]))\n"
    )


def write_launchers(root: str | os.PathLike | None = None) -> dict:
    root = Path(root) if root else app_root()
    svc = root / SERVICE_LAUNCHER
    bg = root / BACKGROUND_LAUNCHER
    svc.write_text(service_launcher_source(), encoding="utf-8")
    bg.write_text(background_launcher_source(), encoding="utf-8")
    return {"service_launcher": str(svc), "background_launcher": str(bg)}


def service_bin_path(python_exe: str | os.PathLike, root: str | os.PathLike | None = None) -> str:
    root = Path(root) if root else app_root()
    return f'"{python_exe}" "{root / SERVICE_LAUNCHER}"'


# ---------------------------------------------------------------- 服务管理（sc.exe）
def service_status(name: str = SERVICE_NAME) -> dict:
    """查询 Windows 服务状态：{installed, state, state_label, start_type, raw}。"""
    if not is_windows():
        return {"installed": False, "state": None, "state_label": "N/A", "start_type": "", "raw": "非 Windows"}
    rc, out = _run(["sc.exe", "query", name])
    if rc != 0 or "FAILED" in out.upper() or "1060" in out:
        return {"installed": False, "state": None, "state_label": "NOT_INSTALLED", "start_type": "", "raw": out}
    state = None
    for line in out.splitlines():
        s = line.strip()
        if s.upper().startswith("STATE"):
            parts = s.replace(":", " ").split()
            for p in parts:
                if p.isdigit():
                    state = int(p)
                    break
    rc_qc, out_qc = _run(["sc.exe", "qc", name])
    start_type = ""
    for line in out_qc.splitlines():
        s = line.strip()
        if s.upper().startswith("START_TYPE"):
            start_type = s.split(":", 1)[-1].strip()
    return {"installed": True, "state": state, "state_label": STATE_LABELS.get(state, "UNKNOWN"),
            "start_type": start_type, "raw": out}


def install_service(python_exe: str | os.PathLike | None = None, root: str | os.PathLike | None = None,
                    *, name: str = SERVICE_NAME, start: bool = True, log=print) -> dict:
    """注册 Windows 系统服务（需要管理员）：开机自动启动，失败自动重启。"""
    if not is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    root = Path(root) if root else app_root()
    python_exe = str(python_exe or sys.executable)
    write_launchers(root)
    bin_path = service_bin_path(python_exe, root)
    st = service_status(name)
    if st["installed"]:
        rc, out = _run(["sc.exe", "config", name, "binPath=", bin_path, "start=", "auto",
                        "DisplayName=", DISPLAY_NAME])
        action = "update"
    else:
        rc, out = _run(["sc.exe", "create", name, "binPath=", bin_path, "start=", "auto",
                        "DisplayName=", DISPLAY_NAME, "type=", "own"])
        action = "create"
    if rc != 0:
        return {"ok": False, "action": action, "error": out, "bin_path": bin_path}
    _run(["sc.exe", "description", name, DESCRIPTION])
    _run(["sc.exe", "failure", name, "reset=", "86400",
          "actions=", "restart/5000/restart/10000/restart/30000"])
    # 失败不阻止重启（非关键服务）
    _run(["sc.exe", "failureflag", name, "0"])
    result = {"ok": True, "action": action, "bin_path": bin_path, "started": False}
    if start:
        rc_s, out_s = _run(["sc.exe", "start", name], timeout=45)
        result["start_output"] = out_s
        deadline = time.time() + 25
        while time.time() < deadline:
            cur = service_status(name)
            if cur.get("state") == SERVICE_RUNNING:
                result["started"] = True
                break
            time.sleep(0.5)
        if not result["started"]:
            result["ok"] = rc_s == 0
    return result


def uninstall_service(name: str = SERVICE_NAME) -> dict:
    if not is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    st = service_status(name)
    if not st["installed"]:
        return {"ok": True, "action": "not_installed"}
    if st.get("state") != SERVICE_STOPPED:
        _run(["sc.exe", "stop", name], timeout=45)
        for _ in range(30):
            if service_status(name).get("state") == SERVICE_STOPPED:
                break
            time.sleep(0.5)
    rc, out = _run(["sc.exe", "delete", name])
    return {"ok": rc == 0, "action": "delete", "output": out}


def start_service(name: str = SERVICE_NAME) -> dict:
    rc, out = _run(["sc.exe", "start", name], timeout=45)
    return {"ok": rc == 0, "output": out, "status": service_status(name)}


def stop_service(name: str = SERVICE_NAME) -> dict:
    rc, out = _run(["sc.exe", "stop", name], timeout=45)
    return {"ok": rc == 0, "output": out, "status": service_status(name)}


# ---------------------------------------------------------------- 当前用户登录自启动（HKCU Run）
def register_user_autostart(python_exe: str | os.PathLike | None = None,
                            root: str | os.PathLike | None = None) -> dict:
    if not is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    root = Path(root) if root else app_root()
    write_launchers(root)
    exe = Path(python_exe or sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.is_file():
        exe = pythonw
    command = f'"{exe}" "{root / BACKGROUND_LAUNCHER}"'
    try:
        key = selfwin.reg_create("HKCU", RUN_KEY)
        ok = selfwin.reg_set(key, AUTOSTART_VALUE, command) if key else False
        selfwin.reg_close(key)
        if not ok:
            return {"ok": False, "error": "注册表自启动写入失败（自研 selfwin 兼容层）"}
        return {"ok": True, "command": command, "launcher": str(root / BACKGROUND_LAUNCHER)}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def unregister_user_autostart() -> dict:
    if not is_windows():
        return {"ok": False, "error": "仅支持 Windows"}
    try:
        key = selfwin.reg_open("HKCU", RUN_KEY, write=True)
        if key is None:
            return {"ok": True, "note": "未注册"}
        ok = selfwin.reg_delete_value(key, AUTOSTART_VALUE)
        selfwin.reg_close(key)
        return {"ok": True} if ok else {"ok": False, "error": "自启动项删除失败（自研 selfwin 兼容层）"}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def user_autostart_registered() -> dict:
    if not is_windows():
        return {"registered": False, "command": ""}
    try:
        key = selfwin.reg_open("HKCU", RUN_KEY)
        if key is None:
            return {"registered": False, "command": ""}
        q = selfwin.reg_query(key, AUTOSTART_VALUE)
        selfwin.reg_close(key)
        if q:
            return {"registered": True, "command": str(q[0])}
        return {"registered": False, "command": ""}
    except Exception:
        return {"registered": False, "command": ""}


def install_autostart(python_exe: str | os.PathLike | None = None,
                      root: str | os.PathLike | None = None, *,
                      prefer_service: bool = True, start: bool = True, log=print) -> dict:
    """把 AmikaNG 写入 Windows 后台：管理员 → 系统服务；否则 → 当前用户登录自启动（HKCU Run）。"""
    root = Path(root) if root else app_root()
    python_exe = str(python_exe or sys.executable)
    write_launchers(root)
    if prefer_service and is_admin():
        res = install_service(python_exe, root, start=start, log=log)
        if res.get("ok"):
            res["mode"] = "service"
            return res
        log(f"  [警告] 注册 Windows 服务失败（{str(res.get('error'))[:160]}），回退到当前用户登录自启动")
    res = register_user_autostart(python_exe, root)
    res["mode"] = "user_autostart" if res.get("ok") else "failed"
    return res


# ---------------------------------------------------------------- 原生 Windows 服务运行时（SCM，ctypes）
if is_windows():
    _advapi32 = selfwin.load_dll("advapi32", use_last_error=True)
    _kernel32 = selfwin.load_dll("kernel32", use_last_error=True)

    class SERVICE_STATUS(ctypes.Structure):
        _fields_ = [("dwServiceType", wt.DWORD), ("dwCurrentState", wt.DWORD),
                    ("dwControlsAccepted", wt.DWORD), ("dwWin32ExitCode", wt.DWORD),
                    ("dwServiceSpecificExitCode", wt.DWORD), ("dwCheckPoint", wt.DWORD),
                    ("dwWaitHint", wt.DWORD)]

    class SERVICE_TABLE_ENTRYW(ctypes.Structure):
        _fields_ = [("lpServiceName", wt.LPWSTR), ("lpServiceProc", ctypes.c_void_p)]

    HANDLER_EX = ctypes.WINFUNCTYPE(ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p)
    SERVICE_MAIN_PROC = ctypes.WINFUNCTYPE(None, wt.DWORD, ctypes.POINTER(wt.LPWSTR))

    _advapi32.RegisterServiceCtrlHandlerExW.argtypes = [wt.LPCWSTR, HANDLER_EX, ctypes.c_void_p]
    _advapi32.RegisterServiceCtrlHandlerExW.restype = wt.HANDLE
    _advapi32.SetServiceStatus.argtypes = [wt.HANDLE, ctypes.POINTER(SERVICE_STATUS)]
    _advapi32.SetServiceStatus.restype = wt.BOOL
    _advapi32.StartServiceCtrlDispatcherW.argtypes = [ctypes.POINTER(SERVICE_TABLE_ENTRYW)]
    _advapi32.StartServiceCtrlDispatcherW.restype = wt.BOOL
    _kernel32.GetCurrentThreadId.restype = wt.DWORD


class GatewayServiceWorker:
    """Windows 服务里常驻的大脑网关（复用 serve 同一套 ProviderRouter + HTTP 网关）。"""

    def __init__(self, root: str | os.PathLike | None = None):
        self.root = Path(root) if root else app_root()
        self._server = None
        self._router = None
        self._thread: Optional[threading.Thread] = None
        self.error: Optional[str] = None

    def _log(self) -> logging.Logger:
        log_dir = self.root / "data"
        log_dir.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger("amika_ng.service")
        logger.setLevel(logging.INFO)
        if not logger.handlers:
            fh = logging.FileHandler(log_dir / "service.log", encoding="utf-8")
            fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
            logger.addHandler(fh)
        return logger

    def start(self) -> None:
        log = self._log()
        os.chdir(str(self.root))
        os.environ.setdefault("AMIKA_NG_CONFIG", str(self.root / "config.json"))
        if str(self.root) not in sys.path:
            sys.path.insert(0, str(self.root))
        from .config import load_config
        from .gateway import create_server
        from .hardware import detect_hardware
        from .router import ProviderRouter
        config = load_config(os.environ["AMIKA_NG_CONFIG"])
        hw = detect_hardware()
        self._router = ProviderRouter.from_config(config, hardware=hw)
        host = str(config.get("server", {}).get("host") or "127.0.0.1")
        port = int(config.get("server", {}).get("port") or 5800)
        self._server = create_server(self._router, host, port, config)
        self._thread = threading.Thread(target=self._server.serve_forever, name="amika-gateway-service",
                                        daemon=True)
        self._thread.start()
        log.info("AmikaNG 系统服务已启动：网关 http://%s:%s（根目录 %s）", host, port, self.root)

    def stop(self) -> None:
        log = self._log()
        try:
            if self._server is not None:
                self._server.shutdown()
                self._server.server_close()
        except Exception as exc:
            log.warning("关闭网关异常: %s", exc)
        try:
            if self._router is not None:
                self._router.close()
        except Exception as exc:
            log.warning("关闭路由异常: %s", exc)
        log.info("AmikaNG 系统服务已停止")
        # 关闭并释放日志文件句柄（便于升级 / 卸载时清理目录）
        logger = logging.getLogger("amika_ng.service")
        for h in list(logger.handlers):
            try:
                h.flush()
                h.close()
            except Exception:
                pass
            logger.removeHandler(h)


def run_service(name: str = SERVICE_NAME, root: str | os.PathLike | None = None) -> int:
    """Windows 服务入口：由 SCM 调用 StartServiceCtrlDispatcherW 驱动；必须由服务控制管理器启动。"""
    if not is_windows():
        raise RuntimeError("Windows 服务仅支持 Windows")
    status = SERVICE_STATUS()
    status.dwServiceType = SERVICE_WIN32_OWN_PROCESS
    status.dwCurrentState = SERVICE_STOPPED
    state = {"handle": None, "stop": threading.Event(), "worker": None, "thread": None}
    worker = GatewayServiceWorker(root)
    logger = worker._log()

    def report(code: int, accepted: int = 0, hint: int = 0) -> None:
        status.dwCurrentState = code
        status.dwControlsAccepted = accepted
        status.dwWin32ExitCode = 0
        status.dwCheckPoint = 0
        status.dwWaitHint = hint
        if state["handle"]:
            _advapi32.SetServiceStatus(state["handle"], ctypes.byref(status))

    def handler(control: int, _event_type: int, _event_data, _context) -> int:
        if control == SERVICE_CONTROL_STOP or control == SERVICE_CONTROL_SHUTDOWN:
            report(SERVICE_STOP_PENDING, 0, 5000)
            state["stop"].set()
            return 0
        if control == SERVICE_CONTROL_INTERROGATE:
            return 0
        return 0

    handler_cb = HANDLER_EX(handler)

    def service_main(_argc, _argv) -> None:
        state["handle"] = _advapi32.RegisterServiceCtrlHandlerExW(name, handler_cb, None)
        if not state["handle"]:
            return
        report(SERVICE_START_PENDING, 0, 5000)

        def work() -> None:
            try:
                worker.start()
            except Exception as exc:
                worker.error = f"{type(exc).__name__}: {exc}"
                logger.exception("AmikaNG 系统服务启动失败: %s", exc)
                state["stop"].set()
                return
            state["stop"].wait()
            worker.stop()

        state["thread"] = threading.Thread(target=work, name="amika-service-work", daemon=True)
        state["thread"].start()
        # 等待 worker 完成初始化（网关开始监听）或失败
        deadline = time.time() + 20
        while time.time() < deadline and not state["stop"].is_set():
            if getattr(worker, "_server", None) is not None:
                break
            time.sleep(0.1)
        if state["stop"].is_set():
            report(SERVICE_STOPPED)
            return
        report(SERVICE_RUNNING, SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN, 0)
        state["thread"].join()
        report(SERVICE_STOPPED)

    main_cb = SERVICE_MAIN_PROC(service_main)
    table = (SERVICE_TABLE_ENTRYW * 2)()
    table[0].lpServiceName = name
    table[0].lpServiceProc = ctypes.cast(main_cb, ctypes.c_void_p).value
    table[1].lpServiceName = None
    table[1].lpServiceProc = None
    ok = _advapi32.StartServiceCtrlDispatcherW(table)
    if not ok:
        err = ctypes.get_last_error()
        logger.error("StartServiceCtrlDispatcherW 失败: %s", err)
        raise RuntimeError(f"无法作为 Windows 服务启动（错误 {err}）；请在服务管理器中启动 {name}，"
                           "或直接运行 python -m amika_ng serve")
    return 0


def format_status(status: dict, autostart: Optional[dict] = None) -> str:
    lines = ["【Windows 后台进程 / 系统服务】"]
    if status.get("installed"):
        lines.append(f"  ✓ Windows 服务 {SERVICE_NAME}: {status.get('state_label')}（启动类型：{status.get('start_type') or '?'}）")
    else:
        lines.append(f"  ○ Windows 服务 {SERVICE_NAME}: 未注册（管理员可运行 service install 注册为开机系统服务）")
    reg = autostart if autostart is not None else user_autostart_registered()
    if reg.get("registered"):
        lines.append(f"  ✓ 当前用户登录自启动: {reg.get('command')}")
    else:
        lines.append("  ○ 当前用户登录自启动: 未注册")
    return "\n".join(lines)