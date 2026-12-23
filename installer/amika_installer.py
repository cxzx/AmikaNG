#!/usr/bin/env python3
"""AmikaNG 64 位 EXE 安装程序（引导器，0.9.0 · 多语言 zh-CN / en-US / ru-RU）。

纯标准库实现，由 64 位 Python 打包为单文件 ``AmikaNG-Setup-<版本>.exe``（仅支持 64 位 Windows）。
内嵌载荷：
  * payload/AmikaNG.zip              —— 程序源代码（不含运行时不覆盖的用户数据）
  * payload/runtime.zip              —— 随程序融合的内置运行时：
                                        统一清单内全部 Python 依赖包（runtime/pydeps，程序启动由 runtime_deps 统一加载）、
                                        自研原生算子（runtime/native）与 Rust/Go 服务（native/bin）、
                                        whisper.cpp 可执行文件与 Silero VAD 模型（runtime/asr）
  * payload/python-3.11.9-amd64.exe  —— 系统没有可用 64 位 Python 时静默安装的官方 64 位安装器（可选）

安装流程：
  1. 校验运行环境为 64 位；查找可用的 64 位 Python（>=3.10，带 pip，优先带 tkinter 的 3.10~3.12）；
     找不到时静默安装随包附带的 64 位 Python 3.11.9 到 <安装目录>\\python；
  2. 解压 AmikaNG 源码到安装目录（不覆盖 runtime/ models/ data/ output/ config.json）；
  2.5 解压随包的内置运行时 runtime.zip 到 <安装目录>\\runtime（Windows ML / 音频后端 /
      Whisper 引擎 / Silero VAD 全部随安装融合，目标机器无需 pip 安装这些组件）；
  3. 生成 AmikaNG.cmd 启动包装器；
  4. 运行 ``python -m amika_ng setup`` 复核环境并补齐仍需联网的模型（Whisper 识别模型）；
  5. 创建桌面 / 开始菜单快捷方式，并把程序写入 Windows 后台进程：管理员环境注册为开机自启的
     Windows 系统服务 AmikaNG（原生 SCM 服务，后台常驻网关）；普通权限回退为当前用户登录自启动
     （HKCU\\...\\Run，pythonw 静默运行托盘 + 网关 + 实时同传）；另生成 AmikaNG-InstallService.cmd
     供非管理员用户一键提权升级为系统服务（--no-service 可跳过）；
  6. 可选 --launch 立即启动。

多语言：默认跟随系统界面语言（中文 / English / Русский），交互式安装时会先让用户选择语言；
也可用 ``--lang zh-CN|en-US|ru-RU`` 指定；静默安装不询问。选择结果在调优后写入 config.json 的 ui.locale。

示例：
  AmikaNG-Setup-0.9.0.exe
  AmikaNG-Setup-0.9.0.exe --lang en-US --dir D:\\AmikaNG --all --launch
  AmikaNG-Setup-0.9.0.exe --silent --skip-bootstrap --no-shortcuts --dir C:\\Temp\\AmikaTest
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import string
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = "AmikaNG"
APP_VERSION = "0.41.15"
PAYLOAD_ZIP = "AmikaNG.zip"
RUNTIME_ZIP = "runtime.zip"
PYTHON_INSTALLER_NAME = "python-3.11.9-amd64.exe"
PYTHON_DOWNLOAD_URL = "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"
PYTHON_MIN = (3, 10)
PREFERRED_MINORS = {(3, 10), (3, 11), (3, 12)}
# 这些目录 / 文件属于用户数据或已安装的运行时：重装 / 升级时保留
PRESERVE_DIRS = {"runtime", "models", "data", "output"}
PRESERVE_FILES = {"config.json", "config.local.json"}
GENERATED_FILES = {"AmikaNG.cmd", "AmikaNG-SetupEnv.cmd", "AmikaNG-Native.cmd"}

SUPPORTED_LANGUAGES = ("zh-CN", "en-US", "ru-RU")
LANGUAGE_NAMES = {"zh-CN": "简体中文", "en-US": "English", "ru-RU": "Русский"}
_LANG_ALIASES = {
    "zh": "zh-CN", "zh-cn": "zh-CN", "zh_cn": "zh-CN", "chinese": "zh-CN", "cn": "zh-CN",
    "en": "en-US", "en-us": "en-US", "en_us": "en-US", "english": "en-US",
    "ru": "ru-RU", "ru-ru": "ru-RU", "ru_ru": "ru-RU", "russian": "ru-RU", "русский": "ru-RU",
}
_WIN_PRIMARY_LANG = {0x04: "zh-CN", 0x09: "en-US", 0x19: "ru-RU"}

# ---------------------------------------------------------------------------- 多语言文案
STRINGS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "title": "{app} {version} 安装程序（64 位 Windows）",
        "install_dir": "安装目录：{path}",
        "disk_relocate": "  · 磁盘探测：当前盘剩余 {free_mb} MB（低于安装所需 {need_mb} MB），自动改安装到空间充足的盘：{path}",
        "step1": "[1/6] 检查 64 位 Python 运行环境…",
        "platform": "  · 目标平台：64 位 Windows（x64）",
        "err_spec_py": "  [错误] 指定的 Python 不可用（需 ≥3.10 且含 pip）：{path}",
        "ok_spec_py": "  使用指定 64 位 Python {ver}：{exe}",
        "ok_found_py": "  ✓ 找到 64 位 Python {ver}：{exe}",
        "err_no_py": "  [错误] 未找到 64 位 Python ≥3.10，且已禁用自动安装（--no-python-install）",
        "bundled_try": "  未找到可用的 64 位 Python，使用随包 64 位安装器（python-3.11.9-amd64.exe）自动安装…",
        "ok_bundled_py": "  ✓ 已安装 64 位 Python {ver}：{exe}",
        "err_bundled_py": "  [错误] 自动安装 64 位 Python 失败，请手动安装 64 位 Python 3.11 后重试。",
        "hint_no_tk": "  [提示] 该 Python 缺少 tkinter：字幕窗不可用，同传会退回终端字幕（建议安装时勾选 tcl/tk）。",
        "bundled_not_found": "  随包未找到 {name}，尝试联网下载…",
        "err_dl_py": "  [错误] 下载 Python 安装器失败：{detail}",
        "bundled_installing": "  正在静默安装 Python 3.11.9 → {target}",
        "err_run_py": "  [错误] 运行 Python 安装器失败：{detail}",
        "err_py_missing": "  [错误] Python 安装后仍未检测到可用的 python.exe",
        "step2": "[2/6] 释放 AmikaNG 程序文件与内置运行时…",
        "ok_payload": "  ✓ 已写入 {count} 个程序文件（保留已有的 runtime/ models/ data/ output/ 与 config.json）",
        "ok_runtime": "  ✓ 已融合内置运行时 {count} 个文件（全部 Python 依赖包 runtime/pydeps + 原生算子 + Whisper / Silero VAD，程序内统一加载，无需安装到系统）",
        "hint_no_runtime": "  [提示] 安装包未内置 runtime.zip，首次运行 setup 时将自动联网补齐运行时",
        "err_extract": "  [错误] 释放程序文件失败：{detail}",
        "step3": "[3/6] 自动检测电脑配置并调优（CPU / 内存 / 显卡 / NPU → 生成最适合本机的设置）…",
        "ok_tune": "  ✓ 已根据本机配置写入调优参数（config.json：上下文、线程、批大小、Windows ML 设备等）",
        "hint_tune": "  [提示] 硬件自动调优未完成，稍后可在设置中心或 `python -m amika_ng tune` 重新执行。",
        "warn_tune": "  [警告] 自动检测硬件调优失败（不影响安装）：{detail}",
        "step4": "[4/6] 生成启动入口…",
        "step5": "[5/6] 检测并复核运行环境（内置运行时已就绪；仍需联网补齐 语音识别模型）…",
        "skipped_bootstrap": "  （已跳过：--skip-bootstrap，可稍后运行 AmikaNG-SetupEnv.cmd 或 python -m amika_ng setup）",
        "env_ok": "  ✓ 环境完整，可直接运行。",
        "env_warn": "  [警告] 环境尚未完全就绪（可能是网络问题）。稍后可运行 AmikaNG-SetupEnv.cmd 重试。",
        "err_bootstrap": "  [错误] 运行环境自举失败：{detail}",
        "step6": "[6/6] 创建快捷方式并把 AmikaNG 写入 Windows 后台进程（系统服务 / 登录自启动）…",
        "skipped_shortcuts": "  （已跳过快捷方式：--no-shortcuts）",
        "hint_no_shortcuts": "  [提示] 未能创建快捷方式，可直接双击安装目录下的 AmikaNG.cmd 启动。",
        "warn_shortcut": "  [警告] 创建快捷方式失败：{path}",
        "skipped_service": "  （已跳过写入 Windows 后台进程：--no-service）",
        "service_ok": "  ✓ 已写入 Windows 后台进程（管理员：系统服务 AmikaNG 开机自启；普通权限：当前用户登录自启动）",
        "service_upgrade_hint": "    如需升级为系统服务，可双击安装目录下的 AmikaNG-InstallService.cmd（会请求管理员权限）",
        "hint_service": "  [提示] 写入 Windows 后台进程未完成，可稍后运行 AmikaNG-InstallService.cmd 或 `python -m amika_ng service install-autostart`",
        "warn_service": "  [警告] 写入 Windows 后台进程失败（不影响安装）：{detail}",
        "done_all": " {app} {version} 安装完成！",
        "done_partial": " {app} {version} 程序已安装，但环境尚未完整（见上方报告）。",
        "summary_dir": "  安装目录：{path}",
        "summary_launch": "  启动方式：双击 {cmd} 或桌面 {app} 快捷方式",
        "summary_check": "  一体化启动会自动再检查一次环境并补齐缺失组件。",
        "launched": "已启动 AmikaNG。",
        "err_launch": "[警告] 启动失败：{detail}",
        "not_ready_no_launch": "环境未就绪，未自动启动。请修复网络后运行 AmikaNG-SetupEnv.cmd。",
        "err_64bit": "[错误] 本安装程序仅支持 64 位 Windows（x64），当前不是 64 位环境。",
        "canceled": "\n安装已取消。",
        "err_unexpected": "\n[错误] 安装过程出现异常：{detail}",
        "press_enter": "\n按回车键退出…",
        "lang_prompt_title": "请选择安装 / 界面语言（直接回车使用默认）：",
        "lang_prompt_default": "默认：{name}",
        "lang_invalid": "无效的语言选项：{value}（可用：zh-CN / en-US / ru-RU）",
        "lang_help": "安装与界面语言：zh-CN / en-US / ru-RU（默认跟随系统：{default}）",
        "help_desc": "{app} {version} 安装程序：释放程序、自动检测并安装全部运行环境（Python / 依赖 / whisper.cpp / 模型）。",
        "help_dir": "安装目录（默认 {default}）",
        "help_python": "指定使用的 python.exe（默认自动查找，找不到时静默安装随包 Python 3.11.9）",
        "help_all": "同时下载可选组件（高精度 Whisper 模型）",
        "help_silent": "静默安装：不等待按键、不询问语言，适合脚本 / 批量部署",
        "help_no_shortcuts": "不创建任何快捷方式",
        "help_no_desktop": "不创建桌面快捷方式（仍创建开始菜单项）",
        "help_skip_bootstrap": "跳过环境检测与自动安装（仅释放程序文件）",
        "help_no_service": "不把程序写入 Windows 后台进程（不注册系统服务 / 登录自启动）",
        "help_no_python_install": "禁止自动安装 Python（找不到时直接报错退出）",
        "help_launch": "安装完成后立即启动 AmikaNG",
 "help_dry_run": "只显示安装计划，不写入任何文件",
 "help_uninstall": "卸载已安装的 AmikaNG（移除启动器/快捷方式/自启动）",
 "dry_run_title": "安装计划（--dry-run，不修改系统）:",
 "dry_run_steps": "1) 准备 Python 3.11+  2) 解压 AmikaNG 源码与运行时  3) 硬件检测与调优  4) 生成启动器/快捷方式  5) 环境自举与后台服务注册",
 "dry_run_dir": "目标目录: {path} | 安装语言: {lang}",
 "uninstall_title": "卸载 AmikaNG: {path}",
 "uninstall_removed": "已移除 {count} 项启动器/快捷方式/自启动",
 "uninstall_keep": "安装目录已保留；如需彻底删除请手动移除该目录。",
        "shortcut_repair_name": "AmikaNG 环境修复与升级.lnk",
        "shortcut_desc": "AmikaNG 一体化本地 AI 助手（大脑网关 + 托盘 + 离线同传）",
        "hint_locale_saved": "  ✓ 已把界面语言写入配置：{lang}",
        "lang_menu_1": "1) 简体中文",
        "lang_menu_2": "2) English",
        "lang_menu_3": "3) Русский",
        "usage_prefix": "用法：",
        "options_prefix": "选项：",
        "help_option": "显示此帮助信息并退出",
        "version_option": "显示程序版本号并退出",
    },
    "en-US": {
        "title": "{app} {version} Setup (64-bit Windows)",
        "install_dir": "Install folder: {path}",
        "disk_relocate": "  · Disk probe: only {free_mb} MB free on the current drive (< {need_mb} MB needed); switching install folder to a drive with enough space: {path}",
        "step1": "[1/6] Checking 64-bit Python runtime…",
        "platform": "  · Target platform: 64-bit Windows (x64)",
        "err_spec_py": "  [Error] The specified Python is not usable (requires >=3.10 with pip): {path}",
        "ok_spec_py": "  Using the specified 64-bit Python {ver}: {exe}",
        "ok_found_py": "  ✓ Found 64-bit Python {ver}: {exe}",
        "err_no_py": "  [Error] No 64-bit Python >=3.10 found, and automatic installation is disabled (--no-python-install)",
        "bundled_try": "  No usable 64-bit Python found. Installing the bundled 64-bit Python 3.11.9 automatically…",
        "ok_bundled_py": "  ✓ Installed 64-bit Python {ver}: {exe}",
        "err_bundled_py": "  [Error] Failed to install 64-bit Python automatically. Install 64-bit Python 3.11 manually and retry.",
        "hint_no_tk": "  [Hint] This Python has no tkinter: subtitle window unavailable; live interpreting will fall back to terminal subtitles (enable tcl/tk when installing Python).",
        "bundled_not_found": "  Bundled {name} not found, trying to download it…",
        "err_dl_py": "  [Error] Failed to download the Python installer: {detail}",
        "bundled_installing": "  Silently installing Python 3.11.9 → {target}",
        "err_run_py": "  [Error] Failed to run the Python installer: {detail}",
        "err_py_missing": "  [Error] python.exe is still not available after installing Python",
        "step2": "[2/6] Extracting AmikaNG files and built-in runtime…",
        "ok_payload": "  ✓ Wrote {count} program files (kept existing runtime/ models/ data/ output/ and config.json)",
        "ok_runtime": "  ✓ Merged built-in runtime ({count} files: all Python packages in runtime/pydeps + native ops + Whisper / Silero VAD; loaded in-app, nothing installed system-wide)",
        "hint_no_runtime": "  [Hint] runtime.zip is not bundled; the first `setup` run will download the runtime online",
        "err_extract": "  [Error] Failed to extract program files: {detail}",
        "step3": "[3/6] Detecting hardware and tuning settings (CPU / RAM / GPU / NPU → best settings for this PC)…",
        "ok_tune": "  ✓ Tuned parameters written to config.json (context, threads, batch size, Windows ML device, etc.)",
        "hint_tune": "  [Hint] Hardware tuning did not finish; rerun it later from Settings or `python -m amika_ng tune`.",
        "warn_tune": "  [Warning] Hardware auto-tuning failed (installation continues): {detail}",
        "step4": "[4/6] Creating launchers…",
        "step5": "[5/6] Checking the runtime environment (built-in runtime ready; speech models still need network download)…",
        "skipped_bootstrap": "  (Skipped: --skip-bootstrap. You can run AmikaNG-SetupEnv.cmd or `python -m amika_ng setup` later.)",
        "env_ok": "  ✓ Environment is complete. Ready to run.",
        "env_warn": "  [Warning] Environment is not fully ready (possibly a network issue). Retry later with AmikaNG-SetupEnv.cmd.",
        "err_bootstrap": "  [Error] Environment bootstrap failed: {detail}",
        "step6": "[6/6] Creating shortcuts and registering AmikaNG as a Windows background process (service / sign-in autostart)…",
        "skipped_shortcuts": "  (Skipped shortcuts: --no-shortcuts)",
        "hint_no_shortcuts": "  [Hint] No shortcuts were created. Double-click AmikaNG.cmd in the install folder to start.",
        "warn_shortcut": "  [Warning] Failed to create shortcut: {path}",
        "skipped_service": "  (Skipped Windows background process registration: --no-service)",
        "service_ok": "  ✓ Registered as a Windows background process (admin: auto-start service AmikaNG; standard user: sign-in autostart)",
        "service_upgrade_hint": "    To upgrade to a system service, double-click AmikaNG-InstallService.cmd in the install folder (requests admin rights)",
        "hint_service": "  [Hint] Background process registration did not finish. Run AmikaNG-InstallService.cmd or `python -m amika_ng service install-autostart` later.",
        "warn_service": "  [Warning] Failed to register the Windows background process (installation continues): {detail}",
        "done_all": " {app} {version} installation complete!",
        "done_partial": " {app} {version} is installed, but the environment is not fully ready (see report above).",
        "summary_dir": "  Install folder: {path}",
        "summary_launch": "  To start: double-click {cmd} or the {app} desktop shortcut",
        "summary_check": "  The all-in-one launcher re-checks the environment and installs missing components automatically.",
        "launched": "AmikaNG has been started.",
        "err_launch": "[Warning] Failed to start: {detail}",
        "not_ready_no_launch": "Environment is not ready; AmikaNG was not started. Fix the network and run AmikaNG-SetupEnv.cmd.",
        "lang_prompt_title": "Select installation / interface language (press Enter for the default):",
        "lang_prompt_default": "Default: {name}",
        "lang_invalid": "Invalid language: {value} (available: zh-CN / en-US / ru-RU)",
        "lang_help": "Installer and interface language: zh-CN / en-US / ru-RU (default: system language, {default})",
        "help_desc": "{app} {version} Setup: extracts the app, detects hardware and installs the full runtime (Python / dependencies / whisper.cpp / models).",
        "help_dir": "Install folder (default: {default})",
        "help_python": "Use the specified python.exe (default: auto-detect, otherwise silently install bundled Python 3.11.9)",
        "help_all": "Also download optional components (high-precision Whisper model)",
        "help_silent": "Silent install: no prompts or language selection (for scripts / batch deployment)",
        "help_no_shortcuts": "Do not create any shortcuts",
        "help_no_desktop": "Do not create a desktop shortcut (Start Menu entries are still created)",
        "help_skip_bootstrap": "Skip environment check and automatic installation (only extract program files)",
        "help_no_service": "Do not register as a Windows background process (no service / sign-in autostart)",
        "help_no_python_install": "Never install Python automatically (fail if no usable Python is found)",
        "help_launch": "Start AmikaNG right after installation",
 "help_dry_run": "Show the installation plan without writing anything",
 "help_uninstall": "Uninstall AmikaNG (remove launchers, shortcuts and autostart)",
 "dry_run_title": "Installation plan (--dry-run, no changes made):",
 "dry_run_steps": "1) Prepare Python 3.11+  2) Extract source and runtime  3) Hardware tune  4) Launchers and shortcuts  5) Bootstrap and background service",
 "dry_run_dir": "Target directory: {path} | Language: {lang}",
 "uninstall_title": "Uninstalling AmikaNG: {path}",
 "uninstall_removed": "Removed {count} launcher/shortcut/autostart entries",
 "uninstall_keep": "Install directory kept; delete it manually for a full removal.",
        "shortcut_repair_name": "AmikaNG Repair & Update Environment.lnk",
        "shortcut_desc": "AmikaNG all-in-one local AI assistant (gateway + tray + offline interpreting)",
        "hint_locale_saved": "  ✓ Interface language saved to config: {lang}",
        "err_64bit": "[Error] This installer only supports 64-bit Windows (x64); the current environment is not 64-bit.",
        "canceled": "\nInstallation canceled.",
        "err_unexpected": "\n[Error] Unexpected installer error: {detail}",
        "press_enter": "\nPress Enter to exit…",
        "lang_menu_1": "1) 简体中文",
        "lang_menu_2": "2) English",
        "lang_menu_3": "3) Русский",
        "usage_prefix": "Usage: ",
        "options_prefix": "Options:",
        "help_option": "show this help message and exit",
        "version_option": "show program's version number and exit",
    },
    "ru-RU": {
        "title": "Установщик {app} {version} (64-бит Windows)",
        "install_dir": "Папка установки: {path}",
        "disk_relocate": "  · Проверка диска: на текущем диске свободно {free_mb} МБ (< {need_mb} МБ); установка перенесена на диск с достаточным местом: {path}",
        "step1": "[1/6] Проверка 64-битной среды Python…",
        "platform": "  · Целевая платформа: 64-бит Windows (x64)",
        "err_spec_py": "  [Ошибка] Указанный Python непригоден (нужен >=3.10 с pip): {path}",
        "ok_spec_py": "  Используется указанный 64-бит Python {ver}: {exe}",
        "ok_found_py": "  ✓ Найден 64-бит Python {ver}: {exe}",
        "err_no_py": "  [Ошибка] 64-бит Python >=3.10 не найден, а автоматическая установка отключена (--no-python-install)",
        "bundled_try": "  Пригодный 64-бит Python не найден. Автоматически устанавливается встроенный 64-бит Python 3.11.9…",
        "ok_bundled_py": "  ✓ Установлен 64-бит Python {ver}: {exe}",
        "err_bundled_py": "  [Ошибка] Не удалось автоматически установить 64-бит Python. Установите 64-бит Python 3.11 вручную и повторите.",
        "hint_no_tk": "  [Подсказка] В этом Python нет tkinter: окно субтитров недоступно, перевод переключится на субтитры в терминале (включите tcl/tk при установке Python).",
        "bundled_not_found": "  Встроенный файл {name} не найден, пробуем скачать…",
        "err_dl_py": "  [Ошибка] Не удалось скачать установщик Python: {detail}",
        "bundled_installing": "  Тихая установка Python 3.11.9 → {target}",
        "err_run_py": "  [Ошибка] Не удалось запустить установщик Python: {detail}",
        "err_py_missing": "  [Ошибка] После установки Python так и не найден python.exe",
        "step2": "[2/6] Распаковка файлов AmikaNG и встроенной среды выполнения…",
        "ok_payload": "  ✓ Записано файлов программы: {count} (существующие runtime/ models/ data/ output/ и config.json сохранены)",
        "ok_runtime": "  ✓ Встроенная среда объединена ({count} файлов: все Python-зависимости runtime/pydeps + нативные операторы + Whisper / Silero VAD; загружаются внутри программы, в систему ничего не ставится)",
        "hint_no_runtime": "  [Подсказка] В установщике нет runtime.zip; при первом запуске setup среда будет скачана из сети",
        "err_extract": "  [Ошибка] Не удалось распаковать файлы программы: {detail}",
        "step3": "[3/6] Автоопределение конфигурации и настройка (CPU / ОЗУ / GPU / NPU → оптимальные параметры для этого ПК)…",
        "ok_tune": "  ✓ Параметры записаны в config.json (контекст, потоки, размер батча, устройство Windows ML и т. д.)",
        "hint_tune": "  [Подсказка] Автонастройка не завершена; повторите позже в настройках или командой `python -m amika_ng tune`.",
        "warn_tune": "  [Предупреждение] Автонастройка оборудования не удалась (установка продолжается): {detail}",
        "step4": "[4/6] Создание файлов запуска…",
        "step5": "[5/6] Проверка среды выполнения (встроенная среда готова; модели распознавания речи ещё нужно скачать из сети)…",
        "skipped_bootstrap": "  (Пропущено: --skip-bootstrap. Позже можно запустить AmikaNG-SetupEnv.cmd или `python -m amika_ng setup`.)",
        "env_ok": "  ✓ Среда полностью готова, можно запускать.",
        "env_warn": "  [Предупреждение] Среда готова не полностью (возможно, проблема с сетью). Повторите позже через AmikaNG-SetupEnv.cmd.",
        "err_bootstrap": "  [Ошибка] Не удалось подготовить среду: {detail}",
        "step6": "[6/6] Создание ярлыков и регистрация AmikaNG как фонового процесса Windows (служба / автозапуск при входе)…",
        "skipped_shortcuts": "  (Ярлыки пропущены: --no-shortcuts)",
        "hint_no_shortcuts": "  [Подсказка] Ярлыки не созданы. Запустите AmikaNG.cmd из папки установки двойным щелчком.",
        "warn_shortcut": "  [Предупреждение] Не удалось создать ярлык: {path}",
        "skipped_service": "  (Регистрация фонового процесса пропущена: --no-service)",
        "service_ok": "  ✓ Зарегистрировано как фоновый процесс Windows (администратор: служба AmikaNG с автозапуском; обычный пользователь: автозапуск при входе)",
        "service_upgrade_hint": "    Для перевода в системную службу дважды щёлкните AmikaNG-InstallService.cmd в папке установки (потребуются права администратора)",
        "hint_service": "  [Подсказка] Регистрация фонового процесса не завершена. Позже запустите AmikaNG-InstallService.cmd или `python -m amika_ng service install-autostart`.",
        "warn_service": "  [Предупреждение] Не удалось зарегистрировать фоновый процесс Windows (установка продолжается): {detail}",
        "done_all": " Установка {app} {version} завершена!",
        "done_partial": " {app} {version} установлен, но среда готова не полностью (см. отчёт выше).",
        "summary_dir": "  Папка установки: {path}",
        "summary_launch": "  Запуск: двойной щелчок по {cmd} или ярлыку {app} на рабочем столе",
        "summary_check": "  При запуске среда ещё раз проверится, недостающие компоненты установятся автоматически.",
        "launched": "AmikaNG запущен.",
        "err_launch": "[Предупреждение] Не удалось запустить: {detail}",
        "not_ready_no_launch": "Среда не готова, AmikaNG не запущен. Исправьте сеть и запустите AmikaNG-SetupEnv.cmd.",
        "lang_prompt_title": "Выберите язык установки / интерфейса (Enter — язык по умолчанию):",
        "lang_prompt_default": "По умолчанию: {name}",
        "lang_invalid": "Недействительный язык: {value} (доступно: zh-CN / en-US / ru-RU)",
        "lang_help": "Язык установщика и интерфейса: zh-CN / en-US / ru-RU (по умолчанию — системный: {default})",
        "help_desc": "Установщик {app} {version}: распаковка программы, автоопределение оборудования и установка всей среды (Python / зависимости / whisper.cpp / модели).",
        "help_dir": "Папка установки (по умолчанию: {default})",
        "help_python": "Использовать указанный python.exe (по умолчанию: автопоиск, иначе тихая установка встроенного Python 3.11.9)",
        "help_all": "Также скачать дополнительные компоненты (модель Whisper высокой точности)",
        "help_silent": "Тихая установка: без пауз и выбора языка (для скриптов / массового развёртывания)",
        "help_no_shortcuts": "Не создавать ярлыки",
        "help_no_desktop": "Не создавать ярлык на рабочем столе (пункты меню «Пуск» создаются)",
        "help_skip_bootstrap": "Пропустить проверку и автоустановку среды (только распаковать файлы)",
        "help_no_service": "Не регистрировать как фоновый процесс Windows (без службы / автозапуска при входе)",
        "help_no_python_install": "Запретить автоматическую установку Python (ошибка и выход, если Python не найден)",
        "help_launch": "Запустить AmikaNG сразу после установки",
 "help_dry_run": "Показать план установки без изменений в системе",
 "help_uninstall": "Удалить AmikaNG (ярлыки, запускаторы и автозапуск)",
 "dry_run_title": "План установки (--dry-run, без изменений):",
 "dry_run_steps": "1) Python 3.11+  2) Распаковка исходников и runtime  3) Настройка под железо  4) Ярлыки  5) Bootstrap и фоновая служба",
 "dry_run_dir": "Каталог: {path} | Язык: {lang}",
 "uninstall_title": "Удаление AmikaNG: {path}",
 "uninstall_removed": "Удалено элементов: {count}",
 "uninstall_keep": "Каталог установки сохранён; удалите его вручную для полного удаления.",
        "shortcut_repair_name": "AmikaNG Восстановление и обновление среды.lnk",
        "shortcut_desc": "AmikaNG — локальный ИИ-помощник «всё в одном» (шлюз + трей + офлайн-синхроперевод)",
        "hint_locale_saved": "  ✓ Язык интерфейса сохранён в конфигурации: {lang}",
        "err_64bit": "[Ошибка] Установщик поддерживает только 64-бит Windows (x64); текущая среда не 64-битная.",
        "canceled": "\nУстановка отменена.",
        "err_unexpected": "\n[Ошибка] Неожиданная ошибка установщика: {detail}",
        "press_enter": "\nНажмите Enter для выхода…",
        "lang_menu_1": "1) 简体中文",
        "lang_menu_2": "2) English",
        "lang_menu_3": "3) Русский",
        "usage_prefix": "Использование: ",
        "options_prefix": "Параметры:",
        "help_option": "показать эту справку и выйти",
        "version_option": "показать версию программы и выйти",
    },
}

_CURRENT_LANG = "zh-CN"
LOG_LINES: list[str] = []


def normalize_language(tag: str | None) -> str | None:
    """把 zh / en-US / russian 等写法归一化为受支持的 locale；无法识别返回 None。"""
    if not tag:
        return None
    key = str(tag).strip().lower()
    return _LANG_ALIASES.get(key)


def detect_system_language() -> str:
    """读取系统界面语言（Windows GetUserDefaultUILanguage；其它平台看环境变量 / locale）。"""
    if os.name == "nt":
        try:
            import ctypes
            langid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            mapped = _WIN_PRIMARY_LANG.get(langid & 0x3FF)
            if mapped:
                return mapped
        except Exception:
            pass
    for env_key in ("AMIKA_LANG", "LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(env_key)
        if val:
            base = val.split(".")[0].replace("_", "-").split("-")[0]
            mapped = normalize_language(base)
            if mapped:
                return mapped
    return "zh-CN"


def set_language(tag: str | None) -> str:
    global _CURRENT_LANG
    norm = normalize_language(tag)
    _CURRENT_LANG = norm or detect_system_language()
    return _CURRENT_LANG


def current_language() -> str:
    return _CURRENT_LANG


def tr(key: str, **kwargs) -> str:
    """取当前语言的安装器文案；缺失时回退中文，再回退 key。"""
    table = STRINGS.get(_CURRENT_LANG) or STRINGS["zh-CN"]
    value = table.get(key)
    if value is None:
        value = STRINGS["zh-CN"].get(key, key)
    if kwargs:
        try:
            return value.format(**kwargs)
        except Exception:
            return value
    return value


def _prescan_language(argv: list[str]) -> tuple[str | None, bool]:
    """从命令行 / 环境变量里预判语言（供 argparse 帮助文本本地化）。返回 (语言, 是否显式指定)。"""
    lang = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--lang" and i + 1 < len(argv):
            lang = argv[i + 1]
            i += 1
        elif arg.startswith("--lang="):
            lang = arg.split("=", 1)[1]
        i += 1
    if lang is not None:
        norm = normalize_language(lang)
        if norm:
            return norm, True
    env_lang = os.environ.get("AMIKA_LANG")
    if env_lang:
        norm = normalize_language(env_lang)
        if norm:
            return norm, True
    return detect_system_language(), False


def log(msg: str = "") -> None:
    LOG_LINES.append(msg)
    try:
        print(msg, flush=True)
    except Exception:
        pass


def payload_dir() -> Path:
    """PyInstaller onefile 解包目录或脚本同级 payload 目录。"""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        return base / "payload"
    return Path(__file__).resolve().parent / "payload"


def default_install_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / APP_NAME


INSTALL_MIN_FREE_MB = 2048  # 安装盘至少需要的剩余空间（MB）


def _drive_root_of(path: Path) -> str:
    drive = os.path.splitdrive(str(path))[0]
    return (drive + "\\") if drive else "/"


def _free_mb(root: str) -> float | None:
    try:
        return shutil.disk_usage(root).free / (1024 * 1024)
    except OSError:
        return None


def choose_install_dir(preferred: Path | None = None) -> tuple[Path, bool, float]:
    """磁盘探测：默认安装盘剩余空间 < INSTALL_MIN_FREE_MB 时，自动切换到剩余空间最大且可写的其它盘符的 \\AmikaNG。"""
    pref = Path(preferred) if preferred else default_install_dir()
    root = _drive_root_of(pref)
    free_mb = _free_mb(root)
    if free_mb is None or free_mb >= INSTALL_MIN_FREE_MB:
        return pref, False, float(free_mb or 0)
    candidates: list[tuple[float, str, Path]] = []
    for ch in string.ascii_uppercase:
        r = f"{ch}:\\"
        if os.path.normcase(r) == os.path.normcase(root):
            continue
        try:
            if not os.path.exists(r):
                continue
        except OSError:
            continue
        fm = _free_mb(r)
        if fm is None or fm < INSTALL_MIN_FREE_MB:
            continue
        candidates.append((fm, r, Path(r) / APP_NAME))
    candidates.sort(key=lambda c: -c[0])
    for fm, r, target in candidates:
        try:
            existed = target.exists()
            target.mkdir(parents=True, exist_ok=True)
            probe = target / f".amika_write_test_{os.getpid()}"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return target, True, float(free_mb)
        except Exception:
            try:
                if not existed:
                    target.rmdir()
            except Exception:
                pass
            continue
    return pref, False, float(free_mb)


# ------------------------------------------------------------------ Python 探测
def _run_probe(exe: str | Path) -> dict | None:
    """返回 {'exe','version','tk','pip'} 或 None。"""
    exe = str(exe)
    code = (
        "import sys\n"
        "print('%d.%d.%d' % sys.version_info[:3])\n"
        "print('%d' % (64 if sys.maxsize > 2**32 else 32))\n"
        "try:\n"
        "    import pip\n"
        "    print('pip')\n"
        "except Exception:\n"
        "    print('nopip')\n"
        "try:\n"
        "    import tkinter\n"
        "    print('tk')\n"
        "except Exception:\n"
        "    print('notk')\n"
        "print(sys.executable)\n"
    )
    try:
        proc = subprocess.run([exe, "-c", code], capture_output=True, text=True, timeout=25)
    except Exception:
        return None
    if proc.returncode != 0:
        return None
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if len(lines) < 4:
        return None
    try:
        ver = tuple(int(x) for x in lines[0].split(".")[:3])
    except Exception:
        return None
    if ver[:2] < PYTHON_MIN or ver[:2] >= (3, 14):
        return None
    if lines[1] != "64":
        return None          # 只接受 64 位 Python（AmikaNG 依赖的 Windows ML / 原生引擎均为 64 位）
    real_exe = lines[-1] if len(lines) >= 5 and Path(lines[-1]).is_file() else exe
    return {
        "exe": real_exe,
        "version": ver,
        "bits": 64,
        "pip": "pip" in lines,
        "tk": "tk" in lines,
        "preferred": ver[:2] in PREFERRED_MINORS,
    }


def _find_python(install_dir: Path) -> dict | None:
    """按优先级寻找可用 Python，返回排序后的最佳候选。"""
    candidates: list[str] = []

    def add(p) -> None:
        if not p:
            return
        s = str(p)
        if s and s not in candidates:
            candidates.append(s)

    # 1) 安装目录内自带的 Python
    add(install_dir / "python" / "python.exe")
    # 2) py 启动器
    py_launcher = shutil.which("py")
    if py_launcher:
        for minor in ("3.11", "3.12", "3.10", "3.13"):
            try:
                proc = subprocess.run([py_launcher, f"-{minor}", "-c", "import sys;print(sys.executable)"],
                                      capture_output=True, text=True, timeout=15)
                if proc.returncode == 0:
                    add(proc.stdout.strip().splitlines()[-1])
            except Exception:
                pass
    # 3) PATH 中的 python
    for name in ("python", "python3"):
        add(shutil.which(name))
    # 4) 常见安装位置
    local = os.environ.get("LOCALAPPDATA", "")
    roots = []
    if local:
        roots.append(Path(local) / "Programs" / "Python")
    for envk in ("ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(envk):
            roots.append(Path(os.environ[envk]) / "Python")
    roots.append(Path("C:/"))
    for root in roots:
        if not root.is_dir():
            continue
        try:
            matches = sorted(root.glob("Python3*")) if root != Path("C:/") else sorted(root.glob("Python3*"))
        except Exception:
            matches = []
        for m in matches:
            exe = m / "python.exe" if m.is_dir() else m
            add(exe)

    seen: set[str] = set()
    infos: list[dict] = []
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        p = Path(cand)
        if not p.is_file():
            continue
        if getattr(sys, "frozen", False):
            try:
                if p.resolve() == Path(sys.executable).resolve():
                    continue
            except Exception:
                pass
        info = _run_probe(p)
        if info and info["pip"]:
            infos.append(info)
    if not infos:
        return None
    infos.sort(key=lambda i: (i["preferred"], i["tk"], i["version"]), reverse=True)
    return infos[0]


def install_bundled_python(install_dir: Path) -> dict | None:
    """用随包附带的官方安装器静默安装 Python 3.11.9 到 <安装目录>\\python。"""
    installer = payload_dir() / PYTHON_INSTALLER_NAME
    tmp_path: Path | None = None
    if not installer.is_file():
        log(tr("bundled_not_found", name=PYTHON_INSTALLER_NAME))
        try:
            tmp_path = Path(tempfile.gettempdir()) / PYTHON_INSTALLER_NAME
            urllib.request.urlretrieve(PYTHON_DOWNLOAD_URL, tmp_path)
            installer = tmp_path
        except Exception as exc:
            log(tr("err_dl_py", detail=exc))
            return None
    target = install_dir / "python"
    log(tr("bundled_installing", target=target))
    cmd = [
        str(installer), "/quiet",
        "InstallAllUsers=0",
        f"TargetDir={target}",
        "Include_pip=1",
        "Include_tcltk=1",
        "Include_launcher=0",
        "Include_test=0",
        "Include_doc=0",
        "Shortcuts=0",
        "AssociateFiles=0",
        "PrependPath=0",
    ]
    try:
        subprocess.run(cmd, check=False, timeout=600)
    except Exception as exc:
        log(tr("err_run_py", detail=exc))
        return None
    exe = target / "python.exe"
    deadline = time.time() + 300
    while time.time() < deadline:
        if exe.is_file():
            info = _run_probe(exe)
            if info:
                return info
        time.sleep(2)
    log(tr("err_py_missing"))
    return None


# ------------------------------------------------------------------ 解压载荷
def _safe_parts(name: str) -> list[str]:
    raw = name.replace("\\", "/")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return []
    # 去掉 zip 内顶层目录 AmikaNG/
    if parts and parts[0] == APP_NAME:
        parts = parts[1:]
    return parts


def extract_payload(install_dir: Path) -> int:
    zpath = payload_dir() / PAYLOAD_ZIP
    if not zpath.is_file():
        raise FileNotFoundError(f"installer payload missing: {zpath}")
    install_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            parts = _safe_parts(info.filename)
            if not parts:
                continue
            # 保留用户数据与已装运行时
            if parts[0] in PRESERVE_DIRS:
                continue
            if len(parts) == 1 and parts[0] in PRESERVE_FILES and (install_dir / parts[0]).exists():
                continue
            dest = install_dir.joinpath(*parts)
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            written += 1
    return written


# ------------------------------------------------------------------ 启动包装 / 快捷方式
def extract_runtime_payload(install_dir: Path) -> int:
    """把随包内置的运行时（Windows ML / 音频后端私有运行时、Whisper、Silero VAD）
    直接解压融合到 <安装目录>\\runtime。升级时覆盖同名二进制文件，但保留已有的模型文件。"""
    zpath = payload_dir() / RUNTIME_ZIP
    if not zpath.is_file():
        return 0
    install_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    skip_dirs = {"__pycache__"}
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            parts = _safe_parts(info.filename)
            if not parts:
                continue
            if any(p in skip_dirs for p in parts):
                continue
            dest = install_dir.joinpath(*parts)
            if info.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            # 保留用户已下载的识别模型（ggml-*.bin 等），不覆盖
            if len(parts) >= 4 and parts[0] == "runtime" and parts[1] == "asr" and parts[2] == "models" \
                    and dest.exists() and not dest.name.lower().endswith(".onnx"):
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            written += 1
    return written


def write_launchers(install_dir: Path, python_exe: str) -> None:
    env_lines = (
        "set \"AMIKA_PYDEPS_DIR=%CD%\\runtime\\pydeps\"\n"
        "set \"AMIKA_PROGRAM_DEPS=%CD%\\runtime\\pydeps\"\n"
        "set \"PYTHONNOUSERSITE=1\"\n"
    )
    run_cmd = (
        "@echo off\n"
        "chcp 65001 >nul\n"
        "cd /d \"%~dp0\"\n"
        + env_lines +
        f"\"{python_exe}\" -s -m amika_ng run %*\n"
        "if errorlevel 1 pause\n"
    )
    setup_cmd = (
        "@echo off\n"
        "chcp 65001 >nul\n"
        "cd /d \"%~dp0\"\n"
        + env_lines +
        f"\"{python_exe}\" -s -m amika_ng setup --all %*\n"
        "pause\n"
    )
    (install_dir / "AmikaNG.cmd").write_text(run_cmd, encoding="utf-8", newline="\r\n")
    (install_dir / "AmikaNG-SetupEnv.cmd").write_text(setup_cmd, encoding="utf-8", newline="\r\n")
    native_cmd = (
        "@echo off\n"
        "chcp 65001 >nul\n"
        "cd /d \"%~dp0\"\n"
        + env_lines +
        "if exist \"runtime\\native\\amika_ops.dll\" set AMIKA_NATIVE_OPS=%CD%\\runtime\\native\\amika_ops.dll\n"
        "if exist \"runtime\\native\\amika_ops.dll\" set AMIKA_ENABLE_NATIVE_OPS=1\n"
        f"\"{python_exe}\" -s -m amika_ng run %*\n"
        "if errorlevel 1 pause\n"
    )
    (install_dir / "AmikaNG-Native.cmd").write_text(native_cmd, encoding="utf-8", newline="\r\n")
    # 管理员一键升级为 Windows 系统服务（普通权限安装时先写入当前用户登录自启动）
    ps = (
        "Start-Process -FilePath $env:AMIKA_PY -ArgumentList '-m','amika_ng','service','install' "
        "-WorkingDirectory $env:AMIKA_WD -Verb RunAs"
    )
    elev = (
        "@echo off\n"
        "chcp 65001 >nul\n"
        f"set \"AMIKA_PY={python_exe}\"\n"
        "set \"AMIKA_WD=%~dp0\"\n"
        f"powershell -NoProfile -ExecutionPolicy Bypass -Command \"{ps}\"\n"
        "pause\n"
    )
    (install_dir / "AmikaNG-InstallService.cmd").write_text(elev, encoding="utf-8", newline="\r\n")


def _make_shortcut(lnk: Path, target: Path, workdir: Path, description: str, icon: str = "") -> bool:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = (
        "$w = New-Object -ComObject WScript.Shell\n"
        "$s = $w.CreateShortcut($env:AMIKA_LNK)\n"
        "$s.TargetPath = $env:AMIKA_TARGET\n"
        "$s.WorkingDirectory = $env:AMIKA_WD\n"
        "$s.Description = $env:AMIKA_DESC\n"
        "if ($env:AMIKA_ICON) { $s.IconLocation = $env:AMIKA_ICON }\n"
        "$s.Save()\n"
    )
    env = dict(os.environ)
    env.update({
        "AMIKA_LNK": str(lnk),
        "AMIKA_TARGET": str(target),
        "AMIKA_WD": str(workdir),
        "AMIKA_DESC": description,
        "AMIKA_ICON": icon,
    })
    try:
        proc = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                              env=env, capture_output=True, text=True, timeout=60)
        return proc.returncode == 0 and lnk.is_file()
    except Exception:
        return False


def create_shortcuts(install_dir: Path, make_desktop: bool = True) -> list[Path]:
    made: list[Path] = []
    icon = r"%SystemRoot%\System32\shell32.dll,167"
    target_run = install_dir / "AmikaNG.cmd"
    target_setup = install_dir / "AmikaNG-SetupEnv.cmd"
    desc = tr("shortcut_desc")

    desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    start_menu = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME
    plan: list[tuple[Path, Path]] = []
    if make_desktop:
        plan.append((desktop / f"{APP_NAME}.lnk", target_run))
    plan.append((start_menu / f"{APP_NAME}.lnk", target_run))
    plan.append((start_menu / tr("shortcut_repair_name"), target_setup))
    for lnk, target in plan:
        if _make_shortcut(lnk, target, install_dir, desc, icon):
            made.append(lnk)
        else:
            log(tr("warn_shortcut", path=lnk))
    return made


# ------------------------------------------------------------------ 主流程
def run_hardware_tune(python_exe: str, install_dir: Path) -> bool:
    """安装时自动检测电脑配置（CPU / 内存 / 显卡 / NPU），调整 config.json 让其发挥最佳体验。"""
    cmd = [python_exe, "-m", "amika_ng", "tune"]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    log("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, cwd=str(install_dir), env=env)
        return proc.returncode == 0
    except Exception as exc:
        log(tr("warn_tune", detail=exc))
        return False


def apply_install_language(install_dir: Path, lang: str) -> bool:
    """把安装时选择的界面语言写入 <安装目录>/config.json 的 ui.locale。"""
    path = install_dir / "config.json"
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            return False
        ui = data.get("ui")
        if not isinstance(ui, dict):
            ui = {}
            data["ui"] = ui
        ui["locale"] = lang
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def run_service_registration(python_exe: str, install_dir: Path) -> bool:
    """把 AmikaNG 写入 Windows 后台进程：管理员 → 系统服务；否则 → 当前用户登录自启动（HKCU Run）。"""
    cmd = [python_exe, "-m", "amika_ng", "service", "install-autostart"]
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    log("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, cwd=str(install_dir), env=env)
        return proc.returncode == 0
    except Exception as exc:
        log(tr("warn_service", detail=exc))
        return False


def run_bootstrap(python_exe: str, install_dir: Path, install_all: bool) -> bool:
    cmd = [python_exe, "-m", "amika_ng", "setup"]
    if install_all:
        cmd.append("--all")
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    log("$ " + " ".join(cmd))
    try:
        proc = subprocess.run(cmd, cwd=str(install_dir), env=env)
        return proc.returncode == 0
    except Exception as exc:
        log(tr("err_bootstrap", detail=exc))
        return False


def run_uninstall(install_dir: Path) -> int:
    """卸载入口：移除启动器/快捷方式/自启动；保留安装目录与用户数据。"""
    removed: list[str] = []
    exe = install_dir / "python" / "python.exe"
    if not exe.is_file():
        found = shutil.which("python")
        exe = Path(found) if found else None
    if exe and install_dir.is_dir():
        for action in ("uninstall-autostart", "uninstall"):
            try:
                subprocess.run([str(exe), "-m", "amika_ng", "service", action], cwd=str(install_dir),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            except Exception:
                pass
    if os.name == "nt":
        try:
            subprocess.run(["reg", "delete", r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                            "/v", APP_NAME, "/f"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        except Exception:
            pass
    targets: list[Path] = [
        install_dir / "AmikaNG.cmd", install_dir / "AmikaNG-SetupEnv.cmd",
        install_dir / "AmikaNG-Native.cmd", install_dir / "AmikaNG-InstallService.cmd",
        Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop" / f"{APP_NAME}.lnk",
    ]
    start_menu = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / APP_NAME
    if start_menu.is_dir():
        targets.extend(start_menu.glob("*.lnk"))
    for t in targets:
        try:
            if t.is_file():
                t.unlink()
                removed.append(str(t))
        except OSError:
            pass
    try:
        if start_menu.is_dir() and not any(start_menu.iterdir()):
            start_menu.rmdir()
    except OSError:
        pass
    log(tr("uninstall_removed", count=len(removed)))
    for r in removed:
        log(f"  - {r}")
    log(tr("uninstall_keep"))
    return 0


def run_installer(args: argparse.Namespace) -> int:
    log("=" * 60)
    log(" " + tr("title", app=APP_NAME, version=APP_VERSION))
    log("=" * 60)
    if args.dir:
        install_dir = Path(args.dir).expanduser().resolve()
    else:
        install_dir, _relocated, _src_free = choose_install_dir()
        if _relocated:
            log(tr("disk_relocate", free_mb=int(_src_free), need_mb=INSTALL_MIN_FREE_MB, path=install_dir))
    log(tr("install_dir", path=install_dir))
    if getattr(args, "uninstall", False):
        log("")
        log(tr("uninstall_title", path=install_dir))
        return run_uninstall(install_dir)
    if getattr(args, "dry_run", False):
        log("")
        log(tr("dry_run_title"))
        log("  " + tr("dry_run_steps"))
        log("  " + tr("dry_run_dir", path=install_dir, lang=current_language()))
        return 0

    # 1) Python
    log("")
    log(tr("step1"))
    log(tr("platform"))
    force_bundled = os.environ.get("AMIKA_FORCE_BUNDLED_PYTHON") == "1"
    info: dict | None = None
    if args.python:
        info = _run_probe(args.python)
        if not info or not info["pip"]:
            log(tr("err_spec_py", path=args.python))
            return 1
        ver = f"{info['version'][0]}.{info['version'][1]}.{info['version'][2]}"
        log(tr("ok_spec_py", ver=ver, exe=info["exe"]))
    elif not force_bundled:
        info = _find_python(install_dir)
    if info:
        if info["exe"] != str(install_dir / "python" / "python.exe") and not args.python:
            ver = f"{info['version'][0]}.{info['version'][1]}.{info['version'][2]}"
            log(tr("ok_found_py", ver=ver, exe=info["exe"]))
    else:
        if args.no_python_install:
            log(tr("err_no_py"))
            return 1
        log(tr("bundled_try"))
        install_dir.mkdir(parents=True, exist_ok=True)
        info = install_bundled_python(install_dir)
        if not info:
            log(tr("err_bundled_py"))
            return 1
        ver = f"{info['version'][0]}.{info['version'][1]}.{info['version'][2]}"
        log(tr("ok_bundled_py", ver=ver, exe=info["exe"]))
    if not info["tk"]:
        log(tr("hint_no_tk"))
    python_exe = info["exe"]

    # 2) 解压源码
    log("")
    log(tr("step2"))
    try:
        written = extract_payload(install_dir)
        log(tr("ok_payload", count=written))
        rt_written = extract_runtime_payload(install_dir)
        if rt_written:
            log(tr("ok_runtime", count=rt_written))
        else:
            log(tr("hint_no_runtime"))
    except Exception as exc:
        log(tr("err_extract", detail=exc))
        return 1

    # 3) 自动检测电脑配置并调优
    log("")
    log(tr("step3"))
    tune_ok = run_hardware_tune(python_exe, install_dir)
    if tune_ok:
        log(tr("ok_tune"))
    else:
        log(tr("hint_tune"))
    if getattr(args, "apply_lang", False):
        chosen = getattr(args, "lang", None) or current_language()
        if apply_install_language(install_dir, chosen):
            log(tr("hint_locale_saved", lang=chosen))

    # 4) 启动包装器
    log("")
    log(tr("step4"))
    write_launchers(install_dir, python_exe)
    log(f"  ✓ {install_dir / 'AmikaNG.cmd'}")
    log(f"  ✓ {install_dir / 'AmikaNG-SetupEnv.cmd'}")

    # 5) 环境自举（检测 + 自动安装依赖 / 运行时 / 模型）
    log("")
    log(tr("step5"))
    bootstrap_ok = True
    if args.skip_bootstrap:
        log(tr("skipped_bootstrap"))
    else:
        bootstrap_ok = run_bootstrap(python_exe, install_dir, args.all)
        if bootstrap_ok:
            log(tr("env_ok"))
        else:
            log(tr("env_warn"))

    # 6) 快捷方式 + 写入 Windows 后台进程（系统服务 / 登录自启动）
    log("")
    log(tr("step6"))
    shortcuts: list[Path] = []
    if args.no_shortcuts:
        log(tr("skipped_shortcuts"))
    else:
        shortcuts = create_shortcuts(install_dir, make_desktop=not args.no_desktop)
        for lnk in shortcuts:
            log(f"  ✓ {lnk}")
        if not shortcuts:
            log(tr("hint_no_shortcuts"))
    if getattr(args, "no_service", False):
        log(tr("skipped_service"))
    else:
        if run_service_registration(python_exe, install_dir):
            log(tr("service_ok"))
            log(tr("service_upgrade_hint"))
        else:
            log(tr("hint_service"))

    # 汇总
    log("")
    log("=" * 60)
    if bootstrap_ok:
        log(tr("done_all", app=APP_NAME, version=APP_VERSION))
    else:
        log(tr("done_partial", app=APP_NAME, version=APP_VERSION))
    log(tr("summary_dir", path=install_dir))
    log(tr("summary_launch", cmd=install_dir / "AmikaNG.cmd", app=APP_NAME))
    log(tr("summary_check"))
    log("=" * 60)

    rc = 0 if bootstrap_ok else 2
    if args.launch and bootstrap_ok:
        try:
            subprocess.Popen(["cmd", "/c", "start", "", str(install_dir / "AmikaNG.cmd")], cwd=str(install_dir))
            log(tr("launched"))
        except Exception as exc:
            log(tr("err_launch", detail=exc))
    elif args.launch and not bootstrap_ok:
        log(tr("not_ready_no_launch"))
    return rc


class _LocalizedParser(argparse.ArgumentParser):
    """把 argparse 自带的 usage / options / help 提示也切到当前安装语言。"""

    def _localize(self, text: str) -> str:
        for old in ("usage: ", "Usage: "):
            if text.startswith(old):
                text = tr("usage_prefix") + text[len(old):]
                break
        for old in ("options:\n", "Options:\n", "可选参数:\n"):
            text = text.replace(old, tr("options_prefix") + "\n")
        text = text.replace("show this help message and exit", tr("help_option"))
        text = text.replace("show program's version number and exit", tr("version_option"))
        return text

    def format_usage(self) -> str:
        return self._localize(super().format_usage())

    def format_help(self) -> str:
        return self._localize(super().format_help())


def build_parser() -> argparse.ArgumentParser:
    default_lang = detect_system_language()
    p = _LocalizedParser(
        prog="AmikaNG-Setup",
        description=tr("help_desc", app=APP_NAME, version=APP_VERSION),
        add_help=True,
    )
    p.add_argument("--version", action="version", version=f"{APP_NAME} Setup {APP_VERSION}")
    p.add_argument("--lang", metavar="LANG", help=tr("lang_help", default=LANGUAGE_NAMES.get(default_lang, default_lang)))
    p.add_argument("--dir", metavar="PATH", help=tr("help_dir", default=default_install_dir()))
    p.add_argument("--python", metavar="EXE", help=tr("help_python"))
    p.add_argument("--all", action="store_true", help=tr("help_all"))
    p.add_argument("--silent", action="store_true", help=tr("help_silent"))
    p.add_argument("--no-shortcuts", action="store_true", help=tr("help_no_shortcuts"))
    p.add_argument("--no-desktop", action="store_true", help=tr("help_no_desktop"))
    p.add_argument("--skip-bootstrap", action="store_true", help=tr("help_skip_bootstrap"))
    p.add_argument("--no-service", action="store_true", help=tr("help_no_service"))
    p.add_argument("--no-python-install", action="store_true", help=tr("help_no_python_install"))
    p.add_argument("--launch", action="store_true", help=tr("help_launch"))
    p.add_argument("--dry-run", dest="dry_run", action="store_true", help=tr("help_dry_run"))
    p.add_argument("--uninstall", action="store_true", help=tr("help_uninstall"))
    return p


def prompt_language(default_lang: str) -> tuple[str, bool]:
    """交互式选择安装语言。返回 (语言, 是否明确选择)。非交互环境不调用。"""
    log("")
    log(tr("lang_prompt_title"))
    for idx, code in enumerate(SUPPORTED_LANGUAGES, start=1):
        mark = " *" if code == default_lang else ""
        log(f"  {idx}) {LANGUAGE_NAMES[code]}{mark}")
    log("  " + tr("lang_prompt_default", name=LANGUAGE_NAMES.get(default_lang, default_lang)))
    try:
        raw = input("> ").strip()
    except Exception:
        return default_lang, False
    if not raw:
        return default_lang, False
    if raw in ("1", "2", "3"):
        code = SUPPORTED_LANGUAGES[int(raw) - 1]
        return code, code != default_lang
    norm = normalize_language(raw)
    if norm:
        return norm, norm != default_lang
    log(tr("lang_invalid", value=raw))
    return default_lang, False


def main(argv: list[str] | None = None) -> int:
    # 管道 / 重定向时统一用 UTF-8 输出，避免在非中文系统代码页下中文乱码或写标准输出失败
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except Exception:
            pass
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    pre_lang, pre_explicit = _prescan_language(raw_argv)
    set_language(pre_lang)
    parser = build_parser()
    args = parser.parse_args(raw_argv)

    lang_explicit = pre_explicit
    if getattr(args, "lang", None):
        norm = normalize_language(args.lang)
        if not norm:
            parser.error(tr("lang_invalid", value=args.lang))
        set_language(norm)
        lang_explicit = True
    args.lang = current_language()

    # 交互式安装：未指定 --lang、非静默、终端交互时，先让用户选择安装语言
    if not lang_explicit and not args.silent and sys.stdin is not None and sys.stdin.isatty():
        chosen, explicit_choice = prompt_language(current_language())
        set_language(chosen)
        args.lang = chosen
        lang_explicit = explicit_choice
    # 明确选择的语言要写进 config.json（用户回车跟随系统时保持 auto）
    args.apply_lang = bool(lang_explicit)

    if sys.maxsize <= 2 ** 32:
        log(tr("err_64bit"))
        return 1
    try:
        rc = run_installer(args)
    except KeyboardInterrupt:
        log(tr("canceled"))
        rc = 130
    except Exception as exc:  # 兜底：把未知错误写清楚
        log(tr("err_unexpected", detail=f"{type(exc).__name__}: {exc}"))
        rc = 1
    if not args.silent:
        try:
            input(tr("press_enter"))
        except Exception:
            pass
    return rc


if __name__ == "__main__":
    sys.exit(main())
