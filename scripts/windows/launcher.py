"""AmikaNG Windows 启动器（T248）。

被安装包 / 开始菜单快捷方式调用：
    pythonw launcher.py            # 默认进入桌面界面
    pythonw launcher.py --page settings
    pythonw launcher.py --classic  # 保留经典 3D 桌宠

设计约束（与仓库真实入口对齐，不假定不存在的产物）：
  - 入口依据 pyproject.toml: [project.scripts] amika-ng = "amika_ng.cli:main"
  - 零第三方依赖，只用标准库（subprocess / pathlib / sys / os）
  - 优先走 `python -m amika_ng`，取不到再退回可执行文件 `amika-ng.exe`
  - 失败时把错误写入 %LOCALAPPDATA%\\AmikaNG\\launcher.log 并弹 MessageBox，
    不静默退出（安装验收时要能看到真实原因）
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

APP_NAME = "AmikaNG"
LOG_DIR_ENV = "LOCALAPPDATA"


def _log_dir() -> Path:
    base = os.environ.get(LOG_DIR_ENV) or str(Path.home())
    d = Path(base) / APP_NAME
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        d = Path.home()
    return d


def _write_log(text: str) -> None:
    try:
        with open(_log_dir() / "launcher.log", "a", encoding="utf-8") as f:
            f.write(text.rstrip() + "\n")
    except OSError:
        pass


def _msgbox(text: str) -> None:
    """无第三方依赖的 Windows 弹窗；非 Windows 直接打印到 stderr。"""
    if os.name != "nt":
        print(text, file=sys.stderr)
        return
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, APP_NAME, 0x10)  # MB_ICONERROR
    except Exception:
        print(text, file=sys.stderr)


def _find_module_root() -> Path | None:
    """返回包含 amika_ng/ 包的目录（本文件位于 scripts/windows/，向上三级即仓库根）。"""
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "amika_ng" / "__main__.py").is_file():
            return parent
    return None


def _find_exe() -> Path | None:
    """安装态：同目录或上级目录下的 AmikaNG.exe / amika-ng.exe。"""
    here = Path(__file__).resolve().parent
    for name in ("AmikaNG.exe", "amika-ng.exe"):
        for cand in (here / name, here.parent / name, here.parent.parent / name):
            if cand.is_file():
                return cand
    return None


def build_command(argv: list[str]) -> tuple[list[str], Path] | None:
    """拼出实际启动命令与工作目录；找不到任何入口返回 None。"""
    root = _find_module_root()
    if root is not None:
        cmd = [sys.executable, "-m", "amika_ng", *argv]
        return cmd, root
    exe = _find_exe()
    if exe is not None:
        return [str(exe), *argv], exe.parent
    return None


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    resolved = build_command(args)
    if resolved is None:
        msg = (
            "AmikaNG 启动失败：未找到 amika_ng 包或 AmikaNG.exe。\n"
            "请重新运行安装程序，或确认安装目录未被手动删除。"
        )
        _write_log(msg)
        _msgbox(msg)
        return 2
    cmd, cwd = resolved
    _write_log(f"launch: {cmd} (cwd={cwd})")
    try:
        # 用 Popen 而非 run：启动器要立刻退出，不阻塞快捷方式
        subprocess.Popen(cmd, cwd=str(cwd), close_fds=True)
    except OSError as exc:
        msg = f"AmikaNG 启动失败：{exc}"
        _write_log(msg)
        _msgbox(msg)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
