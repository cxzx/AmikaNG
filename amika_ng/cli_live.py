"""CLI 实时同传/托盘命令组（从 cli.py 抽出，架构优化 ADR-006 第三阶段）。

包含：时间格式化 _fmt_clock、音频设备列表 _print_device_list、同传结果打印 _print_live_result、
实时同传 cmd_live、设置窗口 _open_settings_window、系统托盘 cmd_tray。
依赖标准库、config.load_config、i18n.I18n、interpret.live（LiveService / sources_from_arg）。
cli.py 以 re-export 方式保留名称（build_parser、cmd_interpret、cmd_meetings 与既有测试无需改动）。
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from .config import load_config
from .i18n import I18n
from .interpret.live import LiveService, sources_from_arg


def _fmt_clock(seconds) -> str:
    seconds = max(0, int(round(float(seconds or 0))))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _print_device_list(i18n: I18n) -> int:
    from .interpret.capture import device_summary
    summary = device_summary()
    print(i18n.t("live.devices_title"))
    print(f"  {i18n.t('live.speaker_mic')}:")
    if summary["inputs"]:
        for d in summary["inputs"]:
            print(f"    {'*' if d.is_default else ' '} [{d.id}] {d.name} | {d.detail}")
    else:
        print(f"    {i18n.t('live.devices_empty')}")
    print(f"  {i18n.t('live.speaker_loopback')}:")
    if summary["loopbacks"]:
        for d in summary["loopbacks"]:
            print(f"    {'*' if d.is_default else ' '} [{d.id}] {d.name} | {d.detail}")
    else:
        print(f"    {i18n.t('live.devices_empty')}")
    for err in summary["errors"]:
        print(f"  [!] {err}")
    print("  （* = 默认设备；配置里填名称关键字或 id 即可指定）")
    return 0


def _print_live_result(result: dict, i18n: I18n) -> None:
    segments = result.get("segments") or []
    print("-" * 60)
    print(i18n.t("interpret.done", count=len(segments)))
    minutes = result.get("minutes") or {}
    if minutes.get("summary"):
        print(f"{i18n.t('minutes.summary')}: {minutes['summary']}")
    for path in result.get("exports") or []:
        print(i18n.t("interpret.exported", path=path))
    for note in result.get("notes") or []:
        print(f"[note] {note}")
    if result.get("dropped_segments"):
        print(f"[note] {i18n.t('live.queue_full', count=result['dropped_segments'])}")


def cmd_live(args) -> int:
    config = load_config(args.config)
    i18n = I18n((config.get("ui") or {}).get("locale", "auto"))
    if args.list_devices:
        return _print_device_list(i18n)
    sources = sources_from_arg(args.source)
    scfg = (config.get("interpret") or {}).get("subtitle") or {}
    window = None
    use_subtitle = not args.no_subtitle and bool(scfg.get("enabled", True))
    if use_subtitle:
        try:
            from .interpret.subtitle import SubtitleWindow, SubtitleUnavailable
            window = SubtitleWindow(
                i18n=i18n, width=int(scfg.get("width") or 980), height=int(scfg.get("height") or 150),
                alpha=float(scfg.get("alpha") or 0.85), font_size=int(scfg.get("font_size") or 22),
                duration_ms=int(scfg.get("duration_ms") if scfg.get("duration_ms") is not None else 8000),
                topmost=bool(scfg.get("topmost", True)),
            )
        except Exception as exc:  # SubtitleUnavailable 或 tkinter 初始化失败
            print(f"[warning] {i18n.t('subtitle.unavailable', detail=str(exc))}", file=sys.stderr)
            window = None

    print_lock = threading.Lock()

    def on_event(ev: dict) -> None:
        kind = ev.get("type")
        if kind == "segment":
            flag = " ?" if ev.get("uncertain") else ""
            lines = [f"[{_fmt_clock(ev.get('t_start'))}] {ev.get('speaker') or ''}{flag}: {ev.get('source_text')}"]
            if ev.get("translated_text") and ev.get("translated_text") != ev.get("source_text"):
                lines.append(f"    → {ev.get('translated_text')}")
            with print_lock:
                print("\n".join(lines), flush=True)
        elif kind in ("error", "warning"):
            with print_lock:
                print(f"[{kind}] {ev.get('message')}", file=sys.stderr if kind == "error" else sys.stdout, flush=True)
        elif kind == "status":
            with print_lock:
                print(f"[status] {ev.get('message')}", flush=True)
        if window is not None:
            window.push(ev)

    service = LiveService(
        config, i18n=i18n, sources=sources, source_lang=args.source_lang, target_lang=args.target_lang,
        mode=args.mode, title=args.title, mic_key=args.mic, loopback_key=args.loopback,
        on_event=on_event, generate_minutes=not args.no_minutes, export=not args.no_export,
        formats=("md", "docx") if args.docx else ("md",), write_memory=False if args.no_memory else None,
    )
    try:
        service.start()
    except Exception as exc:
        if window is not None:
            window.close()
        print(f"{i18n.t('live.start_failed', detail=str(exc))}", file=sys.stderr)
        service.close()
        return 2
    for kind, dev in service.devices.items():
        print(f"  {service.speaker_label(kind)}: {dev.name} | {dev.detail}")
    print(f"模式: {args.mode or config['interpret'].get('mode')} | "
          f"{args.source_lang or config['interpret'].get('source_lang')} → "
          f"{args.target_lang or config['interpret'].get('target_lang')} | "
          f"{'字幕窗已开启' if window is not None else '终端输出'}", flush=True)

    result = None
    try:
        if window is not None:
            if args.duration:
                def _timer(seconds: float) -> None:
                    time.sleep(max(0.0, float(seconds)))
                    window.close()
                threading.Thread(target=_timer, args=(args.duration,), name="amika-live-timer", daemon=True).start()
            window.run()
        else:
            deadline = time.time() + args.duration if args.duration else None
            while True:
                if deadline is not None and time.time() >= deadline:
                    break
                time.sleep(0.2)
    except KeyboardInterrupt:
        print("\n" + i18n.t("live.finalizing"), flush=True)
    finally:
        print(i18n.t("live.finalizing"), flush=True)
        try:
            result = service.stop(finalize=True)
        finally:
            service.close()
    _print_live_result(result or {}, i18n)
    return 0


def _open_settings_window(config_path=None) -> None:
    """打开设置窗口：常规安装用独立子进程（python -m amika_ng settings，无控制台窗口）；冻结态用线程兜底。"""
    import os
    import subprocess
    try:
        if getattr(sys, "frozen", False):
            from .settings_ui import run_settings_ui
            threading.Thread(target=run_settings_ui, kwargs={"config_path": config_path}, daemon=True,
                             name="amika-settings").start()
            return
        env = dict(os.environ)
        if config_path:
            env["AMIKA_NG_CONFIG"] = str(Path(config_path).resolve())
        cmd = [sys.executable, "-m", "amika_ng", "settings"]
        if config_path:
            cmd += ["--config", str(Path(config_path).resolve())]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(cmd, env=env, creationflags=flags, close_fds=True)  # 继承当前工作目录 = 项目根
    except Exception as exc:
        print(f"[warning] 无法打开设置窗口：{exc}", file=sys.stderr, flush=True)


def cmd_tray(args) -> int:
    from .tray import TrayApp, TrayUnavailable
    config = load_config(args.config)
    i18n = I18n((config.get("ui") or {}).get("locale", "auto"))
    scfg = (config.get("interpret") or {}).get("subtitle") or {}
    state: dict = {"service": None, "cleaned": False, "companion": None}
    lock = threading.Lock()
    window = None
    if not args.no_subtitle and bool(scfg.get("enabled", True)):
        try:
            from .interpret.subtitle import SubtitleWindow
            window = SubtitleWindow(
                i18n=i18n, width=int(scfg.get("width") or 980), height=int(scfg.get("height") or 150),
                alpha=float(scfg.get("alpha") or 0.85), font_size=int(scfg.get("font_size") or 22),
                duration_ms=int(scfg.get("duration_ms") if scfg.get("duration_ms") is not None else 8000),
                topmost=bool(scfg.get("topmost", True)),
            )
        except Exception as exc:
            print(f"[warning] {i18n.t('subtitle.unavailable', detail=str(exc))}", file=sys.stderr)
            window = None

    def on_event(ev: dict) -> None:
        if window is not None:
            window.push(ev)
        if ev.get("type") == "segment":
            line = f"[{_fmt_clock(ev.get('t_start'))}] {ev.get('speaker') or ''}: {ev.get('source_text')}"
            if ev.get("translated_text") and ev.get("translated_text") != ev.get("source_text"):
                line += f"  →  {ev.get('translated_text')}"
            print(line, flush=True)
        elif ev.get("type") in ("error", "warning"):
            print(f"[{ev.get('type')}] {ev.get('message')}", file=sys.stderr, flush=True)

    tray = TrayApp(i18n=i18n)

    def ensure_companion(start: bool = True):
        comp = state.get("companion")
        if comp is None and start:
            try:
                from .live2d import Live2DCompanion
                comp = Live2DCompanion(config)
                if comp.start(timeout=4.0):
                    state["companion"] = comp
                    tray.companion_running = True
                else:
                    print(f"[warning] 龙女桌宠启动失败：{comp.status().get('error')}", file=sys.stderr, flush=True)
                    comp = None
            except Exception as exc:
                print(f"[warning] 龙女桌宠启动失败：{exc}", file=sys.stderr, flush=True)
                comp = None
        return comp

    def on_companion() -> None:
        comp = state.get("companion")
        if comp is not None and comp.hwnd:
            try:
                comp.stop()
            except Exception:
                pass
            state["companion"] = None
            tray.companion_running = False
        else:
            ensure_companion(True)
        tray.refresh()

    if bool((config.get("live2d") or {}).get("enabled", False)):
        ensure_companion(True)

    def do_start() -> None:
        if state["service"] is not None:
            return
        try:
            svc = LiveService(config, i18n=i18n, on_event=on_event, generate_minutes=True, export=True,
                              companion=state.get("companion"))
            state["service"] = svc
            svc.start()
        except Exception as exc:
            state["service"] = None
            msg = i18n.t("live.start_failed", detail=str(exc))
            print(msg, file=sys.stderr, flush=True)
            if window is not None:
                window.push({"type": "error", "message": msg})
            tray.running = False
            tray.refresh()

    def do_stop() -> None:
        with lock:
            svc = state["service"]
            state["service"] = None
        if svc is None:
            return
        try:
            result = svc.stop(finalize=True)
        except Exception as exc:
            result = {"segments": [], "notes": [str(exc)]}
        finally:
            svc.close()
        count = len(result.get("segments") or [])
        if window is not None:
            window.push({"type": "done", "segments": count})
        _print_live_result(result, i18n)

    def cleanup() -> None:
        with lock:
            if state["cleaned"]:
                return
            state["cleaned"] = True
            svc = state["service"]
            state["service"] = None
        if svc is not None:
            try:
                result = svc.stop(finalize=True)
                _print_live_result(result, i18n)
            except Exception as exc:
                print(f"[error] {exc}", file=sys.stderr, flush=True)
            finally:
                try:
                    svc.close()
                except Exception:
                    pass

    def on_start() -> None:
        threading.Thread(target=do_start, name="amika-tray-start", daemon=True).start()

    def on_stop() -> None:
        threading.Thread(target=do_stop, name="amika-tray-stop", daemon=True).start()

    def on_language(_code: str) -> None:
        if window is not None:
            window.push({"type": "language"})

    def on_open() -> None:
        if window is not None:
            window.show()

    def on_settings() -> None:
        _open_settings_window(getattr(args, "config", None))

    def on_quit() -> None:
        cleanup()
        comp = state.get("companion")
        if comp is not None:
            try:
                comp.stop()
            except Exception:
                pass
            state["companion"] = None
        if window is not None:
            window.close()

    tray.on_open = on_open
    tray.on_start = on_start
    tray.on_stop = on_stop
    tray.on_language = on_language
    tray.on_settings = on_settings
    tray.on_companion = on_companion
    tray.on_quit = on_quit
    try:
        tray.build_menu()
    except TrayUnavailable as exc:
        print(f"无法启动托盘：{exc}", file=sys.stderr)
        if window is not None:
            window.close()
        return 2

    tray_thread = threading.Thread(target=tray.run, name="amika-tray", daemon=True)
    tray_thread.start()

    if window is not None:
        try:
            window.run()
        finally:
            cleanup()
            try:
                if tray._icon is not None:
                    tray._icon.stop()
            except Exception:
                pass
    else:
        try:
            while tray_thread.is_alive():
                tray_thread.join(timeout=0.5)
        except KeyboardInterrupt:
            pass
        finally:
            cleanup()
    return 0
