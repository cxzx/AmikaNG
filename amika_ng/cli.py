"""命令行入口：

  python -m amika_ng doctor            自检：硬件、显存预算、模型目录、降级阶梯
  python -m amika_ng models            查看自研本地模型池
  python -m amika_ng serve             启动网关（OpenAI + Ollama 兼容，供任意本地客户端使用）
  python -m amika_ng chat "你好"        直接用当前配置对话测试
  """
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path

from . import __version__
from .backends.amika_pool import LocalAmikaPool
from .config import load_config, default_config_path
from .gateway import create_server
from .hardware import HardwareProfile, detect_hardware
from .router import ProviderRouter, RouterError
from .i18n import I18n
from .interpret.pipeline import OfflineInterpreter, build_router as build_interpret_router, build_store, runtime_status
from .interpret.live import LiveService, sources_from_arg


def _setup_logging(verbose: bool = False) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


def _print_hardware(hw: HardwareProfile) -> None:
    print("【硬件】")
    print(f"  CPU 线程: {hw.cpu_threads}")
    if hw.ram_total_mb > 0:
        print(f"  内存: 可用 {hw.ram_available_mb:.0f} MB / 共 {hw.ram_total_mb:.0f} MB")
    if not hw.gpus:
        print("  GPU: 未检测到（语言模型将纯 CPU 运行）")
    for g in hw.gpus:
        kind = {"discrete": "独显", "integrated": "集显"}.get(g.kind, "未知类型")
        extra = ""
        if g.vram_total_mb > 0:
            extra = f"显存 {g.vram_total_mb:.0f} MB"
            if g.vram_free_mb and g.vram_free_mb != g.vram_total_mb:
                extra += f"（可用 {g.vram_free_mb:.0f} MB）"
        print(f"  GPU: [{kind}] {g.name} | {extra or '显存未知'} | {g.vendor} | 来源 {g.source or '?'}")
    if hw.npus:
        for n in hw.npus:
            print(f"  NPU: {n.name} | {n.vendor} | 推理运行时 {n.runtime} | 来源 {n.source or '?'}")
    else:
        print("  NPU: 未检测到（语言模型按 独显 → CPU 顺序使用）")
    vgpu = hw.vision_gpu()
    if vgpu is not None:
        print(f"  【眼睛/视觉】默认关闭；开启后自动跑集显：{vgpu.name}，推荐后端 {hw.vision_backend_hint()}")
    else:
        print("  【眼睛/视觉】默认关闭；未检测到集显，开启时走 CPU 兜底")
    print()


def _print_models(pool: LocalAmikaPool) -> None:
    st = pool.status()
    print(f"【自研本地模型】{st.get('active_model')} | 引擎: {st.get('engine')}")
    print("  Amika-Super + NumPy 主核；不再使用 llama.cpp / GGUF。")
    print()


def _build_local_pool(config: dict, hw: HardwareProfile, loader=None) -> LocalAmikaPool:
    sc = dict(config.get("supermode") or {})
    return LocalAmikaPool("local", sc, hardware=hw, full_config=config)

def cmd_service(args) -> int:
    """把 AmikaNG 写入 Windows 后台进程：系统服务（管理员）/ 当前用户登录自启动。"""
    from . import service
    action = args.action
    if action == "run":
        return service.run_service()
    if action == "status":
        print(service.format_status(service.service_status()))
        return 0
    if action == "install-autostart":
        res = service.install_autostart(args.python, None, prefer_service=not args.user_only,
                                        start=not args.no_start)
        mode = res.get("mode")
        if mode == "service" and res.get("ok"):
            service.unregister_user_autostart()      # 系统服务优先，移除用户登录项避免双开
            print(f"✓ 已把 AmikaNG 写入 Windows 系统服务（开机自动启动，后台常驻网关）：{res.get('bin_path')}")
            if res.get("started"):
                print("  ✓ 服务已启动：http://127.0.0.1:5800")
            return 0
        if mode == "user_autostart" and res.get("ok"):
            print("✓ 已把 AmikaNG 写入当前用户登录自启动（登录后后台静默运行托盘 + 网关 + 实时同传）")
            print(f"  自启动命令: {res.get('command')}")
            print("  提示：如需注册为开机即启动的 Windows 系统服务，请以管理员身份运行 python -m amika_ng service install")
            return 0
        print(f"✗ 写入 Windows 后台进程失败: {res.get('error')}")
        return 2
    if action == "uninstall-autostart":
        a = service.uninstall_service()
        b = service.unregister_user_autostart()
        ok = bool(a.get("ok") and b.get("ok"))
        print("✓ 已移除 AmikaNG 的 Windows 服务与登录自启动" if ok else f"✗ 移除失败: {a} / {b}")
        return 0 if ok else 2
    if action == "install":
        if not service.is_admin():
            print("✗ 注册 Windows 系统服务需要管理员权限：请右键以管理员身份运行终端后重试")
            return 3
        res = service.install_service(args.python, None, start=not args.no_start)
        if res.get("ok"):
            service.unregister_user_autostart()
            print(f"✓ Windows 服务 {service.SERVICE_NAME} 已注册（开机自动启动）: {res.get('bin_path')}")
            if res.get("started"):
                print("  ✓ 服务已启动：http://127.0.0.1:5800")
            else:
                print("  提示：服务尚未确认启动，可运行 python -m amika_ng service status 查看")
            return 0
        print(f"✗ 注册 Windows 服务失败: {res.get('error')}")
        return 2
    if action == "uninstall":
        res = service.uninstall_service()
        print("✓ 已卸载 Windows 服务 AmikaNG" if res.get("ok") else f"✗ 卸载失败: {res}")
        return 0 if res.get("ok") else 2
    if action == "start":
        res = service.start_service()
        print("✓ 服务已启动" if res.get("ok") else f"✗ 启动失败: {res.get('output')}")
        return 0 if res.get("ok") else 2
    if action == "stop":
        res = service.stop_service()
        print("✓ 服务已停止" if res.get("ok") else f"✗ 停止失败: {res.get('output')}")
        return 0 if res.get("ok") else 2
    print(f"未知操作: {action}")
    return 2


def cmd_tune(args) -> int:
    """自动检测电脑配置并调优 config.json（安装程序释放文件后会自动调用）。"""
    from .tuning import apply_tuning
    if args.config:
        root = Path(args.config).resolve().parent
    elif os.environ.get("AMIKA_NG_CONFIG"):
        root = Path(os.environ["AMIKA_NG_CONFIG"]).resolve().parent
    else:
        root = Path.cwd()
    report = apply_tuning(root, dry_run=bool(args.dry_run), log=None if args.json else print)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def _copilot_provider(config: dict):
    """找到（或 None）配置里的 Microsoft Copilot provider 字典。"""
    for p in config.get("providers") or []:
        if isinstance(p, dict) and (p.get("name") == "copilot" or
                                    str(p.get("type") or "").lower() in ("copilot", "edge_copilot", "ms_copilot")):
            return p
    return None


def cmd_copilot(args) -> int:
    """Microsoft Copilot（自研直连引擎，内置在 AmikaNG 进程里，不依赖 Edge / 浏览器）：
    status / login / poll / logout / ask / close。"""
    from .backends import copilot_edge as ce
    config = load_config(args.config)
    action = args.action
    if action == "status":
        info = ce.copilot_status(None, config)
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        print("【Microsoft Copilot（自研直连引擎 · 内置 AmikaNG 进程 · 不依赖 Edge / 浏览器）】")
        print("  登录方式：OAuth 2.0 设备码（不打开浏览器窗口、不依赖 Edge）")
        print("  对话通道：Copilot 官方 SignalR WebSocket（substrate.office.com，纯标准库直连）")
        print(f"  当前模型：{info.get('model_label')}（{info.get('model')} · tone={info.get('model_tone')}）")
        print("  可选模型：自动（Auto）/ Claude Sonnet 5.5 / Claude Opus 5.5 / Claude Fable 5 / GPT-6.2 Sol / GPT-6.1 Sol"
              "（`copilot models` 查看，`copilot use <模型>` 切换）")
        print(f"  令牌文件：{info.get('token_path')}")
        if info.get("account"):
            print(f"  微软帐号：{info.get('account')}")
        print(f"  登录状态：{info.get('state_label')}")
        if info.get("logged_in"):
            remain = int(info.get("token_remaining_s") or 0)
            print(f"  令牌有效期：剩余约 {max(1, remain // 60)} 分钟（过期自动续期；可续期={'是' if info.get('has_refresh_token') else '否'}）")
        if info.get("pending_login"):
            print(f"  待完成登录：打开 {info.get('verification_uri')} 输入验证码 {info.get('user_code')}，然后运行 `copilot poll`")
        return 0
    if action == "login":
        acct = str(getattr(args, "account", None) or "").strip()
        if acct:
            provs = config.get("providers") or []
            cop = next((p for p in provs if isinstance(p, dict) and (
                p.get("name") == "copilot" or str(p.get("type") or "").lower() in ("copilot", "edge_copilot", "ms_copilot"))), None)
            if cop is None:
                cop = {"name": "copilot", "type": "copilot", "enabled": True, "profile_dir": "data/copilot"}
                config.setdefault("providers", []).append(cop)
            cop["account"] = acct
            try:
                if config.get("_config_path"):
                    from .settings_ui import save_config_file
                    save_config_file(config, config["_config_path"])
                print(f"✓ 已把微软帐号 {acct} 写入配置")
            except Exception as exc:
                print(f"[提示] 保存帐号到配置失败：{exc}", file=sys.stderr)
        res = ce.open_login_window(None, config, wait_ready_s=0.0, account=acct)
        if not res.get("ok"):
            print(f"✗ 申请登录验证码失败：{res.get('error')}")
            return 2
        code = res.get("user_code") or ""
        uri = res.get("verification_uri") or "https://www.microsoft.com/link"
        mins = max(1, int(round(float(res.get("expires_in") or 900) / 60.0)))
        print(f"① 打开 {uri}")
        print(f"② 输入验证码：{code}")
        print(f"③ 用你的微软帐号登录并确认授权（{mins} 分钟内有效）")
        print("登录全程在 AmikaNG 进程内完成，不会打开任何浏览器窗口，无需 Edge。")
        if args.wait and float(args.wait) > 0:
            print(f"正在等待登录完成（最多 {int(float(args.wait))} 秒）…", flush=True)
            deadline = time.time() + float(args.wait)
            interval = max(2.0, float(res.get("interval") or 5))
            while time.time() < deadline:
                time.sleep(min(interval, 5.0))
                out = ce.copilot_poll_login(None, config)
                if out.get("state") == "ready":
                    print(f"✓ 已登录 Microsoft Copilot（帐号：{out.get('account') or acct}）；现在可以直接 copilot ask 或作为 AI 接口使用")
                    return 0
                if not out.get("ok"):
                    print(f"✗ 登录未完成：{out.get('error')}")
                    return 2
            print("等待超时：登录可能尚未完成，可运行 `python -m amika_ng copilot poll` 再查一次")
            return 1
        print("完成微软页面上的登录后，运行 `python -m amika_ng copilot poll` 或 `copilot status` 查看结果。")
        return 0
    if action == "poll":
        res = ce.copilot_poll_login(None, config)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 2
        st = res.get("state")
        if st == "ready":
            print(f"✓ 已登录 Microsoft Copilot（帐号：{res.get('account') or ''}）")
            return 0
        if st == "signing_in":
            print(f"仍在等待登录完成：打开 {res.get('verification_uri')} 输入验证码 {res.get('user_code')}")
            return 0
        if st == "no_pending":
            print("没有进行中的设备码登录；请先运行 `python -m amika_ng copilot login`")
            return 0
        print(f"✗ {res.get('error')}")
        return 2
    if action == "logout":
        res = ce.copilot_sign_out(None, config)
        print(json.dumps(res, ensure_ascii=False, indent=2) if args.json else
              ("✓ 已退出 Copilot 登录并删除本地保存的令牌（下次需要重新点『登录此微软帐号』）" if res.get("ok") else f"✗ 退出失败：{res.get('error')}"))
        return 0 if res.get("ok") else 2
    if action == "models":
        rows = ce.copilot_model_list()
        if args.json:
            print(json.dumps({"current": ce.normalize_model_id(_copilot_provider(config).get("model")), "models": rows},
                             ensure_ascii=False, indent=2))
            return 0
        cur_id = ce.normalize_model_id(_copilot_provider(config).get("model"))
        cur_st = ce.copilot_status(None, config)
        print("【Microsoft Copilot 可选模型（与 Office Copilot 模型选择器一致）】")
        print(f"  当前模型：{cur_st.get('model_label')}（{cur_id}）")
        for m in rows:
            mark = "●" if m["id"] == cur_id else "○"
            route = "付费场景 Premium" if str(m.get("scenario", "")).endswith("PaidCopilot") else (
                "免费消费者版默认场景" if m["id"] == "auto" else "随订阅包含场景 Starter")
            print(f"  {mark} {m['id']:<18} {m['display']:<18} 供应商={m['vendor']:<9} tone={m['tone']:<28} {route}"
                  + ("  [使用 Copilot 点数]" if m.get("credits") else ""))
            print(f"      {m['desc']}")
        print("切换：`copilot use <模型 id 或名称>`（如 `copilot use claude-opus-5.5`、`copilot use 自动`），"
              "或在设置中心『AI 接口 → Microsoft Copilot → 模型』下拉选择并保存。")
        return 0
    if action == "use":
        from .backends.copilot_direct import copilot_model_list
        raw = " ".join(getattr(args, "message", None) or []).strip()
        if not raw:
            print("用法：copilot use <模型 id 或名称>（copilot models 查看可选模型）")
            return 2
        mid = ce.normalize_model_id(raw)
        valid_ids = {m["id"] for m in copilot_model_list()}
        auto_words = ("auto", "automatic", "copilot", "m365-copilot", "magic", "自动", "默认", "自动（auto）", "自动（Auto）")
        if raw.strip().lower() not in auto_words and mid == "auto":
            # 明确输入了无法识别的名字时，不静默改成自动
            print(f"✗ 不认识的模型：{raw}（运行 `copilot models` 查看可选模型）")
            return 2
        if mid not in valid_ids:
            print(f"✗ 不认识的模型：{raw}（运行 `copilot models` 查看可选模型）")
            return 2
        provs = config.setdefault("providers", [])
        cop = _copilot_provider(config)
        if cop is None:
            cop = {"name": "copilot", "type": "copilot", "enabled": True, "profile_dir": "data/copilot"}
            provs.append(cop)
        cop["model"] = mid
        if config.get("_config_path"):
            try:
                from .settings_ui import save_config_file
                save_config_file(config, config["_config_path"])
            except Exception as exc:
                print(f"[提示] 保存模型到配置失败：{exc}", file=sys.stderr)
        info = ce.model_info(mid)
        print(f"✓ 已切换 Microsoft Copilot 模型：{info['label']}（{mid} · tone={info['tone']}）")
        if info.get("scenario"):
            print(f"  通道场景：scenario={info['scenario']} · licenseType={info['license_type']}"
                  + ("（使用 Copilot 点数）" if info.get("credits") else ""))
        else:
            print("  通道场景：沿用默认免费消费者版参数")
        print("  可用性取决于该微软帐号实际拥有的 Copilot 权益；可用 `copilot ask \"你好\"` 或设置中心『测试对话』验证。")
        return 0
    if action == "import-login":
        print("直连引擎不依赖 Edge 浏览器：请直接运行 `python -m amika_ng copilot login` 用设备码登录")
        return 0
    if action == "ask":
        prompt = " ".join(args.message) if args.message else "请只回复一句话：你好，我是 Microsoft Copilot"
        try:
            text = ce.ask(None, config, prompt, model=getattr(args, "model", None))
        except Exception as exc:
            print(f"✗ Microsoft Copilot 调用失败：{type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        print(text)
        return 0
    if action == "close":
        print("✓ 直连引擎直接内置在 AmikaNG 进程里，没有浏览器/后台进程需要关闭")
        return 0
    print(f"未知操作: {action}")
    return 2


def cmd_doctor(args) -> int:
    config = load_config(args.config)
    hw = detect_hardware()
    if getattr(args, "json", False):
        st = runtime_status(config)
        out = {"version": __version__,
               "config_path": config.get("_config_path") or default_config_path(),
               "hardware": hw if isinstance(hw, dict) else str(hw),
               "providers": config.get("providers") or [],
               "runtime": st}
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    print(f"AmikaNG {__version__} 自检")
    print(f"配置文件: {config.get('_config_path') or default_config_path()}")
    print()
    _print_hardware(hw)

    pool = _build_local_pool(config, hw)
    _print_models(pool)

    print("【推理后端顺序】")
    for item in config.get("providers") or []:
        ptype = item.get("type") or "amika_super"
        target = item.get("base_url") or "自研 NumPy 主核"
        print(f"  - {item.get('name') or ptype} ({ptype}) → {target}")
    print()

    st = runtime_status(config)
    locale_cfg = (config.get("ui") or {}).get("locale", "auto")
    i18n = I18n(locale_cfg)
    print("【界面语言】")
    print(f"  配置: {locale_cfg} → 当前使用: {i18n.locale}（{i18n.t('app.tagline')}）")
    print()
    print("【离线同传】")
    print(f"  whisper.cpp: {'✓' if st['asr_binary_exists'] else '✗'} {st['asr_binary']}")
    print(f"  标准模型:    {'✓' if st['asr_model_exists'] else '✗'} {st['asr_model']}")
    print(f"  高精度模型:  {'✓' if st['asr_model_high_exists'] else '✗'} {st['asr_model_high']}")
    print(f"  Piper TTS:   {'开启' if st['tts_enabled'] else '关闭'} | 可执行文件 {'✓' if st['tts_binary_exists'] else '✗'}")
    print(f"  长期记忆库:  {st['memory_db']} {'(已存在)' if st['memory_db_exists'] else '(首次使用时创建)'}")
    print("  LLM 引擎:    ✓ Amika-Super 自研超模型（NumPy/ndarray，无 llama.cpp / GGML）")
    from .interpret.capture import device_summary
    dev = device_summary()
    mic = next((d for d in dev["inputs"] if d.is_default), dev["inputs"][0] if dev["inputs"] else None)
    loop = next((d for d in dev["loopbacks"] if d.is_default), dev["loopbacks"][0] if dev["loopbacks"] else None)
    print(f"  音频采集:    麦克风 {'✓ ' + mic.name if mic else '✗ 未找到'} | "
          f"系统内录 {'✓ ' + loop.name if loop else '✗ 未找到'}")
    for err in dev["errors"]:
        print(f"    [!] {err}")
    print()
    print("【环境完整性】")
    try:
        from .bootstrap import env_summary, inspect_environment
        comps = inspect_environment(config=config)
        ok_n, total, missing, missing_opt = env_summary(comps)
        print(f"  必需组件: {ok_n}/{total} 就绪" + (" ✓" if not missing else ""))
        for c in missing:
            line = f"  ✗ {c.title}: {c.detail}"
            if c.hint:
                line += f"  → {c.hint}"
            print(line)
        if missing_opt:
            print("  可选未装: " + "、".join(c.title for c in missing_opt))
        if missing:
            print("  提示: 运行 python -m amika_ng setup 可自动检测并安装缺失环境（python -m amika_ng run 启动时也会自动补齐）")
    except Exception as exc:
        print(f"  [warn] 环境检测失败: {type(exc).__name__}: {exc}")
    print()
    print("【0.7.0 能力模块】")
    try:
        from .backends import npu
        nst = npu.status(config)
        print(f"  NPU 推理: {'✓ ' + ', '.join(n.get('name', '') for n in (nst.get('npus') or [])) if nst.get('available') else '未检测到（自动回退 DirectML/CPU）'}")
    except Exception as exc:
        print(f"  NPU 推理: [warn] {type(exc).__name__}: {exc}")
    try:
        from .interpret.capture import list_input_devices, list_loopback_devices
        ins = list_input_devices()
        outs = list_loopback_devices()
        w = next((d for d in ins if str(d.id).startswith("wasapi:")), None)
        wl = next((d for d in outs if str(d.id).startswith("wasapi:")), None)
        print(f"  自研 WASAPI: 麦克风 {'✓ ' + w.name if w else '✗'} | 回环 {'✓ ' + wl.name if wl else '✗'}")
    except Exception as exc:
        print(f"  自研 WASAPI: [warn] {type(exc).__name__}: {exc}")
    try:
        from .interpret.tts_native import WindowsNativeTts
        ns = WindowsNativeTts().status()
        print(f"  自研 Windows TTS: {'✓ ' + ', '.join(ns.get('languages') or []) if ns.get('available') else '✗ 无系统语音'}")
    except Exception as exc:
        print(f"  自研 Windows TTS: [warn] {type(exc).__name__}: {exc}")
    try:
        from .vision import list_cameras
        cams = list_cameras()
        print(f"  视觉模块: 摄像头 {'✓ ' + str(len(cams)) + ' 个（' + cams[0].get('name', '') + '）' if cams else '✗ 未找到'} | 抓屏 GDI ✓")
    except Exception as exc:
        print(f"  视觉模块: [warn] {type(exc).__name__}: {exc}")
    try:
        from .live2d import Live2DCompanion
        print("  Live2D 桌面伙伴: ✓ 自研 GDI 透明置顶窗口可用（python -m amika_ng live2d 启动）")
    except Exception as exc:
        print(f"  Live2D 桌面伙伴: [warn] {type(exc).__name__}: {exc}")
    try:
        from .agent import build_registry
        tools = build_registry(config).names()
        print(f"  工具 Agent: ✓ {len(tools)} 个工具（{', '.join(tools)}）")
    except Exception as exc:
        print(f"  工具 Agent: [warn] {type(exc).__name__}: {exc}")
    print()
    print("下一步: python -m amika_ng run   （一体化启动：网关 + 托盘 + 同传；本地 Ollama 地址：http://127.0.0.1:"
          f"{config.get('server', {}).get('port', 5800)}）")
    return 0


def cmd_models(args) -> int:
    config = load_config(args.config)
    hw = detect_hardware()
    pool = _build_local_pool(config, hw)
    _print_models(pool)
    print("本地推理已完全切换到自研 NumPy 主核；GGUF 模型下载与 llama.cpp 规划均已移除。")
    return 0

def cmd_deps(args) -> int:
    """查看并从程序目录加载内置 Python 依赖（runtime/pydeps）。"""
    from . import runtime_deps
    info = runtime_deps.mount()
    if getattr(args, "json", False):
        print(json.dumps(runtime_deps.status(), ensure_ascii=False, indent=2))
    else:
        print(runtime_deps.format_status(runtime_deps.status()))
    return 0 if info.get("ok", True) else 2


def cmd_settings(args) -> int:
    """打开设置中心（AI 接口 / 本地模型 / 环境自检 / 常规）。--describe 只输出当前设置摘要。"""
    from . import settings_ui
    config = load_config(args.config)
    root = Path(config.get("_config_path")).resolve().parent if config.get("_config_path") else Path.cwd()
    if getattr(args, "describe", False):
        form = settings_ui.form_from_config(config)
        print("【当前设置】")
        if form["mode"] == "api":
            mode_desc = "外部接口 " + form["base_url"] + " / " + form["api_model"]
        elif form["mode"] == "copilot":
            mode_desc = "Microsoft Copilot（自研接入，使用你登录的微软帐号）"
        else:
            mode_desc = "内置自研模型 Amika-Super（NumPy 主核，离线）"
        print(f"  推理后端：{mode_desc}")
        print(f"  本地模型：{((config.get('local') or {}).get('model_id') or '未指定')}（目录 {settings_ui.settings_config_path(root).parent / 'models'}）")
        print(f"  界面语言：{form['language']}；VAD 引擎：{form['vad_engine']}；Windows ML 设备偏好：{form['winml_provider']}")
        try:
            from . import catalog
            rec = catalog.recommend_model(detect_hardware())
            print(f"  按本机配置推荐：{rec['model']['name']}（{rec['model']['size_gb']} GB）—— {rec['reason']}")
        except Exception:
            pass
        print(f"  配置文件：{settings_ui.settings_config_path(root)}")
        return 0
    if not settings_ui.can_open_gui():
        print("当前环境没有图形界面，无法打开设置窗口。可执行：")
        print("  python -m amika_ng settings --describe       查看当前设置")
        print("  python -m amika_ng models --catalog          查看模型目录与推荐")
        print("  python -m amika_ng models --download recommended   按本机配置下载推荐模型")
        print("  python -m amika_ng setup                     自动检测并补齐环境")
        return 2
    return settings_ui.run_settings_ui(root, settings_ui.settings_config_path(root) if args.config else None)


def cmd_serve(args) -> int:
    _setup_logging(args.verbose)
    config = load_config(args.config)
    hw = detect_hardware()
    router = ProviderRouter.from_config(config, hardware=hw)
    host = args.host or config.get("server", {}).get("host", "127.0.0.1")
    port = int(args.port or config.get("server", {}).get("port", 5800))
    server = create_server(router, host, port, config)

    print(f"AmikaNG 大脑网关 {__version__} 已启动")
    print(f"  OpenAI 兼容: http://{host}:{port}/v1   （模型列表 GET /v1/models）")
    print(f"  Ollama 兼容: http://{host}:{port}      （本地 Ollama 客户端地址填这个）")
    print(f"  运行状态:    http://{host}:{port}/v1/status")
    print("  当前模型:    Amika-Super 自研模型（NumPy 主核，无需 GGUF）")
    print("  按 Ctrl+C 停止")
    sys.stdout.flush()

    if args.preload:
        try:
            pool = next((b for b in router.backends if isinstance(b, LocalAmikaPool)), None)
            if pool is not None:
                pool.select_model(pool.model_id, preload=True)
                print("  已预加载自研模型")
        except Exception as exc:
            print(f"  [警告] 预加载失败（首次请求时会自动重试）: {type(exc).__name__}: {exc}")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        server.server_close()
        router.close()
    return 0


def cmd_chat(args) -> int:
    config = load_config(args.config)
    hw = detect_hardware()
    router = ProviderRouter.from_config(config, hardware=hw)
    messages = []
    if args.system:
        messages.append({"role": "system", "content": args.system})
    elif not getattr(args, "no_persona", False):
        try:
            from .selfmodel.persona import PersonaEngine
            sb_cfg = (config.get("superbody") or {})
            eng = PersonaEngine(sb_cfg.get("persona") or "amika")
            messages.append({"role": "system", "content": eng.system_prompt()})
        except Exception:
            pass
    messages.append({"role": "user", "content": " ".join(args.message)})
    kwargs = {"model": args.model, "max_tokens": args.max_tokens, "temperature": args.temperature}
    try:
        if args.stream:
            actual_model = ""
            for chunk in router.stream_chat(messages, **kwargs):
                if chunk.model:
                    actual_model = chunk.model
                if chunk.delta:
                    print(chunk.delta, end="", flush=True)
                if chunk.done and chunk.usage:
                    print(f"\n\n[模型={actual_model} tokens={chunk.usage.get('completion_tokens', 0)}]")
            if not actual_model:
                print()
        else:
            result = router.chat(messages, **kwargs)
            print(result.content)
            print(f"\n[模型={result.model} tokens={result.usage.get('completion_tokens', 0)}]")
    except RouterError as exc:
        print(f"推理失败: {exc}", file=sys.stderr)
        return 2
    finally:
        router.close()
    return 0


def cmd_plan(args) -> int:
    print("llama.cpp / GGUF 显存规划功能已在 0.38.0 移除；本地推理由自研 NumPy 主核直接执行。", file=sys.stderr)
    return 2

def _fmt_clock(seconds) -> str:
    seconds = max(0, int(round(float(seconds or 0))))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def cmd_interpret(args) -> int:
    config = load_config(args.config)
    i18n = I18n((config.get("ui") or {}).get("locale", "auto"))
    store = build_store(config)
    router = build_interpret_router(config)
    try:
        interp = OfflineInterpreter(config, store=store, router=router, i18n=i18n)
        formats = ("md", "docx") if args.docx else ("md",)
        result = interp.transcribe_file(
            args.audio, title=args.title, source_lang=args.source_lang,
            target_lang=args.target_lang, mode=args.mode, speaker=args.speaker or "",
            generate_minutes=not args.no_minutes, export=not args.no_export,
            formats=formats, write_memory=False if args.no_memory else None,
        )
    finally:
        store.close()
        if router is not None:
            router.close()

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    segments = result.get("segments") or []
    if not segments:
        print(result.get("message") or i18n.t("interpret.no_speech"))
        return 0
    print(f"会议 ID: {result['meeting_id']} | 模式: {result['mode']} | "
          f"语言: {result.get('detected_language') or '?'} → {args.target_lang or config['interpret'].get('target_lang')}")
    print(f"模型: {result.get('asr_model')}")
    hp = result.get("high_precision") or {}
    if hp and result.get("mode") in ("high_precision", "hybrid"):
        flags = []
        flags.append("两遍识别 ✓" if hp.get("two_pass") else "两遍识别 ✗（缺高精度模型）")
        flags.append(f"热词 {len(hp.get('hotwords') or [])} 个")
        flags.append(f"自动重译 {'✓' if hp.get('verify') else '✗'}")
        flags.append(f"回译复核 {'✓' if hp.get('back_check') else '✗'}")
        flags.append(f"领域记忆 {'✓' if hp.get('domain_memory') else '✗'}")
        print("高精度模块: " + " | ".join(flags))
    print("-" * 60)
    for seg in segments:
        flags = ""
        if seg.get("important"):
            flags += " ★"
        if seg.get("uncertain"):
            flags += " ?"
        if seg.get("corrected"):
            flags += " ✎"
        print(f"[{_fmt_clock(seg.get('t_start'))}] {seg.get('speaker') or 'Speaker'}{flags}: {seg.get('source_text')}")
        if seg.get("translated_text") and seg.get("translated_text") != seg.get("source_text"):
            print(f"    → {seg.get('translated_text')}")
    minutes = result.get("minutes") or {}
    print("-" * 60)
    if minutes.get("summary"):
        print(f"{i18n.t('minutes.summary')}: {minutes['summary']}")
    for key in ("decisions", "todos", "risks"):
        items = minutes.get(key) or []
        if items:
            print(f"{i18n.t('minutes.' + key)}:")
            for item in items:
                if isinstance(item, dict):
                    print(f"  - {item.get('task', '')} | {item.get('owner', '')} | {item.get('deadline', '')}")
                else:
                    print(f"  - {item}")
    for path in result.get("exports") or []:
        print(i18n.t("interpret.exported", path=path))
    for note in result.get("notes") or []:
        print(f"[note] {note}")
    return 0


def cmd_meetings(args) -> int:
    config = load_config(args.config)
    store = build_store(config)
    try:
        action = args.meetings_action or "list"
        if action == "list":
            rows = store.list_meetings()
            if args.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
                return 0
            if not rows:
                print("（还没有会议记录）")
                return 0
            for r in rows:
                print(f"{r['id']} | {r['started_at']} | {r['title']} | {r['mode']} | {r['segments']} 句 | {r['status']}")
            return 0
        if action == "show":
            if not args.meeting_id:
                print("用法: amika_ng meetings show <meeting_id>", file=sys.stderr)
                return 2
            meeting = store.get_meeting(args.meeting_id)
            if not meeting:
                print(f"找不到会议：{args.meeting_id}", file=sys.stderr)
                return 1
            if args.json:
                print(json.dumps(meeting, ensure_ascii=False, indent=2))
                return 0
            print(f"# {meeting['title']} ({meeting['id']})")
            print(f"状态: {meeting['status']} | 模式: {meeting['mode']} | "
                  f"{meeting['source_lang']} → {meeting['target_lang']}")
            for seg in meeting["segments"]:
                print(f"[{_fmt_clock(seg['t_start'])}] {seg['speaker'] or 'Speaker'}: {seg['source_text']}")
                if seg["translated_text"] and seg["translated_text"] != seg["source_text"]:
                    print(f"    → {seg['translated_text']}")
            if meeting.get("minutes"):
                print("-" * 60)
                print(json.dumps(meeting["minutes"], ensure_ascii=False, indent=2))
            return 0
        if action == "correct":
            # 人工修正闭环：修改某一句原文 / 译文，标记 corrected，并可把修正结果写回术语表
            if not args.meeting_id or args.seq is None:
                print("用法: amika_ng meetings correct <meeting_id> --seq N [--source 原文] [--translated 译文] [--add-glossary]",
                      file=sys.stderr)
                return 2
            meeting = store.get_meeting(args.meeting_id)
            if not meeting:
                print(f"找不到会议：{args.meeting_id}", file=sys.stderr)
                return 1
            seq = int(args.seq)
            seg = next((s for s in meeting["segments"] if int(s["seq"]) == seq), None)
            if seg is None:
                print(f"找不到第 {seq} 句", file=sys.stderr)
                return 1
            new_source = args.source if args.source is not None else seg.get("source_text") or ""
            new_trans = args.translated if args.translated is not None else seg.get("translated_text") or ""
            fields = {"source_text": new_source, "translated_text": new_trans,
                      "corrected": True, "uncertain": False, "confidence": 1.0}
            store.update_segment(args.meeting_id, seq, **fields)
            glossary_written = False
            if args.add_glossary and new_source.strip() and new_trans.strip():
                store.upsert_term(new_source.strip(), new_trans.strip(),
                                  lang=args.lang or meeting.get("target_lang") or "zh-CN")
                glossary_written = True
            if args.json:
                print(json.dumps({"meeting_id": args.meeting_id, "seq": seq, **fields,
                                  "glossary_written": glossary_written}, ensure_ascii=False, indent=2))
            else:
                print(f"已修正 {args.meeting_id} 第 {seq} 句：")
                print(f"  原文: {new_source}")
                print(f"  译文: {new_trans}")
                if glossary_written:
                    print("  已写回术语表，下次同场景翻译会自动使用该译法。")
            return 0
    finally:
        store.close()
    return 0


def cmd_calibrate(args) -> int:
    """离线同传校准评测：真实 whisper.cpp 识别 + 本地 LLM 翻译，统计准确率与关键信息保真率。"""
    from .interpret.calibrate import evaluate_manifest, render_report, write_report
    config = load_config(args.config)
    store = build_store(config)
    router = None if args.no_llm else build_interpret_router(config)
    try:
        report = evaluate_manifest(
            config, args.manifest, mode=args.mode, target=args.target,
            use_llm=not args.no_llm, only=args.case, store=store, router=router,
            log=None if args.json else (lambda m: print(m, flush=True)),
        )
    finally:
        store.close()
        if router is not None:
            router.close()
    s = report["summary"]
    if not args.no_save:
        json_path, md_path = write_report(report, config)
        s["report_json"] = str(json_path)
        s["report_md"] = str(md_path)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_report(report))
        if not args.no_save:
            print(f"报告已保存：{s['report_md']}")
            print(f"           {s['report_json']}")
    if args.strict and not s["passed"]:
        return 3
    return 0


def cmd_languages(args) -> int:
    """列出离线同传支持的全部语言（whisper 100 种 / 翻译提示词 / Piper 语音目录）。"""
    from .interpret.languages import (PIPER_VOICES, describe_languages, language_choices,
                                      language_info, to_bcp47)
    choices = language_choices()
    if args.json:
        rows = []
        for code, _label in choices:
            info = language_info(code)
            rows.append({**info, "asr": True, "translate": True,
                         "tts_catalog": bool(info.get("tts"))})
        print(json.dumps({"count": len(rows), "piper_catalog": len(PIPER_VOICES), "languages": rows},
                         ensure_ascii=False, indent=2))
        return 0
    print(f"离线同传语言支持：ASR（whisper.cpp）{len(choices)} 种；翻译提示词覆盖全部 {len(choices)} 种；"
          f"Piper 语音目录 {len(PIPER_VOICES)} 种（可继续按需扩展）。")
    print("说明：识别用 `-l auto` 会自动判断语种；翻译与 TTS 用 BCP-47 代码（如 zh-CN / en-US / ru-RU）。")
    print("-" * 60)
    print(describe_languages([to_bcp47(c) for c, _ in choices]))
    print("-" * 60)
    print("Piper 语音建议（HuggingFace rhasspy/piper-voices）：")
    for c, v in sorted(PIPER_VOICES.items()):
        print(f"  {c:<4} {v['voice']}")
    return 0


def cmd_memory(args) -> int:
    config = load_config(args.config)
    i18n = I18n((config.get("ui") or {}).get("locale", "auto"))
    store = build_store(config)
    try:
        action = args.memory_action
        if action == "add":
            if not args.value:
                print("用法: amika_ng memory add \"内容\" [--title 标题] [--kind note]", file=sys.stderr)
                return 2
            mem_id = store.add_memory(args.value, title=args.title or "", kind=args.kind or "note",
                                      tags=args.tags or "")
            print(i18n.t("memory.added", id=mem_id))
            return 0
        if action == "list":
            rows = store.list_memories(kind=args.kind, include_archived=args.include_archived)
            if not rows:
                print(i18n.t("memory.empty"))
                return 0
            for m in rows:
                mark = " [已归档]" if m["archived"] else ""
                print(f"#{m['id']} [{m['kind']}]{mark} {m['title']} | {m['content'][:80]}")
            return 0
        if action == "search":
            rows = store.search(args.value or "", k=args.k or 8, kind=args.kind)
            if not rows:
                print(i18n.t("memory.search_hint"))
                return 0
            for m in rows:
                print(f"#{m['id']} score={m['score']} [{m['kind']}] {m['title']} | {m['content'][:100]}")
            return 0
        if action == "delete":
            mem_id = int(args.value or 0)
            print(i18n.t("memory.deleted", id=mem_id) if store.delete_memory(mem_id) else i18n.t("memory.not_found", id=mem_id))
            return 0
        if action == "archive":
            mem_id = int(args.value or 0)
            ok = store.archive_memory(mem_id, archived=not args.unarchive)
            key = "memory.unarchived" if args.unarchive else "memory.archived"
            print(i18n.t(key, id=mem_id) if ok else i18n.t("memory.not_found", id=mem_id))
            return 0
        if action == "cleanup":
            count = store.cleanup(days=args.days, archived_only=not args.include_active)
            print(i18n.t("memory.cleaned", count=count))
            return 0
    finally:
        store.close()
    return 0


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


def cmd_setup(args) -> int:
    """环境自检与自动安装（一份清单统一管理全部依赖与运行时）。"""
    from .bootstrap import ensure_environment, format_report_text, root_for_config
    config = load_config(args.config)
    root = root_for_config(config)
    log = (lambda _msg: None) if args.json else (lambda msg: print(msg, flush=True))
    install_model = None
    if args.skip_model:
        install_model = False
    elif args.all:
        install_model = True
    report = ensure_environment(
        root, config,
        auto=not args.check,
        install_optional=bool(args.all),
        install_model=install_model,
        skip_pip=bool(args.skip_pip),
        skip_runtime=bool(args.skip_runtime),
        pip_index=args.pip_index,
        force=bool(args.repair),
        log=log,
    )
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print()
        print(format_report_text(report))
    return 0 if report.ok else 2


def cmd_run(args) -> int:
    """一体化启动（默认命令）：环境自举 → 3D 龙女桌宠主程序（单进程单实例）。

    默认：以桌宠窗口为主界面，AI 助手（对话/工具 Agent/记忆/看屏幕/语音输入/TTS 口型）+ 大脑网关 + 托盘 + 设置
    全部并入同一进程。`--no-pet` 可回退旧的「网关 + 托盘」模式。
    """
    _setup_logging(getattr(args, "verbose", False))
    from .bootstrap import ensure_environment, format_report_text, root_for_config
    config = load_config(args.config)
    root = root_for_config(config)
    if not getattr(args, "no_auto", False):
        print(f"AmikaNG {__version__} 正在自检运行环境…", flush=True)
        report = ensure_environment(root, config, auto=True, install_optional=False, install_model=None, log=print)
        if report.installed:
            print("已自动补齐: " + "、".join(report.installed), flush=True)
        if not report.ok:
            print(format_report_text(report))
            return 2

    if not getattr(args, "no_pet", False):
        from .pet_app import PetApp
        auto_speak = False if getattr(args, "no_speak", False) else None
        app = PetApp(config, args.config, serve_gateway=not getattr(args, "no_gateway", False),
                     start_tray=not getattr(args, "no_tray", False), enable_chat=not getattr(args, "no_chat", False),
                     auto_speak=auto_speak)
        try:
            return app.run()
        except KeyboardInterrupt:
            app.quit()
            app._shutdown()
            return 0

    return _run_legacy(args)


def _run_legacy(args) -> int:
    """旧的一体化模式（--no-pet）：大脑网关 + 托盘 + 实时同传/字幕。"""
    from .bootstrap import root_for_config
    config = load_config(args.config)
    root = root_for_config(config)
    server = None
    router = None
    host = str(config.get("server", {}).get("host") or "127.0.0.1")
    port = int(config.get("server", {}).get("port") or 5800)
    try:
        hw = detect_hardware()
        router = ProviderRouter.from_config(config, hardware=hw)
        server = create_server(router, host, port, config)
        threading.Thread(target=server.serve_forever, name="amika-gateway", daemon=True).start()
        print(f"AmikaNG {__version__} 一体化运行中")
        print(f"  大脑网关: http://{host}:{port}   （OpenAI /v1 + Ollama 兼容，无 WebUI）")
        print(f"  运行状态: http://{host}:{port}/v1/status")
        print("  托盘/字幕: 托盘菜单可开始/停止同传、切换语言、退出")
        sys.stdout.flush()
    except Exception as exc:
        print(f"[警告] 大脑网关未能启动（{type(exc).__name__}: {exc}），继续以托盘/同传模式运行", flush=True)
        if server is not None:
            try:
                server.server_close()
            except Exception:
                pass
            server = None

    try:
        return cmd_tray(argparse.Namespace(config=args.config, no_subtitle=bool(getattr(args, "no_subtitle", False))))
    finally:
        if server is not None:
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
        if router is not None:
            try:
                router.close()
            except Exception:
                pass



def _router_from_config(config: dict):
    hw = detect_hardware()
    return ProviderRouter.from_config(config, hardware=hw)


def cmd_agent(args) -> int:
    from .agent import build_registry, run_agent
    config = load_config(args.config)
    if args.list_tools:
        tools = build_registry(config)
        if args.json:
            print(json.dumps(tools.list(), ensure_ascii=False, indent=2))
        else:
            for t in tools.list():
                print(f"  - {t['name']}: {t['description']}")
        return 0
    if not args.task:
        print("用法: amika_ng agent \"任务描述\" [--model ...] [--max-steps N] [--shell] [--json]", file=sys.stderr)
        return 2
    if args.shell:
        config.setdefault("agent", {})["allow_shell"] = True
    if args.max_steps:
        config.setdefault("agent", {})["max_steps"] = int(args.max_steps)
    task_text = " ".join(args.task)
    if getattr(args, "skill", None):
        task_text = f"/{str(args.skill).strip().lstrip('/')} {task_text}"
    router = _router_from_config(config)
    try:
        def on_step(step):
            if args.json or args.quiet:
                return
            if step.get("type") == "tool":
                print(f"[工具 {step.get('step')}] {step.get('tool')}({json.dumps(step.get('arguments'), ensure_ascii=False)})", file=sys.stderr)
            elif step.get("type") == "error":
                print(f"[错误] {step.get('error')}", file=sys.stderr)
        res = run_agent(config, router, task_text, model=args.model, on_step=on_step)
        if args.json:
            print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        else:
            print(res.answer if res.ok else f"Agent 失败: {res.error}")
            if res.tools_used:
                print(f"\n[调用工具: {', '.join(res.tools_used)} | 模型: {res.model}]")
        return 0 if res.ok else 2
    finally:
        router.close()


def cmd_mic(args) -> int:
    from .interpret.capture import (CaptureError, capture_blocks, list_input_devices, select_device,
                                   ensure_com_initialized)
    from .selfmodel.audio_enhance import AudioEnhancer, analyze_pcm, build_enhancer, DEFAULT_ENHANCE
    config = load_config(args.config)
    acfg = dict((config.get("interpret") or {}).get("audio") or {})
    backend = args.backend or acfg.get("backend") or "auto"
    ensure_com_initialized()
    if args.list:
        devices = list_input_devices(backend)
        rows = [{"name": d.name, "id": d.id,
                 "backend": getattr(d, "backend", "wasapi" if str(d.id).startswith("wasapi:") else ""),
                 "default": d.is_default} for d in devices]
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            for d in devices:
                print(f"{'*' if d.is_default else ' '} {d.name}  [{getattr(d, 'backend', 'wasapi' if str(d.id).startswith('wasapi:') else '')}]  {d.id}")
            if not devices:
                print("未找到麦克风设备")
        return 0
    dev = select_device(list_input_devices(backend), args.device or acfg.get("mic") or "auto", "input")
    if dev is None:
        print("未找到可用麦克风", file=sys.stderr)
        return 2
    stop = threading.Event()
    raw_chunks: list[bytes] = []
    sr = int(acfg.get("sample_rate") or 16000)
    block_ms = int(acfg.get("block_ms") or 100)
    started = time.time()
    try:
        for pcm in capture_blocks(dev, stop, block_ms=block_ms, native_rate=sr):
            raw_chunks.append(pcm)
            if args.seconds and time.time() - started >= args.seconds:
                stop.set()
                break
    except KeyboardInterrupt:
        stop.set()
    except CaptureError as exc:
        print(f"采集失败: {exc}", file=sys.stderr)
        return 2
    raw = b"".join(raw_chunks)
    if not raw:
        print("没有采集到音频", file=sys.stderr)
        return 2
    enhancer = None
    if not args.no_enhance:
        enhancer = build_enhancer(config, source="mic")
    before = analyze_pcm(raw)
    after = analyze_pcm(enhancer.process(raw)) if enhancer is not None else before
    dev_backend = getattr(dev, "backend", "wasapi" if str(dev.id).startswith("wasapi:") else "")
    out = {"device": dev.name, "backend": dev_backend, "seconds": round(len(raw) / (sr * 2), 2),
           "enhanced": enhancer is not None, "before": before, "after": after,
           "stats": enhancer.stats() if enhancer is not None else None}
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"麦克风: {dev.name} [{dev_backend}] | 采集 {out['seconds']} 秒")
        print(f"增强前: RMS {before.get('rms_db', 0):.1f} dB | 峰值 {before.get('peak_db', 0):.1f} dB | 底噪 {before.get('noise_db', 0):.1f} dB | SNR {before.get('snr_db', 0):.1f} dB | 削波 {before.get('clipped', 0)}")
        if enhancer is not None:
            print(f"增强后: RMS {after.get('rms_db', 0):.1f} dB | 峰值 {after.get('peak_db', 0):.1f} dB | 底噪 {after.get('noise_db', 0):.1f} dB | SNR {after.get('snr_db', 0):.1f} dB | 削波 {after.get('clipped', 0)}")
        else:
            print("（已禁用增强：--no-enhance）")
    return 0


def cmd_tts(args) -> int:
    from .interpret.live import build_tts
    from .interpret.tts_native import WindowsNativeTts
    from .interpret.tts import PiperTts, normalize_lang
    from .config import resolve_config_path
    config = load_config(args.config)
    tcfg = dict((config.get("interpret") or {}).get("tts") or {})
    timbre = getattr(args, "timbre", None) or None
    if args.engine:
        tcfg["engine"] = args.engine
    if args.engine == "windows":
        tcfg["enabled"] = True
    if timbre:
        tcfg["voice"] = timbre
    cfg2 = dict(config); cfg2["interpret"] = dict(config.get("interpret") or {}); cfg2["interpret"]["tts"] = tcfg
    native = WindowsNativeTts(cache_dir=resolve_config_path(config, tcfg.get("cache_dir") or "data/tts_cache") if tcfg.get("cache_dir") else None,
                              voices=tcfg.get("native_voices") or None, rate=int(tcfg.get("rate") or 0),
                              voice=timbre)
    if args.list:
        out = {"native": native.status()}
        try:
            piper_bin = resolve_config_path(config, tcfg.get("binary") or "runtime/tts/piper.exe")
            voices = {k: str(resolve_config_path(config, v)) for k, v in (tcfg.get("voices") or {}).items()}
            piper = PiperTts(piper_bin, voices)
            out["piper"] = {"available": any(piper.available(k) for k in voices), "binary": str(piper_bin)}
        except Exception as exc:
            out["piper"] = {"available": False, "error": str(exc)}
        try:
            from .selfmodel.speech import speech_status
            out["selfmodel_speech"] = speech_status()
        except Exception as exc:
            out["selfmodel_speech"] = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            ns = out["native"]
            print(f"自研 Windows TTS: {'✓' if ns.get('available') else '✗'} | 语言: {', '.join(ns.get('languages') or [])}")
            for code, name in (ns.get("voices") or {}).items():
                print(f"  - {code}: {name}")
            print(f"Piper: {'✓' if out['piper'].get('available') else '✗'} {out['piper'].get('binary', '')}")
            sp_st = out.get("selfmodel_speech") or {}
            print(f"自研声学模型: {'✓' if sp_st.get('ok') else '✗'} 参数 {sp_st.get('params')} 权重 {sp_st.get('weights')}")
        return 0
    if not args.text:
        print("用法: amika_ng tts \"要朗读的文字\" [--lang zh-CN] [--voice windows|auto] [--out x.wav] [--play] [--list]", file=sys.stderr)
        return 2
    lang = normalize_lang(args.lang or (config.get("interpret") or {}).get("target_lang") or "zh-CN")
    if args.voice == "native":
        tts = native
    else:
        tcfg["enabled"] = True
        cfg2["interpret"]["tts"] = tcfg
        tts = build_tts(cfg2) or native
    try:
        out_path = Path(args.out).expanduser().resolve() if args.out else None
        path = tts.synthesize(args.text, lang, out_wav=out_path) if out_path else tts.synthesize(args.text, lang)
        info = {"ok": True, "engine": getattr(tts, "name", type(tts).__name__), "lang": lang,
                "timbre": timbre or getattr(tts, "voicebank_voice", "") or "default",
                "audio": str(path), "bytes": Path(path).stat().st_size}
        if args.play:
            tts.speak(args.text, lang)
            info["played"] = True
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"TTS 合成成功: {info['audio']} ({info['bytes']} 字节, 引擎 {info['engine']}, 语言 {lang})")
        return 0
    except Exception as exc:
        print(f"TTS 失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        try:
            tts.close()
        except Exception:
            pass


def cmd_voicebank(args) -> int:
    """自研音色库：list/status/use/compile/import-pack/analyze/process/speak。"""
    from . import voicebank as vb
    config = load_config(args.config)
    action = args.vb_action
    target = args.target or ""
    try:
        if action == "list":
            rows = vb.list_voices(config)
            if args.json:
                print(json.dumps({"voices": rows}, ensure_ascii=False, indent=2))
            else:
                print(vb.format_voices(rows, config=config))
            return 0
        if action == "status":
            out = vb.voicebank_status(config)
        elif action == "use":
            if not target:
                raise ValueError("请提供要切换的音色名称或 id")
            v = vb.set_default_voice(target, config)
            out = {"ok": True, "current": v["id"], "name": v.get("name", v["id"])}
        elif action == "compile":
            if not target or not args.name:
                raise ValueError("compile 需要参考音频路径与 --name")
            out = vb.compile_reference(target, args.name, voice_id=args.voice or args.name,
                                       description=args.description or "", config=config)
        elif action == "import-pack":
            if not target:
                raise ValueError("import-pack 需要 zip 或目录路径")
            out = vb.import_pack(target, config=config, name_prefix=args.prefix or "pack")
        elif action == "analyze":
            if not target:
                raise ValueError("analyze 需要音频路径")
            out = vb.analyze_audio(target)
        elif action == "process":
            if not target or not args.out:
                raise ValueError("process 需要输入音频与 --out")
            out = vb.process_wav(target, args.out, args.voice or vb.default_voice(config) or "longnv", config=config)
        elif action == "speak":
            if not target:
                raise ValueError("speak 需要文本")
            out = vb.apply_to_text_audio(target, args.voice or "longnv", lang=args.lang,
                                          out_path=args.out, config=config)
        elif action == "fusion":
            if not target:
                raise ValueError("fusion 需要文本")
            from . import tts_fusion as tf
            out = tf.synthesize_fusion(target, voice=args.voice, lang=args.lang, style=args.style,
                                       out_path=args.out, config=config, backend=args.backend or "auto",
                                       use_supermodel=not args.no_supermodel)
        else:
            raise ValueError(f"未知音色库操作：{action}")
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        print(f"自研音色库：{out.get('count')} 个音色（内置 {out.get('builtin')}，编译 {out.get('compiled')}），"
              f"当前 {out.get('current_name')} ({out.get('current')})，目录 {out.get('dir')}")
    elif action == "use":
        print(f"已切换默认音色：{out.get('name')} ({out.get('current')})")
    elif action == "compile":
        v = out.get("voice") or {}
        print(f"已编译参考音色：{v.get('name')} ({v.get('id')}) → {out.get('file')}")
        a = out.get("analysis") or {}
        print(f"  分析：基频 {a.get('f0_hz')}Hz 时长 {a.get('duration_s')}s 亮度 {a.get('zcr')} 低频比 {a.get('low_ratio')} 高频比 {a.get('high_ratio')}")
    elif action == "import-pack":
        print(f"语音包导入完成：{out.get('pack')} | 元数据名称 {out.get('names_found')} 个 | 生成音色 {len(out.get('created') or [])} 个")
        for v in out.get("created") or []:
            print(f"  - {v['id']} · {v['name']} [{v['source']}]")
        if out.get("opaque_dat"):
            print(f"  说明：{out['opaque_dat']} 个第三方专有 .dat 未解码/未复制，仅使用其听感分类映射自研参数。")
    elif action == "analyze":
        print(f"音频分析：基频 {out.get('f0_hz')}Hz 时长 {out.get('duration_s')}s 过零率 {out.get('zcr')} "
              f"低频比 {out.get('low_ratio')} 高频比 {out.get('high_ratio')}")
    elif action == "fusion":
        sm = out.get("supermodel") or {}
        print(f"自研融合 TTS：{out.get('audio')} | 音色 {out.get('voice_name')} ({out.get('voice')}) | 风格 {out.get('style')} | "
              f"规划器 {out.get('planner')} | 超模型前端 {'已参与' if sm.get('used') else '规则回退'}")
    else:
        print(f"完成：{out.get('audio') or out.get('text') or out}")
    return 0


def cmd_lingua(args) -> int:
    """多语言 / 方言识别与同传文本增强（0.25.0）。"""
    from . import lingua_boost as lb
    config = load_config(args.config)
    text = " ".join(args.text or []).strip() or getattr(args, "text_value", "") or ""
    action = args.lingua_action
    if action == "status":
        out = lb.lingua_status()
    elif action == "detect":
        out = lb.detect_language(text, hint=args.hint)
    elif action == "dialect":
        out = lb.detect_dialect(text)
    elif action == "enhance":
        out = lb.enhance_transcript(text, detected_lang=args.hint or "auto", config=config)
    else:
        raise ValueError(f"未知操作：{action}")
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        print(f"多语言增强：支持 {out.get('languages')} 个语种 + {out.get('dialects')} 类中国方言")
        print("方言：" + "、".join(d["name"] for d in out.get("dialect_list") or []))
        for s in out.get("strategies") or []:
            print(f"  - {s}")
        print(f"边界：{out.get('accuracy_boundary')}")
    elif action == "detect":
        print(f"语种：{out.get('lang_name')} ({out.get('lang')}) 置信度 {out.get('confidence')} "
              f"方言：{out.get('dialect_name') or '无'} 脚本：{out.get('script')}")
    elif action == "dialect":
        print(f"方言：{out.get('name') or '未命中'} ({out.get('dialect') or '—'}) 置信度 {out.get('confidence')} 特征词：{', '.join(out.get('hits') or []) or '无'}")
    else:
        print(f"增强结果：{out.get('text')}")
        if out.get("applied"):
            print("  应用规则：" + "；".join(out.get("applied") or []))
        print(f"  语种：{out.get('lang_name') or out.get('lang')} 方言：{out.get('dialect_name') or '无'} "
              f"置信度：{out.get('confidence')} 需复核：{out.get('needs_review')}")
    return 0


def cmd_vision(args) -> int:
    from .vision import VisionModule, list_cameras
    config = load_config(args.config)
    if args.list_cameras:
        cams = list_cameras()
        if args.json:
            print(json.dumps(cams, ensure_ascii=False, indent=2))
        else:
            for c in cams:
                print(f"[{c.get('index')}] {c.get('name')} {c.get('width', '')}x{c.get('height', '')} ({c.get('id', '')})")
            if not cams:
                print("未找到摄像头")
        return 0
    if args.image:
        try:
            from . import vision_engine as ve
            try:
                from .config import config_base_dir
                base_dir = str(config_base_dir(config))
            except Exception:
                base_dir = None
            ocr_langs = (config.get("vision") or {}).get("ocr_langs") if isinstance(config.get("vision"), dict) else None
            res = ve.analyze_image(args.image, base_dir=base_dir, ocr_langs=ocr_langs)
        except Exception as exc:
            print(f"图文识别失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if args.json else ve.format_analysis(res))
        return 0 if res.get("ok") else 2
    vm = VisionModule(config)
    image_path = args.image or None
    try:
        if image_path:
            desc = vm.describe(source="screen", image_path=image_path)
        elif args.camera:
            frame = vm.grab_camera(args.index)
            if args.out:
                frame.save_bmp(args.out)
            from .vision import analyze_frame, describe_stats
            stats = analyze_frame(frame)
            desc = {"ok": True, "source": "camera", "text": describe_stats(stats), "stats": stats,
                    "width": frame.width, "height": frame.height}
        else:
            frame = vm.grab_screen()
            if args.out:
                frame.save_bmp(args.out)
            from .vision import analyze_frame, describe_stats
            stats = analyze_frame(frame)
            desc = {"ok": True, "source": "screen", "text": describe_stats(stats), "stats": stats,
                    "width": frame.width, "height": frame.height}
    except Exception as exc:
        print(f"视觉模块失败: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(desc, ensure_ascii=False, indent=2, default=str))
    else:
        print(desc.get("text") or desc)
    return 0


def cmd_live2d(args) -> int:
    from .live2d import Live2DCompanion
    config = load_config(args.config)
    if getattr(args, "list_actions", False):
        from .live2d import ACTIONS, ACTION_LABELS
        print(json.dumps({"actions": [{"id": a, "label": ACTION_LABELS.get(a, a)} for a in ACTIONS]},
                         ensure_ascii=False, indent=2))
        return 0
    if getattr(args, "demo", False):
        st = {"state": "idle", "expression": "neutral", "actions": ["wave", "dance", "sit", "sleep", "eat", "jump"]}
        print(json.dumps(st, ensure_ascii=False))
        return 0
    l2 = config.setdefault("live2d", {})
    if getattr(args, "renderer", None):
        l2["renderer"] = args.renderer
    if getattr(args, "width", None):
        l2["width"] = int(args.width)
    if getattr(args, "height", None):
        l2["height"] = int(args.height)
    if getattr(args, "no_roam", False):
        l2["roam"] = False
    comp = Live2DCompanion(config)
    if not comp.start(timeout=8.0):
        print(f"龙女桌宠启动失败: {comp.status().get('error')}", file=sys.stderr)
        return 2
    st = comp.status()
    rend = st.get("renderer") or {}
    print(f"AmikaNG 龙女桌宠已启动 hwnd={comp.hwnd} 渲染={rend.get('engine') or st.get('style')} "
          f"（拖动移动，单击摸头，Ctrl+拖动旋转，滚轮缩放，双击/右键菜单，关闭窗口退出）")
    if args.action:
        if not comp.do_action(args.action):
            print(f"未知动作: {args.action}（可用 --list-actions 查看）", file=sys.stderr)
    if args.say:
        comp.say(args.say, duration=max(2.0, float(args.duration or 4.0)))
    try:
        if args.seconds:
            time.sleep(float(args.seconds))
        else:
            while comp.hwnd:
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        comp.stop()
    return 0


def cmd_attach(args) -> int:
    """文件上传：add(本地文件/目录/链接/data URL) / list / text / remove / doctor。"""
    from . import attachments as att
    config = load_config(args.config)
    action = args.at_action
    as_json = bool(getattr(args, "json", False))
    targets = list(getattr(args, "target", []) or [])
    try:
        if action in ("add", "import"):
            if not targets:
                raise att.AttachmentError("请提供要上传的文件路径、目录或链接")
            results = [att.ingest(config, t, title=args.title, note=getattr(args, "note", None) or "") for t in targets]
            out = {"results": results}
            if len(results) == 1:
                out = {**results[0], "results": results}
        elif action == "doctor":
            out = att.doctor(config, install=bool(getattr(args, "install", False)),
                             log=None if as_json else (lambda m: print(m, file=sys.stderr)))
        elif action == "list":
            out = {"attachments": att.list_attachments(config, limit=args.limit or 50,
                                                        kind=getattr(args, "kind", None))}
        elif action == "text":
            if not targets:
                raise att.AttachmentError("请提供附件 id（先用 attach list 查看）")
            aid = targets[0]
            out = {"id": aid, "text": att.read_text(config, aid, max_chars=getattr(args, "chars", None))}
        elif action == "remove":
            if not targets:
                raise att.AttachmentError("请提供附件 id（先用 attach list 查看）")
            out = {"id": targets[0], "removed": att.remove_attachment(config, targets[0])}
        else:
            raise att.AttachmentError(f"未知操作: {action}")
    except att.AttachmentError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    if action in ("add", "import"):
        for rec in out.get("results", []):
            print(att.format_reply(rec))
        return 0 if all(r.get("ok") for r in out.get("results", [])) else 1
    if action == "list":
        items = out.get("attachments") or []
        print(f"附件库共 {len(items)} 个（显示最近 {args.limit or 50}）：")
        for it in items:
            print(f"  {it.get('id')}  [{it.get('kind')}]  {it.get('name')}  {it.get('size', 0) // 1024} KB  {it.get('chars', 0)} 字  {it.get('created')}")
    elif action == "text":
        print(out.get("text") or "（该附件没有可显示的正文，可能为图片/音视频/二进制文件）")
    elif action == "remove":
        print(("已删除: " if out.get("removed") else "未找到: ") + str(out.get("id")))
    elif action == "doctor":
        print(f"上传/文档解析组件自检（共 {out.get('checked')} 项）：可用 {len(out.get('ok') or [])} 项")
        for it in out.get("installed") or []:
            print(f"  + 已自动安装: {it}")
        for it in out.get("missing") or []:
            print(f"  - 缺少: {it.get('feature')} ({it.get('pip')}) → 可运行 `amika-ng attach doctor --install` 自动安装")
        for it in out.get("failed") or []:
            print(f"  ! 失败: {it.get('feature')} ({it.get('pip')}) {it.get('error')}")
        print("结论：" + ("全部可用" if out.get("ready") else "存在缺失项（图片/文本/音视频/压缩包不受影响）"))
    return 0


def cmd_storage(args) -> int:
    """磁盘探测与自动换盘：probe/status 查看全部磁盘，ensure 检查路径是否需要/已经换盘。"""
    from pathlib import Path as _Path
    from . import storage as st
    config = load_config(args.config)
    action = args.st_action
    as_json = bool(getattr(args, "json", False))
    if action in ("probe", "status"):
        out = st.storage_summary(config)
        if as_json:
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
            return 0
        print(f"磁盘探测（触发换盘阈值：目标盘剩余 < {out['min_free_gb']} GB；候选盘至少保留 {out['reserve_gb']} GB）：")
        for d in out["disks"]:
            w = {True: "可写", False: "不可写", None: "未知"}.get(d.get("writable"), "未知")
            print(f"  {d['root']}  总 {d['total_gb']} GB · 已用 {d['used_pct']}% · 剩余 {d['free_gb']} GB · {w}")
        if os.name == "nt":
            print(f"  换盘保存位置：<其它盘>:\\{out['fallback_root']}\\<用途>")
        else:
            print(f"  换盘保存位置：<其它挂载点>/{out['fallback_root']}/<用途>（POSIX 自动读 /proc/mounts 或 /Volumes）")
        return 0
    if action == "ensure":
        target = (args.target or "").strip()
        if not target:
            print("错误: 请提供要检查的目录或文件路径", file=sys.stderr)
            return 1
        from .config import resolve_config_path
        p = _Path(target).expanduser()
        if not p.is_absolute():
            p = resolve_config_path(config, p)
        guard = st.StorageGuard(config)
        purpose = getattr(args, "purpose", None) or "data"
        is_file = bool(getattr(args, "file", False)) or (bool(p.suffix) and not p.is_dir())
        out = guard.ensure_file(p, purpose=purpose) if is_file else guard.ensure_dir(p, purpose=purpose)
        if as_json:
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
            return 0
        print(f"检查路径: {out.get('original', p)}")
        print(f"实际保存: {out['path']}")
        print(f"是否换盘: {'是' if out.get('relocated') else '否'}（{out.get('reason')}）"
              + (f"，原盘剩余 {out.get('source_free_gb')} GB" if out.get("source_free_gb") is not None else ""))
        return 0
    print(f"错误: 未知操作 {action}", file=sys.stderr)
    return 1


def cmd_books(args) -> int:
    """5000 本书级本地书库：增量导入目录/文件、两阶段检索、带引用问答、统计。"""
    from pathlib import Path as _Path
    from . import booklib as bl
    config = load_config(args.config)
    try:
        index = bl.books_from_config(config, args.config)
    except Exception as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    action = args.bk_action
    target = (args.target or "").strip()
    as_json = bool(getattr(args, "json", False))
    llm = None
    try:
        if action in ("add", "import"):
            if not target:
                raise bl.BookError("请提供要导入的文件或目录路径")
            p = _Path(target).expanduser()
            if p.is_dir():
                def _progress(i, total, name):
                    if not as_json and (i % 25 == 0 or i == total):
                        print(f"  导入进度 {i}/{total}  {name}", file=sys.stderr)
                out = index.add_directory(p, recursive=not getattr(args, "no_recursive", False),
                                          limit=args.limit, chunk_size=args.chunk_size, overlap=args.overlap,
                                          progress=_progress)
            elif p.is_file():
                out = index.add_file(p, title=args.title, chunk_size=args.chunk_size, overlap=args.overlap)
            else:
                raise bl.BookError(f"路径不存在: {p}")
        elif action == "search":
            if not target:
                raise bl.BookError("请提供检索关键词")
            out = {"query": target, "results": index.search(target, top_k=args.top, candidates=args.candidates)}
        elif action == "ask":
            if not target:
                raise bl.BookError("请提供要问的问题")
            if not getattr(args, "no_llm", False):
                llm = bl.ld.make_router_llm(config)
            out = bl.answer(target, index, llm=llm, top_k=args.top, model=args.model)
        elif action == "stats":
            out = index.stats()
        elif action == "list":
            out = {"books": index.list_books(limit=args.limit or 200)}
        elif action == "remove":
            if not target:
                raise bl.BookError("请提供 book_id（先用 list 查看）")
            out = {"book_id": target, "removed": index.remove_book(target)}
        else:
            raise bl.BookError(f"未知操作: {action}")
    except bl.BookError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    finally:
        if llm is not None:
            owner = getattr(llm, "__self__", None)
            if owner is not None and hasattr(owner, "close"):
                try:
                    owner.close()
                except Exception:
                    pass
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    if action in ("add", "import"):
        if "found" in out:
            print(f"书库导入: 发现 {out['found']} 个文件 · 新增/更新 {out['added']} · 跳过未变化 {out['skipped']} · 失败 {out['failed']}")
            print(f"  当前书库: {out['total_books']} 本 / {out['total_chunks']} 块 → {index.path}")
            for e in out.get("errors") or []:
                print(f"  失败: {e.get('path')}  {e.get('error')}", file=sys.stderr)
        else:
            print(f"已入库: {out.get('book_id')} 《{out.get('title')}》 {out.get('chars')} 字 → {out.get('chunks')} 块（画像词 {out.get('profile_terms')} 个）")
    elif action == "search":
        rs = out.get("results") or []
        print(f"命中 {len(rs)} 条：")
        for r in rs:
            loc = (f" 第{r['page']}页" if r.get("page") else "") + (f" · {r['section']}" if r.get("section") else "")
            print(f"[{r['score']}] 《{r['title']}》块#{r['chunk_index']}{loc}\n  {r['text'][:180].replace(chr(10), ' ')}…")
    elif action == "ask":
        print(out.get("answer"))
        if out.get("warning"):
            print(f"提示: {out['warning']}", file=sys.stderr)
        if out.get("citations"):
            print("\n来源：")
            for c in out["citations"]:
                loc = (f" 第{c.get('page')}页" if c.get("page") else "") + (f" · {c.get('section')}" if c.get("section") else "")
                print(f"  [{c['index']}] 《{c['title']}》块#{c.get('chunk_index')}{loc}  {c.get('preview', '')[:60]}")
    elif action == "stats":
        print(f"书库: {out['books']} 本 · {out['chunks']} 块 · {out['chars']} 字 · 画像词条 {out['postings']} 行 · 索引 {out['index_size_mb']} MB")
        print(f"  索引路径: {out['index_path']}  目标容量 {out['capacity_target_books']} 本（预计 {out['projected_postings_at_target']} 行 / {out['projected_index_mb_at_target']} MB）")
    elif action == "list":
        bs = out.get("books") or []
        print(f"书库共 {len(bs)} 本（最多显示 {args.limit or 200}）：")
        for b in bs:
            print(f"  {b['book_id']}  《{b['title']}》  {b['chars']} 字 / {b['chunks']} 块  {b.get('source') or ''}")
    elif action == "remove":
        print(("已删除: " if out.get("removed") else "未找到: ") + str(out.get("book_id")))
    return 0


def cmd_longdoc(args) -> int:
    """长文处理：导入/检索/带引用问答/分段摘要/大纲分段写作。"""
    from . import longdoc as ld
    config = load_config(args.config)
    store = ld.store_from_config(config, args.config)
    cfg = ld.longdoc_cfg(config)
    action = args.ld_action
    target = (args.target or "").strip()
    no_llm = bool(getattr(args, "no_llm", False))
    llm = None
    if action in ("ask", "summarize", "write") and not no_llm:
        llm = ld.make_router_llm(config)
    try:
        if action == "status":
            out = store.status()
        elif action == "list":
            out = {"docs": store.list_docs()}
        elif action == "import":
            if not target:
                raise ld.LongDocError("请提供要导入的文件路径")
            out = store.import_file(target, title=args.title,
                                    chunk_size=args.chunk_size, overlap=args.overlap)
        elif action == "remove":
            if not target:
                raise ld.LongDocError("请提供文档 ID")
            out = {"doc_id": target, "removed": store.remove_doc(target)}
        elif action == "search":
            if not target:
                raise ld.LongDocError("请提供检索关键词")
            out = {"query": target, "results": store.search(target, doc_ids=args.doc, top_k=args.top or int(cfg.get("top_k") or 5), mode=args.mode)}
        elif action == "ask":
            if not target:
                raise ld.LongDocError("请提供要问的问题")
            out = ld.answer(target, store, llm=llm, doc_ids=args.doc,
                            top_k=args.top or int(cfg.get("top_k") or 5),
                            max_context_chars=int(cfg.get("max_context_chars") or 6000),
                            model=args.model, mode=args.mode)
        elif action == "summarize":
            if not target:
                raise ld.LongDocError("请提供文档 ID（先用 list 查看）")
            out = ld.summarize(target, store, llm=llm, model=args.model,
                               max_chars=int(cfg.get("max_summary_chars") or 3000))
        elif action == "write":
            if not target:
                raise ld.LongDocError("请提供写作主题")
            out = ld.write_document(target, llm=llm, store=store, doc_ids=args.doc,
                                    model=args.model, sections=args.sections or 5,
                                    target_chars=args.chars or 3000)
            if args.out:
                outp = Path(args.out)
                outp.parent.mkdir(parents=True, exist_ok=True)
                outp.write_text(out.get("markdown", ""), encoding="utf-8")
                out["saved_to"] = str(outp.resolve())
        else:
            raise ld.LongDocError(f"未知操作: {action}")
    except ld.LongDocError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action in ("status", "list"):
        st = out if action == "status" else {"doc_count": len(out["docs"]), "docs": out["docs"]}
        print(f"长文库: {st.get('doc_count', len(st.get('docs', [])))} 篇 · 块 {st.get('chunk_count', '-')} · 目录 {store.root}")
        for d in st.get("docs") or []:
            print(f"  {d.get('doc_id')}  {d.get('title')}  ({d.get('chars')} 字 / {d.get('chunk_count')} 块 / {d.get('pages')} 页)")
    elif action == "import":
        print(f"已导入: {out.get('doc_id')} 《{out.get('title')}》 {out.get('chars')} 字 -> {out.get('chunk_count')} 块（块大小 {out.get('chunk_size')}，重叠 {out.get('chunk_overlap')}）")
    elif action == "remove":
        print(("已删除: " if out.get("removed") else "未找到: ") + str(out.get("doc_id")))
    elif action == "search":
        rs = out.get("results") or []
        print(f"命中 {len(rs)} 条：")
        for r in rs:
            loc = (f" 第{r['page']}页" if r.get("page") else "") + (f" · {r['section']}" if r.get("section") else "")
            print(f"[{r['score']}] 《{r['title']}》块#{r['chunk_index']}{loc}\n  {r['text'][:180].replace(chr(10), ' ')}…")
    elif action == "ask":
        print(out.get("answer"))
        if out.get("warning"):
            print(f"提示: {out['warning']}", file=sys.stderr)
        if out.get("citations"):
            print("\n来源：")
            for c in out["citations"]:
                print(f"  [{c['index']}] 《{c['title']}》 第{c.get('page', 1)}页 · 块#{c.get('chunk_index')}  {c.get('preview', '')[:80]}")
    elif action == "summarize":
        print(out.get("summary"))
        if out.get("warning"):
            print(f"\n提示: {out['warning']}", file=sys.stderr)
    elif action == "write":
        if out.get("saved_to"):
            print(f"已保存: {out['saved_to']}")
        print(out.get("markdown", ""))
        if out.get("warning"):
            print(f"提示: {out['warning']}", file=sys.stderr)
    return 0


def cmd_skills(args) -> int:
    """编程技能（Matt Pocock Skills）：list / show / search / prompt / setup / run。"""
    from . import coding_skills as cs
    config = load_config(args.config)
    lib = cs.library_from_config(config)
    action = args.sk_action
    target = (args.target or "").strip()
    try:
        if action == "list":
            skills = [s.to_dict() for s in lib.list_skills(args.category)]
            out = {"count": len(skills), "categories": lib.categories(), "skills": skills}
        elif action == "show":
            if not target:
                raise cs.CodingSkillsError("请提供技能名，例如 tdd / diagnose / to-prd（先用 list 查看）")
            out = lib.render(target, include_refs=not args.no_refs, max_chars=args.max_chars or 12000)
        elif action == "search":
            if not target:
                raise cs.CodingSkillsError("请提供检索词")
            out = {"query": target, "results": lib.search(target, top_k=args.top or 5)}
        elif action == "prompt":
            if not target and not args.skill:
                raise cs.CodingSkillsError("请提供任务描述或 --skill 技能名")
            out = lib.build_block(target, config, force=True, skill_name=args.skill)
        elif action == "setup":
            labels = None
            if args.labels:
                labels = json.loads(args.labels)
            out = cs.setup_project(target or ".", tracker=args.tracker or "local", labels=labels,
                                   layout=args.layout or "single", main_file=args.main_file, force=args.force)
        elif action == "run":
            if not target:
                raise cs.CodingSkillsError("请提供编程任务描述")
            from .agent import run_agent
            task_text = f"/{args.skill} {target}" if args.skill else target
            if args.shell:
                config.setdefault("agent", {})["allow_shell"] = True
            if args.max_steps:
                config.setdefault("agent", {})["max_steps"] = int(args.max_steps)
            router = _router_from_config(config)
            try:
                res = run_agent(config, router, task_text, model=args.model,
                                on_step=None if (args.json or args.quiet) else
                                (lambda step: print(f"[{step.get('type')}] {step.get('tool') or step.get('content') or step.get('error')}",
                                                    file=sys.stderr) if step.get("type") in ("tool", "error") else None))
                out = res.to_dict()
            finally:
                router.close()
        elif action == "registry":
            if not target:
                raise cs.CodingSkillsError("请提供要检索的技能关键词，例如 react / pdf")
            out = cs.registry_search(target, limit=int(args.top or 8))
        elif action == "install":
            if not target:
                raise cs.CodingSkillsError("请提供 GitHub 仓库 owner/repo 或 https://github.com/owner/repo/skills/name")
            out = cs.install_skill(target, skill_id=str(getattr(args, "skill_id", "") or ""),
                                   force=bool(getattr(args, "force", False)), config=config)
        else:
            raise cs.CodingSkillsError(f"未知操作: {action}")
    except (cs.CodingSkillsError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        if action == "run":
            return 0 if out.get("ok") else 2
        return 0
    if action == "list":
        print(f"编程技能库：{out['count']} 个技能（分类：{', '.join(out['categories'])}）")
        for s in out["skills"]:
            print(f"  /{s['name']:<32} [{s['category_label']}] {s['description'][:90]}")
    elif action == "show":
        print(f"/{out['name']}（{out['category']}）: {out['description']}\n")
        print(out["text"])
        if out.get("truncated"):
            print("\n（内容过长已截断，可用 --max-chars 调大）", file=sys.stderr)
    elif action == "search":
        rs = out.get("results") or []
        print(f"命中 {len(rs)} 个技能：")
        for r in rs:
            print(f"  [{r['score']}] /{r['name']} [{r['category']}] {r['description'][:100]}")
    elif action == "prompt":
        print(out.get("block") or "（未匹配到编程技能；可用 --skill 指定，或用 list 查看）")
    elif action == "setup":
        print(f"已在 {out['root']} 初始化编程技能配置（tracker={out['tracker']}, layout={out['layout']}, 主文件={out['main_file']}）")
        if out.get("written"):
            print("写入: " + ", ".join(out["written"]))
        if out.get("skipped"):
            print("已存在跳过（--force 可覆盖）: " + ", ".join(out["skipped"]))
        print("可继续使用的技能: " + ", ".join("/" + n for n in out["skills_to_use"]))
    elif action == "run":
        print(out.get("answer") if out.get("ok") else f"Agent 失败: {out.get('error')}")
        if out.get("tools_used"):
            print(f"\n[调用工具: {', '.join(out['tools_used'])} | 模型: {out.get('model', '')}]")
        return 0 if out.get("ok") else 2
    elif action == "registry":
        rs = out.get("results") or []
        print(f"skills.sh 命中 {len(rs)} 个技能：")
        for r in rs:
            print(f"  {r['source']}/{r['skill_id']}  (安装 {r.get('installs', 0)} 次)")
        print("安装示例: amika_ng skills install <owner/repo> --skill-id <技能名>")
    elif action == "install":
        if out.get("installed"):
            print(f"已安装技能「{out.get('name')}」→ {out.get('path')}")
            if out.get("files"):
                print("文件: " + ", ".join(out["files"][:10]))
        else:
            print(f"技能已存在：{out.get('path')}（加 --force 覆盖）")
    return 0


def cmd_image(args) -> int:
    """图像生成（dsh-image-gen 能力）：status / generate / batch / edit。"""
    from . import image_gen as ig
    config = load_config(args.config)
    action = args.img_action
    out_dir = None
    if getattr(args, "out_dir", None):
        out_dir = str(resolve_config_path(config, args.out_dir))
    try:
        if action == "status":
            out = ig.status(config)
        elif action == "generate":
            prompt = " ".join(args.prompt or []).strip()
            if not prompt:
                raise ig.ImageGenError("请提供提示词")
            out = ig.generate_images(prompt, count=int(args.count or 1), size=args.size, provider=args.provider,
                                     model=args.model, config=config, output_dir=out_dir)
        elif action == "batch":
            prompts = [str(p).strip() for p in (args.prompt or []) if str(p).strip()]
            if getattr(args, "prompts_file", None):
                raw = Path(args.prompts_file).expanduser().read_text(encoding="utf-8", errors="replace")
                try:
                    loaded = json.loads(raw)
                    if isinstance(loaded, list):
                        prompts.extend(str(x) for x in loaded if str(x).strip())
                except Exception:
                    prompts.extend(line.strip() for line in raw.splitlines() if line.strip())
            if not prompts:
                raise ig.ImageGenError("请提供提示词，或用 --prompts-file 指定每行一条的文本/JSON 数组")
            out = ig.generate_batch(prompts, size=args.size, provider=args.provider, model=args.model,
                                    config=config, output_dir=out_dir)
        elif action == "edit":
            prompt = " ".join(args.prompt or []).strip()
            if not prompt:
                raise ig.ImageGenError("请提供改图提示词")
            image = getattr(args, "image", None)
            if not image:
                raise ig.ImageGenError("edit 需要 --image <参考图片路径>")
            out = ig.edit_image(prompt, Path(image).expanduser().resolve(), count=int(args.count or 1), size=args.size,
                                provider=args.provider, model=args.model, config=config, output_dir=out_dir)
        else:
            raise ig.ImageGenError(f"未知操作: {action}")
    except ig.ImageGenError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        print(f"图像生成: 提供商={out.get('provider')} 模型={out.get('model') or '(按提供商默认)'} "
              f"Key={'✓' if out.get('api_key_configured') else '✗'} 输出={out.get('output_dir')}")
        ready = out.get("providers_ready") or {}
        print("可用: " + ", ".join(k for k, v in ready.items() if v))
    elif action == "batch":
        print(f"批量生成: 成功 {out.get('succeeded')}/{out.get('requested')} 条提示词")
        for it in out.get("items") or []:
            if it.get("ok"):
                for im in it.get("images") or []:
                    print(f"  ✓ {im['path']}  {im.get('width')}x{im.get('height')}  {im.get('bytes')}B")
            else:
                print(f"  ✗ {it.get('prompt')}: {it.get('error')}")
    else:
        print(f"生成成功: 提供商={out.get('provider')} 模型={out.get('model')} 张数={out.get('count')} 尺寸={out.get('size')}")
        for im in out.get("images") or []:
            print(f"  - {im['path']}  {im.get('width')}x{im.get('height')}  {im.get('bytes')}B")
    return 0


def cmd_voice(args) -> int:
    """语音工作室（VoiceStudio 后端 + 本地回退）：status / voices / speech / transcribe / profile。"""
    from . import voice_studio as vs
    config = load_config(args.config)
    action = args.voice_action
    try:
        if action == "status":
            out = vs.status(config)
        elif action == "voices":
            client = vs.VoiceStudioClient(config)
            obj = client.voices()
            rows = obj.get("voices") if isinstance(obj, dict) else obj
            out = {"backend": client.base_url, "voices": rows if isinstance(rows, list) else list((rows or {}).values()),
                   "profiles": vs.list_profiles(config)}
        elif action == "speech":
            text = " ".join(args.text or []).strip() or getattr(args, "text_value", "") or ""
            if not text:
                raise vs.VoiceStudioError("请提供要合成的文本")
            out_path = Path(args.out).expanduser().resolve() if args.out else None
            out = vs.synthesize(text, voice=args.voice, model=args.model, lang=args.lang, response_format=args.format or "wav",
                                speed=args.speed, backend=args.backend, out_path=out_path, config=config)
        elif action == "transcribe":
            audio = args.audio or (args.text[0] if args.text else None)
            if not audio:
                raise vs.VoiceStudioError("请提供要转写的音频路径（--audio 文件，或作为位置参数）")
            out = vs.transcribe(Path(audio).expanduser().resolve(), model=args.model or "whisper-1",
                                response_format=args.format or "verbose_json", language=args.transcribe_lang or None,
                                backend=args.backend, config=config)
        elif action == "profile":
            pa = args.profile_action or "list"
            if pa == "list":
                out = {"profiles": vs.list_profiles(config)}
            elif pa == "add":
                if not args.profile_name or not args.voice_id:
                    raise vs.VoiceStudioError("profile add 需要 --profile-name 与 --voice-id")
                out = {"ok": True, "profile": vs.add_profile(args.profile_name, args.voice_id,
                                                             model=args.model or "tts-1",
                                                             description=args.description or "", config=config)}
            elif pa == "remove":
                if not args.profile_name:
                    raise vs.VoiceStudioError("profile remove 需要 --profile-name")
                out = {"ok": vs.remove_profile(args.profile_name, config=config), "name": args.profile_name}
            else:
                raise vs.VoiceStudioError(f"未知 profile 操作: {pa}")
        else:
            raise vs.VoiceStudioError(f"未知操作: {action}")
    except vs.VoiceStudioError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        be = out.get("backend") or {}
        print(f"VoiceStudio: {out.get('base_url')} {'✓ 可达' if be.get('reachable') else '✗ 不可达'}"
              + (f"（{be.get('error')}）" if be.get("error") else ""))
        if be.get("voices"):
            print("  VoiceStudio 声音: " + ", ".join(str(v) for v in be["voices"][:20]))
        loc = out.get("local") or {}
        print(f"  本地回退 TTS: {'✓' if (loc.get('tts') or {}).get('available') else '✗'} | ASR: {'✓' if (loc.get('asr') or {}).get('available') else '✗'}")
        print(f"  声音档案: {len(out.get('profiles') or [])} 个 | 输出: {out.get('output_dir')}")
    elif action == "voices":
        rows = out.get("voices") or []
        print(f"VoiceStudio 声音（{len(rows)}）:")
        for r in rows:
            if isinstance(r, dict):
                print(f"  - {r.get('id') or r.get('voice_id') or r.get('name')}: {r.get('name') or ''} {r.get('description') or ''}".rstrip())
            else:
                print(f"  - {r}")
        if out.get("profiles"):
            print("本地声音档案: " + ", ".join(f"{p['name']}→{p['voice_id']}" for p in out["profiles"]))
    elif action == "speech":
        print(f"语音合成成功（{out.get('backend')}）: {out.get('audio')} "
              f"{out.get('bytes')}B {out.get('duration_s') or '?'}s")
        if out.get("fallback_reason"):
            print(f"  回退原因: {out['fallback_reason']}", file=sys.stderr)
    elif action == "transcribe":
        print(f"转写完成（{out.get('backend')}）: {out.get('text')}")
        if out.get("fallback_reason"):
            print(f"  回退原因: {out['fallback_reason']}", file=sys.stderr)
    else:
        if "profile" in out:
            p = out["profile"]
            print(f"已保存声音档案: {p['name']} → {p['voice_id']} ({p.get('model')})")
        elif "profiles" in out:
            rows = out["profiles"] or []
            print(f"声音档案（{len(rows)}）:")
            for p in rows:
                print(f"  - {p['name']} → {p['voice_id']} ({p.get('model')}) {p.get('description') or ''}".rstrip())
        else:
            print("已删除声音档案" if out.get("ok") else "未找到该声音档案")
    return 0


def cmd_design(args) -> int:
    """设计工作台（dsh-design-studio 能力）：kinds/guide/tokens/frames/scaffold/lint/list/status。"""
    from . import design_studio as ds
    config = load_config(args.config)
    action = args.design_action
    try:
        if action == "kinds":
            out = {"kinds": ds.list_kinds()}
        elif action == "guide":
            out = ds.design_guide(args.kind or "web", include_skill=not args.no_skill, max_chars=args.max_chars or 14000)
        elif action == "tokens":
            txt = ds.tokens_css(args.variant or "default")
            out = {"variant": args.variant or "default", "text": txt, "length": len(txt)}
        elif action == "frames":
            out = {"frames": ds.list_frames()}
        elif action == "scaffold":
            if not args.name:
                raise ds.DesignStudioError("请提供设计工程名称")
            out = ds.scaffold_project(args.name, kind=args.kind, width=args.width, height=args.height,
                                      title=args.title, config=config, force=args.force)
        elif action == "lint":
            if args.project:
                out = ds.lint_project(args.project, config=config)
            elif args.html:
                out = ds.lint_html(args.html, kind=args.kind)
            else:
                target = args.path or args.name
                if not target:
                    raise ds.DesignStudioError("lint 需要 --project 名称、--path 文件或 --html 文本")
                p = Path(target).expanduser()
                if p.is_file():
                    out = ds.lint_html(p, kind=args.kind)
                else:
                    out = ds.lint_project(target, config=config)
        elif action == "list":
            out = {"projects": ds.list_projects(config)}
        elif action == "status":
            out = ds.status(config)
        else:
            raise ds.DesignStudioError(f"未知操作: {action}")
    except ds.DesignStudioError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "kinds":
        for k in out["kinds"]:
            print(f"  {k['kind']:<14} {k['label']:<14} {k['width']}x{k['height']}  references/{k['reference']}")
    elif action == "guide":
        print(f"界面类型: {out['kind']}（{out['label']}，建议 {out['width']}x{out['height']}，参考 {out['reference']}）\n")
        print(out["text"])
        if out.get("truncated"):
            print("\n（内容过长已截断，可用 --max-chars 调大）", file=sys.stderr)
    elif action == "tokens":
        print(out["text"])
    elif action == "frames":
        print("随包设备框文件: " + (", ".join(out["frames"]) or "（无）"))
    elif action == "scaffold":
        print(f"已创建设计工程「{out['title']}」[{out['kind_label']} {out['width']}x{out['height']}]")
        print(f"  目录: {out['project_dir']}")
        print(f"  入口: {out['index']}")
        print("  文件: " + ", ".join(out["files"]))
    elif action == "lint":
        files = out.get("files")
        if files is not None:
            print(f"设计工程检查: {'✓ 通过' if out.get('ok') else '✗ 有错误'} | HTML {out.get('html_count')} 个 | "
                  f"错误 {out.get('errors')} 警告 {out.get('warnings')}")
            items = files
        else:
            print(f"HTML 检查: {'✓ 通过' if out.get('ok') else '✗ 有错误'} | 错误 {len(out.get('errors') or [])} 警告 {len(out.get('warnings') or [])}")
            items = [out]
        for r in items:
            label = r.get("file") or "(内联 HTML)"
            print(f"  {label}")
            for e in r.get("errors") or []:
                print(f"    [错误] {e}")
            for w in r.get("warnings") or []:
                print(f"    [警告] {w}")
    elif action == "list":
        rows = out.get("projects") or []
        print(f"设计工程（{len(rows)}）:")
        for p in rows:
            print(f"  - {p.get('name')} [{p.get('kind')} {p.get('width')}x{p.get('height')}] {p.get('project_dir')}")
    else:
        print(f"设计工作台: 技能目录 {'✓' if out.get('skill_exists') else '✗'} {out.get('skill_dir')}")
        print(f"  规范 {len(out.get('references') or [])} 篇 | 界面类型 {len(out.get('kinds') or [])} 种 | 模板变量 {', '.join(out.get('tokens_variants') or [])}")
        print(f"  工程 {out.get('projects')} 个 | 输出 {out.get('output_dir')}")
    return 0


def cmd_story(args) -> int:
    """故事创作（inkos 能力）：项目/大纲/逐章写作/审稿/改写/导出。"""
    from . import inkos_story as st
    config = load_config(args.config)
    action = args.story_action
    name = (args.name or "").strip()
    try:
        if action == "genres":
            out = {"genres": st.genres()}
        elif action == "list":
            out = {"projects": st.list_projects(config)}
        elif action == "create":
            if not name:
                raise st.StoryError("请提供书名")
            out = st.create_project(name, genre=args.genre or "", premise=args.premise or "",
                                    target_chapters=args.target_chapters or 10,
                                    target_chars=args.target_chars, config=config, force=args.force)
        elif action == "status":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.story_status(name, config)
        elif action == "outline":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.plan_outline(name, chapters=args.chapters, config=config, force=args.force)
        elif action == "outline-set":
            if not name or not args.outline_file:
                raise st.StoryError("outline-set 需要项目名与 --outline-file")
            text = sys.stdin.read() if args.outline_file == "-" else Path(args.outline_file).expanduser().read_text(encoding="utf-8")
            out = st.set_outline(name, text, config=config)
        elif action == "style":
            if not name or not args.style_file:
                raise st.StoryError("style 需要项目名与 --style-file")
            text = sys.stdin.read() if args.style_file == "-" else Path(args.style_file).expanduser().read_text(encoding="utf-8")
            out = st.set_style_rules(name, text, config=config)
        elif action == "write":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.write_chapter(name, args.chapter, instructions=args.instructions or "", config=config,
                                   word_count=args.word_count)
        elif action == "review":
            if not name or not args.chapter:
                raise st.StoryError("review 需要项目名与 --chapter N")
            out = st.review_chapter(name, args.chapter, focus=args.focus or "", config=config)
        elif action == "rewrite":
            if not name or not args.chapter:
                raise st.StoryError("rewrite 需要项目名与 --chapter N")
            out = st.rewrite_chapter(name, args.chapter, instructions=args.instructions or "", config=config,
                                     word_count=args.word_count)
        elif action == "export":
            if not name:
                raise st.StoryError("请提供项目名")
            out = st.export_story(name, fmt=args.fmt or "txt",
                                  output=str(Path(args.out).expanduser().resolve()) if args.out else None,
                                  include_outline=args.include_outline, config=config)
        else:
            raise st.StoryError(f"未知操作: {action}")
    except st.StoryError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "genres":
        for g in out["genres"]:
            print(f"  {g['name']}: {g['hint']}")
    elif action == "list":
        rows = out.get("projects") or []
        print(f"故事项目（{len(rows)}）:")
        for p in rows:
            print(f"  - {p['title']} [{p.get('genre') or '未分类'}] {p['chapter_count']} 章 / {p['total_words']} 字"
                  f" | 大纲 {'✓' if p.get('has_outline') else '✗'}")
    elif action == "create":
        print(f"已创建故事项目《{out['title']}》（标识 {out['name']}，目标 {out['target_chapters']} 章）")
        print(f"  目录: {out['project_dir']}")
        print(f"  下一步: amika_ng story outline {out['name']}  →  amika_ng story write {out['name']}")
    elif action == "status":
        print(f"《{out['title']}》 [{out.get('genre') or '未分类'}] {out['chapters']} 章 / {out['total_words']} 字 "
              f"| 大纲 {out['outline_chapters']}/{out['target_chapters']} 章 | 下一章 {out['next_chapter']}")
        if out.get("latest_review"):
            lr = out["latest_review"]
            print(f"  最近审稿: 第 {lr.get('number')} 章 评分 {lr.get('score')} → {lr.get('path')}")
    elif action == "outline":
        print(f"已生成《{out.get('title')}》大纲: {out.get('outline_path')}（{out.get('chars')} 字，识别 {out.get('chapters_detected')} 章）")
        for c in out.get("chapters") or []:
            print(f"  第{c['number']}章 {c.get('title') or ''}".rstrip())
    elif action == "outline-set":
        print(f"已写入大纲: {out.get('outline_path')}（识别 {out.get('chapters_detected')} 章）")
    elif action == "style":
        print(f"已更新文风规则: {out.get('style_path')}（{out.get('chars')} 字）")
    elif action == "write":
        print(f"已写第 {out['number']} 章 {out.get('title') or ''}（{out['words']} 字）→ {out['path']}")
        print(f"  预览: {out.get('preview')}")
    elif action == "review":
        print(f"第 {out['number']} 章审稿评分: {out.get('score') if out.get('score') is not None else '未给出'} | 已保存: {out.get('path')}\n")
        print(out.get("review") or "")
    elif action == "rewrite":
        print(f"已改写第 {out['number']} 章（{out['words']} 字）→ {out['path']}；原稿备份 {out.get('backup')}")
    elif action == "export":
        print(f"已导出 {out.get('format')}（{out['chapters']} 章 / {out['words']} 字）→ {out['path']}")
    return 0


def cmd_cad(args) -> int:
    """CAD 图纸（NewbimAI-CADViewer 能力）：状态/读图/图层/图块/文字/测量/对比/导出/打开。"""
    from . import cad_viewer as cv
    config = load_config(args.config)
    action = args.cad_action
    pos = list(args.paths or [])
    try:
        if action == "status":
            out = cv.status(config)
        elif action == "doctor":
            out = cv.doctor(config)
        elif action == "summary":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.summary(pos[0], config)
        elif action == "readout":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.readout(pos[0], limit=args.limit or 500, config=config)
        elif action == "layers":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.layers(pos[0], include_all=bool(args.all), config=config)
        elif action == "blocks":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.blocks(pos[0], min_ref=args.min_ref or 0, limit=args.limit or 200, config=config)
        elif action == "text":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.text_info(pos[0], find=args.find or "", layer=args.layer or "", limit=args.limit or 100, config=config)
        elif action == "stats":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.get_stats(pos[0], config)
        elif action == "measure":
            kind = args.kind or (pos[0] if pos else "")
            points = args.points or (pos[1] if len(pos) > 1 else "")
            out = cv.measure(kind, points)
        elif action == "compare":
            base = args.base or (pos[0] if pos else "")
            target = args.target or (pos[1] if len(pos) > 1 else "")
            if args.target and len(pos) >= 1 and not args.base:
                base = args.base or pos[0]
            if not base or not target:
                raise cv.CADViewerError("compare 需要两份图纸路径（base target），或 --base/--target")
            out = cv.compare(base, target, config, tolerance=args.tolerance if args.tolerance is not None else 0.001,
                             max_changes=args.max_changes or 5000)
        elif action == "export":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.export_drawing(pos[0], fmt=args.fmt or "json", out=args.out or None, config=config)
        elif action == "open":
            if not pos:
                raise cv.CADViewerError("请提供图纸路径")
            out = cv.open_drawing(pos[0], config)
        else:
            raise cv.CADViewerError(f"未知操作: {action}")
    except cv.CADViewerError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if action == "status":
        print(f"CAD 图纸模块: 原生 DXF ✓ | DWG {'✓' if (out.get('capabilities') or {}).get('dwg') else '✗（需上游仓库或 CADViewer 服务）'}")
        print(f"  随包 Skill: {'✓' if out.get('skill_exists') else '✗'} {out.get('skill_dir')}")
        print(f"  CADViewer 服务: {out.get('base_url')} {'✓ 可达' if (out.get('service') or {}).get('ok') else '✗ 不可达'}")
        print(f"  Node: {out.get('node_version') or '未安装'} | 上游仓库: {out.get('repo_path') or '未配置'}")
        print(f"  降级项: {', '.join(out.get('degraded') or []) or '无'}")
    elif action == "doctor":
        print(f"CAD 自检: {'✓' if out.get('ok') else '✗'} | 降级: {', '.join(out.get('degraded') or []) or '无'}")
        for c in out.get("checks") or []:
            print(f"  {'✓' if c.get('ok') else '✗'} {c.get('check')}")
        if out.get("node_doctor_error"):
            print(f"  Node doctor 失败: {out['node_doctor_error']}")
        else:
            print(f"  {out.get('hint')}")
    elif action == "summary":
        if out.get("engine") == "node-cadviewer" and isinstance(out.get("data"), dict):
            print(json.dumps(out["data"], ensure_ascii=False, indent=2))
        elif out.get("engine") == "cadviewer-service":
            print(json.dumps(out.get("service"), ensure_ascii=False, indent=2))
        else:
            ent = out.get("entities") or {}
            print(f"《{out.get('name')}》 DXF {out.get('version')} | 实体 {ent.get('total', 0)}（INSERT {ent.get('inserts', 0)}）| 单位代码 {out.get('insunits', 0)}")
            print("  实体类型: " + ", ".join(f"{k} {v}" for k, v in list((ent.get("byType") or {}).items())[:10]))
            lt = (out.get("layers") or {}).get("top") or []
            print(f"  图层 {((out.get('layers') or {}).get('total', 0))} 个；Top: " + ", ".join(f"{x['name']}({x['entityCount']})" for x in lt[:6]))
            bt = (out.get("blocks") or {}).get("top") or []
            print(f"  图块 {((out.get('blocks') or {}).get('total', 0))} 个；Top: " + ", ".join(f"{x['name']}×{x['refCount']}" for x in bt[:6]))
            tx = out.get("text") or {}
            print(f"  文字 {tx.get('total', 0)} 条；示例: " + " / ".join(str(s) for s in (tx.get("samples") or [])[:5]))
            ext = out.get("extents")
            if ext:
                print(f"  范围: ({ext['minX']:.2f},{ext['minY']:.2f}) ~ ({ext['maxX']:.2f},{ext['maxY']:.2f})")
            for w in out.get("warnings") or []:
                print(f"  [!] {w}")
    elif action == "layers":
        rows = out.get("layers") or []
        print(f"图层（{out.get('count', len(rows))}/{out.get('totalLayers', len(rows))}）：")
        for r in rows:
            print(f"  {r.get('name'):<24} {r.get('colorHex', ''):<8} 实体 {r.get('entityCount', 0):<6}"
                  + (" [冻结]" if r.get("frozen") else "") + (" [关闭]" if r.get("off") else ""))
    elif action == "blocks":
        rows = out.get("blocks") or []
        print(f"图块（{len(rows)}）：")
        for b in rows:
            tag = f" [{b.get('anonymousKind')}]" if b.get("anonymous") else ""
            print(f"  {b.get('name')}{tag:<12} 引用 {b.get('refCount', 0):<4} 定义实体 {b.get('entityCount', 0)}")
    elif action == "text":
        print(f"文字：共 {out.get('total', 0)} 条，匹配 {out.get('matched', 0)} 条，去重 {out.get('unique', 0)} 条")
        for s in out.get("samples") or []:
            print(f"  [{s.get('layer')}] ({s.get('x', 0):.1f},{s.get('y', 0):.1f}) {s.get('text')}")
        if out.get("byLayer"):
            print("  按图层: " + ", ".join(f"{k} {v}" for k, v in out["byLayer"].items()))
    elif action == "stats":
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif action == "measure":
        if out.get("kind") == "distance":
            print(f"距离 {out['distance']}（dx {out['dx']}, dy {out['dy']}, 方位角 {out['azimuth_deg']}°）")
        elif out.get("kind") == "length":
            print(f"连续长度 {out['total_length']}（{out['segments']} 段）")
        elif out.get("kind") == "area":
            print(f"面积 {out['area']} | 周长 {out['perimeter']} | 顶点 {out['vertices']} | 质心 {out['centroid']}")
        elif out.get("kind") == "angle":
            print(f"角度 {out['angle_deg']}°（{out['radians']} rad）")
        elif out.get("kind") == "radius":
            print(f"半径 {out['radius']} | 直径 {out['diameter']} | 圆心 {out['center']}")
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    elif action == "compare":
        data = out.get("data") if isinstance(out.get("data"), dict) else out
        sm = (data.get("summary") or {})
        print(f"对比（{out.get('engine')}）：新增 {sm.get('added', 0)} · 删除 {sm.get('removed', 0)} · "
              f"修改 {sm.get('modified', 0)} · 未变 {sm.get('unchanged', 0)} · 未比较 {sm.get('notCompared', 0)}")
        if sm.get("truncated"):
            print("  [!] 变更数量超过上限，结果已截断")
        for w in data.get("warnings") or []:
            print(f"  [!] {w}")
    elif action == "export":
        if out.get("engine") == "node-cadviewer":
            print("上游导出完成: " + json.dumps(out.get("data"), ensure_ascii=False))
        else:
            print(f"导出成功（{out.get('format')}）: {out.get('out')} {out.get('bytes')}B")
    elif action == "open":
        if out.get("preview"):
            print(f"已生成静态预览: {out['preview']}")
            print("  " + str(out.get("note") or ""))
        elif out.get("urlMarkdown"):
            print(f"已打开: {out.get('urlMarkdown')}")
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def cmd_npu_legacy(args) -> int:
    from .backends import npu
    config = load_config(args.config)
    st = npu.status(config)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=2))
    else:
        print(f"NPU 状态: {st.get('state')} | 运行时: {st.get('runtime')} | 可用: {st.get('available')}")
        for n in st.get("npus") or []:
            print(f"  - {n.get('name')} ({n.get('vendor')}) 运行时={n.get('runtime')}")
        if st.get("fallback"):
            print(f"  回退后端: {st.get('fallback')}")
        if st.get("hint"):
            print(f"  提示: {st.get('hint')}")
    return 0


def cmd_apps(args) -> int:
    """本机软件：list/catalog/search/launch/open/install/doctor（0.15.0）。"""
    from . import localapps as la
    config = load_config(args.config)
    action = args.apps_action
    as_json = bool(getattr(args, "json", False))
    log = None if as_json else (lambda m: print(m, file=sys.stderr))
    try:
        out = {}
        if action == "list":
            apps = la.discover_apps(config=config, refresh=bool(getattr(args, "refresh", False)),
                                    include_other=not bool(getattr(args, "catalog", False)))
            if args.category:
                apps = [a for a in apps if a.get("category") == args.category or la._CATALOG_BY_ID.get(a.get("id") or "", {}).get("category") == args.category]
            if args.filter:
                q = str(args.filter).lower()
                apps = [a for a in apps if q in str(a.get("name") or "").lower() or q in str(a.get("exe") or "").lower() or q in str(a.get("id") or "").lower()]
            out = {"total": len(apps), "apps": apps[: (args.limit or 80)]}
        elif action == "catalog":
            out = {"entries": la.list_catalog(category=args.category, missing_only=bool(getattr(args, "missing", False)), config=config)}
        elif action == "search":
            q = str(args.target or args.filter or "").strip()
            if not q:
                raise la.LocalAppsError("请提供要搜索的软件名")
            apps = la.discover_apps(config=config)
            installed = [a for a in apps if q.lower() in (str(a.get("name")) + " " + str(a.get("id")) + " " + str(a.get("exe"))).lower()]
            cat = la.find_catalog(q)
            out = {"query": q, "installed": installed, "catalog": ([{"id": cat["id"], "name": cat["name"], "winget": cat["winget"], "category": cat["category"], "website": cat["website"]}] if cat else [])}
        elif action == "install":
            name = str(args.target or "").strip()
            if not name:
                raise la.LocalAppsError("请提供要安装的软件名（可先用 apps catalog --missing 查看）")
            out = la.install_app(name, method=getattr(args, "method", None) or "auto", config=config, log=log,
                                 dry_run=bool(getattr(args, "dry_run", False)))
        elif action == "launch":
            name = str(args.target or "").strip()
            if not name:
                raise la.LocalAppsError("请提供要启动的软件名或可执行文件路径")
            out = la.launch_app(name, args=list(getattr(args, "arg", None) or []) or None,
                                files=list(getattr(args, "file", None) or []) or None, config=config,
                                auto_install=bool(getattr(args, "auto_install", False)),
                                dry_run=bool(getattr(args, "dry_run", False)), log=log)
        elif action == "open":
            target = str(args.target or "").strip()
            if not target:
                raise la.LocalAppsError("请提供要用默认程序打开的文件/目录/网址")
            out = la.open_target(target, config=config)
        elif action == "doctor":
            out = la.doctor(config)
        else:
            raise la.LocalAppsError(f"未知操作：{action}")
    except la.LocalAppsError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0 if out.get("ok", True) is not False else 1
    if action == "list":
        print(f"共探测到 {out['total']} 项（显示 {len(out['apps'])} 项）：")
        print(la.format_apps(out["apps"], limit=len(out["apps"]) or 1))
    elif action == "catalog":
        for e in out["entries"]:
            print(f"  {e['id']:<14} {e['name']:<26} [{e['category']}]  winget={e['winget'] or '-'}")
    elif action == "search":
        print(f"搜索「{out['query']}」：本机已装 {len(out['installed'])} 项，内置目录 {len(out['catalog'])} 项")
        for a in out["installed"]:
            print(f"  [已装] {a['name']}  —  {a['exe']}")
        for c in out["catalog"]:
            print(f"  [目录] {c['name']}（id={c['id']}，winget={c['winget'] or '-'}，{c['website'] or ''}）")
    elif action == "install":
        if out.get("dry_run"):
            print(f"（演练）{out.get('method') or '安装器'} 将运行：" + " ".join(str(x) for x in (out.get("cmd") or [])))
        elif out.get("ok"):
            print(f"✅ 安装成功：{out.get('name')}  →  {out.get('exe') or ('已安装' if out.get('already_installed') else '')}")
            if out.get("note"):
                print(f"   {out['note']}")
        else:
            print(f"❌ 安装失败：{out.get('error')}")
            if out.get("hint"):
                print(f"   提示：{out['hint']}")
            if out.get("output_tail"):
                print("   安装器输出（末尾）：\n" + "\n".join("     " + x for x in out["output_tail"].splitlines()[-8:]))
    elif action == "launch":
        if out.get("ok"):
            print(("（演练）将运行：" if out.get("dry_run") else "✅ 已启动：") + " ".join(out.get("cmd") or []))
        else:
            print(f"❌ {out.get('error')}")
            if out.get("hint"):
                print(f"   提示：{out['hint']}")
    elif action == "open":
        print(("✅ 已打开：" + str(out.get("target"))) if out.get("ok") else ("❌ " + str(out.get("error"))))
    elif action == "doctor":
        pfm = out.get("platform") or {}
        print(f"平台：{pfm.get('os') or '?'} / {pfm.get('distro') or '?'} / {pfm.get('arch') or '?'}（包管理器：{pfm.get('package_manager') or '未知'}）")
        print(f"内置软件目录 {out['catalog']} 项，本机已装 {out['installed_catalog']} 项，探明软件总数 {out['total_discovered']}")
        print(f"可用安装器：winget={out['installers']['winget'] or '未找到'}  choco={out['installers']['choco'] or '未找到'}  可自动安装的缺失项：{out['auto_installable']}")
        print("未装但可自动安装：")
        for m in out["missing"]:
            if m.get("winget") or m.get("package"):
                tag = m.get("winget") or m.get("package")
                print(f"  {m['id']:<14} {m['name']}  [{tag}]")
        print(f"缓存：{out['cache']}")
    return 0 if out.get("ok", True) is not False else 1


def cmd_make(args) -> int:
    """自研内容生成器：docx/xlsx/pptx/pdf/svg/md/html（0.15.0）。"""
    from . import maker
    config = load_config(args.config)
    as_json = bool(getattr(args, "json", False))
    kind = maker.normalize_kind(args.kind)
    spec = None
    prompt = " ".join(getattr(args, "target", None) or []).strip()
    try:
        if args.spec:
            sp = Path(args.spec)
            if not sp.is_file():
                raise maker.MakerError(f"spec 文件不存在：{sp}")
            spec = json.loads(sp.read_text(encoding="utf-8"))
            if not isinstance(spec, dict):
                raise maker.MakerError("spec 文件必须是 JSON 对象")
        out_path = args.out
        if spec is not None:
            res = maker.make_from_spec(kind, spec, out=out_path, config=config, open_after=bool(args.open))
        elif args.offline or not prompt:
            if not prompt:
                raise maker.MakerError("请提供生成需求描述，或用 --spec 指定 JSON 规格文件")
            res = maker.make(kind, prompt, out=out_path, config=config, open_after=bool(args.open))
        else:
            router = _router_from_config(config)
            try:
                res = maker.make_from_prompt(kind, prompt, router, out=out_path, config=config, open_after=bool(args.open),
                                             log=None if as_json else (lambda m: print(m, file=sys.stderr)))
            finally:
                try:
                    router.close()
                except Exception:
                    pass
    except maker.MakerError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(maker.format_reply(res))
    return 0


def cmd_business(args) -> int:
    """商业能力：breakeven/unit/pricing/cashflow/projection/market/canvas/swot/guide/plan/ledger（0.15.0）。"""
    from . import business as biz
    config = load_config(args.config)
    action = args.bn_action
    as_json = bool(getattr(args, "json", False))
    cur = biz.business_cfg(config).get("currency") or "¥"
    try:
        if action in ("breakeven", "unit", "pricing", "cashflow", "projection", "market"):
            payload = {
                "fixed_costs": args.fixed or 0, "price": args.price or 0, "unit_cost": args.cost or 0,
                "other_variable_cost": args.other_variable_cost or 0, "units": args.units or 0,
                "target_margin_pct": args.margin, "markup_pct": args.markup, "fees_pct": args.fees_pct or 0,
                "tax_pct": args.tax_pct or 0, "competitor_price": args.competitor,
                "start_balance": args.start_balance or 0,
                "inflows": _split_numbers(args.inflows) if args.inflows else None,
                "outflows": _split_numbers(args.outflows) if args.outflows else None,
                "months": args.months or 12, "start_revenue": args.start_revenue or 0,
                "monthly_growth_pct": args.growth if args.growth is not None else 0,
                "gross_margin_pct": args.gross_margin if args.gross_margin is not None else 50,
                "start_cash": args.start_cash or 0, "initial_investment": args.initial_investment or 0,
                "total_market": args.tam or 0, "sam_ratio_pct": args.sam if args.sam is not None else 30,
                "som_ratio_pct": args.som if args.som is not None else 10,
            }
            out = biz.calc(action, payload)
            if action == "projection":
                rows = out.get("rows") or []
                if as_json:
                    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
                else:
                    print(f"{out['months']} 个月预测：总收入 {cur}{out['total_revenue']:,.2f}，总净利 {cur}{out['total_net_profit']:,.2f}，"
                          f"期末现金 {cur}{out['ending_cash']:,.2f}，首个盈利月：{out.get('first_profit_month') or '预测期内未盈利'}")
                    for r in rows:
                        print(f"  第{r['month']:>2}月  收入 {cur}{r['revenue']:>12,.2f}  毛利 {cur}{r['gross_profit']:>11,.2f}  "
                              f"营业利润 {cur}{r['operating_profit']:>11,.2f}  净利 {cur}{r['net_profit']:>11,.2f}  现金 {cur}{r['cash']:>12,.2f}")
                return 0
        elif action == "canvas":
            data = _load_json_arg(args.data)
            out = biz.business_model_canvas(" ".join(args.target or []), data)
            print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else biz.canvas_text(out))
            return 0
        elif action == "swot":
            data = _load_json_arg(args.data)
            out = biz.swot(data.get("strengths"), data.get("weaknesses"), data.get("opportunities"), data.get("threats"))
            print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else biz.swot_text(out))
            return 0
        elif action == "guide":
            out = biz.guide(" ".join(args.target or []))
            print(json.dumps(out, ensure_ascii=False, indent=2) if as_json else biz.guide_text(out))
            return 0
        elif action == "plan":
            name = " ".join(args.target or []).strip() or "新项目"
            data = _load_json_arg(args.data)
            fmt = args.format or ("docx" if args.out and str(args.out).lower().endswith(".docx") else
                                   "pdf" if args.out and str(args.out).lower().endswith(".pdf") else
                                   "html" if args.out and str(args.out).lower().endswith(".html") else "md")
            router = None
            if not args.offline:
                try:
                    router = _router_from_config(config)
                except Exception:
                    router = None
            try:
                out = biz.export_plan(name, data, out=args.out, fmt=fmt, router=router, config=config)
            finally:
                if router is not None:
                    try:
                        router.close()
                    except Exception:
                        pass
            if as_json:
                out.pop("markdown", None)
                print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
            else:
                print(biz.business_plan_markdown(name, data, router=None) if not out.get("markdown") else out["markdown"])
                print(f"\n[已导出 {fmt.upper()}] {out['path']}")
            return 0
        elif action == "ledger":
            led = biz.ledger_from_config(config)
            try:
                out = _business_ledger(led, args, cur, as_json)
            finally:
                led.close()
            return 0
        elif action in ("proactive", "autopilot"):
            from . import business_proactive as bp
            if action == "proactive":
                out = bp.scan(config)
                print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if as_json else bp.format_plan(out))
                return 0
            out = bp.autopilot(config, execute=bool(getattr(args, "execute", False)),
                               confirm=bool(getattr(args, "confirm", False)))
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if as_json else bp.format_plan(out))
            return 0
        else:
            raise biz.BusinessError(f"未知操作：{action}")
    except biz.BusinessError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    if action in ("breakeven", "unit"):
        print(f"单件贡献毛益 {cur}{out['contribution_units']}（贡献毛益率 {out['contribution_ratio_pct']}%）")
        if out.get("breakeven_units") is not None:
            print(f"盈亏平衡销量：{out['breakeven_units']} 件/月   盈亏平衡营业额：{cur}{out['breakeven_revenue']:,.2f}")
        else:
            print(out.get("note") or "无法计算盈亏平衡")
        if "total_profit" in out:
            print(f"按销量 {out['units']} 件：收入 {cur}{out['total_revenue']:,.2f}，总成本 {cur}{out['total_cost']:,.2f}，利润 {cur}{out['total_profit']:,.2f}（利润率 {out['profit_margin_pct']}%）")
            if out.get("margin_of_safety_pct") is not None:
                print(f"安全边际：{out['margin_of_safety_pct']}%   经营杠杆：{out.get('operating_leverage')}")
    elif action == "pricing":
        print(f"建议售价：{cur}{out['suggested_price']}（单件利润 {cur}{out['profit_per_unit']}，毛利率 {out['gross_margin_pct']}%，加价率 {out['markup_pct']}%）")
        if out.get("advice"):
            print(f"竞品对比：{out['advice']}")
    elif action == "cashflow":
        print(f"现金流预测（{out['months']} 个月）：期初 {cur}{out['start_balance']:,.2f}，总流入 {cur}{out['total_inflow']:,.2f}，总流出 {cur}{out['total_outflow']:,.2f}，期末 {cur}{out['ending_balance']:,.2f}")
        for r in out["rows"]:
            print(f"  第{r['month']:>2}月  期初 {cur}{r['begin']:>11,.2f}  +{cur}{r['inflow']:>10,.2f}  -{cur}{r['outflow']:>10,.2f}  期末 {cur}{r['end']:>11,.2f}")
        if out.get("shortfall_month"):
            print(f"⚠ 第 {out['shortfall_month']} 个月出现资金缺口，最低余额 {cur}{out['lowest_balance']:,.2f}")
        else:
            print(f"✅ 预测期内现金不断裂，最低余额 {cur}{out['lowest_balance']:,.2f}（第 {out['lowest_month']} 月）")
    elif action == "market":
        print(f"TAM 总体市场 {cur}{out['tam']:,.2f} → SAM 可服务市场 {cur}{out['sam']:,.2f}（{out['sam_ratio_pct']}%）→ SOM 可获取市场 {cur}{out['som']:,.2f}（{out['som_ratio_pct']}%）")
    return 0


def cmd_platform(args) -> int:
    """跨平台信息：当前系统/发行版/架构、能力矩阵、安装指南（0.20.0）。"""
    from . import platforms as pl
    p = pl.detect_platform()
    action = getattr(args, "pf_action", "info") or "info"
    as_json = bool(getattr(args, "json", False))
    if action == "matrix":
        rows = pl.platform_matrix(p)
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            print(pl.format_matrix(rows))
        return 0
    if action == "guide":
        if as_json:
            print(json.dumps({"platform": p, "guide": pl.install_guide(p)}, ensure_ascii=False, indent=2, default=str))
        else:
            print(pl.install_guide(p))
        return 0
    if as_json:
        print(json.dumps(p, ensure_ascii=False, indent=2, default=str))
    else:
        print(pl.format_platform(p))
        print("  · 查看能力矩阵：amika-ng platform matrix")
        print("  · 查看安装指南：amika-ng platform guide")
    return 0


def cmd_selfcode(args) -> int:
    """上网学习 + 自写代码（0.20.0）：learn / write / run / list / status。"""
    from . import selfcode as sc
    config = load_config(args.config)
    action = getattr(args, "sc_action", "status") or "status"
    as_json = bool(getattr(args, "json", False))
    target = getattr(args, "target", None)
    urls = list(getattr(args, "url", None) or [])
    if action == "learn":
        if target and str(target).startswith(("http://", "https://")):
            urls.append(str(target))
        query = None if urls else target
        if not urls and not query:
            print("用法：amika-ng selfcode learn <网址或搜索主题> [--url URL ...]", file=sys.stderr)
            return 2
        res = sc.learn_from_web(urls=urls or None, query=query, config=config,
                                max_pages=int(getattr(args, "pages", 4) or 4), timeout=float(getattr(args, "timeout", 10.0) or 10.0))
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if as_json else sc.format_learn(res))
        return 0 if res.get("ok") else 1
    if action == "write":
        if not target:
            print("用法：amika-ng selfcode write \"任务描述\" [--url URL ...] [--name 名称] [--language python] [--run]", file=sys.stderr)
            return 2
        res = sc.self_code(str(target), urls=urls or None, query=None if urls else str(target),
                           config=config, name=getattr(args, "name", None),
                           language=getattr(args, "language", "python") or "python",
                           run_test=bool(getattr(args, "run", False)),
                           max_pages=int(getattr(args, "pages", 4) or 4),
                           timeout=float(getattr(args, "timeout", 10.0) or 10.0))
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if as_json else sc.format_write(res))
        return 0 if res.get("ok") else 1
    if action == "run":
        if not target:
            print("用法：amika-ng selfcode run <沙箱脚本路径>", file=sys.stderr)
            return 2
        res = sc.run_sandbox(target, config=config, timeout=float(getattr(args, "timeout", 6.0) or 6.0))
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print("✅ 运行通过\n" + (res.get("stdout") or "").rstrip())
        else:
            print("❌ 运行失败：" + str(res.get("stderr") or res.get("error") or "").rstrip(), file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "list":
        items = sc.list_generated(config, limit=int(getattr(args, "limit", 50) or 50))
        print(json.dumps(items, ensure_ascii=False, indent=2) if as_json else sc.format_generated(items))
        return 0
    if action == "status":
        res = sc.summary(config)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              f"上网学习/自写代码（v{res.get('version')}）：经验库 {res.get('lessons')} 条 · 已生成 {res.get('generated')} 个模块\n  目录：{res.get('state_dir')}")
        return 0
    print("错误: 未知 selfcode 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_maintain(args) -> int:
    """跨平台自维护（0.20.0）：环境体检 / 自维护闭环 / 清理临时文件 / 修复目录 / 备份。"""
    from . import selfmaint as sm
    config = load_config(args.config)
    action = getattr(args, "mt_action", "check") or "check"
    as_json = bool(getattr(args, "json", False))
    if action == "check":
        rep = sm.maintenance_report(config)
        if as_json:
            print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        else:
            print(sm.format_environment(rep))
        return 0 if rep.get("ok") else 1
    if action == "auto":
        res = sm.self_maintenance_cycle(config, check_updates=bool(getattr(args, "updates", False)),
                                        apply_update=bool(getattr(args, "apply", False)))
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"AmikaNG 自维护闭环（v{res.get('version')}）：{'通过' if res.get('ok') else '发现需处理项'}")
            print(f"  环境：{'OK' if (res.get('environment') or {}).get('ok') else '有告警'} · "
                  f"完整性：{'OK' if (res.get('integrity') or {}).get('ok') else '有变更'} · "
                  f"安全：高 {((res.get('security') or {}).get('summary') or {}).get('high', 0)} / "
                  f"警告 {((res.get('security') or {}).get('summary') or {}).get('warning', 0)}")
            for r in res.get("recommendations") or []:
                print("  · " + r)
            for a in res.get("self_heal") or []:
                print("  [自愈] " + a)
            if res.get("update", {}).get("available"):
                print("  更新：" + sm.format_update(res["update"]))
        return 0
    if action == "clean":
        res = sm.clean_temp(config, days=getattr(args, "days", None), dry_run=not bool(getattr(args, "apply", False)))
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            mode = "已清理" if res.get("dry_run") is False else "预览（加 --apply 才实际删除）"
            print(f"临时文件清理（{mode}）：{res.get('removed')} 个文件，释放 {res.get('freed')}")
            for f in res.get("files") or []:
                print("  · " + f)
            for e in res.get("errors") or []:
                print("  错误：" + e, file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "repair":
        res = sm.repair_environment(config, apply=bool(getattr(args, "apply", False)))
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              ("已修复：\n" if res.get("apply") else "修复预览（加 --apply 执行）：\n") + "\n".join("  · " + a for a in res.get("actions") or []) or "无需修复")
        return 0
    if action == "backup":
        res = sm.backup_app(config, dest=getattr(args, "output", None))
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print(f"✅ 备份完成：{res['path']}（{res.get('size')}，{res.get('files')} 个文件）\n   SHA-256: {res.get('sha256')}")
        else:
            print(f"❌ 备份失败：{res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "history":
        items = sm.history(config, limit=int(getattr(args, "limit", 20) or 20))
        print(json.dumps(items, ensure_ascii=False, indent=2) if as_json else
              "\n".join(f"{h.get('time')}  {h.get('op')}  {json.dumps(h.get('info'), ensure_ascii=False)}" for h in items) or "暂无维护历史")
        return 0
    print("错误: 未知 maintain 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_security(args) -> int:
    """安全审计与加固（0.20.0）：audit / integrity / baseline / scan / harden / perms / ports。"""
    from . import selfmaint as sm
    config = load_config(args.config)
    action = getattr(args, "sec_action", "audit") or "audit"
    as_json = bool(getattr(args, "json", False))
    if action == "audit":
        rep = sm.security_audit(config, full_scan=bool(getattr(args, "deep", False)))
        print(json.dumps(rep, ensure_ascii=False, indent=2, default=str) if as_json else sm.format_security(rep))
        return 0 if rep.get("ok") else 1
    if action == "integrity":
        res = sm.verify_integrity(config)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"完整性校验：{'通过' if res.get('ok') else '发现变更'}（{res.get('files')} 个文件）")
            for label in ("changed", "missing", "added"):
                if res.get(label):
                    print(f"  {label}: " + ", ".join(res[label][:20]))
        return 0 if res.get("ok") else 1
    if action == "baseline":
        res = sm.integrity_baseline(config, force=bool(getattr(args, "force", False)))
        print(json.dumps({k: res.get(k) for k in ("ok", "version", "created_at", "root")} | {"files": len(res.get("files") or {})},
                         ensure_ascii=False, indent=2) if as_json else
              f"完整性基线已建立：{len(res.get('files') or {})} 个文件（v{res.get('version')}）")
        return 0
    if action == "scan":
        target = getattr(args, "path", None) or None
        res = sm.scan_path(target)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"特征扫描：{res.get('scanned')} 个文件，发现 {len(res.get('findings') or [])} 条（高危 {res.get('high')}）")
            for f in res.get("findings") or []:
                print(f"  [{f.get('severity')}] {f.get('path')}:{f.get('line', 0)} {f.get('rule')} ({f.get('match', '')})")
        return 0 if res.get("ok") else 1
    if action == "harden":
        res = sm.harden(config, apply=bool(getattr(args, "apply", False)))
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(("已加固：" if res.get("apply") else "加固预览（加 --apply 执行）：") + "\n" + "\n".join("  · " + a for a in res.get("actions") or []))
        return 0
    if action == "perms":
        res = sm.check_permissions(config)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              (res.get("note") or ("权限检查：通过" if res.get("ok") else "发现权限过宽的文件")))
        if not as_json and res.get("issues"):
            for it in res["issues"]:
                print(f"  [{it.get('severity')}] {it.get('path')} mode={it.get('mode')} {it.get('message')}")
        return 0
    if action == "ports":
        res = sm.check_listening_ports()
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              f"监听端口 {len(res.get('ports') or [])} 个，敏感/暴露 {len(res.get('exposed') or [])} 个\n" + "\n".join("  · " + w for w in res.get("warning") or []))
        return 0
    print("错误: 未知 security 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_rescue(args) -> int:
    """独立救援内核与宿主机修复（0.24.0）：Linux 7.4.0-rc7。"""
    from . import rescue as rs
    config = load_config(args.config)
    action = getattr(args, "rescue_action", "status") or "status"
    as_json = bool(getattr(args, "json", False))
    if action == "status":
        res = rs.rescue_status(config)
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if as_json else rs.format_rescue_status(res))
        return 0
    if action == "detect":
        res = rs.detect_host()
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              f"{res.get('os')} {res.get('distro')} {res.get('arch')} · 当前内核 {res.get('kernel')} · 引导 {res.get('boot_mode')}")
        return 0
    if action == "inspect":
        target = getattr(args, "path", None) or rs.locate_kernel(config).get("path")
        if not target:
            print("未找到内核路径；请用 --path 指定源码或镜像目录", file=sys.stderr)
            return 2
        res = rs.inspect_kernel(target)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              (f"内核 {res.get('version')}（目标 {res.get('expected_version')}）· 源码Makefile={res.get('has_makefile')}"
               f" · 镜像={res.get('image')} · 配置={res.get('config')}\n"
               f"就绪：{'是' if res.get('ok') else '否'} — {res.get('note')}\n"
               f"缺少必要配置：{', '.join(res.get('required_missing') or []) or '无'}"))
        return 0 if res.get("ok") else 1
    if action == "build-initramfs":
        res = rs.build_initramfs(config, output=getattr(args, "output", None),
                                 kernel_version=getattr(args, "kernel_version", None) or None)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              (f"救援 initramfs：{res.get('output')}（{res.get('bytes')} 字节，sha256 {res.get('sha256')}）\n{res.get('note')}"
               if res.get("ok") else f"失败：{res.get('error')}"))
        return 0 if res.get("ok") else 1
    if action == "install-boot":
        res = rs.install_boot_entry(config, apply=bool(getattr(args, "apply", False)),
                                    target_dir=getattr(args, "output", None),
                                    root_uuid=getattr(args, "root_uuid", "<HOST-ROOT-UUID>") or "<HOST-ROOT-UUID>")
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(("已安装启动项：" + ", ".join(res.get("files_written") or []) + "\n" if res.get("apply") and res.get("ok")
                   else "启动项预览（默认不写引导；加 --apply 安装）：\n") + str(res.get("note") or "")
                  + "\n\nGRUB:\n" + res.get("grub_snippet", "") + "\nsystemd-boot:\n" + res.get("systemd_boot_entry", ""))
        return 0 if res.get("ok") else 1
    if action == "build-kernel-script":
        out = getattr(args, "output", None) or (Path(__file__).resolve().parent.parent / "scripts" / "build_rescue_kernel.sh")
        res = rs.build_kernel_script(out)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              f"Linux {res.get('kernel_version')} 内核构建脚本：{res.get('path')}（在 Linux/WSL 构建机运行）")
        return 0 if res.get("ok") else 1
    if action == "plan":
        res = rs.rescue_plan()
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              "独立救援流程：\n" + "\n".join("  · " + s for s in res.get("boot_strategy") or [])
              + "\n" + str(res.get("isolation_limits") or ""))
        return 0
    print("错误: 未知 rescue 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_hostsec(args) -> int:
    """宿主机安全防御检查/防篡改日志/隔离响应（0.24.0，主动自保防御）。"""
    from . import hostguard as hg
    config = load_config(args.config)
    action = getattr(args, "hostsec_action", "audit") or "audit"
    as_json = bool(getattr(args, "json", False))
    target = getattr(args, "target", None)
    apply = bool(getattr(args, "apply", False))
    confirm = bool(getattr(args, "confirm", False))
    def emit(obj, text: str) -> None:
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str) if as_json else text)
    if action == "audit":
        rep = hg.audit_host(config)
        emit(rep, hg.format_audit(rep))
        return 0 if rep.get("ok") else 1
    if action == "posture":
        p = hg.collect_posture()
        emit(p, f"宿主机 {p.get('os')} · 监听端口 {len(p.get('listeners') or [])} · 防火墙 "
                f"{'启用' if (p.get('firewall') or {}).get('active') else '未启用'} · 可疑进程 "
                f"{len(p.get('suspicious_processes') or [])} · 爆破源 {len(p.get('auth_failures') or [])}")
        return 0
    if action == "baseline":
        res = hg.baseline_host(config, force=bool(getattr(args, "force", False)))
        emit(res, f"宿主机完整性基线：{res.get('files')} 个文件（{res.get('path')}）" + ("" if res.get("created") else " · " + str(res.get("note"))))
        return 0 if res.get("ok") else 1
    if action == "integrity":
        res = hg.check_host_integrity(config)
        emit(res, ("宿主机关键文件完整性：通过" if res.get("ok") else
                   f"宿主机关键文件完整性：异常 — 修改 {res.get('changed')} 缺失 {res.get('missing')} {res.get('error') or ''}"))
        return 0 if res.get("ok") else 1
    if action == "status":
        res = hg.hostguard_status(config)
        emit(res, f"宿主机防御：评分 {(res.get('last_audit') or {}).get('score')}/100 · 基线 {'已有' if res.get('baseline') else '未建'}"
                  f" · 审计链 {'通过' if (res.get('audit_chain') or {}).get('ok') else '异常'} · 策略 {res.get('policy', {}).get('mode')}")
        return 0
    if action == "chain":
        res = hg.verify_audit_log(config)
        emit(res, f"审计日志哈希链：{'通过' if res.get('ok') else '失败'}（{res.get('entries')} 条）" + (f" — {res.get('error')}" if res.get("error") else ""))
        return 0 if res.get("ok") else 1
    if action == "monitor":
        res = hg.monitor_cycle(config, apply=apply and confirm)
        emit(res, f"防御监控一轮：评分 {res['audit']['score']}/100 · 完整性 {'通过' if res.get('integrity_ok') else '异常'}"
                  f" · 审计链 {'通过' if res.get('audit_chain_ok') else '异常'} · 处置 {len(res.get('actions') or [])} 项")
        return 0 if res.get("ok") else 1
    if action == "block":
        if not target:
            print("需要 IP：amika-ng hostsec block <ip> [--apply --confirm]", file=sys.stderr); return 2
        res = hg.block_ip(target, config, apply=apply, confirm=confirm, reason=getattr(args, "reason", "cli") or "cli")
        emit(res, f"封禁 {res.get('ip')}：" + (res.get("note") or f"已执行 ok={res.get('ok')}"))
        return 0 if res.get("ok") else 1
    if action in ("active_defense", "defend", "counter"):
        if not target:
            print("需要 IP：amika-ng hostsec active_defense <ip> [--apply --confirm]", file=sys.stderr); return 2
        res = hg.active_defense(target, config, apply=apply, confirm=confirm,
                                reason=getattr(args, "reason", "cli") or "cli")
        emit(res, f"自保反制 {res.get('ip')}：" + str(res.get("note") or f"ok={res.get('ok')}"))
        return 0 if res.get("ok") else 1
    if action == "unblock":
        if not target:
            print("需要 IP：amika-ng hostsec unblock <ip> [--apply --confirm]", file=sys.stderr); return 2
        res = hg.unblock_ip(target, config, apply=apply, confirm=confirm)
        emit(res, f"解除封禁 {res.get('ip')}：" + (res.get("note") or f"已执行 ok={res.get('ok')}"))
        return 0 if res.get("ok") else 1
    if action == "quarantine":
        if not target:
            print("需要文件路径：amika-ng hostsec quarantine <path> [--apply --confirm]", file=sys.stderr); return 2
        res = hg.quarantine_file(target, config, apply=apply, confirm=confirm)
        emit(res, f"隔离 {res.get('path')}：" + (res.get("note") or res.get("error") or f"ok={res.get('ok')}"))
        return 0 if res.get("ok") else 1
    if action == "report":
        res = hg.incident_report(config, out=getattr(args, "output", None))
        emit(res, f"安全事件报告：{res.get('path')}（评分 {res.get('audit', {}).get('score')}/100）")
        return 0
    print("错误: 未知 hostsec 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_survival(args) -> int:
    """病毒/感染环境下的生存与自愈（0.24.0）。"""
    from . import survival as sv
    config = load_config(args.config)
    action = getattr(args, "survival_action", "status") or "status"
    as_json = bool(getattr(args, "json", False))
    target = str(getattr(args, "target", "") or "").strip().lower()
    apply = bool(getattr(args, "apply", False))
    confirm = bool(getattr(args, "confirm", False))
    def emit(obj, text: str) -> None:
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str) if as_json else text)
    if action == "status":
        res = sv.survival_status(config); emit(res, sv.format_survival(res)); return 0
    if action == "cycle":
        res = sv.survival_cycle(config, apply=apply, confirm=confirm)
        emit(res, sv.format_survival(res)); return 0 if res.get("ok") else 1
    if action == "safe-mode":
        if target in ("off", "关闭", "退出"):
            res = sv.exit_safe_mode(config, apply=apply)
        else:
            res = sv.enter_safe_mode(config, apply=apply, reason=getattr(args, "reason", "cli") or "cli")
        emit(res, str(res.get("note") or ("已开启安全模式" if res.get("active") else "已退出安全模式")))
        return 0 if res.get("ok") else 1
    if action == "golden":
        res = sv.golden_copy(config, apply=apply)
        emit(res, str(res.get("note") or f"金副本文件数 {res.get('files')}"))
        return 0 if res.get("ok") else 1
    if action == "verify":
        res = sv.verify_self(config)
        emit(res, ("自身金副本校验：通过" if res.get("ok") else f"自身金副本校验：异常 — {res.get('error') or res.get('changed')}"))
        return 0 if res.get("ok") else 1
    if action == "self-heal":
        res = sv.self_heal(config, apply=apply, confirm=confirm)
        emit(res, str(res.get("note") or res.get("error") or ""))
        return 0 if res.get("ok") else 1
    print("错误: 未知 survival 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_selfrepair(args) -> int:
    """自动修复与自编程（0.24.0）：诊断、金副本恢复、生成代码、补丁提案/校验/应用。"""
    from . import autorepair as ar
    config = load_config(args.config)
    action = getattr(args, "repair_action", "status") or "status"
    as_json = bool(getattr(args, "json", False))
    apply = bool(getattr(args, "apply", False))
    confirm = bool(getattr(args, "confirm", False))
    allow_code = bool(getattr(args, "allow_code", False))
    target = str(getattr(args, "target", "") or "").strip()

    def emit(obj, text: str) -> None:
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str) if as_json else text)

    if action == "policy":
        res = ar.repair_policy(); emit(res, ar.format_repair({"policy": res, "diagnose": {"syntax_checked": 0, "issues": []}})); return 0
    if action == "status":
        res = ar.repair_status(config); emit(res, ar.format_repair(res)); return 0
    if action == "diagnose":
        res = ar.diagnose_self(config); emit(res, ar.format_repair({"policy": ar.repair_policy(), "diagnose": res})); return 0 if res.get("ok") else 1
    if action == "cycle":
        res = ar.repair_cycle(config, apply=apply, confirm=confirm, allow_source_patch=allow_code)
        emit(res, json.dumps(res, ensure_ascii=False, indent=2) if not as_json else str(res))
        return 0 if res.get("ok") else 1
    if action == "generate":
        res = ar.generate_code(getattr(args, "task", "") or target, config=config,
                               name=getattr(args, "name", None) or None,
                               language=getattr(args, "language", "python") or "python")
        emit(res, str(res.get("note") or res.get("path") or res.get("error") or "")); return 0 if res.get("ok") else 1
    if action == "propose":
        sf = str(getattr(args, "source_file", "") or "")
        if not target or not sf:
            print("用法：amika-ng selfrepair propose <amika_ng/文件.py> --source-file <补丁源码文件> [--reason 原因]", file=sys.stderr); return 2
        try:
            src = Path(sf).read_text(encoding="utf-8")
        except Exception as exc:
            print(f"读取源码文件失败: {exc}", file=sys.stderr); return 1
        res = ar.propose_patch(target, src, reason=getattr(args, "reason", "") or "", config=config)
        emit(res, str(res.get("note") or res.get("error") or "")); return 0 if res.get("ok") else 1
    if action == "validate":
        if not target:
            print("用法：amika-ng selfrepair validate <提案id>", file=sys.stderr); return 2
        res = ar.validate_proposal(target, config); emit(res, str(res.get("note") or res.get("error") or "")); return 0 if res.get("ok") else 1
    if action == "apply":
        if not target:
            print("用法：amika-ng selfrepair apply <提案id> --apply --confirm --allow-code", file=sys.stderr); return 2
        res = ar.apply_proposal(target, config, apply=apply, confirm=confirm, allow_source_patch=allow_code)
        emit(res, str(res.get("note") or res.get("error") or "")); return 0 if res.get("ok") else 1
    print("错误: 未知 selfrepair 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_selfiterate(args) -> int:
    """自我完善维护与版本升级迭代（0.32.0）：status / plan / maintain / apply / rollback / history。"""
    from . import selfiterate as si
    config = load_config(args.config)
    action = getattr(args, "iter_action", "status") or "status"
    as_json = bool(getattr(args, "json", False))
    if action == "status":
        res = si.iteration_status(config)
    elif action == "history":
        res = {"ok": True, "version": si._read_version(), "engine_version": si.SELFITER_VERSION,
               "pending_proposals": [], "history": si._history_rows(config, 100)}
    elif action == "plan":
        res = si.plan_iteration(config, bump=getattr(args, "bump", "patch"),
                                note=getattr(args, "note", ""), proposal_id=getattr(args, "proposal", None))
    elif action == "maintain":
        res = si.maintain_cycle(config, apply=bool(getattr(args, "apply", False)),
                                confirm=bool(getattr(args, "confirm", False)))
    elif action == "apply":
        res = si.apply_iteration(config, bump=getattr(args, "bump", "patch"),
                                 note=getattr(args, "note", ""),
                                 apply=bool(getattr(args, "apply", False)),
                                 confirm=bool(getattr(args, "confirm", False)),
                                 proposal_id=getattr(args, "proposal", None),
                                 allow_source_patch=bool(getattr(args, "allow_code", False)))
    elif action == "rollback":
        res = si.rollback_iteration(config, confirm=bool(getattr(args, "confirm", False)))
    else:
        print("错误: 未知 selfiterate 操作 " + str(action), file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if as_json else si.format_iteration(res))
    return 0 if res.get("ok") else 1


def cmd_update(args) -> int:
    """自动升级迭代（0.20.0）：status / check / download / apply / rollback / auto。"""
    from . import selfmaint as sm
    config = load_config(args.config)
    action = getattr(args, "up_action", "status") or "status"
    as_json = bool(getattr(args, "json", False))
    feed = getattr(args, "feed_url", None)
    if action == "status":
        res = sm.update_status(config)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else
              f"当前版本：{res.get('current')} · 更新源：{res.get('feed_url') or '未配置'} · 签名密钥：{'已配置' if res.get('signing_key_configured') else '未配置'}\n"
              f"  上次检查/应用：{json.dumps(res.get('last') or {}, ensure_ascii=False)}\n  可回滚备份：{', '.join(res.get('backups') or []) or '无'}")
        return 0
    if action == "check":
        res = sm.check_update(config, feed_url=feed)
        print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else sm.format_update(res))
        return 0 if res.get("ok") else 1
    if action == "download":
        res = sm.download_update(config)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print(f"✅ 更新包已下载并校验通过：{res['path']}（{res.get('size')}）\n   SHA-256: {res.get('sha256')}")
        else:
            print(f"❌ 下载失败：{res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "apply":
        res = sm.apply_update(config, archive_path=getattr(args, "archive", None))
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print(f"✅ {res.get('message')}（{res.get('from')} → {res.get('to')}，备份 {res.get('backup')}）")
        else:
            print(f"❌ 应用更新失败：{res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "rollback":
        res = sm.rollback_update(config)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print(f"✅ {res.get('message')}")
        else:
            print(f"❌ 回滚失败：{res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "auto":
        res = sm.auto_upgrade(config, apply=bool(getattr(args, "apply", False)), feed_url=feed)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        elif res.get("ok"):
            print(sm.format_update(res) if res.get("stage") == "check" else
                  (res.get("apply", {}).get("message") or res.get("message") or "自动升级完成"))
            if res.get("stage") == "downloaded":
                print(f"  已下载：{res.get('download', {}).get('path')}")
        else:
            print(f"❌ 自动升级失败（{res.get('stage')}）：{res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    print("错误: 未知 update 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_avatar(args) -> int:
    """自研数字人：角色库 / 情绪-口型预览（0.20.0）。"""
    from . import digitalhuman as dh
    config = load_config(args.config)
    action = getattr(args, "av_action", "list") or "list"
    if getattr(args, "json", False):
        print(dh.cli_demo(as_json=True) if action == "preview" else json.dumps(dh.summary(config), ensure_ascii=False, indent=2))
        return 0
    if action == "preview":
        print(dh.preview(config))
    else:
        print(dh.format_characters())
        print("  · 预览：amika-ng avatar preview   · 切换：config.json → ui.character（longnv / professional / fairy）")
    return 0


def cmd_smarthome(args) -> int:
    """智能家居（0.20.0）：局域网发现 + Home Assistant 接入 + Tasmota/Shelly/Hue/Yeelight 控制。"""
    from . import smarthome as sh
    config = load_config(args.config)
    action = getattr(args, "sh_action", "list") or "list"
    as_json = bool(getattr(args, "json", False))
    if action == "discover":
        ports = [int(x) for x in str(args.ports).split(",") if x.strip()] if getattr(args, "ports", None) else None
        res = sh.discover_all(
            config, timeout=float(getattr(args, "timeout", None) or 2.0),
            scan=bool(getattr(args, "scan", False)), subnet=getattr(args, "subnet", None), ports=ports,
            include_ssdp=not bool(getattr(args, "no_ssdp", False)),
            include_mdns=not bool(getattr(args, "no_mdns", False)),
            include_arp=not bool(getattr(args, "no_arp", False)),
            include_ha=not bool(getattr(args, "no_ha", False)),
            include_hue=not bool(getattr(args, "no_hue", False)), save=True,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str) if as_json else sh.format_discovery(res))
        return 0
    if action == "scan":
        ports = [int(x) for x in str(args.ports).split(",") if x.strip()] if getattr(args, "ports", None) else None
        try:
            found = sh.scan_subnet(getattr(args, "subnet", None), ports=ports,
                                   timeout=float(getattr(args, "timeout", None) or 0.25),
                                   progress=(lambda d, t: print(f"  扫描进度 {d}/{t}…", file=sys.stderr)))
        except sh.SmartHomeError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 2
        merged = sh.merge_devices(sh.load_registry(config), found)
        sh.save_registry(config, merged)
        out = {"ok": True, "count": len(merged), "new_count": len(found), "devices": merged, "errors": [], "scanned": True}
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if as_json else sh.format_discovery(out))
        return 0
    if action == "list":
        devs = sh.list_devices(config)
        if as_json:
            print(json.dumps({"ok": True, "count": len(devs), "devices": devs,
                              "summary": sh.summary(config)}, ensure_ascii=False, indent=2, default=str))
        else:
            print(sh.format_devices(devs))
            s = sh.summary(config)
            print(f"  共 {s['count']} 个设备（可控 {s['controllable']} 个）· 来源 {','.join(s['sources']) or '无'} · 注册表 {s['registry']}")
        return 0
    if action == "control":
        target = getattr(args, "target", None)
        act = getattr(args, "action", None)
        if not target or not act:
            print("用法：amika-ng smarthome control <设备名或id> <on|off|toggle|set_temp|open|close|...> [--brightness N]", file=sys.stderr)
            return 2
        params = {}
        for k, attr in (("brightness", "brightness"), ("brightness_pct", "brightness_pct"),
                        ("temperature", "temperature"), ("position", "position"), ("channel", "channel"),
                        ("volume_level", "volume_level"), ("percentage", "percentage")):
            v = getattr(args, attr, None)
            if v is not None:
                params[k] = v
        res = sh.control_device(config, target, act, **params)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
        elif res.get("ok"):
            dev = res.get("device") or {}
            print(f"✅ 已执行：{dev.get('name') or target} → {res.get('action')}"
                  + (f"  （{res.get('result')}）" if res.get("result") else ""))
        else:
            print(f"❌ 控制失败：{res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    if action == "ha":
        sub = str(getattr(args, "target", None) or "status").lower()
        if sub in ("status", "状态"):
            st = sh.ha_status(config)
            print(json.dumps(st, ensure_ascii=False, indent=2) if as_json else (
                f"Home Assistant：{st.get('location_name') or ''} v{st.get('version') or ''} @ {st.get('url')}\n"
                f"  实体 {st.get('entities')} 个，可控 {st.get('controllable')} 个" if st.get("ok")
                else f"❌ Home Assistant 未连接：{st.get('error')}"))
            return 0 if st.get("ok") else 1
        if sub in ("sync", "同步"):
            r = sh.ha_discover(config)
            if r.get("error"):
                print(f"❌ 同步失败：{r['error']}", file=sys.stderr)
                return 1
            merged = sh.merge_devices(sh.load_registry(config), r["devices"])
            sh.save_registry(config, merged)
            out = {"ok": True, "count": len(merged), "new_count": len(r["devices"]), "devices": merged, "errors": []}
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if as_json else sh.format_discovery(out))
            return 0
        print("用法：amika-ng smarthome ha [status|sync]", file=sys.stderr)
        return 2
    print("错误: 未知 smarthome 操作 " + str(action), file=sys.stderr)
    return 2


def cmd_web(args) -> int:
    """移动端 Web/PWA 服务（0.20.0）：默认按配置关闭；需显式开启才监听，支持对话与相册/文件上传。"""
    from . import webui
    config = load_config(args.config)
    wcfg = config.get("webui") if isinstance(config.get("webui"), dict) else {}
    if wcfg.get("enabled", True) is False and not bool(getattr(args, "force", False)):
        print("Web UI 已关闭（config.json → webui.enabled=false）。为安全默认拒绝启动；"
              "如确需临时启用，请加 --force 或把配置改为 true。", file=sys.stderr)
        return 2
    return webui.run_web(config, config_path=args.config, host=args.host, port=args.port,
                         token=args.token or "", lan=bool(getattr(args, "lan", False)),
                         open_browser=bool(getattr(args, "open", False)),
                         verbose=bool(getattr(args, "verbose", False)))


def cmd_ui(args) -> int:
    """跨平台图形对话窗口（Windows 原生桌宠；macOS/Linux Tk；iOS/Android/无显示回退终端或 Web/PWA）。"""
    from . import platforms as pl
    config = load_config(args.config)
    p = pl.detect_platform()
    if getattr(args, "console", False):
        from . import crossui
        return crossui.run_console(config, config_path=args.config)
    if p["os"] == "ios":
        print("[ui] iOS 上 Tkinter 不可用：可在电脑上运行 `amika-ng web --lan` 用 Safari「添加到主屏幕」，"
              "或本机执行 `amika-ng web` 后 Safari 打开 127.0.0.1；现在进入终端对话。", file=sys.stderr)
        from . import crossui
        return crossui.run_console(config, config_path=args.config)
    if p["os"] == "windows" and not getattr(args, "tk", False):
        try:
            from .pet_app import PetApp
            app = PetApp(config, args.config, auto_speak=False)
            return app.run()
        except Exception as exc:
            print(f"[ui] 原生 3D 桌宠窗口不可用（{type(exc).__name__}: {exc}），改用跨平台窗口…", file=sys.stderr)
    try:
        from . import crossui
        return crossui.run_gui(config, config_path=args.config)
    except Exception as exc:
        print(f"[ui] 图形界面不可用（{type(exc).__name__}: {exc}），回退终端对话。", file=sys.stderr)
        from . import crossui
        return crossui.run_console(config, config_path=args.config)


def cmd_npu(args) -> int:
    """全平台 NPU：探测全部厂商（含手机）/ 厂商矩阵 / 运行时可用性 / 推理规划 / 自研 NPU-IR 与 INT8 微内核（0.20.0）。"""
    from . import npu as npu_mod
    action = getattr(args, "npu_action", "detect") or "detect"
    as_json = bool(getattr(args, "json", False))
    if action in ("detect", "list"):
        items = npu_mod.detect_npus()
        if as_json:
            print(json.dumps({"npus": items, "count": len(items)}, ensure_ascii=False, indent=2, default=str))
        else:
            print(npu_mod.format_detected(items))
        return 0
    if action == "matrix":
        rows = npu_mod.runtime_matrix()
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            print(npu_mod.format_matrix())
        return 0
    if action == "runtimes":
        rows = npu_mod.list_runtimes()
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
        else:
            print(npu_mod.format_runtimes())
        return 0
    if action == "plan":
        config = load_config(args.config)
        plan = npu_mod.plan_npu_inference(config if isinstance(config, dict) else None)
        if as_json:
            print(json.dumps(plan, ensure_ascii=False, indent=2, default=str))
        else:
            print(npu_mod.format_plan(plan))
        return 0
    if action == "run":
        graph = [{"op": "linear", "x": "input", "weight": "W", "bias": "b", "out": "h1", "relu": True},
                 {"op": "softmax", "x": "h1", "out": "prob"}]
        inputs = {"input": [[0.8, -0.4, 0.2], [-0.1, 0.6, 0.9]],
                  "W": [[0.5, -0.2], [0.3, 0.7], [-0.6, 0.4]],
                  "b": [0.05, -0.1]}
        res = npu_mod.run_ir(graph, inputs)
        if as_json:
            print(json.dumps({"runtime": res["runtime"], "shapes": res["shapes"], "h1": res["outputs"]["h1"],
                              "prob": res["outputs"]["prob"]}, ensure_ascii=False, indent=2))
        else:
            print("Amika 自研 NPU-IR 示例（linear(ReLU)→softmax；INT8 整数累加 + 定点重量化）：")
            print("  h1  :", [[round(v, 4) for v in row] for row in res["outputs"]["h1"]])
            print("  prob:", [[round(v, 4) for v in row] for row in res["outputs"]["prob"]])
            print("  runtime=" + res["runtime"] + "  shapes=" + str(res["shapes"]))
        return 0
    if action == "bench":
        res = npu_mod.benchmark_purepy(size=getattr(args, "size", 32) or 32, rounds=getattr(args, "rounds", 3) or 3)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(npu_mod.format_bench(res))
        return 0
    print("错误: 未知 npu 操作 " + str(action), file=sys.stderr)
    return 2


def _load_json_arg(raw) -> dict:
    from .business import BusinessError
    s = str(raw or "").strip()
    if not s:
        return {}
    p = _existing_file(s)
    if p is not None:
        s = p.read_text(encoding="utf-8")
    try:
        data = json.loads(s)
    except Exception as exc:
        raise BusinessError(f"--data 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise BusinessError("--data 必须是 JSON 对象")
    return data


def _split_numbers(text):
    return [float(x) for x in re.split(r"[\s,，;]+", str(text or "").strip()) if x]


def _business_ledger(led, args, cur: str, as_json: bool) -> int:
    """经营台账子操作（business ledger ...）。"""
    from . import business as biz
    words = list(args.target or [])
    sub = (words[0] if words else "report").lower()
    rest = words[1:]
    out = {}
    if sub in ("report", "报表", "summary"):
        out = led.report(start=args.start, end=args.end)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if as_json else led.report_text(out, cur))
        return 0
    if sub in ("products", "商品", "库存"):
        out = {"products": led.list_products(low_stock=args.low_stock)}
        if as_json:
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        else:
            if not out["products"]:
                print("（还没有商品，先用 `business ledger add-product SKU 名称 --price 售价 --cost 成本 --stock 库存` 登记）")
            for p in out["products"]:
                print(f"  {p['sku']:<10} {p['name']:<16} 售价 {cur}{p['price']:.2f}  成本 {cur}{p['unit_cost']:.2f}  库存 {p['stock']:g}")
        return 0
    if sub in ("customers", "客户"):
        out = {"customers": led.list_customers()}
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str) if as_json else "\n".join(
            f"  #{c['id']} {c['name']}  {c.get('phone') or ''}  {c.get('note') or ''}" for c in out["customers"]) or "（还没有客户）")
        return 0
    if sub in ("add-product", "add_product", "添加商品"):
        if len(rest) < 2:
            raise biz.BusinessError("用法：business ledger add-product SKU 名称 --price 售价 --cost 成本 --stock 库存")
        pid = led.add_product(rest[0], " ".join(rest[1:]), price=args.price or 0, unit_cost=args.cost or 0, stock=args.stock or 0)
        out = {"ok": True, "id": pid, "sku": rest[0]}
    elif sub in ("add-customer", "add_customer", "添加客户"):
        if not rest:
            raise biz.BusinessError("用法：business ledger add-customer 客户名 [--phone 电话]")
        cid = led.add_customer(" ".join(rest), phone=args.phone or "")
        out = {"ok": True, "id": cid, "name": " ".join(rest)}
    elif sub in ("sale", "order", "开单", "销售"):
        if len(rest) < 2:
            raise biz.BusinessError("用法：business ledger sale 客户名 SKU:数量 [SKU:数量 ...] [--unpaid] [--note 备注]")
        customer = rest[0]
        items = []
        for tok in rest[1:]:
            if ":" in tok or "：" in tok:
                k, q = re.split(r"[:：]", tok, maxsplit=1)
                items.append((k.strip(), float(q), None))
            elif "*" in tok:
                k, q = tok.split("*", 1)
                items.append((k.strip(), float(q), None))
            else:
                items.append((tok.strip(), 1.0, None))
        out = led.add_order(customer, items, note=args.note or "", paid=not args.unpaid)
    elif sub in ("expense", "支出"):
        if not rest:
            raise biz.BusinessError("用法：business ledger expense 金额 [--category 分类] [--note 备注]")
        out = led.record_expense(float(rest[0]), category=args.category or "费用", note=args.note or "", date=args.date)
    elif sub in ("income", "收入"):
        if not rest:
            raise biz.BusinessError("用法：business ledger income 金额 [--category 分类] [--note 备注]")
        out = led.add_transaction("income", float(rest[0]), category=args.category or "其他收入", note=args.note or "", date=args.date)
    elif sub in ("restock", "补货"):
        if len(rest) < 2:
            raise biz.BusinessError("用法：business ledger restock SKU 数量 [--cost 新进价]")
        out = led.restock(rest[0], float(rest[1]), unit_cost=args.cost if args.cost is not None else None)
    elif sub in ("pay", "收款"):
        if not rest:
            raise biz.BusinessError("用法：business ledger pay 订单号")
        out = led.mark_paid(int(rest[0]))
    else:
        raise biz.BusinessError("ledger 子操作支持：report/products/customers/add-product/add-customer/sale/expense/income/restock/pay")
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    else:
        print("✅ " + json.dumps(out, ensure_ascii=False, default=str))
    return 0


def cmd_hub(args) -> int:
    """DSH 插件市场自研镜像：stats/search/show/cover/import-skill/skills（0.15.0）。"""
    from . import plugin_hub as hub
    config = load_config(args.config)
    action = args.hub_action
    as_json = bool(getattr(args, "json", False))
    log = None if as_json else (lambda m: print(m, file=sys.stderr))
    try:
        if action in ("stats", "refresh"):
            out = hub.stats(config, refresh=True if action == "refresh" else bool(args.refresh))
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
            else:
                print(hub.format_stats(out))
            return 0
        if action == "search":
            q = " ".join(args.target or []).strip()
            out = hub.search(q, category=args.category, limit=args.limit or 10, sort=args.sort or ("relevance" if q else "stars"),
                             verified_only=bool(args.verified), config=config, refresh=bool(args.refresh))
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
            else:
                print(hub.format_results(out))
                for r in out["results"]:
                    print(f"      {r['url']}")
            return 0
        if action == "show":
            slug = " ".join(args.target or []).strip()
            item = hub.get(slug, config=config, refresh=bool(args.refresh))
            if item is None:
                print(f"未找到插件：{slug}", file=sys.stderr)
                return 1
            if as_json:
                print(json.dumps(item, ensure_ascii=False, indent=2, default=str))
            else:
                print(hub.format_item(item))
            return 0
        if action == "cover":
            rows = hub.cover(config, refresh=bool(args.refresh))
            if as_json:
                print(json.dumps(rows, ensure_ascii=False, indent=2, default=str))
            else:
                print(hub.format_cover(rows))
            return 0
        if action in ("import-skill", "import_skill", "learn"):
            slug = " ".join(args.target or []).strip()
            if not slug:
                print("错误: 请提供要吸收的插件名（slug）", file=sys.stderr)
                return 1
            out = hub.import_skill(slug, config=config, refresh=bool(args.refresh), force=bool(args.force), log=log)
            if as_json:
                print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
            else:
                print(("✅ 已吸收 DSH 技能：" if not out.get("already") else "ℹ 已存在：") + str(out.get("slug")) + "  →  " + str(out.get("path")))
                print("   " + str(out.get("note") or ""))
            return 0
        if action in ("skills", "local"):
            rows = hub.list_local_skills(config)
            if as_json:
                print(json.dumps({"skills": rows}, ensure_ascii=False, indent=2, default=str))
            else:
                print(f"自研技能库（自定义目录）已吸收 {len(rows)} 个技能：")
                for r in rows:
                    print(f"  · {r['slug']}  —  {r['path']}")
            return 0
        print(f"未知操作：{action}", file=sys.stderr)
        return 1
    except hub.PluginHubError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="amika_ng", description="AmikaNG：自研 NumPy 主核本地 AI 助手")
    parser.add_argument("--version", action="version", version=f"AmikaNG {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doctor = sub.add_parser("doctor", help="自检：硬件、显存预算、模型列表、规划")
    p_doctor.add_argument("--config", help="配置文件路径（默认 ./config.json 或 AMIKA_NG_CONFIG）")
    p_doctor.add_argument("--json", action="store_true", help="以 JSON 输出自检报告（0.41.15）")
    p_doctor.set_defaults(func=cmd_doctor)

    p_tune = sub.add_parser("tune", help="自动检测电脑配置并调优 config.json（安装程序安装时会自动执行）")
    p_tune.add_argument("--config", help="配置文件路径（默认 ./config.json 或 AMIKA_NG_CONFIG）")
    p_tune.add_argument("--dry-run", action="store_true", help="只显示检测与调优结果，不写入配置")
    p_tune.add_argument("--json", action="store_true", help="以 JSON 输出检测与调优报告")
    p_tune.set_defaults(func=cmd_tune)

    p_service = sub.add_parser(
        "service", help="把程序写入 Windows 后台进程：系统服务（开机自启，管理员）/ 当前用户登录自启动")
    p_service.add_argument("action", choices=["install", "uninstall", "start", "stop", "status", "run",
                                              "install-autostart", "uninstall-autostart"])
    p_service.add_argument("--python", help="注册服务 / 自启动使用的 python.exe（默认当前解释器）")
    p_service.add_argument("--no-start", action="store_true", help="注册后不立即启动")
    p_service.add_argument("--user-only", action="store_true", help="install-autostart 时只写当前用户登录自启动，不注册系统服务")
    p_service.set_defaults(func=cmd_service)

    p_copilot = sub.add_parser(
        "copilot", help="Microsoft Copilot（自研直连引擎，内置进程，不依赖 Edge / 浏览器）：status / models / use / login / poll / logout / ask")
    p_copilot.add_argument("action", choices=["status", "models", "use", "login", "poll", "logout", "import-login", "ask", "close"])
    p_copilot.add_argument("message", nargs="*", help="ask 时发送的话；use 时为模型 id 或名称")
    p_copilot.add_argument("--model", help="ask 时临时指定模型（auto / claude-sonnet-5.5 / claude-opus-5.5 / claude-fable-5 / gpt-6.2-sol / gpt-6.1-sol）")
    p_copilot.add_argument("--config")
    p_copilot.add_argument("--wait", type=float, default=0.0, help="login 后最多等待多少秒直到检测到已登录")
    p_copilot.add_argument("--account", help="要登录的微软帐号（邮箱），会写入配置；登录时在微软验证码页用该帐号确认")
    p_copilot.add_argument("--import-edge", action="store_true", help="已废弃（直连引擎不依赖 Edge）")
    p_copilot.add_argument("--json", action="store_true")
    p_copilot.set_defaults(func=cmd_copilot)

    p_models = sub.add_parser("models", help="查看自研本地模型池")
    p_models.add_argument("--config")
    p_models.add_argument("--catalog", action="store_true", help="列出模型目录（预设大小、最低配置、安装状态、本机推荐）")
    p_models.add_argument("--recommend", action="store_true", help="只显示按本机配置推荐的模型与理由")
    p_models.add_argument("--download", metavar="ID|recommended", help="下载指定模型预设，或 recommended 按本机配置自动下载推荐模型")
    p_models.add_argument("--use", metavar="ID", help="把已下载的预设设为默认激活模型（写入 config.json）")
    p_models.set_defaults(func=cmd_models)

    p_settings = sub.add_parser("settings", help="打开设置中心：AI 接口 / 本地模型下载与选择 / 环境自检 / 常规")
    p_settings.add_argument("--config")
    p_settings.add_argument("--describe", action="store_true", help="不打开窗口，只打印当前设置摘要")
    p_settings.set_defaults(func=cmd_settings)

    p_deps = sub.add_parser("deps", help="查看并从程序目录加载内置依赖（runtime/pydeps）")
    p_deps.add_argument("--json", action="store_true", help="以 JSON 输出依赖来源与状态")
    p_deps.set_defaults(func=cmd_deps)

    p_serve = sub.add_parser("serve", help="启动网关服务")
    p_serve.add_argument("--config")
    p_serve.add_argument("--host")
    p_serve.add_argument("--port", type=int)
    p_serve.add_argument("--preload", action="store_true", help="启动时预加载当前激活模型")
    p_serve.add_argument("--verbose", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_chat = sub.add_parser("chat", help="命令行对话测试")
    p_chat.add_argument("message", nargs="+")
    p_chat.add_argument("--config")
    p_chat.add_argument("--model", help="模型 id（本地 GGUF 名或远端模型 id），不填则自动")
    p_chat.add_argument("--stream", action="store_true")
    p_chat.add_argument("--system", help="系统提示词")
    p_chat.add_argument("--no-persona", dest="no_persona", action="store_true", help="关闭默认拟人人格系统提示")
    p_chat.add_argument("--max-tokens", type=int, default=256)
    p_chat.add_argument("--temperature", type=float, default=None)
    p_chat.set_defaults(func=cmd_chat)

    p_plan = sub.add_parser("plan", help="（已移除）原 GGUF 显存规划")
    p_plan.add_argument("--model", required=True, help="GGUF 文件路径")
    p_plan.add_argument("--ctx", type=int, default=4096)
    p_plan.add_argument("--kv", default="f16", choices=["f16", "q8_0", "q4_0"])
    p_plan.add_argument("--vram-mb", type=float, default=None, help="手动指定显存（MiB），不填用探测值")
    p_plan.add_argument("--vram-free-mb", type=float, default=None)
    p_plan.add_argument("--vendor", choices=["nvidia", "amd", "intel"], default="nvidia")
    p_plan.add_argument("--reserve", type=float, default=600)
    p_plan.add_argument("--overhead", type=float, default=256)
    p_plan.set_defaults(func=cmd_plan)

    p_interp = sub.add_parser("interpret", help="离线同传：WAV → whisper.cpp 识别 → 翻译 → 会议记录与纪要")
    p_interp.add_argument("audio", help="16kHz 单声道 16 位 WAV（其它 WAV 会自动转换）")
    p_interp.add_argument("--config")
    p_interp.add_argument("--title", help="会议标题（默认用文件名）")
    p_interp.add_argument("--source-lang", default=None, help="源语言（默认 auto 自动检测）")
    p_interp.add_argument("--target-lang", default=None, help="目标语言（默认配置里的 zh-CN）")
    p_interp.add_argument("--mode", choices=["standard", "high_precision", "hybrid"], default=None)
    p_interp.add_argument("--speaker", default="", help="说话人标签（例如 麦克风 / 系统内录）")
    p_interp.add_argument("--no-minutes", action="store_true", help="不生成纪要")
    p_interp.add_argument("--no-export", action="store_true", help="不导出 Markdown")
    p_interp.add_argument("--no-memory", action="store_true", help="不把纪要写入长期记忆")
    p_interp.add_argument("--docx", action="store_true", help="同时导出 Word（需要 python-docx）")
    p_interp.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    p_interp.set_defaults(func=cmd_interpret)

    p_meet = sub.add_parser("meetings", help="查看会议记录；correct 可人工修正某句并写回术语表")
    p_meet.add_argument("meetings_action", nargs="?", choices=["list", "show", "correct"], default="list")
    p_meet.add_argument("meeting_id", nargs="?")
    p_meet.add_argument("--seq", type=int, default=None, help="correct 用：句子序号")
    p_meet.add_argument("--source", default=None, help="correct 用：修正后的原文")
    p_meet.add_argument("--translated", default=None, help="correct 用：修正后的译文")
    p_meet.add_argument("--add-glossary", action="store_true", help="correct 用：把修正结果写回术语表")
    p_meet.add_argument("--lang", default=None, help="correct 用：术语表目标语言（默认会议目标语言）")
    p_meet.add_argument("--config")
    p_meet.add_argument("--json", action="store_true")
    p_meet.set_defaults(func=cmd_meetings)

    p_cal = sub.add_parser("calibrate", help="离线同传校准评测：对照标准答案统计 CER/WER 与关键信息保真率，判定是否达到目标（默认 98%%）")
    p_cal.add_argument("manifest", nargs="?", default="samples/calibration.json", help="校准清单 JSON（默认 samples/calibration.json）")
    p_cal.add_argument("--config")
    p_cal.add_argument("--mode", choices=["standard", "high_precision", "hybrid"], default=None)
    p_cal.add_argument("--target", type=float, default=None, help="目标分（默认取清单 target 或 0.98）")
    p_cal.add_argument("--case", default=None, help="只评测指定 id 的用例")
    p_cal.add_argument("--no-llm", action="store_true", help="只测语音识别，不调用本地 LLM 测翻译")
    p_cal.add_argument("--no-save", action="store_true", help="不把报告写到 output/calibration")
    p_cal.add_argument("--strict", action="store_true", help="未达标时以退出码 3 结束")
    p_cal.add_argument("--json", action="store_true")
    p_cal.set_defaults(func=cmd_calibrate)

    p_lang = sub.add_parser("languages", help="列出离线同传支持的 100 种语言 / 方言（ASR、翻译、TTS 语音）")
    p_lang.add_argument("--json", action="store_true")
    p_lang.set_defaults(func=cmd_languages)

    p_mem = sub.add_parser("memory", help="长期记忆管理：add/list/search/delete/archive/cleanup")
    p_mem.add_argument("memory_action", choices=["add", "list", "search", "delete", "archive", "cleanup"])
    p_mem.add_argument("value", nargs="?", help="内容 / 查询词 / 记忆 id")
    p_mem.add_argument("--config")
    p_mem.add_argument("--title")
    p_mem.add_argument("--kind", help="note / doc / code / preference / meeting / term")
    p_mem.add_argument("--tags")
    p_mem.add_argument("-k", "--k", type=int, default=8)
    p_mem.add_argument("--include-archived", action="store_true")
    p_mem.add_argument("--unarchive", action="store_true")
    p_mem.add_argument("--include-active", action="store_true")
    p_mem.add_argument("--days", type=int, default=30)
    p_mem.set_defaults(func=cmd_memory)

    p_live = sub.add_parser("live", help="实时同传：麦克风 + 系统内录 → 流式断句 → 识别翻译 → 置顶双语字幕")
    p_live.add_argument("--config")
    p_live.add_argument("--source", choices=["mic", "loopback", "both"], default="both",
                        help="音源：mic 麦克风 / loopback 系统内录 / both 双轨（默认）")
    p_live.add_argument("--source-lang", default=None, help="源语言（默认 auto 自动检测）")
    p_live.add_argument("--target-lang", default=None, help="目标语言（默认配置里的 zh-CN）")
    p_live.add_argument("--mode", choices=["standard", "high_precision", "hybrid"], default=None)
    p_live.add_argument("--title", help="会议标题")
    p_live.add_argument("--duration", type=float, default=None, help="运行多少秒后自动停止并生成纪要（默认一直运行到 Ctrl+C）")
    p_live.add_argument("--no-subtitle", action="store_true", help="不显示悬浮字幕窗，只在终端输出")
    p_live.add_argument("--no-minutes", action="store_true", help="结束时不再生成纪要")
    p_live.add_argument("--no-export", action="store_true", help="结束时不导出 Markdown")
    p_live.add_argument("--no-memory", action="store_true", help="不把纪要写入长期记忆")
    p_live.add_argument("--docx", action="store_true", help="同时导出 Word（需要 python-docx）")
    p_live.add_argument("--mic", default=None, help="麦克风设备名称关键字或 id（默认用配置 audio.mic）")
    p_live.add_argument("--loopback", default=None, help="系统内录扬声器关键字或 id（默认用配置 audio.loopback）")
    p_live.add_argument("--list-devices", action="store_true", help="列出麦克风与系统内录设备后退出")
    p_live.set_defaults(func=cmd_live)

    p_tray = sub.add_parser("tray", help="启动系统托盘控制端 + 字幕窗（原生 Win32 托盘，零第三方依赖）")
    p_tray.add_argument("--config")
    p_tray.add_argument("--no-subtitle", action="store_true", help="不创建字幕窗（只保留托盘与终端输出）")
    p_tray.set_defaults(func=cmd_tray)

    p_setup = sub.add_parser("setup", help="环境自检与自动安装：依赖包 / whisper.cpp / 语音模型 / 配置一次补齐")
    p_setup.add_argument("--config")
    p_setup.add_argument("--check", action="store_true", help="只检测不安装")
    p_setup.add_argument("--all", action="store_true", help="同时安装可选组件（高精度 Whisper 模型、python-docx）")
    p_setup.add_argument("--skip-model", action="store_true", help="跳过语音模型自动下载")
    p_setup.add_argument("--skip-pip", action="store_true", help="不执行 pip 安装")
    p_setup.add_argument("--skip-runtime", action="store_true", help="不下载 whisper.cpp / 模型")
    p_setup.add_argument("--pip-index", default=None, help="给依赖指定 pip 镜像源")
    p_setup.add_argument("--repair", action="store_true", help="强制重装 whisper.cpp 与语音模型")
    p_setup.add_argument("--json", action="store_true", help="以 JSON 输出检测与安装结果")
    p_setup.set_defaults(func=cmd_setup)

    p_run = sub.add_parser("run", help="桌宠主程序启动（默认命令）：单进程单实例，3D 龙女桌宠为主界面 + AI 助手 + 网关 + 托盘")
    p_run.add_argument("--config")
    p_run.add_argument("--no-subtitle", action="store_true", help="不创建字幕窗（仅旧托盘模式生效）")
    p_run.add_argument("--no-auto", action="store_true", help="启动前只检测环境，不自动安装")
    p_run.add_argument("--verbose", action="store_true")
    p_run.add_argument("--no-pet", action="store_true", help="旧模式：不启用龙女桌宠主程序，仅大脑网关 + 托盘")
    p_run.add_argument("--no-gateway", action="store_true", help="桌宠模式下不启动 HTTP 网关线程")
    p_run.add_argument("--no-tray", action="store_true", help="桌宠模式下不创建系统托盘")
    p_run.add_argument("--no-chat", action="store_true", help="桌宠模式下不启用 AI 对话面板")
    p_run.add_argument("--no-speak", action="store_true", help="桌宠模式下 AI 回复不自动语音播报")
    p_run.set_defaults(func=cmd_run)

    p_agent = sub.add_parser("agent", help="工具 Agent：让模型调用内置工具（时间/计算/文件/记忆/视觉/TTS）完成任务")
    p_agent.add_argument("--config")
    p_agent.add_argument("--model", default=None)
    p_agent.add_argument("--max-steps", type=int, default=None)
    p_agent.add_argument("--shell", action="store_true", help="允许调用 shell 工具（默认关闭）")
    p_agent.add_argument("--skill", default=None, help="用指定编程技能处理任务（如 tdd / diagnose / to-prd）")
    p_agent.add_argument("--list-tools", action="store_true", help="列出可用工具")
    p_agent.add_argument("--quiet", action="store_true", help="不显示工具调用过程")
    p_agent.add_argument("--json", action="store_true")
    p_agent.add_argument("task", nargs="*", help="要完成的任务描述")
    p_agent.set_defaults(func=cmd_agent)

    p_mic = sub.add_parser("mic", help="麦克风增强自测：自研 WASAPI 采集 + 降噪/AGC/高通/限幅前后对比")
    p_mic.add_argument("--config")
    p_mic.add_argument("--seconds", type=float, default=3.0, help="采集秒数（默认 3 秒）")
    p_mic.add_argument("--device", default=None, help="麦克风名称关键字或 id")
    p_mic.add_argument("--backend", default=None, help="auto / wasapi / sounddevice / soundcard")
    p_mic.add_argument("--no-enhance", action="store_true", help="不做增强，只输出原始音频指标")
    p_mic.add_argument("--list", action="store_true", help="列出麦克风设备")
    p_mic.add_argument("--json", action="store_true")
    p_mic.set_defaults(func=cmd_mic)

    p_tts = sub.add_parser("tts", help="语音合成：自研 Windows 原生 TTS（可叠加 Piper）")
    p_tts.add_argument("--config")
    p_tts.add_argument("--lang", default=None)
    p_tts.add_argument("--voice", choices=["auto", "native"], default="auto", help="auto=优先 Piper 否则原生 / native=强制自研原生")
    p_tts.add_argument("--timbre", default=None, help="自研音色库音色（id/名称，如 longnv、moli_yujie、mengwa；见 amika-ng voicebank list）")
    p_tts.add_argument("--engine", choices=["auto", "piper", "windows", "speech", "speech3", "self"], default=None,
                       help="覆盖配置里的 engine：speech=阶段2自研声学模型，speech3=阶段3帧级声码器，self=自研共振峰兜底")
    p_tts.add_argument("--out", default=None, help="输出 WAV 路径")
    p_tts.add_argument("--play", action="store_true", help="合成后播放")
    p_tts.add_argument("--list", action="store_true", help="列出自研 TTS 语言/语音与 Piper 状态")
    p_tts.add_argument("--json", action="store_true")
    p_tts.add_argument("text", nargs="*", help="要朗读的文字")
    p_tts.set_defaults(func=cmd_tts)

    p_vis = sub.add_parser("vision", help="视觉模块：抓屏/摄像头/图片描述（OpenCV 私有运行时优先）")
    p_vis.add_argument("--config")
    p_vis.add_argument("--screen", action="store_true", help="抓取屏幕并描述（默认）")
    p_vis.add_argument("--camera", action="store_true", help="抓取摄像头并描述")
    p_vis.add_argument("--index", type=int, default=None, help="摄像头序号")
    p_vis.add_argument("--image", default=None, help="分析指定图片文件")
    p_vis.add_argument("--list-cameras", action="store_true", help="列出摄像头")
    p_vis.add_argument("--out", default=None, help="保存抓到的画面（BMP）")
    p_vis.add_argument("--json", action="store_true")
    p_vis.set_defaults(func=cmd_vision)

    p_l2d = sub.add_parser("live2d", help="单独启动自研 3D 龙女桌宠窗口（OpenGL GPU 渲染优先，透明置顶）")
    p_l2d.add_argument("--config")
    p_l2d.add_argument("--say", default=None, help="显示一条字幕气泡")
    p_l2d.add_argument("--duration", type=float, default=None, help="气泡停留秒数")
    p_l2d.add_argument("--seconds", type=float, default=None, help="自动退出前运行秒数（默认一直运行）")
    p_l2d.add_argument("--action", default=None, help="启动时触发一个龙女动作（wave/dance/fly/spin/jump/bow/shy/sit/sleep/eat 等）")
    p_l2d.add_argument("--renderer", choices=["auto", "gl", "soft", "2d"], default=None, help="渲染器：auto=OpenGL GPU 优先，失败自动回退软件 3D / 2D")
    p_l2d.add_argument("--width", type=int, default=None, help="窗口宽度（默认 330）")
    p_l2d.add_argument("--height", type=int, default=None, help="窗口高度（默认 460）")
    p_l2d.add_argument("--no-roam", action="store_true", help="关闭桌面漫游")
    p_l2d.add_argument("--list-actions", action="store_true", help="列出全部可用动作")
    p_l2d.add_argument("--demo", action="store_true", help="只输出状态演示 JSON，不创建窗口")
    p_l2d.set_defaults(func=cmd_live2d)

    p_npu = sub.add_parser("npu", help="全平台 NPU：探测所有厂商（含手机 NPU）/ 运行时 / 推理规划 / 自研 INT8 微内核（0.20.0）")
    p_npu.add_argument("npu_action", nargs="?", default="detect",
                       choices=["detect", "list", "matrix", "runtimes", "plan", "run", "bench"])
    p_npu.add_argument("--config")
    p_npu.add_argument("--json", action="store_true")
    p_npu.add_argument("--size", type=int, default=32, help="bench 的矩阵大小")
    p_npu.add_argument("--rounds", type=int, default=3, help="bench 的轮数")
    p_npu.set_defaults(func=cmd_npu)


    p_ld = sub.add_parser("longdoc", help="长文处理：导入分块/检索/带引用问答/分段摘要/长文写作")
    p_ld.add_argument("--config")
    p_ld.add_argument("--json", action="store_true")
    p_ld.add_argument("ld_action", choices=["import", "list", "search", "ask", "summarize", "write", "remove", "status"],
                      help="操作：import/list/search/ask/summarize/write/remove/status")
    p_ld.add_argument("target", nargs="?", default=None, help="文件路径 / 查询词 / 问题 / 文档ID / 写作主题")
    p_ld.add_argument("--title", default=None, help="导入时覆盖标题")
    p_ld.add_argument("--doc", action="append", default=None, help="限定文档 ID，可重复")
    p_ld.add_argument("--top", type=int, default=None, help="检索返回块数")
    p_ld.add_argument("--chunk-size", type=int, default=None, help="导入分块大小（字符）")
    p_ld.add_argument("--overlap", type=int, default=None, help="分块重叠（字符）")
    p_ld.add_argument("--sections", type=int, default=None, help="长文写作小节数")
    p_ld.add_argument("--chars", type=int, default=None, help="长文写作目标字数")
    p_ld.add_argument("--out", default=None, help="长文写作输出 Markdown 路径")
    p_ld.add_argument("--model", default=None, help="覆盖使用的模型（如远端大上下文模型）")
    p_ld.add_argument("--mode", choices=["hybrid", "bm25", "vector"], default=None, help="检索模式（默认取配置 retrieval_mode）")
    p_ld.add_argument("--no-llm", action="store_true", help="不调用大模型，仅用离线检索/抽取式模式")
    p_ld.set_defaults(func=cmd_longdoc)

    p_bk = sub.add_parser("books", help="5000 本书级本地书库：SQLite 倒排画像粗筛 + 候选书内块级精排（add/search/ask/stats/list/remove）")
    p_bk.add_argument("bk_action", choices=["add", "import", "search", "ask", "stats", "list", "remove"],
                      help="操作：add(目录或文件，增量)/search/ask/stats/list/remove")
    p_bk.add_argument("target", nargs="?", default=None, help="文件或目录路径 / 查询词 / 问题 / book_id")
    p_bk.add_argument("--config")
    p_bk.add_argument("--json", action="store_true")
    p_bk.add_argument("--title", default=None, help="add 单个文件时覆盖书名")
    p_bk.add_argument("--top", type=int, default=None, help="search/ask 返回块数")
    p_bk.add_argument("--candidates", type=int, default=None, help="粗筛候选书数量（默认 8）")
    p_bk.add_argument("--limit", type=int, default=None, help="add 时最多导入文件数 / list 时最多显示书数")
    p_bk.add_argument("--no-recursive", action="store_true", help="add 目录时不递归子目录")
    p_bk.add_argument("--chunk-size", type=int, default=None)
    p_bk.add_argument("--overlap", type=int, default=None)
    p_bk.add_argument("--no-llm", action="store_true", help="ask 时只用离线抽取式回答，不调用大模型")
    p_bk.add_argument("--model", default=None, help="ask 时覆盖使用的模型")
    p_bk.set_defaults(func=cmd_books)

    p_at = sub.add_parser("attach", help="文件上传：本地文件/目录/图片/文档/音视频/网络直链/data URL → 附件库（可注入对话）")
    p_at.add_argument("at_action", choices=["add", "import", "list", "text", "remove", "doctor"],
                      help="操作：add(可多个路径或链接)/list/text/remove/doctor(自检并可按需自动安装解析组件)")
    p_at.add_argument("--install", action="store_true", help="doctor 时自动 pip 安装缺失的文档解析组件（pypdf/docx/pptx/openpyxl）")
    p_at.add_argument("target", nargs="*", default=None, help="文件/目录/链接 / 附件 id")
    p_at.add_argument("--config")
    p_at.add_argument("--json", action="store_true")
    p_at.add_argument("--title", default=None, help="覆盖附件标题")
    p_at.add_argument("--note", default=None, help="备注")
    p_at.add_argument("--kind", default=None, help="list 时按类型过滤：image/document/audio/video/archive/other")
    p_at.add_argument("--limit", type=int, default=None)
    p_at.add_argument("--chars", type=int, default=None, help="text 时最多输出字符数")
    p_at.set_defaults(func=cmd_attach)

    p_st = sub.add_parser("storage", help="磁盘探测：probe/status 列出全部磁盘容量；ensure 检查保存路径，空间不足自动换盘")
    p_st.add_argument("st_action", choices=["probe", "status", "ensure"], help="操作：probe/status/ensure")
    p_st.add_argument("target", nargs="?", default=None, help="ensure 时要检查的目录或文件路径")
    p_st.add_argument("--config")
    p_st.add_argument("--json", action="store_true")
    p_st.add_argument("--purpose", default=None, help="ensure 时用途名（换盘后的子目录名，如 books/attachments）")
    p_st.add_argument("--file", action="store_true", help="ensure 时把目标当作文件路径")
    p_st.set_defaults(func=cmd_storage)
    p_pf = sub.add_parser("platform", help="跨平台信息：系统/发行版/架构、能力矩阵、各系统安装指南（0.20.0）")
    p_pf.add_argument("pf_action", nargs="?", default="info", choices=["info", "matrix", "guide"],
                      help="info=当前平台 / matrix=平台能力矩阵 / guide=安装指南")
    p_pf.add_argument("--config")
    p_pf.add_argument("--json", action="store_true")
    p_pf.set_defaults(func=cmd_platform)
    p_ui = sub.add_parser("ui", help="跨平台图形对话窗口（Windows 原生 3D 桌宠；Linux/macOS Tk 窗口；无显示自动回退终端）")
    p_ui.add_argument("--config")
    p_ui.add_argument("--tk", action="store_true", help="Windows 也强制使用 Tk 跨平台窗口")
    p_ui.add_argument("--console", action="store_true", help="强制终端对话（适用于 SSH / Termux）")
    p_ui.set_defaults(func=cmd_ui)
    p_web = sub.add_parser("web", help="移动端 Web/PWA 界面（0.20.0）：iPhone/iPad/Android Safari/Chrome 打开并添加到主屏幕，支持对话与上传")
    p_web.add_argument("--config")
    p_web.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机 127.0.0.1；手机访问用 --lan 或 0.0.0.0）")
    p_web.add_argument("--port", type=int, default=8765, help="端口（默认 8765）")
    p_web.add_argument("--token", default="", help="访问口令（局域网共享建议设置；URL 用 ?token=口令）")
    p_web.add_argument("--lan", action="store_true", help="监听 0.0.0.0 并打印局域网地址（供 iPhone/iPad 等手机浏览器访问）")
    p_web.add_argument("--open", action="store_true", help="启动后自动在本机浏览器打开")
    p_web.add_argument("--verbose", action="store_true", help="打印 HTTP 访问日志")
    p_web.add_argument("--force", action="store_true", help="即使配置中 webui.enabled=false 也强制启动（不推荐；默认关闭以保安全）")
    p_web.set_defaults(func=cmd_web)
    p_sh = sub.add_parser("smarthome", help="智能家居（0.20.0）：局域网发现（ARP/SSDP/mDNS/子网扫描）+ Home Assistant 接入 + Tasmota/Shelly/Hue/Yeelight 控制")
    p_sh.add_argument("sh_action", nargs="?", default="list", choices=["discover", "scan", "list", "control", "ha"],
                      help="discover=局域网发现 / scan=扫描私有子网 / list=已保存设备 / control=控制设备 / ha=HA 状态或同步")
    p_sh.add_argument("target", nargs="?", default=None, help="control 时为设备名或 id；ha 时为 status|sync")
    p_sh.add_argument("action", nargs="?", default=None, help="control 时动作：on/off/toggle/开/关/切换/set_temp/open/close/lock/...")
    p_sh.add_argument("--config")
    p_sh.add_argument("--json", action="store_true")
    p_sh.add_argument("--scan", action="store_true", help="discover 时同时扫描私有子网端口")
    p_sh.add_argument("--subnet", default=None, help="扫描私有网段（如 192.168.1.0/24 或 192.168.1.1-50；禁止公网）")
    p_sh.add_argument("--ports", default=None, help="逗号分隔端口（默认 80,443,8080,8123,5000,55443）")
    p_sh.add_argument("--timeout", type=float, default=None, help="超时秒数（discover 默认 2.0；scan 默认 0.25）")
    p_sh.add_argument("--no-ssdp", action="store_true")
    p_sh.add_argument("--no-mdns", action="store_true")
    p_sh.add_argument("--no-arp", action="store_true")
    p_sh.add_argument("--no-ha", action="store_true")
    p_sh.add_argument("--no-hue", action="store_true")
    p_sh.add_argument("--brightness", type=int, default=None)
    p_sh.add_argument("--brightness-pct", dest="brightness_pct", type=float, default=None)
    p_sh.add_argument("--temperature", type=float, default=None)
    p_sh.add_argument("--position", type=int, default=None)
    p_sh.add_argument("--channel", type=int, default=None)
    p_sh.add_argument("--volume-level", dest="volume_level", type=float, default=None)
    p_sh.add_argument("--percentage", type=int, default=None)
    p_sh.set_defaults(func=cmd_smarthome)
    p_av = sub.add_parser("avatar", help="自研数字人（0.20.0）：角色库 / 情绪与口型（viseme）状态预览")
    p_av.add_argument("av_action", nargs="?", default="list", choices=["list", "preview"], help="list=角色库 / preview=当前角色状态与口型预览")
    p_av.add_argument("--config")
    p_av.add_argument("--json", action="store_true")
    p_av.set_defaults(func=cmd_avatar)
    p_mt = sub.add_parser("maintain", help="自维护（0.20.0）：环境体检 / 自维护闭环 / 清理临时 / 修复目录 / 备份 / 历史")
    p_mt.add_argument("mt_action", nargs="?", default="check", choices=["check", "auto", "clean", "repair", "backup", "history"])
    p_mt.add_argument("--config")
    p_mt.add_argument("--json", action="store_true")
    p_mt.add_argument("--apply", action="store_true", help="clean/repair 实际执行（否则仅预览）")
    p_mt.add_argument("--updates", action="store_true", help="auto 时同时检查更新")
    p_mt.add_argument("--days", type=int, default=None, help="clean 保留天数")
    p_mt.add_argument("--output", default=None, help="backup 输出 zip 路径")
    p_mt.add_argument("--limit", type=int, default=20)
    p_mt.set_defaults(func=cmd_maintain)
    p_sec = sub.add_parser("security", help="安全审计与加固（0.20.0）：audit / integrity / baseline / scan / harden / perms / ports")
    p_sec.add_argument("sec_action", nargs="?", default="audit", choices=["audit", "integrity", "baseline", "scan", "harden", "perms", "ports"])
    p_sec.add_argument("path", nargs="?", default=None, help="scan 时的扫描目录")
    p_sec.add_argument("--config")
    p_sec.add_argument("--json", action="store_true")
    p_sec.add_argument("--deep", action="store_true", help="audit 时执行特征扫描")
    p_sec.add_argument("--force", action="store_true", help="baseline 强制重建")
    p_sec.add_argument("--apply", action="store_true", help="harden 实际执行")
    p_sec.set_defaults(func=cmd_security)
    p_rs = sub.add_parser("rescue", help="独立救援环境（0.24.0）：Linux 7.4.0-rc7 内核校验/initramfs/启动项/修复")
    p_rs.add_argument("rescue_action", nargs="?", default="status",
                      choices=["status", "detect", "inspect", "build-initramfs", "install-boot", "build-kernel-script", "plan"])
    p_rs.add_argument("--config")
    p_rs.add_argument("--json", action="store_true")
    p_rs.add_argument("--path", default=None, help="inspect 时的内核源码/镜像路径")
    p_rs.add_argument("--output", default=None, help="initramfs 输出路径 / 启动项目录 / 构建脚本输出路径")
    p_rs.add_argument("--kernel-version", dest="kernel_version", default=None)
    p_rs.add_argument("--apply", action="store_true", help="install-boot 实际写入引导（默认仅预览）")
    p_rs.add_argument("--root-uuid", dest="root_uuid", default="<HOST-ROOT-UUID>")
    p_rs.set_defaults(func=cmd_rescue)
    p_hs = sub.add_parser("hostsec", help="宿主机安全防御（0.24.0，主动自保）：audit/posture/baseline/integrity/block/active_defense/quarantine/report")
    p_hs.add_argument("hostsec_action", nargs="?", default="audit",
                      choices=["audit", "posture", "baseline", "integrity", "status", "chain", "monitor",
                               "block", "unblock", "quarantine", "report", "active_defense", "defend", "counter"])
    p_hs.add_argument("target", nargs="?", default=None, help="IP 或待隔离文件路径")
    p_hs.add_argument("--config")
    p_hs.add_argument("--json", action="store_true")
    p_hs.add_argument("--apply", action="store_true", help="实际执行封禁/隔离/监控处置（需同时 --confirm）")
    p_hs.add_argument("--confirm", action="store_true", help="明确确认危险操作")
    p_hs.add_argument("--force", action="store_true", help="baseline 强制重建")
    p_hs.add_argument("--reason", default="cli")
    p_hs.add_argument("--output", default=None, help="report 输出路径")
    p_hs.set_defaults(func=cmd_hostsec)
    p_sv = sub.add_parser("survival", help="病毒环境生存与自愈（0.24.0）：安全模式/金副本/评估/自愈")
    p_sv.add_argument("survival_action", nargs="?", default="status",
                      choices=["status", "cycle", "safe-mode", "golden", "verify", "self-heal"])
    p_sv.add_argument("target", nargs="?", default="", help="safe-mode: on/off")
    p_sv.add_argument("--config")
    p_sv.add_argument("--json", action="store_true")
    p_sv.add_argument("--apply", action="store_true", help="实际进入安全模式/创建金副本/自愈")
    p_sv.add_argument("--confirm", action="store_true", help="明确确认自愈/处置")
    p_sv.add_argument("--reason", default="cli")
    p_sv.set_defaults(func=cmd_survival)
    p_sr = sub.add_parser("selfrepair", help="自动修复与自编程（0.24.0）：诊断/金副本恢复/生成代码/补丁提案与校验/显式应用")
    p_sr.add_argument("repair_action", nargs="?", default="status",
                      choices=["status", "diagnose", "cycle", "policy", "generate", "propose", "validate", "apply"])
    p_sr.add_argument("target", nargs="?", default="", help="propose: 目标 amika_ng/*.py；validate/apply: 提案 id")
    p_sr.add_argument("--config")
    p_sr.add_argument("--json", action="store_true")
    p_sr.add_argument("--apply", action="store_true", help="实际执行修复/写入（需同时 --confirm）")
    p_sr.add_argument("--confirm", action="store_true", help="明确确认写入/恢复")
    p_sr.add_argument("--allow-code", dest="allow_code", action="store_true", help="明确允许把校验通过的补丁写入核心源码")
    p_sr.add_argument("--source-file", dest="source_file", default="", help="propose 时提供补丁源码文件")
    p_sr.add_argument("--reason", default="cli")
    p_sr.add_argument("--task", default="", help="generate 的任务描述")
    p_sr.add_argument("--name", default="", help="generate 的文件名")
    p_sr.add_argument("--language", default="python")
    p_sr.set_defaults(func=cmd_selfrepair)
    p_si = sub.add_parser("selfiterate", help="自我完善维护与自我版本升级迭代（0.32.0）：status/plan/maintain/apply/rollback/history")
    p_si.add_argument("iter_action", nargs="?", default="status",
                      choices=["status", "plan", "maintain", "apply", "rollback", "history"])
    p_si.add_argument("--config")
    p_si.add_argument("--json", action="store_true")
    p_si.add_argument("--bump", default="patch", choices=["patch", "minor", "major"], help="版本提升级别")
    p_si.add_argument("--note", default="", help="本次迭代说明")
    p_si.add_argument("--proposal", default=None, help="要应用的自动修复补丁提案 id")
    p_si.add_argument("--apply", action="store_true", help="实际执行维护/迭代写入")
    p_si.add_argument("--confirm", action="store_true", help="明确确认写入/回滚")
    p_si.add_argument("--allow-code", dest="allow_code", action="store_true", help="明确允许写核心源码补丁")
    p_si.set_defaults(func=cmd_selfiterate)
    p_up = sub.add_parser("update", help="自动升级迭代（0.20.0）：status / check / download / apply / rollback / auto")
    p_up.add_argument("up_action", nargs="?", default="status", choices=["status", "check", "download", "apply", "rollback", "auto"])
    p_up.add_argument("--config")
    p_up.add_argument("--json", action="store_true")
    p_up.add_argument("--feed-url", dest="feed_url", default=None, help="更新清单 URL（也可 config.update.feed_url 或 AMIKA_UPDATE_FEED）")
    p_up.add_argument("--archive", default=None, help="apply 时指定已下载的包（.zip/.whl/.tar.gz）")
    p_up.add_argument("--apply", action="store_true", help="auto 时下载并应用更新")
    p_up.set_defaults(func=cmd_update)
    p_sc = sub.add_parser("selfcode", help="上网学习 + 自写代码（0.20.0）：抓取网页/文档学习 → 自写模块 → 语法校验 → 沙箱运行")
    p_sc.add_argument("sc_action", nargs="?", default="status", choices=["status", "learn", "write", "run", "list"])
    p_sc.add_argument("target", nargs="?", default=None, help="learn: 网址或搜索主题；write: 任务描述；run: 沙箱脚本路径")
    p_sc.add_argument("--url", action="append", default=[], help="learn/write 时指定学习网址（可多次）")
    p_sc.add_argument("--config")
    p_sc.add_argument("--json", action="store_true")
    p_sc.add_argument("--name", default=None, help="write 时输出模块名")
    p_sc.add_argument("--language", default="python", help="write 语言：python / bash / javascript")
    p_sc.add_argument("--run", action="store_true", help="write 后立即在沙箱运行")
    p_sc.add_argument("--pages", type=int, default=4, help="最多学习网页数")
    p_sc.add_argument("--timeout", type=float, default=10.0, help="抓取/运行超时秒数")
    p_sc.add_argument("--limit", type=int, default=50)
    p_sc.set_defaults(func=cmd_selfcode)

    p_ap = sub.add_parser("apps", help="本机软件：探测已装软件 / 启动 / 打开文件 / 缺软件自动安装（0.15.0）")
    p_ap.add_argument("apps_action", choices=["list", "catalog", "search", "launch", "open", "install", "doctor"],
                      help="操作：list(已装软件)/catalog(内置目录)/search/launch/open/install/doctor")
    p_ap.add_argument("target", nargs="?", default=None, help="软件名/可执行文件路径/文件或网址")
    p_ap.add_argument("--config")
    p_ap.add_argument("--json", action="store_true")
    p_ap.add_argument("--category", default=None, help="按分类过滤：office/design/cad/dev/media/utility/system/comm")
    p_ap.add_argument("--filter", default=None, help="list/search 关键词过滤")
    p_ap.add_argument("--limit", type=int, default=None)
    p_ap.add_argument("--refresh", action="store_true", help="忽略缓存重新探测")
    p_ap.add_argument("--catalog", action="store_true", help="list 时只列内置目录命中的软件")
    p_ap.add_argument("--missing", action="store_true", help="catalog 时只列本机未安装的")
    p_ap.add_argument("--method", default="auto", help="install 方式：auto/winget/choco")
    p_ap.add_argument("--auto-install", action="store_true", help="launch 时未安装则先自动安装再启动")
    p_ap.add_argument("--dry-run", action="store_true", help="install/launch 只显示将执行的命令")
    p_ap.add_argument("--arg", action="append", default=None, help="启动参数（可多次）")
    p_ap.add_argument("--file", action="append", default=None, help="随软件打开的文件（可多次）")
    p_ap.set_defaults(func=cmd_apps)

    p_mk = sub.add_parser("make", help="自研内容生成器：一句话或 JSON 规格生成 docx/xlsx/pptx/pdf/svg/md/html（0.15.0）")
    p_mk.add_argument("kind", help="docx/word、xlsx/excel、pptx/ppt、pdf、svg/chart、md、html")
    p_mk.add_argument("target", nargs="*", default=None, help="生成需求描述（自然语言）")
    p_mk.add_argument("--spec", default=None, help="结构化 JSON 规格文件（blocks / sheets / slides / chart）")
    p_mk.add_argument("--out", default=None, help="输出文件路径（默认 output/maker/<标题>-<时间>.<ext>）")
    p_mk.add_argument("--open", action="store_true", help="生成后用本机软件打开")
    p_mk.add_argument("--offline", action="store_true", help="不调用大模型，直接按 Markdown/文本排版")
    p_mk.add_argument("--config")
    p_mk.add_argument("--json", action="store_true")
    p_mk.set_defaults(func=cmd_make)

    p_bn = sub.add_parser("business", help="商业能力：盈亏平衡/定价/现金流/预测/市场/画布/SWOT/手册/商业计划书/经营台账（0.15.0）")
    p_bn.add_argument("bn_action", choices=["breakeven", "unit", "pricing", "cashflow", "projection", "market",
                                            "canvas", "swot", "guide", "plan", "ledger", "proactive", "autopilot"],
                      help="breakeven/unit/pricing/cashflow/projection/market/canvas/swot/guide/plan/ledger/proactive/autopilot")
    p_bn.add_argument("--execute", action="store_true", help="autopilot：允许执行安全自动补货（仍需 --confirm 与配置 business.proactive.auto_restock=true）")
    p_bn.add_argument("--confirm", action="store_true", help="autopilot：确认执行自动动作")
    p_bn.add_argument("target", nargs="*", default=None, help="名称 / 台账子操作（report/products/customers/add-product/...）/ guide 主题")
    p_bn.add_argument("--config")
    p_bn.add_argument("--json", action="store_true")
    p_bn.add_argument("--price", type=float, default=None, help="售价")
    p_bn.add_argument("--cost", type=float, default=None, help="单位成本")
    p_bn.add_argument("--fixed", type=float, default=None, help="固定成本（月）")
    p_bn.add_argument("--units", type=float, default=None, help="预计销量")
    p_bn.add_argument("--other-variable-cost", dest="other_variable_cost", type=float, default=None)
    p_bn.add_argument("--tax-pct", dest="tax_pct", type=float, default=None, help="税率 %%（如 6 表示 6%%）")
    p_bn.add_argument("--margin", type=float, default=None, help="pricing：目标毛利率 %%")
    p_bn.add_argument("--markup", type=float, default=None, help="pricing：成本加价率 %%")
    p_bn.add_argument("--fees-pct", dest="fees_pct", type=float, default=None, help="pricing：平台佣金等 %%")
    p_bn.add_argument("--competitor", type=float, default=None, help="pricing：竞品价格")
    p_bn.add_argument("--start-balance", dest="start_balance", type=float, default=None, help="cashflow：期初现金")
    p_bn.add_argument("--inflows", default=None, help="cashflow：每月流入，逗号分隔（不足补最后值）")
    p_bn.add_argument("--outflows", default=None, help="cashflow：每月流出，逗号分隔")
    p_bn.add_argument("--months", type=int, default=None)
    p_bn.add_argument("--start-revenue", dest="start_revenue", type=float, default=None, help="projection：首月收入")
    p_bn.add_argument("--growth", type=float, default=None, help="projection：月增长率 %%")
    p_bn.add_argument("--gross-margin", dest="gross_margin", type=float, default=None, help="projection：毛利率 %%")
    p_bn.add_argument("--start-cash", dest="start_cash", type=float, default=None)
    p_bn.add_argument("--initial-investment", dest="initial_investment", type=float, default=None)
    p_bn.add_argument("--tam", type=float, default=None, help="market：总体市场规模")
    p_bn.add_argument("--sam", type=float, default=None, help="market：可服务比例 %%（默认 30）")
    p_bn.add_argument("--som", type=float, default=None, help="market：可获取比例 %%（默认 10）")
    p_bn.add_argument("--data", default=None, help="canvas/swot/plan：JSON 文件或 JSON 字符串")
    p_bn.add_argument("--format", default=None, help="plan：md/docx/pdf/html")
    p_bn.add_argument("--out", default=None, help="plan/ledger report：输出文件")
    p_bn.add_argument("--offline", action="store_true", help="plan：不调用大模型，用模板生成")
    p_bn.add_argument("--start", default=None, help="ledger report：开始日期 YYYY-MM-DD")
    p_bn.add_argument("--end", default=None, help="ledger report：结束日期 YYYY-MM-DD")
    p_bn.add_argument("--low-stock", dest="low_stock", type=float, default=None, help="ledger products：只列库存不高于该值的")
    p_bn.add_argument("--stock", type=float, default=None, help="add-product：初始库存")
    p_bn.add_argument("--phone", default=None, help="add-customer：电话")
    p_bn.add_argument("--category", default=None, help="ledger expense/income：分类")
    p_bn.add_argument("--note", default=None, help="备注")
    p_bn.add_argument("--date", default=None, help="日期 YYYY-MM-DD")
    p_bn.add_argument("--unpaid", action="store_true", help="ledger sale：赊账未收款")
    p_bn.set_defaults(func=cmd_business)

    p_hb = sub.add_parser("hub", help="DSH 插件市场（dsh-plugin.org）镜像与技能吸收：stats/search/show/cover/import-skill/skills（0.15.0）")
    p_hb.add_argument("hub_action", choices=["stats", "refresh", "search", "show", "cover", "import-skill", "skills"],
                      help="stats/refresh(重新拉目录)/search/show/cover(11 大类原生覆盖)/import-skill(吸收 SKILL.md)/skills(已吸收)")
    p_hb.add_argument("target", nargs="*", default=None, help="搜索关键词 / 插件 slug")
    p_hb.add_argument("--category", default=None, help="分类：interface/session/memory/tools/agent/workflow/integration/model/dev/knowledge/fun")
    p_hb.add_argument("--limit", type=int, default=None)
    p_hb.add_argument("--sort", default=None, help="stars/forks/updated/added/name/relevance")
    p_hb.add_argument("--verified", action="store_true", help="只看已验证")
    p_hb.add_argument("--refresh", action="store_true", help="忽略缓存重新拉取目录")
    p_hb.add_argument("--force", action="store_true", help="import-skill 覆盖已存在的技能")
    p_hb.add_argument("--config")
    p_hb.add_argument("--json", action="store_true")
    p_hb.set_defaults(func=cmd_hub)

    p_sk = sub.add_parser("skills", help="编程技能（Matt Pocock Skills）：list/show/search/prompt/setup/run")
    p_sk.add_argument("--config")
    p_sk.add_argument("--json", action="store_true")
    p_sk.add_argument("sk_action", choices=["list", "show", "search", "prompt", "setup", "run", "registry", "install"],
                      help="操作：list/show/search/prompt/setup/run/registry/install")
    p_sk.add_argument("target", nargs="?", default=None, help="技能名 / 检索词 / 任务描述 / 项目目录")
    p_sk.add_argument("--category", default=None, help="list 时按分类过滤：engineering/productivity/misc/personal/in-progress")
    p_sk.add_argument("--skill", default=None, help="prompt/run 时显式指定技能名（如 tdd、diagnose）")
    p_sk.add_argument("--top", type=int, default=None, help="search 返回数量")
    p_sk.add_argument("--max-chars", type=int, default=None, help="show 输出字符上限")
    p_sk.add_argument("--no-refs", action="store_true", help="show 时不附带参考文档（tests.md 等）")
    p_sk.add_argument("--tracker", choices=["local", "github", "gitlab"], default=None, help="setup 的 issue 跟踪方式")
    p_sk.add_argument("--labels", default=None, help="setup 的标签映射 JSON，如 {\"ready-for-agent\":\"afk-ready\"}")
    p_sk.add_argument("--layout", choices=["single", "multi"], default=None, help="setup 的领域文档布局")
    p_sk.add_argument("--main-file", default=None, help="setup 写入 AGENTS.md 或 CLAUDE.md")
    p_sk.add_argument("--force", action="store_true", help="setup 时覆盖已存在的 docs/agents 文件")
    p_sk.add_argument("--model", default=None, help="run 使用的模型")
    p_sk.add_argument("--max-steps", type=int, default=None, help="run 的最大工具步数")
    p_sk.add_argument("--shell", action="store_true", help="run 时允许调用 shell（默认关闭）")
    p_sk.add_argument("--quiet", action="store_true", help="run 时不打印过程")
    p_sk.add_argument("--skill-id", dest="skill_id", default=None, help="install 时指定技能名（目录名或 frontmatter name）")
    p_sk.set_defaults(func=cmd_skills)

    p_img = sub.add_parser("image", help="图像生成（dsh-image-gen 能力）：status/generate/batch/edit")
    p_img.add_argument("--config")
    p_img.add_argument("--json", action="store_true")
    p_img.add_argument("img_action", choices=["status", "generate", "batch", "edit"], help="操作")
    p_img.add_argument("prompt", nargs="*", help="提示词（batch 时每个参数是一条提示词）")
    p_img.add_argument("--provider", default=None, help="auto/openai/gemini/comfyui/mock")
    p_img.add_argument("--model", default=None)
    p_img.add_argument("--size", default=None, help="如 1024x1024 / 1536x1024")
    p_img.add_argument("-n", "--count", type=int, default=1, help="生成张数")
    p_img.add_argument("--out-dir", default=None, help="输出目录（相对配置文件目录）")
    p_img.add_argument("--image", default=None, help="edit 时的参考图片路径")
    p_img.add_argument("--prompts-file", default=None, help="batch 时每行一条提示词的文本或 JSON 数组文件")
    p_img.set_defaults(func=cmd_image)

    p_vo = sub.add_parser("voice", help="语音工作室（VoiceStudio 后端 + 本地回退）：status/voices/speech/transcribe/profile")
    p_vo.add_argument("--config")
    p_vo.add_argument("--json", action="store_true")
    p_vo.add_argument("voice_action", choices=["status", "voices", "speech", "transcribe", "profile"], help="操作")
    p_vo.add_argument("text", nargs="*", help="speech 的文本 / transcribe 的音频路径")
    p_vo.add_argument("--text", dest="text_value", default=None, help="speech 的文本（也可用位置参数）")
    p_vo.add_argument("--voice", default=None, help="voice id 或本地声音档案名")
    p_vo.add_argument("--model", default=None, help="TTS/ASR 模型名")
    p_vo.add_argument("--lang", default="zh-CN", help="speech 的语言（本地回退 TTS 使用）")
    p_vo.add_argument("--backend", choices=["auto", "voicestudio", "local"], default="auto")
    p_vo.add_argument("--out", default=None, help="语音输出文件路径")
    p_vo.add_argument("--format", default=None, help="speech: wav/mp3/...；transcribe: verbose_json/json/text")
    p_vo.add_argument("--speed", type=float, default=None)
    p_vo.add_argument("--audio", default=None, help="transcribe 的音频文件")
    p_vo.add_argument("--transcribe-lang", default=None, help="转写语言提示（如 zh / ru / en）")
    p_vo.add_argument("--profile-action", choices=["list", "add", "remove"], default="list")
    p_vo.add_argument("--profile-name", default=None)
    p_vo.add_argument("--voice-id", default=None)
    p_vo.add_argument("--description", default=None)
    p_vo.set_defaults(func=cmd_voice)

    p_vb = sub.add_parser("voicebank", help="自研音色库（0.25.0）：list/status/use/compile/import-pack/analyze/process/speak/fusion")
    p_vb.add_argument("--config")
    p_vb.add_argument("--json", action="store_true")
    p_vb.add_argument("vb_action", choices=["list", "status", "use", "compile", "import-pack", "analyze", "process", "speak", "fusion"], help="操作")
    p_vb.add_argument("target", nargs="?", default=None, help="音色名/参考音频/语音包 zip/文本")
    p_vb.add_argument("--name", default=None, help="compile 时的新音色名称")
    p_vb.add_argument("--voice", default=None, help="音色 id（compile）或 process/speak 使用的音色")
    p_vb.add_argument("--description", default=None)
    p_vb.add_argument("--out", default=None, help="process/speak 输出 WAV")
    p_vb.add_argument("--lang", default="zh-CN")
    p_vb.add_argument("--style", default=None, help="fusion 风格：gentle/cheerful/serious/sad/story/news")
    p_vb.add_argument("--backend", default="auto", help="fusion 本地 TTS 后端：auto/windows/piper")
    p_vb.add_argument("--no-supermodel", action="store_true", help="fusion 不调用自研超模型前端，只用规则规划")
    p_vb.add_argument("--prefix", default="pack", help="import-pack 生成音色 id 前缀")
    p_vb.set_defaults(func=cmd_voicebank)

    p_lin = sub.add_parser("lingua", help="多语言/方言识别与同传准确率增强（0.25.0）：status/detect/dialect/enhance")
    p_lin.add_argument("--config")
    p_lin.add_argument("--json", action="store_true")
    p_lin.add_argument("lingua_action", choices=["status", "detect", "dialect", "enhance"], help="操作")
    p_lin.add_argument("text", nargs="*", help="待识别/增强文本")
    p_lin.add_argument("--text", dest="text_value", default=None)
    p_lin.add_argument("--hint", default=None, help="语种提示（如 zh / en / ru / yue），或 auto")
    p_lin.set_defaults(func=cmd_lingua)

    p_ds = sub.add_parser("design", help="设计工作台（dsh-design-studio 能力）：kinds/guide/tokens/frames/scaffold/lint/list/status")
    p_ds.add_argument("--config")
    p_ds.add_argument("--json", action="store_true")
    p_ds.add_argument("design_action", choices=["kinds", "guide", "tokens", "frames", "scaffold", "lint", "list", "status"])
    p_ds.add_argument("name", nargs="?", default=None, help="工程名（scaffold）或 HTML 文件（lint）")
    p_ds.add_argument("--kind", default=None, help="界面类型 web/app/tablet/miniprogram/poster/slides/diagram/bigscreen/...")
    p_ds.add_argument("--width", type=int, default=None)
    p_ds.add_argument("--height", type=int, default=None)
    p_ds.add_argument("--title", default=None)
    p_ds.add_argument("--variant", default="default", help="tokens 时 default 或 ha")
    p_ds.add_argument("--project", default=None, help="lint 时检查的工程名")
    p_ds.add_argument("--path", default=None, help="lint 时的 HTML 文件路径")
    p_ds.add_argument("--html", default=None, help="lint 时直接检查的 HTML 字符串")
    p_ds.add_argument("--no-skill", action="store_true", help="guide 时只读 references，不带 SKILL.md")
    p_ds.add_argument("--max-chars", type=int, default=None)
    p_ds.add_argument("--force", action="store_true")
    p_ds.set_defaults(func=cmd_design)

    p_st = sub.add_parser("story", help="故事创作（inkos 能力）：list/create/status/outline/write/review/rewrite/export")
    p_st.add_argument("--config")
    p_st.add_argument("--json", action="store_true")
    p_st.add_argument("story_action", choices=["genres", "list", "create", "status", "outline", "outline-set", "style",
                                               "write", "review", "rewrite", "export"])
    p_st.add_argument("name", nargs="?", default=None, help="书名（create）或项目标识/标题")
    p_st.add_argument("--genre", default=None, help="类型：玄幻/都市/悬疑/科幻/言情/历史/短剧/剧本/互动影游/无限流")
    p_st.add_argument("--premise", default=None, help="一句话梗概/核心设定")
    p_st.add_argument("--target-chapters", type=int, default=None)
    p_st.add_argument("--target-chars", type=int, default=None)
    p_st.add_argument("--chapters", type=int, default=None, help="outline 时生成的章数")
    p_st.add_argument("--chapter", type=int, default=None, help="章节号（review/rewrite 必填；write 省略则写下一章）")
    p_st.add_argument("--instructions", default=None, help="写作/改写附加指令")
    p_st.add_argument("--word-count", type=int, default=None)
    p_st.add_argument("--focus", default=None, help="审稿额外关注点")
    p_st.add_argument("--fmt", default=None, help="export 格式 txt/md")
    p_st.add_argument("--out", default=None, help="export 输出路径")
    p_st.add_argument("--include-outline", action="store_true")
    p_st.add_argument("--outline-file", default=None, help="outline-set 的大纲 Markdown 文件（- 为 stdin）")
    p_st.add_argument("--style-file", default=None, help="style 的文风规则 Markdown 文件（- 为 stdin）")
    p_st.add_argument("--force", action="store_true")
    p_st.set_defaults(func=cmd_story)

    p_cad = sub.add_parser("cad", help="CAD 图纸（NewbimAI-CADViewer 能力）：DXF/DWG 读图、统计、测量、对比、导出")
    p_cad.add_argument("--config")
    p_cad.add_argument("--json", action="store_true")
    p_cad.add_argument("cad_action", choices=["status", "doctor", "summary", "readout", "layers", "blocks", "text",
                                              "stats", "measure", "compare", "export", "open"])
    p_cad.add_argument("paths", nargs="*", help="图纸路径；measure 时为 kind 与 points；compare 时为 base 与 target")
    p_cad.add_argument("--find", default=None, help="text 时的子串过滤")
    p_cad.add_argument("--layer", default=None, help="text 时的图层过滤")
    p_cad.add_argument("--all", action="store_true", help="layers 时包含没有实体的图层")
    p_cad.add_argument("--min-ref", type=int, default=None)
    p_cad.add_argument("--limit", type=int, default=None)
    p_cad.add_argument("--kind", default=None, help="measure 类型：distance/length/area/angle/radius")
    p_cad.add_argument("--points", default=None, help="measure 坐标，如 \"0,0;3000,4000\"")
    p_cad.add_argument("--base", default=None, help="compare 基准图路径（旧图）")
    p_cad.add_argument("--target", default=None, help="compare 对比图路径（新图）")
    p_cad.add_argument("--tolerance", type=float, default=None)
    p_cad.add_argument("--max-changes", type=int, default=None)
    p_cad.add_argument("--fmt", "--to", dest="fmt", default=None, help="export 格式：json/svg/dxf/png/pdf")
    p_cad.add_argument("--out", default=None, help="export 输出路径")
    p_cad.set_defaults(func=cmd_cad)

    p_sm = sub.add_parser("selfmodel", help="Amika 自研 AI 模型（原创 NumPy Transformer：进程内训练 / 推理 / 与大模型互补 / 自进化）")
    p_sm.add_argument("sm_action", choices=["status", "train", "chat", "evolve", "evolve-code", "distill", "teachers", "speech", "speech-train", "speech3", "speech3-train", "speech3-eval", "speech3-auto", "speech6", "speech6-train", "speech-asr", "speech-asr-train", "speech-asr-transcribe", "supertrain"])
    p_sm.add_argument("--wav", default=None, help="speech-asr-transcribe 的 16k 单声道 WAV")
    p_sm.add_argument("--asr-dir", default=None, help="speech-asr 自研 ASR 权重目录（默认 data/speech_multi/pro_asr）")
    p_sm.add_argument("text", nargs="*", help="chat 的对话内容 / evolve-code 的改进目标")
    p_sm.add_argument("--config")
    p_sm.add_argument("--json", action="store_true")
    p_sm.add_argument("--steps", type=int, default=None)
    p_sm.add_argument("--fresh", action="store_true", help="train 时丢弃旧权重全新训练")
    p_sm.add_argument("--raw", action="store_true", help="chat 时只问自研模型本身，不经过互补大脑")
    p_sm.add_argument("--greedy", action="store_true", help="raw 时使用贪心解码")
    p_sm.add_argument("--mode", choices=["complement", "own", "remote"], default=None, help="互补大脑工作模式")
    p_sm.add_argument("--image", action="append", default=None, help="chat 时附带图片路径/URL（可重复；0.22.0 多模态视觉条件融合）")
    p_sm.add_argument("--no-router", action="store_true", help="chat 时不加载本地大模型做兜底")
    p_sm.add_argument("--max-tokens", dest="max_tokens", type=int, default=None)
    p_sm.add_argument("--temperature", type=float, default=None)
    p_sm.add_argument("--research", action="store_true", help="evolve 时先自科研（失败样本→教师蒸馏→续训）")
    p_sm.add_argument("--apply", action="store_true", help="evolve-code 时通过沙盒测试后写回源码")
    p_sm.add_argument("--test", action="store_true", help="evolve-code 时在源码沙盒副本里运行测试")
    p_sm.add_argument("--tests", default="tests", help="evolve-code 沙盒测试路径")
    p_sm.add_argument("--file", default=None, help="distill：教师数据文件或目录（OpenAI JSON/JSONL/CSV/纯文本对话）")
    p_sm.add_argument("--topics", default=None, help="distill：用配置的教师模型合成的主题，逗号分隔")
    p_sm.add_argument("--pairs", type=int, default=None, help="distill：每个主题合成的问答对数（默认 3）")
    p_sm.add_argument("--dry-run", action="store_true", help="distill：只统计不写语料、不训练")
    p_sm.add_argument("--teacher-model", dest="teacher_model", default=None, help="distill：合成时指定教师模型名（如 claude-opus-5.5 / gpt-6.2-sol / deepseek-reasoner）")
    p_sm.add_argument("--teacher", dest="teacher", default=None,
                      help="distill：指定教师后端（copilot / deepseek-web / 其他 provider 名）；teachers 子命令可按 --teacher 过滤")
    p_sm.add_argument("--teacher-thinking", dest="teacher_thinking", default=None,
                      help="distill：教师思考强度（Claude Fable 5 支持 low/medium/high/xhigh/max）")
    p_sm.add_argument("--out", default=None, help="speech 合成输出 WAV / speech-train 权重目录")
    p_sm.add_argument("--epochs", type=int, default=None, help="speech-train 训练轮数")
    p_sm.add_argument("--corpus", default=None, help="speech3-train / speech3-auto / speech6-train 真实语料目录（manifest.jsonl 或 wav+同名txt）")
    p_sm.add_argument("--weights", default=None, help="speech6 指定 speech_pro.npz 权重路径")
    p_sm.add_argument("--lang", default="zh-CN", help="speech6 合成语言")
    p_sm.add_argument("--voice", default=None, help="speech6 / speech3 合成音色（如 longnv）")
    p_sm.add_argument("--target-score", type=float, default=4.0, help="speech3-auto 目标质量代理分（1~5，非真人 MOS）")
    p_sm.add_argument("--max-rounds", type=int, default=4, help="speech3-auto 最大迭代轮数")
    p_sm.add_argument("--deploy-builtin", action="store_true", help="speech3-auto 达标/完成后把最佳权重复制进随包 builtin")
    p_sm.set_defaults(func=cmd_selfmodel)

    p_th = sub.add_parser("think", aliases=["deepthink"],
                          help="正常模式深度思考（0.24.0）：规划→推演→审查→整理多阶段推理")
    p_th.add_argument("text", nargs="*", help="要深度思考的问题")
    p_th.add_argument("--config")
    p_th.add_argument("--json", action="store_true")
    p_th.add_argument("--depth", type=int, default=None, help="推理阶段数 1-4（默认 3）")
    p_th.add_argument("--mode", choices=["auto", "deep", "off"], default=None, help="临时覆盖深度思考模式")
    p_th.add_argument("--trace", action="store_true", help="输出各阶段内容（默认只输出最终答案）")
    p_th.add_argument("--status", action="store_true", help="查看深度思考配置状态")
    p_th.set_defaults(func=cmd_think)

    p_dsweb = sub.add_parser("dsweb", aliases=["deepseek-web"],
                             help="DeepSeek 网页版接入（0.22.0）：userToken 登录、模型列表、状态、网页对话（非官方接口）")
    p_dsweb.add_argument("dsweb_action", choices=["status", "models", "token", "chat", "clear"])
    p_dsweb.add_argument("text", nargs="*", help="chat 的问题；token 的 userToken 值")
    p_dsweb.add_argument("--model", default=None, help="chat 使用的网页模型：deepseek-web-chat（快速）或 deepseek-web-reasoner（深度思考）")
    p_dsweb.add_argument("--token", default=None, help="直接提供 userToken（不写入配置，单次使用）")
    p_dsweb.add_argument("--max-tokens", dest="max_tokens", type=int, default=None)
    p_dsweb.add_argument("--json", action="store_true")
    p_dsweb.add_argument("--config")
    p_dsweb.set_defaults(func=cmd_dsweb)

    p_sup = sub.add_parser("super", help="Amika-Super 自研超模型：自动探测硬件 / 自适应档位 / 一键安装（去除本地大模型依赖）")
    p_sup.add_argument("sup_action", choices=["detect", "plan", "install", "status", "chat"])
    p_sup.add_argument("text", nargs="*", help="chat 的对话内容")
    p_sup.add_argument("--config")
    p_sup.add_argument("--json", action="store_true")
    p_sup.add_argument("--tier", choices=["lite", "nano", "micro", "standard", "pro", "ultra"], default=None,
                       help="手动指定档位（默认按硬件自动探测；不满足时自动降级）")
    p_sup.add_argument("--store-dir", dest="store_dir", default=None, help="模型安装目录（默认 data/supermodel，空间不足自动换盘）")
    p_sup.add_argument("--max-tokens", dest="max_tokens", type=int, default=None)
    p_sup.add_argument("--temperature", type=float, default=None)
    p_sup.add_argument("--force-lite", dest="force_lite", action="store_true", help="chat 时强制使用零依赖 Lite 内核")
    p_sup.set_defaults(func=cmd_super)

    p_sb = sub.add_parser("superbody", help="超级多模态统一层（0.26.0）：超模型大脑 + 摄像头/屏幕视觉 + 长期记忆 + 自研 ASR/TTS + Live2D 身体")
    p_sb.add_argument("sb_action", choices=["status", "capabilities", "invoke", "chat", "look",
                                           "transcribe", "speak", "listen", "realtime",
                                           "compact", "lowspec", "compress", "decompress", "inspect", "persona"])
    p_sb.add_argument("--name", default=None, help="invoke 的能力名，例如 business.calc")
    p_sb.add_argument("--args", dest="cap_args", default=None, help="invoke 的 JSON 参数对象")
    p_sb.add_argument("--confirm", action="store_true", help="invoke 时确认操作")
    p_sb.add_argument("--allow-dangerous", dest="allow_dangerous", action="store_true",
                      help="invoke 时允许高危能力（需同时 --confirm）")
    p_sb.add_argument("text", nargs="*", help="chat/look/speak 的文本内容")
    p_sb.add_argument("--config")
    p_sb.add_argument("--json", action="store_true")
    p_sb.add_argument("--image", default=None, help="chat/look 使用的图片路径（也可用 --camera/--screen）")
    p_sb.add_argument("--camera", action="store_true", help="通过摄像头看外面")
    p_sb.add_argument("--screen", action="store_true", help="看屏幕")
    p_sb.add_argument("--speak", action="store_true", help="chat/listen 后用自研 TTS 播报")
    p_sb.add_argument("--no-play", dest="no_play", action="store_true", help="speak 只合成不播放")
    p_sb.add_argument("--persona", default=None, help="persona 动作：切换人格 amika/professional/genki")
    p_sb.add_argument("--seconds", type=float, default=None, help="录音秒数")
    p_sb.add_argument("--turns", type=int, default=1, help="listen/realtime 的轮数")
    p_sb.add_argument("--max-tokens", dest="max_tokens", type=int, default=None)
    p_sb.add_argument("--language", default=None, help="语言代码（如 zh-CN/ru-RU）")
    p_sb.add_argument("--wav", default=None, help="transcribe 的 WAV 路径")
    p_sb.add_argument("--out", default=None, help="speak 输出 WAV 路径")
    p_sb.add_argument("--src", default=None, help="compress/decompress/inspect 的源文件")
    p_sb.add_argument("--dst", default=None, help="compress/decompress 的输出文件")
    p_sb.add_argument("--older-than", dest="older_than", type=float, default=0.0, help="compact 只处理早于 N 秒的文件")
    p_sb.add_argument("--min-bytes", dest="min_bytes", type=int, default=None, help="compact 的最小文件字节数")
    p_sb.add_argument("--keep", action="store_true", help="compress/compact 保留原文件")
    p_sb.add_argument("--dry-run", dest="dry_run", action="store_true", help="compact 只统计不压缩")
    p_sb.set_defaults(func=cmd_superbody)

    p_pc = sub.add_parser("sysctrl", aliases=["pc"], help="系统控制中心（0.21.0）：查看系统/进程、打开应用、剪贴板、音量、亮度、电源、服务、受限系统命令")
    p_pc.add_argument("pc_action", choices=["info", "list_processes", "kill_process", "run_command", "open", "launch",
                                            "clipboard", "volume", "brightness", "power", "service"])
    p_pc.add_argument("target", nargs="*", help="目标：命令/路径/应用名/服务名；volume/brightness/power/service 的 op 等")
    p_pc.add_argument("--op", default=None, help="子操作，如 volume get/set/mute/up/down；clipboard get/set；service list/status/start/stop/restart")
    p_pc.add_argument("--name", default=None, help="服务名或应用名")
    p_pc.add_argument("--level", type=int, default=None, help="音量/亮度设置值 0-100")
    p_pc.add_argument("--pid", type=int, default=None, help="kill_process 的进程 PID")
    p_pc.add_argument("--text", default=None, help="clipboard set 的文本")
    p_pc.add_argument("--limit", type=int, default=30, help="list_processes 返回数量")
    p_pc.add_argument("--sort", default="cpu", choices=["cpu", "mem", "name"])
    p_pc.add_argument("--timeout", type=float, default=None, help="run_command 超时（秒）")
    p_pc.add_argument("--confirm", action="store_true", help="确认执行危险操作（kill/shutdown/restart/run_command/service 变更）")
    p_pc.add_argument("--force", action="store_true", help="kill_process 强制结束")
    p_pc.add_argument("--dry-run", dest="dry_run", action="store_true", help="只返回将执行的命令，不真正执行")
    p_pc.add_argument("--json", action="store_true")
    p_pc.add_argument("--config")
    p_pc.set_defaults(func=cmd_sysctrl)

    p_lx = sub.add_parser("latex", help="自研 LaTeX 排版引擎（0.21.0）：公式转矢量 SVG / 文档编译 HTML，纯标准库无需 TeX Live")
    p_lx.add_argument("lx_action", choices=["math", "compile", "demo"], help="math=公式转 SVG；compile=LaTeX/Markdown+数学编译 HTML；demo=生成演示")
    p_lx.add_argument("text", nargs="*", help="公式文本、文档文本或文件路径")
    p_lx.add_argument("--in", dest="inp", default=None, help="输入文件路径（公式或文档；也可直接给位置参数）")
    p_lx.add_argument("--out", default=None, help="输出文件路径（math 默认 .svg，compile 默认 .html）")
    p_lx.add_argument("--title", default=None)
    p_lx.add_argument("--font-size", dest="font_size", type=float, default=None)
    p_lx.add_argument("--json", action="store_true")
    p_lx.add_argument("--config")
    p_lx.set_defaults(func=cmd_latex)

    p_lg = sub.add_parser("lang", help="多语言文本识别与统计（0.21.0）：识别语种/文字系统/分句/分词/字符统计，纯标准库")
    p_lg.add_argument("text", nargs="*", help="待识别文本（也可用 --in 文件）")
    p_lg.add_argument("--in", dest="inp", default=None, help="输入文本文件（UTF-8）")
    p_lg.add_argument("--json", action="store_true")
    p_lg.add_argument("--config")
    p_lg.set_defaults(func=cmd_lang)

    p_rs = sub.add_parser("research", help="独立学术 + 独立科研：项目台账 / 自主研究循环 / 文献检索 / 论文精读 / 实验设计 / 统计分析 / 报告 / 同行评议")
    p_rs.add_argument("res_action", choices=["status", "new", "show", "run", "lit", "paper", "design", "stats", "analyze", "write", "review",
                                             "meta", "multiple", "nonparam", "simulate", "bib", "cite", "draft", "latex", "rebuttal",
                                             "screen", "prisma", "grade", "agenda", "plot"])
    p_rs.add_argument("text", nargs="*", help="研究问题、检索关键词、文件路径等")
    p_rs.add_argument("--config")
    p_rs.add_argument("--json", action="store_true")
    p_rs.add_argument("--project", default=None, help="项目编号（show/write 省略时取最近项目）")
    p_rs.add_argument("--title", default=None)
    p_rs.add_argument("--question", default=None)
    p_rs.add_argument("--field", default=None)
    p_rs.add_argument("--hypothesis", default=None)
    p_rs.add_argument("--limit", type=int, default=None)
    p_rs.add_argument("--offline", action="store_true", help="lit/run 时不联网检索")
    p_rs.add_argument("--max-sources", dest="max_sources", type=int, default=None)
    p_rs.add_argument("--no-router", action="store_true")
    p_rs.add_argument("--test", default="auto", help="stats/analyze 检验：auto/welch/anova/chi/corr/spearman/ols/describe/power")
    p_rs.add_argument("--file", default=None)
    p_rs.add_argument("--group", default=None)
    p_rs.add_argument("--value", default=None)
    p_rs.add_argument("--alpha", type=float, default=None)
    p_rs.add_argument("--power", type=float, default=None)
    p_rs.add_argument("--effect", type=float, default=None, help="power 时效应量 d")
    p_rs.add_argument("--a", default=None, help="stats 第一组数值，如 \"1,2,3\"")
    p_rs.add_argument("--b", default=None, help="stats 第二组数值")
    p_rs.add_argument("--table", default=None, help="chi 时的列联表，如 \"10,20;30,15\"")
    p_rs.add_argument("--out", default=None, help="write/draft/latex/bib/plot 等的输出路径")
    p_rs.add_argument("--effects", default=None, help="meta：效应值列表，如 \"0.2,0.5,0.35\"")
    p_rs.add_argument("--ses", default=None, help="meta：标准误列表")
    p_rs.add_argument("--labels", default=None, help="meta：研究标签（逗号分隔）")
    p_rs.add_argument("--model", default="auto", help="meta 模型：auto/fixed/random")
    p_rs.add_argument("--pvals", default=None, help="multiple：p 值列表")
    p_rs.add_argument("--method", default="bh", help="multiple：校正方法 bh/by/holm/bonferroni")
    p_rs.add_argument("--include", default=None, help="screen：纳入关键词（逗号分隔）")
    p_rs.add_argument("--exclude", default=None, help="screen：排除关键词（逗号分隔）")
    p_rs.add_argument("--n", type=int, default=None, help="simulate：样本量")
    p_rs.add_argument("--n-sim", dest="n_sim", type=int, default=None, help="simulate：模拟次数")
    p_rs.add_argument("--seed", type=int, default=None, help="simulate：随机种子")
    p_rs.add_argument("--rho", type=float, default=None, help="simulate：相关系数（给定时做相关功效模拟）")
    p_rs.add_argument("--identified", type=int, default=None, help="prisma：识别记录数")
    p_rs.add_argument("--duplicates", type=int, default=0, help="prisma：重复记录数")
    p_rs.add_argument("--excluded", type=int, default=0, help="prisma：标题/摘要排除数")
    p_rs.add_argument("--fulltext", type=int, default=None, help="prisma：全文评估篇数")
    p_rs.add_argument("--excluded-ft", dest="excluded_ft", type=int, default=0, help="prisma：全文排除篇数")
    p_rs.add_argument("--included", type=int, default=None, help="prisma：最终纳入篇数")
    p_rs.add_argument("--x", default=None, help="plot：散点图 X 列名")
    p_rs.add_argument("--y", default=None, help="plot：散点图 Y 列名")
    p_rs.add_argument("--kind", default=None, help="plot：图表类型 bar/box/scatter/hist")
    p_rs.set_defaults(func=cmd_research)

    p_fr = sub.add_parser("frontier", help="0.33.0 前沿自研能力：搬家/屏幕代理/局域网面板/逆向/看板/创作/低代码/科研/求职/UIUX/户型/公文/PPT/游戏/CAD/办公/边缘视觉/短剧/量化研究/救援内核")
    p_fr.add_argument("action", choices=["status", "migrate-plan", "migrate-bundle", "migrate-restore", "migrate-software",
                                         "screen-plan", "screen-run", "lan-discover", "lan-panel", "reverse", "kanban",
                                         "creator", "autoclip", "video", "lowcode", "research", "job", "uiux", "floorplan", "widgets",
                                         "convert", "trade", "gongwen", "ppt", "game", "cad", "office", "edge", "drama",
                                         "rescue-status", "rescue-plan", "rescue-action"])
    p_fr.add_argument("text", nargs="*", help="输入文本/源路径/输出路径")
    p_fr.add_argument("--out", default=None, help="输出文件或目录")
    p_fr.add_argument("--spec", default=None, help="JSON 规格文件")
    p_fr.add_argument("--execute", action="store_true", help="真实执行（默认 dry-run/规划）")
    p_fr.add_argument("--approved", action="store_true", help="已获宿主批准的高风险动作")
    p_fr.add_argument("--confirm", action="store_true", help="显式确认高风险能力")
    p_fr.add_argument("--allow-dangerous", dest="allow_dangerous", action="store_true")
    p_fr.add_argument("--include-dir", dest="include_dirs", action="append", default=[])
    p_fr.add_argument("--limit", type=int, default=0)
    p_fr.add_argument("--json", action="store_true")
    p_fr.set_defaults(func=cmd_frontier)

    p_pc = sub.add_parser("presence", help="0.34.0 随叫随到的身体投屏：唤醒词 + DLNA/Chromecast/AirPlay/Miracast，支持有线/无线局域网")
    p_pc.add_argument("action", choices=["status", "devices", "say", "summon", "dismiss", "serve", "daemon"])
    p_pc.add_argument("text", nargs="*", help="唤醒文本或目标名称")
    p_pc.add_argument("--target", default=None, help="按设备名称/IP 指定投屏目标")
    p_pc.add_argument("--port", type=int, default=8877)
    p_pc.add_argument("--timeout", type=float, default=1.6)
    p_pc.add_argument("--dry-run", dest="dry_run", action="store_true")
    p_pc.add_argument("--loops", type=int, default=0, help="daemon 最大轮数，0=常驻")
    p_pc.add_argument("--json", action="store_true")
    p_pc.set_defaults(func=cmd_presence)

    from .selfmodel_toolbox_cli import register_cli as _register_selfmodel_toolbox_cli
    _register_selfmodel_toolbox_cli(sub)

    return parser


def _cli_router(config, *, require_llama: bool = False):
    """为 CLI 构造路由器（失败返回 None，不中断命令）。参数名保留仅为旧调用兼容。"""
    try:
        router = ProviderRouter.from_config(config)
        if require_llama:
            ok = any(str(getattr(b, "provider_type", "")) in ("amika_super", "amika_self") for b in router.backends)
            if not ok:
                return None
        return router
    except Exception:
        return None


def cmd_think(args) -> int:
    """正常模式深度思考：多阶段规划/推演/审查/整理（0.24.0）。"""
    from . import deepthink as dt
    config = load_config(args.config)
    as_json = bool(getattr(args, "json", False))
    mode_override = getattr(args, "mode", None)
    text = " ".join(getattr(args, "text", None) or []).strip()
    if getattr(args, "status", False) or not text:
        st = dt.deep_think_status(config, mode_override=mode_override)
        if as_json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
        else:
            print(dt.format_deep_think_status(st))
        return 0
    router = _cli_router(config)
    if router is None:
        msg = "没有可用的推理后端（检查 config 的 providers / selfmodel / supermode）"
        print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False) if as_json else "错误: " + msg,
              file=sys.stderr if not as_json else sys.stdout)
        return 1
    try:
        res = dt.run_deep_think(text, config=config, backend=router, depth=getattr(args, "depth", None),
                                show_stages=bool(getattr(args, "trace", False)) or as_json)
    finally:
        try:
            router.close()
        except Exception:
            pass
    if as_json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(res.get("answer") or "")
        if res.get("error"):
            print("错误: " + str(res["error"]), file=sys.stderr)
        if getattr(args, "trace", False):
            for s in res.get("stages") or []:
                print(f"[{s.get('stage')}] ok={s.get('ok')} {s.get('elapsed_ms')}ms {s.get('content') or ''}")
    return 0 if res.get("ok") else 1


def cmd_selfmodel(args) -> int:
    """Amika 自研 AI 模型：status / train / chat / ask / evolve / evolve-code。"""
    from . import selfmodel as sm
    from .selfmodel import evolve as ev, train as tr
    config = load_config(args.config)
    action = args.sm_action
    as_json = bool(getattr(args, "json", False))
    if action in ("speech-asr", "speech-asr-train", "speech-asr-transcribe"):
        from .selfmodel.speech_asr import AmikaSpeechAsr, asr_status, train_asr
        asr_dir = getattr(args, "asr_dir", None) or "data/speech_multi/pro_asr"
        if action == "speech-asr":
            st = asr_status(asr_dir)
            print(json.dumps(st, ensure_ascii=False, indent=2) if as_json else
                  (f"自研 ASR: {'✓' if st.get('ok') else '✗'} {st.get('engine')} "
                   f"参数 {st.get('params')} 词表 {st.get('vocab_size')} eval_CER {st.get('eval_cer')}"))
            return 0
        if action == "speech-asr-train":
            corpus = getattr(args, "corpus", None) or "data/speech_multi/corpus_all"
            out_dir = getattr(args, "out", None) or asr_dir
            meta = train_asr(corpus, out_dir, epochs=int(getattr(args, "epochs", None) or 12), verbose=not as_json)
            print(json.dumps(meta, ensure_ascii=False, indent=2) if as_json else
                  f"自研 ASR 训练完成: {out_dir} 行数 {meta.get('rows_train')} eval_CER {meta.get('eval_cer')}")
            return 0
        wav = getattr(args, "wav", None)
        if not wav:
            print("错误: speech-asr-transcribe 需要 --wav <wav>", file=sys.stderr)
            return 2
        m = AmikaSpeechAsr(asr_dir)
        hyp = m.transcribe_wav(wav)
        print(json.dumps({"ok": True, "wav": wav, "text": hyp}, ensure_ascii=False, indent=2) if as_json else hyp)
        return 0
    if action == "speech":
        from .selfmodel.speech import AmikaSpeech, speech_status
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            st = speech_status()
            if as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print("【自研声学模型（阶段1）】")
                print(f"  可用={st.get('ok')} 引擎={st.get('engine')} 参数量={st.get('params')} 权重={st.get('weights')}")
                print(f"  边界：{st.get('boundary')}")
            return 0
        model = AmikaSpeech()
        try:
            path = model.synthesize(text, out_wav=getattr(args, "out", None))
        except Exception as exc:
            print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        info = {"ok": True, "engine": model.name, "audio": str(path), "bytes": Path(path).stat().st_size,
                "params": (model.meta or {}).get("params"), "boundary": (model.meta or {}).get("boundary")}
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"自研声学模型已合成：{info['audio']} ({info['bytes']} 字节) | 参数 {info['params']}")
        return 0
    if action == "speech3":
        from .selfmodel.speech_corpus import AmikaSpeechMel, mel_speech_status
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            st = mel_speech_status()
            if as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print("【自研声学模型·阶段3 帧级声码器】")
                print(f"  可用={st.get('ok')} 引擎={st.get('engine')} 参数量={st.get('params')} 权重={st.get('weights')}")
                print(f"  边界：{st.get('boundary')}")
            return 0
        model = AmikaSpeechMel()
        try:
            path = model.synthesize(text, out_wav=getattr(args, "out", None))
        except Exception as exc:
            print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        info = {"ok": True, "engine": model.name, "audio": str(path), "bytes": Path(path).stat().st_size,
                "params": (model.meta or {}).get("params"), "boundary": (model.meta or {}).get("boundary")}
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"阶段3自研声码器已合成：{info['audio']} ({info['bytes']} 字节) | 参数 {info['params']}")
        return 0
    if action == "speech6":
        from .selfmodel.speech_pro import AmikaSpeechPro, pro_speech_status
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            st = pro_speech_status(getattr(args, "weights", None))
            if as_json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"【自研语音·阶段6 上下文声学模型】可用={st.get('ok')} 引擎={st.get('engine')} 参数={st.get('params')} 权重={st.get('weights')}")
                print(f"  边界：{st.get('boundary')}")
            return 0
        model = AmikaSpeechPro(weights_path=getattr(args, "weights", None) or None,
                               voice=getattr(args, "voice", None))
        try:
            path = model.synthesize(text, getattr(args, "lang", "zh-CN") or "zh-CN",
                                    out_wav=getattr(args, "out", None), voice=getattr(args, "voice", None))
        except Exception as exc:
            print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        info = {"ok": True, "engine": model.name, "audio": str(path), "bytes": Path(path).stat().st_size,
                "params": (model.meta or {}).get("params"), "boundary": (model.meta or {}).get("boundary")}
        if as_json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"阶段6自研模型已合成：{info['audio']} ({info['bytes']} 字节) | 参数 {info['params']}")
        return 0
    if action == "speech6-train":
        from .selfmodel.speech_pro import train_pro_speech
        corpus = getattr(args, "corpus", None)
        if not corpus:
            print("错误: speech6-train 需要 --corpus <语料目录>", file=sys.stderr)
            return 2
        meta = train_pro_speech(corpus, getattr(args, "out", None),
                                epochs=int(getattr(args, "epochs", None) or 60), verbose=not as_json)
        if as_json:
            print(json.dumps(meta, ensure_ascii=False, indent=2))
        else:
            print(f"阶段6训练完成：{meta['weights']} | 参数 {meta['params']} | acoustic_loss={meta['loss_acoustic']} | vocoder_loss={meta['loss_vocoder']}")
            print(f"边界：{meta.get('boundary')}")
        return 0
    if action == "speech3-eval":
        from .selfmodel.speech_eval import evaluate_model
        ev = evaluate_model(voice=getattr(args, "voice", None))
        if as_json:
            print(json.dumps(ev, ensure_ascii=False, indent=2))
        else:
            print(f"自研语音质量代理分：{ev['mean_proxy_score']}（1~5，非真人 MOS）")
            print(f"边界：{ev['boundary']}")
        return 0
    if action == "speech3-auto":
        from .selfmodel.speech_eval import auto_train
        rep = auto_train(getattr(args, "corpus", None), getattr(args, "out", None),
                         target_score=float(getattr(args, "target_score", 4.0) or 4.0),
                         max_rounds=int(getattr(args, "max_rounds", 4) or 4),
                         epochs_first=int(getattr(args, "epochs", None) or 30),
                         deploy_builtin=bool(getattr(args, "deploy_builtin", False)),
                         verbose=not as_json)
        if as_json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            print(f"自研语音自动迭代：最佳代理分 {rep['best_score']} / 目标 {rep['target_score']} | 达标={rep['reached_target']} | 最佳权重 {rep['weights']}")
            print(f"边界：{rep['boundary']}")
        return 0
    if action == "speech3-train":
        from .selfmodel.speech_corpus import train_mel_speech
        meta = train_mel_speech(getattr(args, "corpus", None), getattr(args, "out", None),
                                epochs=int(getattr(args, "epochs", None) or 80), verbose=not as_json)
        if as_json:
            print(json.dumps(meta, ensure_ascii=False, indent=2))
        else:
            print(f"阶段3训练完成：{meta['weights']} | 参数 {meta['params']} | acoustic_loss={meta['loss_acoustic']} | vocoder_loss={meta['loss_vocoder']}")
        return 0
    if action == "speech-train":
        from .selfmodel.speech import train_speech_model
        meta = train_speech_model(getattr(args, "out", None), epochs=int(getattr(args, "epochs", None) or 260),
                                  verbose=not as_json)
        if as_json:
            print(json.dumps(meta, ensure_ascii=False, indent=2))
        else:
            print(f"自研声学模型训练完成：{meta['weights']} | 参数 {meta['params']} | acoustic_loss={meta['loss_acoustic']} | vocoder_loss={meta['loss_vocoder']}")
        return 0
    if action == "supertrain":
        from .supertrain import train_supermodel
        rep = train_supermodel(config, distill_steps=int(getattr(args, "steps", None) or 160),
                               finetune_steps=200, target_val_loss=0.38, max_rounds=2,
                               verbose=not as_json)
        if as_json:
            print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))
        else:
            best = rep.get("best") or {}
            print(f"超模训练完成：轮数 {len(rep.get('rounds') or [])} | 验证损失 {best.get('val_loss')} | "
                  f"参数 {best.get('params')} | 报告 {((config.get('selfmodel') or {}).get('store_dir') or 'data/supermodel')}/supertrain_report.json")
        return 0
    if action == "status":
        brain = sm.AmikaBrain(config, router=None)
        st = brain.status()
        st["history"] = ev.read_history(tr.model_paths(config)["dir"], limit=10)
        if as_json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
            return 0
        be = st.get("backend") or {}
        print("【Amika 自研模型】")
        print(f"  模式: {st.get('mode')}  enabled={st.get('enabled')}  已训练={st.get('self_ready')}")
        print(f"  存储目录: {st.get('store_dir')}")
        if be.get("loaded"):
            print(f"  模型: {be.get('model_id')}  参数={be.get('params')}  词表={be.get('vocab_size')}  层数={be.get('n_layers')}  头数={be.get('n_heads')}  上下文={be.get('max_seq')}")
            print(f"  训练步数={be.get('steps')}  验证损失={be.get('val_loss')}  实现={be.get('origin')}")
        else:
            print(f"  状态: {be.get('last_error') or '未训练'}")
        for h in st["history"][-5:]:
            print(f"  历史: {h.get('time')} {h.get('kind')}/{h.get('status')} prev={h.get('prev_val')} new={h.get('new_val')} {h.get('summary') or h.get('goal') or ''}")
        return 0
    if action == "train":
        steps = args.steps or int(((config.get("selfmodel") or {}).get("train") or {}).get("steps") or 900)
        summary = tr.train_from_config(config, steps=steps, fresh=bool(args.fresh), verbose=not as_json)
        if as_json:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0
        print(f"训练完成: 参数 {summary['params']} 词表 {summary['vocab_size']} 验证损失 {summary['val_loss']:.4f} 用时 {summary['elapsed_s']}s → {summary['model_path']}")
        return 0
    if action == "chat":
        text = " ".join(args.text or []).strip()
        images = list(getattr(args, "image", None) or [])
        if not text and not images:
            print("错误: 请提供对话内容，例如: amika-ng selfmodel chat \"你是谁\"，或加 --image 图片路径")
            return 1
        sc = dict(config.get("selfmodel") or {})
        backend = sm.SelfModelBackend("amika", sc, full_config=config)
        if images:
            content = [{"type": "text", "text": text or "请识别这张图片"}]
            content += [{"type": "image_url", "image_url": {"url": p}} for p in images]
            res = backend.chat([{"role": "user", "content": content}],
                               max_tokens=args.max_tokens or 128,
                               temperature=0.0 if args.greedy else args.temperature)
            raw = getattr(res, "raw", None) or {}
            print(res.content)
            print(f"[model={res.model} multimodal={raw.get('multimodal')} condition={str(raw.get('image_condition') or '')[:80]} logprob={raw.get('mean_logprob')}]")
            return 0
        if args.raw:
            out = backend.answer(text, temperature=0.0 if args.greedy else args.temperature, max_new_tokens=args.max_tokens)
            print(out["text"])
            print(f"(raw) logprob={out['mean_logprob']:.3f} tokens={out['tokens']} latency={out['latency_ms']}ms finish={out['finish']}")
            return 0
        router = _cli_router(config) if not args.no_router else None
        brain = sm.AmikaBrain(config, router=router, backend=backend)
        if args.mode:
            brain.sc["mode"] = args.mode
        res = brain.chat([{"role": "user", "content": text}], max_tokens=args.max_tokens, temperature=args.temperature)
        raw = getattr(res, "raw", None) or {}
        print(res.content)
        print(f"[model={res.model} source={raw.get('source', 'router')} logprob={raw.get('mean_logprob')}]")
        if router is not None:
            try:
                router.close()
            except Exception:
                pass
        return 0
    if action == "evolve":
        steps = args.steps
        router = _cli_router(config) if getattr(args, "research", False) else None
        if getattr(args, "research", False):
            rec = ev.self_research_evolve(config, router=router, steps=steps, verbose=not as_json)
        else:
            rec = ev.evolve_data(config, steps=steps, verbose=not as_json)
        if router is not None:
            try:
                router.close()
            except Exception:
                pass
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"自进化: {rec.get('status')}  val {rec.get('prev_val')} → {rec.get('new_val')}  steps={rec.get('steps')}")
            if rec.get("self_research"):
                sr = rec["self_research"]
                print(f"  自科研: 失败样本 {sr.get('failures')} 条，合成对话 {sr.get('pairs')} 条；假设：{sr.get('hypothesis')}")
        return 0 if rec.get("status") != "train_error" else 1
    if action == "distill":
        import re as _re
        from .selfmodel import distill as di
        src = getattr(args, "file", None)
        sources = [src] if src else []
        topics_raw = getattr(args, "topics", None) or " ".join(args.text or []).strip()
        topics = [t.strip() for t in _re.split(r"[,，;；\n]+", topics_raw) if t.strip()] if topics_raw else []
        if not sources and not topics:
            print("错误: 请提供教师数据文件/目录（--file），或用 --topics \"主题1,主题2\" 让配置的教师模型合成数据")
            return 1
        router = None
        teacher_provider = getattr(args, "teacher", None)
        if topics and not teacher_provider and not getattr(args, "no_router", False):
            router = _cli_router(config)
            if router is None:
                print("提示: 当前配置没有可用的教师模型后端，已跳过主题合成（可用 --teacher copilot / --teacher deepseek-web 指定教师，或只用 --file）", file=sys.stderr)
        try:
            rec = di.distill_data(
                config, sources=sources or None, synthesize_topics=topics or None, router=router,
                pairs_per_topic=int(getattr(args, "pairs", None) or 3),
                steps=args.steps, dry_run=bool(getattr(args, "dry_run", False)),
                verbose=not as_json, model=getattr(args, "teacher_model", None),
                teacher_provider=teacher_provider,
                teacher_thinking=getattr(args, "teacher_thinking", None),
            )
        except di.DistillError as exc:
            print(f"错误: {exc}", file=sys.stderr)
            return 1
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            for line in di.distill_summary_lines(rec):
                print(line)
        return 0 if rec.get("status") != "train_error" else 1
    if action == "teachers":
        from .selfmodel import teacher as teacher_mod
        rows = teacher_mod.teacher_catalog()
        filt = teacher_mod.canonical_provider(getattr(args, "teacher", None) or "")
        if filt:
            rows = [r for r in rows if r["provider"] == filt]
        if as_json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        cur = ""
        for r in rows:
            if r["provider_label"] != cur:
                cur = r["provider_label"]
                print(f"\n【{cur}】")
            extra = []
            if r.get("thinking_levels"):
                extra.append("思考强度: " + "/".join(r["thinking_levels"]))
            if r.get("credits"):
                extra.append("消耗 Copilot Credits")
            if r.get("tone"):
                extra.append(f"tone={r['tone']}")
            print(f"  {r['model']:<24} {r['label']}  ({'; '.join(extra)})")
        print("\n蒸馏示例: amika-ng selfmodel distill --teacher copilot --teacher-model claude-opus-5.5 --topics \"图文识别,定价策略\" --pairs 3")
        print("          amika-ng selfmodel distill --teacher deepseek-web --teacher-model deepseek-reasoner --topics \"现金流管理\" --pairs 3")
        return 0
    if action == "evolve-code":
        goal = " ".join(args.text or []).strip()
        if not goal:
            print("错误: 请给出改进目标，例如: amika-ng selfmodel evolve-code \"增加词表统计命令\"")
            return 1
        router = _cli_router(config)
        if router is None:
            print("错误: 代码进化需要可用的推理后端（配置 providers）")
            return 1
        rec = ev.evolve_code(config, goal, router=router, apply=bool(args.apply), test=bool(args.test),
                             tests=args.tests or "tests", store_dir=None, verbose=not as_json)
        try:
            router.close()
        except Exception:
            pass
        if as_json:
            print(json.dumps(rec, ensure_ascii=False, indent=2, default=str))
        else:
            print(f"代码进化: {rec.get('status')}  {rec.get('summary') or rec.get('error') or ''}")
            if rec.get("proposal_path"):
                print(f"  提案: {rec['proposal_path']}")
            if rec.get("errors"):
                print("  校验问题: " + "；".join(rec["errors"]))
            if rec.get("sandbox_tail"):
                print("  沙盒测试输出（末尾）:\n" + rec["sandbox_tail"])
            if rec.get("backup_dir"):
                print(f"  已备份原文件到: {rec['backup_dir']}")
        return 0 if rec.get("status") in ("proposed", "applied", "no_change") else 1
    print("错误: 未知的 selfmodel 动作")
    return 1


def cmd_dsweb(args) -> int:
    """DeepSeek 网页版接入：token 保存 / 状态 / 模型 / 网页对话（非官方接口）。"""
    from .backends import deepseek_web as dw
    from .backends.base import BackendError
    config = load_config(args.config)
    action = args.dsweb_action
    provs = config.get("providers") or []
    idx = None
    pcfg = None
    for i, p in enumerate(provs):
        if not isinstance(p, dict):
            continue
        if str(p.get("type") or "").lower().replace("-", "_") in ("deepseek_web", "dsweb", "deepseek_web_login") or \
                str(p.get("name") or "").lower() in ("deepseek-web", "dsweb", "deepseek_web"):
            idx, pcfg = i, p
            break
    if pcfg is None:
        pcfg = {"name": "deepseek-web", "type": "deepseek_web", "enabled": False, "model": "deepseek-web-chat"}
    base_dir = Path(str(config.get("_config_path") or "config.json")).resolve().parent

    def _save() -> bool:
        try:
            if config.get("_config_path"):
                from .settings_ui import save_config_file
                save_config_file(config, config["_config_path"])
                return True
        except Exception as exc:  # noqa: BLE001
            print(f"[提示] 保存配置失败：{exc}", file=sys.stderr)
        return False

    if action == "token":
        tok = (getattr(args, "token", None) or " ".join(args.text or [])).strip()
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            tok = tok[1:-1].strip()
        if not tok:
            print("错误: 请提供 userToken，例如: amika-ng dsweb token \"<浏览器 LocalStorage 里的 userToken>\"")
            return 1
        if idx is None:
            config.setdefault("providers", []).append(pcfg)
        pcfg["token"] = tok
        pcfg.setdefault("model", "deepseek-web-chat")
        ok = _save()
        masked = tok[:6] + "…" + tok[-4:] if len(tok) > 14 else "***"
        print(f"{'✓ 已保存' if ok else '已临时设置（未写入配置）'} DeepSeek 网页版 userToken（{masked}，长度 {len(tok)}）")
        print("提示：userToken 来自 chat.deepseek.com 登录后的浏览器 LocalStorage；它等同于网页登录凭据，请勿分享。")
        return 0
    if action == "clear":
        if idx is not None:
            pcfg.pop("token", None)
            _save()
        print("✓ 已清除配置里的 DeepSeek 网页版 userToken（环境变量 DEEPSEEK_WEB_TOKEN 需另行取消）")
        return 0

    run_cfg = dict(pcfg)
    if getattr(args, "token", None):
        run_cfg["token"] = args.token
    if getattr(args, "model", None):
        run_cfg["model"] = args.model
    backend = dw.DeepSeekWebBackend(str(run_cfg.get("name") or "deepseek-web"), run_cfg,
                                   full_config=config, base_dir=base_dir)
    if action == "status":
        st = backend.status()
        if args.json:
            print(json.dumps(st, ensure_ascii=False, indent=2))
            return 0
        print("【DeepSeek 网页版接入（非官方接口 · 供 AmikaNG 路由与蒸馏调用）】")
        print(f"  接入地址: {st['base_url']}")
        print(f"  当前模型: {st['model']}（{st['model_label']}）  思考模式={st['thinking']}")
        print(f"  登录令牌: {'已配置' if st['logged_in'] else '未配置'}  （状态: {st['state']}）")
        pow_info = st.get("pow") or {}
        print(f"  PoW 求解: Node={'可用' if pow_info.get('node') else '不可用'} · WASM={'有' if pow_info.get('wasm') else '无'} · 纯Python后备=可用")
        if st.get("last_error"):
            print(f"  最近错误: {st['last_error']}")
        print("  获取令牌: 浏览器登录 chat.deepseek.com → F12 → Application → Local Storage → chat.deepseek.com → userToken")
        print("  保存命令: amika-ng dsweb token \"<userToken>\"")
        return 0
    if action == "models":
        rows = dw.deepseek_web_model_list()
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return 0
        for m in rows:
            mark = "●" if m["id"] == backend.model_choice else "○"
            print(f"  {mark} {m['id']:<24} {m['label']}  思考={'是' if m['thinking'] else '否'}")
        print("用法: amika-ng dsweb chat --model deepseek-web-reasoner \"你的问题\"")
        return 0
    if action == "chat":
        text = " ".join(args.text or []).strip()
        if not text:
            print("错误: 请提供问题，例如: amika-ng dsweb chat --model deepseek-web-reasoner \"你好\"")
            return 1
        try:
            res = backend.chat([{"role": "user", "content": text}], model=backend.model_choice,
                               max_tokens=args.max_tokens)
        except BackendError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps({"content": res.content, "model": res.model, "raw": res.raw}, ensure_ascii=False, indent=2))
        else:
            print(res.content)
            raw = res.raw or {}
            print(f"[model={res.model} thinking={raw.get('thinking_enabled')} latency={int(raw.get('latency_ms') or 0)}ms]")
        return 0
    return 1


def cmd_super(args) -> int:
    """Amika-Super 自研超模型：自动硬件探测 / 安装方案 / 一键安装 / 状态 / 对话。"""
    from . import supermode as sp
    action = args.sup_action
    as_json = bool(getattr(args, "json", False))
    if action == "detect":
        hw = sp.detect_hardware_profile()
        tier = sp.choose_tier(hw)
        if as_json:
            print(json.dumps({"hardware": hw, "tier": sp._public_tier(tier), "tiers": [sp._public_tier(t) for t in sp.TIERS]},
                             ensure_ascii=False, indent=2, default=str))
        else:
            print(sp.format_hardware(hw))
            pt = sp._public_tier(tier)
            print(f"  自动选择档位: {pt['label']}（{pt['id']}，{pt['engine']} 引擎，{pt['params_human']}）")
            print(f"  {pt['description']}")
        return 0
    if action == "plan":
        config = load_config(args.config)
        plan = sp.plan_install(config, tier=args.tier, store_dir=getattr(args, "store_dir", None))
        if as_json:
            print(json.dumps(plan, ensure_ascii=False, indent=2, default=str))
        else:
            print(sp.format_plan(plan))
        return 0
    if action == "install":
        res = sp.install(args.config, tier=args.tier, store_dir=getattr(args, "store_dir", None))
        if as_json:
            slim = {k: v for k, v in res.items() if k != "config"}
            print(json.dumps(slim, ensure_ascii=False, indent=2, default=str))
        else:
            print(sp.format_install(res))
        return 0 if res.get("ok") else 1
    config = load_config(args.config)
    if action == "status":
        st = sp.status(config)
        if as_json:
            print(json.dumps(st, ensure_ascii=False, indent=2, default=str))
        else:
            print(sp.format_status(st))
        return 0
    if action == "chat":
        text = " ".join(getattr(args, "text", None) or []).strip()
        if not text:
            print("错误: 请提供对话内容，例如: amika-ng super chat \"你好\"")
            return 1
        sc = dict(config.get("supermode") or {})
        if getattr(args, "force_lite", False):
            sc["engine"] = "lite"
        be = sp.SuperModelBackend("amika-super", sc, full_config=config)
        res = be.chat([{"role": "user", "content": text}], max_tokens=getattr(args, "max_tokens", None),
                      temperature=getattr(args, "temperature", None))
        raw = res.raw or {}
        if as_json:
            print(json.dumps({"content": res.content, "model": res.model, "usage": res.usage, "raw": raw},
                             ensure_ascii=False, indent=2, default=str))
        else:
            print(res.content)
            print(f"[model={res.model} engine={raw.get('engine')} tier={raw.get('tier')} params={getattr(be, 'model_id', '')}]")
        try:
            be.close()
        except Exception:
            pass
        return 0
    print("错误: 未知的 super 动作")
    return 1


def cmd_superbody(args) -> int:
    """0.26.0 超级多模态统一层：状态 / 图文对话 / 摄像头看外面 / 自研语音转写与合成 / 实时语音。"""
    from .superbody import SuperMultimodal
    config = load_config(args.config)
    sb = SuperMultimodal(config)
    action = str(args.sb_action or "status")
    as_json = bool(getattr(args, "json", False))
    text = " ".join(getattr(args, "text", None) or []).strip()
    out: dict
    code = 0
    try:
        if action == "status":
            out = sb.status()
        elif action == "persona":
            pid = getattr(args, "persona", None) or text
            out = sb.set_persona(pid) if pid else sb.persona_status()
        elif action == "capabilities":
            out = sb.hub.status()
            if not as_json:
                out["specs"] = sb.hub.specs()
        elif action == "invoke":
            cap_name = str(getattr(args, "name", None) or text).strip()
            if not cap_name:
                print("错误: invoke 需要 --name <能力名>", file=sys.stderr)
                return 2
            raw_args = getattr(args, "cap_args", None)
            try:
                cap_args = json.loads(raw_args) if raw_args else {}
                if not isinstance(cap_args, dict):
                    raise ValueError("--args 必须是 JSON 对象")
            except Exception as exc:
                print(f"错误: --args JSON 解析失败: {exc}", file=sys.stderr)
                return 2
            out = sb.invoke_capability(cap_name, cap_args, confirm=bool(getattr(args, "confirm", False)),
                                       allow_dangerous=bool(getattr(args, "allow_dangerous", False)))
            code = 0 if out.get("ok") else 1
        elif action == "compact":
            out = sb.compact_storage(older_than_s=float(getattr(args, "older_than", 0.0) or 0.0),
                                     dry_run=bool(getattr(args, "dry_run", False)),
                                     min_bytes=getattr(args, "min_bytes", None),
                                     remove_original=not bool(getattr(args, "keep", False)))
            code = 0 if out.get("ok") else 1
        elif action == "lowspec":
            out = sb.low_spec_profile()
        elif action in ("compress", "decompress", "inspect"):
            from . import supercompress as sc
            src = getattr(args, "src", None) or getattr(args, "wav", None)
            if not src:
                print(f"错误: {action} 需要 --src <文件>", file=sys.stderr)
                return 2
            if action == "compress":
                out = sc.compress_file(src, getattr(args, "dst", None), remove_original=not bool(getattr(args, "keep", False)))
            elif action == "decompress":
                out = sc.decompress_file(src, getattr(args, "dst", None), remove_original=not bool(getattr(args, "keep", False)))
            else:
                out = sc.inspect(src)
            out["ok"] = bool(out.get("ok", True))
            code = 0 if out.get("ok") else 1
        elif action == "chat":
            if not text:
                text = "你好"
            out = sb.chat(text, image_path=getattr(args, "image", None), camera=bool(getattr(args, "camera", False)),
                          screen=bool(getattr(args, "screen", False)),
                          max_tokens=int(getattr(args, "max_tokens", None) or 512), speak=False,
                          lang=getattr(args, "language", None))
            if out.get("ok") and getattr(args, "speak", False):
                out["speech"] = sb.say(str(out.get("text") or ""), lang=getattr(args, "language", None))
            code = 0 if out.get("ok") else 1
        elif action == "look":
            src = "camera" if getattr(args, "camera", False) else "screen"
            out = sb.look(text or None, source=src, speak=False, lang=getattr(args, "language", None))
            if out.get("ok") and getattr(args, "speak", False):
                out["speech"] = sb.say(str(out.get("text") or ""), lang=getattr(args, "language", None))
            code = 0 if out.get("ok") else 1
        elif action == "transcribe":
            wav = getattr(args, "wav", None)
            if not wav:
                print("错误: transcribe 需要 --wav <wav>", file=sys.stderr)
                return 2
            out = sb.transcribe(wav, language=getattr(args, "language", None))
            code = 0 if out.get("ok") else 1
        elif action == "speak":
            if not text:
                print("错误: speak 需要文本内容", file=sys.stderr)
                return 2
            if getattr(args, "no_play", False):
                out = sb.synthesize(text, lang=getattr(args, "language", None), out_wav=getattr(args, "out", None))
            else:
                out = sb.say(text, lang=getattr(args, "language", None), out_wav=getattr(args, "out", None), block=True)
            code = 0 if out.get("ok") else 1
        elif action in ("listen", "realtime"):
            turns = int(getattr(args, "turns", 1) or 1)
            results = []
            for i in range(max(1, turns)):
                r = sb.listen_once(getattr(args, "seconds", None), speak=bool(getattr(args, "speak", False)),
                                   camera=bool(getattr(args, "camera", False)),
                                   screen=bool(getattr(args, "screen", False)),
                                   lang=getattr(args, "language", None))
                results.append(r)
                if not r.get("ok"):
                    code = 1
                    if action == "listen":
                        break
            out = results[-1] if len(results) == 1 else {"ok": any(r.get("ok") for r in results), "results": results}
        else:
            print("错误: 未知的 superbody 动作", file=sys.stderr)
            return 2
    finally:
        try:
            sb.close()
        except Exception:
            pass
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    else:
        if action == "status":
            print(f"【{out.get('name')} v{out.get('version')}】统一多模态={out.get('unified')}")
            for k, v in (out.get("components") or {}).items():
                if isinstance(v, dict):
                    mark = "✓" if v.get("present", v.get("self_available", False)) else "✗"
                    print(f"  {k}: {mark} {v.get('type') or v.get('engine') or v.get('backend') or ''} "
                          f"{v.get('model_id') or v.get('engine') or ''}".rstrip())
            print("  能力: " + "、".join(out.get("capabilities") or []))
            hub = out.get("capability_hub") or {}
            if hub:
                print(f"  能力中枢: {hub.get('available')}/{hub.get('total')} 项（{hub.get('native_stage')}）")
            for b in out.get("boundaries") or []:
                print("  边界: " + b)
        elif action == "capabilities":
            print(f"【超级能力中枢 v{out.get('version')}】{out.get('available')}/{out.get('total')} 项可用")
            for cat, n in (out.get("categories") or {}).items():
                print(f"  {cat}: {n}")
            for s in out.get("specs") or []:
                mark = "✓" if s.get("available") else "✗"
                risk = s.get("risk") or "low"
                print(f"  {mark} {s['name']}  [{s.get('category')}/{risk}]  {s.get('desc')}")
        elif action == "invoke":
            print(json.dumps(out.get("result") if out.get("ok") else out, ensure_ascii=False, indent=2, default=str))
        elif action == "lowspec":
            s = out.get("settings") or {}
            print(f"低配模式: {'开启' if out.get('active') else '关闭'}（{out.get('reason')}）")
            print(f"  内存: {out.get('ram_gb')} GB / 阈值 {out.get('threshold_gb')} GB")
            print(f"  自动压缩产物: {s.get('compress_artifacts')}，记忆召回≤{s.get('memory_top_k')}，工具回注≤{s.get('tool_result_chars')} 字符")
            print(f"  全部能力仍可用: {s.get('all_capabilities_available')}（{out.get('boundary')}）")
        elif action == "compact":
            print(f"存储整理{'（试运行）' if out.get('dry_run') else ''}: {out.get('files')} 个文件，"
                  f"节省 {out.get('saved_bytes')} 字节（压缩率 {out.get('ratio')}），跳过 {out.get('skipped')}")
            for d in out.get("dirs") or []:
                print(f"  - {d.get('dir')}: {d.get('files')} 个，节省 {d.get('saved_bytes')} 字节")
        elif action in ("compress", "decompress", "inspect"):
            print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        else:
            print(str(out.get("text") or out.get("error") or ""))
            for key in ("backend", "engine", "fallback", "model", "source", "audio", "fallback_reason"):
                if out.get(key) is not None:
                    print(f"[{key}={out.get(key)}]")
    return code


def cmd_sysctrl(args) -> int:
    """Amika 系统控制中心：控制电脑与操作系统（跨平台，危险操作需 --confirm）。"""
    from . import syscontrol as sc
    config = load_config(args.config)
    act = str(args.pc_action or "").strip().lower()
    target = list(getattr(args, "target", None) or [])
    op = getattr(args, "op", None)
    params: dict = {"confirm": bool(getattr(args, "confirm", False)),
                    "dry_run": bool(getattr(args, "dry_run", False))}
    if act == "info":
        pass
    elif act == "list_processes":
        params.update({"limit": getattr(args, "limit", 30), "sort": getattr(args, "sort", "cpu")})
    elif act == "kill_process":
        params.update({"pid": getattr(args, "pid", None), "force": bool(getattr(args, "force", False))})
    elif act == "run_command":
        params["command"] = " ".join(target).strip() or str(getattr(args, "name", "") or "")
        params["timeout_s"] = getattr(args, "timeout", None)
    elif act == "open":
        params["target"] = " ".join(target).strip() or str(getattr(args, "name", "") or "")
    elif act == "launch":
        params["name"] = " ".join(target).strip() or str(getattr(args, "name", "") or "")
    elif act == "clipboard":
        params["op"] = op or (target[0] if target else "get")
        params["text"] = getattr(args, "text", None) if getattr(args, "text", None) is not None else (
            " ".join(target[1:]) if len(target) > 1 else None)
    elif act in ("volume", "brightness"):
        params["op"] = op or (target[0] if target else "get")
        if getattr(args, "level", None) is not None:
            params["level"] = getattr(args, "level")
        elif len(target) > 1:
            try:
                params["level"] = int(target[1])
            except Exception:
                pass
    elif act == "power":
        params["op"] = op or (target[0] if target else "")
        try:
            params["delay_s"] = int(target[1]) if len(target) > 1 else 0
        except Exception:
            params["delay_s"] = 0
    elif act == "service":
        params["op"] = op or (target[0] if target else "list")
        params["name"] = getattr(args, "name", None) or (target[1] if len(target) > 1 else (target[0] if len(target) == 1 and params["op"] == "list" and False else None))
        if params["op"] in ("status", "start", "stop", "restart") and not params["name"] and target:
            # 形如 `service status sshd` 或 `service sshd`
            params["name"] = target[1] if len(target) > 1 else (None if target[0] == params["op"] else target[0])
    dry = bool(params.pop("dry_run", False))
    res = sc.perform(act, params, config=config, dry_run=dry)
    if getattr(args, "json", False):
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(sc.format_result(act, res))
    return 0 if res.get("ok") else 1


def cmd_latex(args) -> int:
    """自研 LaTeX 排版引擎：公式 SVG / 文档 HTML / 演示（纯标准库）。"""
    from . import latex_engine as LE
    config = load_config(args.config) if hasattr(args, "config") else load_config(None)
    lx_cfg = dict(config.get("latex") or {})
    as_json = bool(getattr(args, "json", False))
    action = str(getattr(args, "lx_action", "demo") or "demo").lower()
    text = " ".join(getattr(args, "text", None) or []).strip()
    inp = getattr(args, "inp", None)
    out = getattr(args, "out", None)
    font_size = getattr(args, "font_size", None) or float(lx_cfg.get("font_size") or 20)
    base_out = Path(str(lx_cfg.get("out_dir") or "data/latex"))
    if action == "demo":
        res = LE.demo(out or base_out)
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print("✅ 自研 LaTeX 排版引擎演示已生成（无需 TeX Live / KaTeX / MathJax）")
            print(f"  公式 SVG: {res['formula_svg']}")
            print(f"  文档 HTML: {res['document_html']}（公式数 {res.get('math_count')}）")
        return 0
    if inp:
        src = Path(inp).expanduser().read_text(encoding="utf-8", errors="replace")
    else:
        src = text
    if not src.strip():
        print("用法: amika-ng latex math \"\\frac{1}{2}\" --out f.svg  |  latex compile 文档.tex --out doc.html  |  latex demo", file=sys.stderr)
        return 2
    if action == "math":
        out_path = Path(out).expanduser() if out else (base_out / f"formula_{int(time.time())}.svg")
        if out_path.suffix.lower() != ".svg":
            out_path = out_path.with_suffix(".svg")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        svg = LE.render_math_svg(src, font_size=font_size, color="#111827")
        out_path.write_text(svg, encoding="utf-8")
        res = {"ok": True, "action": "math", "out_path": str(out_path), "chars": len(svg),
               "dimensions": LE.math_dimensions(src, font_size=font_size)}
        if as_json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print(f"✅ 公式已渲染为矢量 SVG: {out_path}（{len(svg)} 字符，{res['dimensions']['width']}×{res['dimensions']['height']}）")
        return 0
    # compile
    out_path = Path(out).expanduser() if out else (base_out / f"document_{int(time.time())}.html")
    res = LE.compile_document(src, out_path=str(out_path), title=getattr(args, "title", None), font_size=font_size)
    if as_json:
        res.pop("html", None)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(LE.format_compile_result(res))
    return 0


def cmd_lang(args) -> int:
    """多语言文本识别与统计（纯标准库）。"""
    from . import multilang as ML
    text = " ".join(getattr(args, "text", None) or []).strip()
    inp = getattr(args, "inp", None)
    if inp:
        text = Path(inp).expanduser().read_text(encoding="utf-8", errors="replace")
    if not text.strip():
        print("用法: amika-ng lang 文本...  |  amika-ng lang --in 文件.txt", file=sys.stderr)
        return 2
    st = ML.text_stats(text)
    if getattr(args, "json", False):
        show = {k: v for k, v in st.items() if k != "normalized"}
        show["tokens_preview"] = ML.tokenize(text, st["language"])[:30]
        show["sentences_preview"] = ML.split_sentences(text, st["language"])[:10]
        print(json.dumps(show, ensure_ascii=False, indent=2))
    else:
        print(ML.format_stats(text))
        sents = ML.split_sentences(text, st["language"])
        if sents:
            print(f"首句: {sents[0][:120]}")
    return 0


def cmd_research(args) -> int:
    """独立学术 + 独立科研：status / new / run / lit / paper / design / stats / analyze / write / review / show。"""
    from . import research as R
    config = load_config(args.config)
    action = args.res_action
    as_json = bool(getattr(args, "json", False))
    text = " ".join(getattr(args, "text", None) or []).strip()
    rc = dict(config.get("research") or {})
    online = not bool(getattr(args, "offline", False))

    def out_json(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))

    if action == "status":
        rows = R.list_projects(config, limit=20)
        root = str(R.research_dir(config))
        if as_json:
            out_json({"dir": root, "projects": rows})
            return 0
        print(f"【独立科研】目录: {root}  已启用={rc.get('enabled', True)}  项目数={len(rows)}")
        for r in rows:
            print(f"  - {r['id']} | {r['title']} | 文献{r['sources']} 假设{r['hypotheses']} 实验{r['experiments']} 分析{r['analyses']} | 更新 {r['updated']}")
        print("能力: 文献检索/论文精读/证据台账/假设生成/实验设计/统计分析(t/ANOVA/卡方/相关/回归/功效)/报告撰写与同行评议/自主研究循环")
        print("深化(0.12): 元分析(固定+随机效应/异质性/森林图)/多重比较校正(BH·Holm·Bonferroni)/非参数检验/蒙特卡洛功效模拟/"
              "BibTeX·RIS 文献库与引用核查/IMRaD 论文初稿+LaTeX 导出/投稿自查/审稿回复/PRISMA 筛选/GRADE 证据分级/研究议程/SVG 图表")
        return 0
    if action == "new":
        title = getattr(args, "title", None) or text or "未命名研究"
        question = getattr(args, "question", None) or title
        proj = R.create_project(config, title=title, question=question, field=getattr(args, "field", None) or "")
        print(f"已创建科研项目: {proj.id}\n  标题: {proj.title}\n  问题: {proj.question}\n  台账: {proj.path}")
        return 0
    if action == "run":
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        question = text or (getattr(args, "question", None) or "")
        try:
            res = R.run_research_cycle(config, question, title=getattr(args, "title", None), field=getattr(args, "field", None) or "",
                                       project_id=getattr(args, "project", None), router=router,
                                       max_sources=getattr(args, "max_sources", None), online=online,
                                       verbose=not as_json)
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if as_json:
            slim = {k: v for k, v in res.items() if k != "report_markdown"}
            out_json(slim)
        else:
            print(res["report_markdown"])
            print(f"\n[研究报告已保存] {res['report_path']}")
            print(f"[项目] {res['project_id']} 第 {res['round']} 轮；文献 {res['sources_total']} 篇，假设 {res['hypotheses']} 条")
        return 0
    if action == "lit":
        q = text
        if not q:
            print("错误: 请给出检索关键词")
            return 1
        res = R.search_literature(q, limit=int(getattr(args, "limit", None) or 5), online=online)
        if as_json:
            out_json(res)
            return 0
        if not res["results"]:
            print("没有检索到文献。" + ("；".join(res.get("errors") or [])))
            return 1
        for i, s in enumerate(res["results"], 1):
            print(f"[{i}] {R.format_citation(s)}")
            if s.get("abstract"):
                print(f"    摘要: {s['abstract'][:200]}")
        pid = getattr(args, "project", None)
        if pid:
            proj = R.load_project(config, pid)
            for s in res["results"]:
                R.pipeline.ingest_source(proj, s)
            proj.save()
            print(f"已把 {len(res['results'])} 篇文献入库到项目 {proj.id}（共 {len(proj.sources)} 篇）")
        return 0
    if action == "paper":
        if not text:
            print("错误: 请给出论文文件路径或论文文本")
            return 1
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        fp = _existing_file(text)
        try:
            src_text = R.pipeline.read_paper_file(text) if fp is not None else text
            an = R.analyze_paper(src_text, title=fp.name if fp is not None else "", router=router)
            pid = getattr(args, "project", None)
            if pid:
                proj = R.load_project(config, pid)
                src = R.pipeline.ingest_source(proj, {"title": an.get("title") or (fp.stem if fp is not None else "粘贴文本"), "abstract": an.get("summary", ""), "source": "paper"}, router=router, full_text=src_text)
                proj.save()
                an["source_id"] = src["id"]
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if as_json:
            out_json(an)
        else:
            print(f"【论文精读】{an.get('title') or ''}")
            print("  章节:", ", ".join(an.get("sections") or []))
            print("  摘要:", an.get("summary") or "—")
            print("  贡献:", "；".join(an.get("contributions") or []) or "—")
            print("  方法:", an.get("method") or "—")
            print("  数据集:", ", ".join(an.get("datasets") or []) or "—")
            print("  发现:", "；".join(an.get("findings") or []) or "—")
            print("  局限:", "；".join(an.get("limitations") or []) or "—")
            print("  关键词:", "、".join(an.get("keywords") or []) or "—")
        return 0
    if action == "design":
        question = text
        pid = getattr(args, "project", None)
        proj = R.load_project(config, pid) if pid else None
        if not question and proj is not None:
            question = proj.question
        if not question:
            print("错误: 请给出研究问题（--project 或文本参数）")
            return 1
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        try:
            hyp = getattr(args, "hypothesis", None) or (proj.hypotheses[0]["text"] if proj is not None and proj.hypotheses else "")
            plan = R.design_experiment(question, hyp, router=router, alpha=float(rc.get("default_alpha", 0.05)), power=float(rc.get("default_power", 0.8)))
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        if proj is not None:
            proj.add_experiment(plan)
            proj.save()
        if as_json:
            out_json(plan)
        else:
            print(R.design_to_markdown(plan))
        return 0
    if action == "stats":
        test = str(getattr(args, "test", None) or "auto").lower()
        a_txt, b_txt = getattr(args, "a", None), getattr(args, "b", None)
        file_ = getattr(args, "file", None)
        res = None
        if file_:
            res = R.analyze_and_record(config, project_id=getattr(args, "project", None), data_path=file_,
                                       group_col=getattr(args, "group", None), value_col=getattr(args, "value", None),
                                       test=test, alpha=float(getattr(args, "alpha", None) or 0.05))
            if as_json:
                out_json(res)
            else:
                for ln in res.get("lines") or []:
                    print("• " + ln)
                if res.get("error"):
                    print("错误:", res["error"])
        elif test in ("power", "sample_size", "samplesize"):
            eff = float(getattr(args, "effect", None) or 0.5)
            res = R.power_analysis(eff, alpha=float(getattr(args, "alpha", None) or 0.05), power=float(getattr(args, "power", None) or 0.8))
            if as_json:
                out_json(res)
            else:
                print(f"样本量估算（{res.get('method')}）: 每组 {res.get('n_per_group')} 人，共 {res.get('n_total')} 人（d={eff}, α={res.get('alpha')}, power={res.get('power')}）")
        elif test in ("chi", "chi2", "chi_square"):
            raw = getattr(args, "table", None) or a_txt or ""
            table = [[float(x) for x in row.replace("，", ",").split(",") if x.strip() != ""] for row in raw.split(";") if row.strip()]
            res = R.stats.chi_square(table, alpha=float(getattr(args, "alpha", None) or 0.05))
            print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else R.format_result(res))
        elif test in ("corr", "pearson", "spearman"):
            x = _parse_numbers(a_txt or "")
            y = _parse_numbers(b_txt or "")
            res = R.stats.pearson(x, y) if test != "spearman" else R.stats.spearman(x, y)
            if as_json:
                out_json(res)
            else:
                print(R.format_result(res))
                if test in ("corr", "pearson"):
                    print("  Spearman:", R.format_result(R.stats.spearman(x, y)))
        elif test in ("describe", "desc"):
            vals = _parse_numbers(a_txt or "")
            res = {"test": "describe", "describe": R.stats.describe(vals)}
            print(json.dumps(res, ensure_ascii=False, indent=2) if as_json else R.format_result(res))
        else:
            # 默认：两组数值 → Welch t 检验（含描述统计与效应量）
            x = _parse_numbers(a_txt or "")
            y = _parse_numbers(b_txt or "")
            if not x:
                print("错误: 请提供 --a 数值列表（或 --file 数据文件）")
                return 1
            res = R.stats.welch_ttest(x, y) if y else {"test": "describe", "describe": R.stats.describe(x)}
            if as_json:
                out_json(res)
            else:
                print(R.format_result(res))
                if y:
                    print("  描述统计 A:", R.stats.describe(x))
                    print("  描述统计 B:", R.stats.describe(y))
        return 0 if not (isinstance(res, dict) and res.get("error")) else 1
    if action == "analyze":
        file_ = text or getattr(args, "file", None)
        if not file_:
            print("错误: 请给出数据文件路径（CSV/JSON）")
            return 1
        res = R.analyze_and_record(config, project_id=getattr(args, "project", None), data_path=file_,
                                   group_col=getattr(args, "group", None), value_col=getattr(args, "value", None),
                                   test=str(getattr(args, "test", None) or "auto"), alpha=float(getattr(args, "alpha", None) or 0.05))
        if as_json:
            out_json(res)
        else:
            print(f"数据文件: {res.get('file')}  行数={res.get('n_rows')}  数值列={res.get('numeric_columns')}  类别列={res.get('categorical_columns')}")
            for ln in res.get("lines") or []:
                print("• " + ln)
            if res.get("error"):
                print("错误:", res["error"])
        return 0
    if action == "write":
        pid = getattr(args, "project", None)
        proj = R.load_project(config, pid or "")
        md = R.build_report(proj, include_log=True)
        review = R.peer_review(md)
        rdir = R.research_dir(config) / "reports"
        rdir.mkdir(parents=True, exist_ok=True)
        out = getattr(args, "out", None)
        rpath = Path(out) if out else rdir / f"{proj.id}-report-{time.strftime('%Y%m%d-%H%M%S')}.md"
        rpath.parent.mkdir(parents=True, exist_ok=True)
        rpath.write_text(md, encoding="utf-8")
        proj.add_report(str(rpath), title="学术研究报告", kind="paper_report")
        proj.save()
        if as_json:
            out_json({"path": str(rpath), "peer_review": review, "chars": len(md)})
        else:
            print(f"报告已生成: {rpath}（{len(md)} 字符）")
            print(f"同行评议自查: {review['score']}/100，{review['verdict']}")
            for it in review["issues"]:
                print("  - 待改进:", it)
        return 0
    if action == "review":
        file_ = text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出待评议的 Markdown/文本文件路径")
            return 1
        res = R.peer_review(fp.read_text(encoding="utf-8", errors="replace"))
        if as_json:
            out_json(res)
        else:
            print(f"同行评议自查: {res['score']}/100，结论：{res['verdict']}")
            print("已通过:", "、".join(res["passed"]) or "—")
            print("缺失项:", "、".join(res["missing"]) or "—")
            for it in res["issues"]:
                print("  - 建议:", it)
        return 0
    if action == "show":
        pid = getattr(args, "project", None)
        proj = R.load_project(config, pid or "")
        if as_json:
            out_json(proj.data)
        else:
            print(json.dumps(proj.summary(), ensure_ascii=False, indent=2))
            print(R.build_report(proj)[:3000])
        return 0
    if action == "meta":
        alpha = float(getattr(args, "alpha", None) or 0.05)
        labels = _split_terms(getattr(args, "labels", None))
        file_ = getattr(args, "file", None)
        eff, ses = [], []
        if file_:
            rows = _read_effect_table(file_)
            eff = [r["effect"] for r in rows]
            ses = [r["se"] for r in rows]
            if not labels:
                labels = [r.get("label") or f"Study {i + 1}" for i, r in enumerate(rows)]
        else:
            eff = _parse_numbers(getattr(args, "effects", None) or "")
            ses = _parse_numbers(getattr(args, "ses", None) or "")
        res = R.pool_effects(eff, ses, labels=labels, model=str(getattr(args, "model", None) or "auto"), alpha=alpha)
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_meta(res))
            forest = R.forest_text(res)
            if forest:
                print()
                print(forest)
        if not res.get("error"):
            pid = getattr(args, "project", None)
            if pid:
                proj = R.load_project(config, pid)
                proj.record_analysis(res, title="元分析")
                proj.save()
                if not as_json:
                    print(f"已记入项目 {proj.id} 的分析台账")
            out = getattr(args, "out", None)
            if out:
                p_svg = R.save_svg(R.svg_forest(res), out)
                if not as_json:
                    print(f"森林图 SVG 已保存: {p_svg}")
        return 0 if not res.get("error") else 1
    if action == "multiple":
        pv = _parse_numbers(getattr(args, "pvals", None) or getattr(args, "a", None) or "")
        res = R.multiple_comparisons(pv, method=str(getattr(args, "method", None) or "bh"), alpha=float(getattr(args, "alpha", None) or 0.05))
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_multiple(res))
        return 0 if not res.get("error") else 1
    if action == "nonparam":
        which = str(getattr(args, "test", None) or "mannwhitney").lower()
        alpha = float(getattr(args, "alpha", None) or 0.05)
        if which in ("kruskal", "kw", "kruskal_wallis"):
            raw = getattr(args, "table", None) or getattr(args, "a", None) or ""
            groups = [_parse_numbers(g) for g in raw.split(";") if g.strip()]
            res = R.kruskal_wallis(*groups, alpha=alpha)
        else:
            x = _parse_numbers(getattr(args, "a", None) or "")
            y = _parse_numbers(getattr(args, "b", None) or "")
            res = R.wilcoxon_signed_rank(x, y, alpha=alpha) if which.startswith("wilcox") else R.mann_whitney_u(x, y, alpha=alpha)
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_result(res))
        return 0 if not res.get("error") else 1
    if action == "simulate":
        alpha = float(getattr(args, "alpha", None) or 0.05)
        n_sim = int(getattr(args, "n_sim", None) or 1000)
        seed = int(getattr(args, "seed", None) if getattr(args, "seed", None) is not None else 42)
        rho = getattr(args, "rho", None)
        test_kind = str(getattr(args, "test", None) or "").lower()
        if rho is not None or test_kind in ("corr", "correlation", "pearson"):
            res = R.simulate_correlation(float(rho if rho is not None else 0.3), n=int(getattr(args, "n", None) or 100),
                                         alpha=alpha, n_sim=n_sim, seed=seed)
        else:
            eff = getattr(args, "effect", None)
            res = R.simulate_two_means(float(eff if eff is not None else 0.5), n_per_group=int(getattr(args, "n", None) or 64),
                                       alpha=alpha, n_sim=n_sim, seed=seed)
        if as_json:
            out_json(res)
        elif res.get("error"):
            print("错误:", res["error"])
        else:
            print(R.format_sim(res))
        return 0 if not res.get("error") else 1
    if action == "bib":
        pid = getattr(args, "project", None)
        lib = R.CitationLibrary.load(R.library_path(config))
        added = 0
        file_ = getattr(args, "file", None)
        srcs = lib.items
        if file_ and Path(file_).is_file():
            added = lib.from_text(Path(file_).read_text(encoding="utf-8", errors="replace"))
            srcs = lib.items
        elif pid:
            proj = R.load_project(config, pid)
            added = lib.from_project(proj)
            srcs = proj.sources
        lib.save()
        bib = R.to_bibtex(srcs)
        out = getattr(args, "out", None)
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text(bib, encoding="utf-8")
        if as_json:
            out_json({"library": str(R.library_path(config)), "library_items": len(lib.items), "added": added,
                      "exported": len(srcs), "out": out})
        else:
            print(f"文献库: {R.library_path(config)}（共 {len(lib.items)} 条，本次新增 {added} 条）")
            if out:
                print(f"已导出 BibTeX（{len(srcs)} 条）→ {out}")
            else:
                print(bib or "（无可导出条目）")
        return 0
    if action == "cite":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出论文稿件文件路径（--file）")
            return 1
        proj = R.load_project(config, getattr(args, "project", None) or "")
        res = R.verify_citations(fp.read_text(encoding="utf-8", errors="replace"), proj.sources)
        if as_json:
            out_json(res)
        else:
            print(R.format_verification(res))
        return 0
    if action == "draft":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        out = getattr(args, "out", None)
        try:
            if out:
                res = R.export_manuscript(proj, out, router=router)
                proj.add_report(res["files"]["markdown"], title="论文初稿（IMRaD）", kind="manuscript")
                proj.save()
                if as_json:
                    out_json(res)
                else:
                    print(f"论文初稿已导出（{res['words']} 词）：{res['dir']}")
                    for k, v in res["files"].items():
                        print(f"  - {k}: {v}")
                    chk = res["checklist"]
                    print(f"投稿自查: {chk['score']}/100，{chk['verdict']}")
                    if chk.get("missing"):
                        print("  待补充: " + "；".join(chk["missing"]))
                    print("  " + R.format_verification(res["verification"]).replace("\n", "\n  "))
            else:
                draft = R.draft_paper(proj, router=router)
                if as_json:
                    out_json({k: v for k, v in draft.items() if k != "markdown"})
                else:
                    print(draft["markdown"])
                    print("\n" + R.format_verification(draft["verification"]))
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        return 0
    if action == "latex":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出 Markdown 稿件文件路径（--file）")
            return 1
        tex = R.markdown_to_latex(fp.read_text(encoding="utf-8", errors="replace"))
        out = getattr(args, "out", None)
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text(tex, encoding="utf-8")
            print(f"LaTeX 已保存: {out}（{len(tex)} 字符）")
        else:
            print(tex)
        return 0
    if action == "rebuttal":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出审稿意见文本文件路径（--file）")
            return 1
        router = _cli_router(config, require_llama=True) if not getattr(args, "no_router", False) else None
        try:
            md = R.rebuttal(fp.read_text(encoding="utf-8", errors="replace"),
                            notes=getattr(args, "question", None) or "", router=router)
        finally:
            if router is not None:
                try:
                    router.close()
                except Exception:
                    pass
        out = getattr(args, "out", None)
        if out:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            Path(out).write_text(md, encoding="utf-8")
            print(f"审稿回复草稿已保存: {out}")
        else:
            print(md)
        return 0
    if action == "screen":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        res = R.screen_sources(proj.sources, include=_split_terms(getattr(args, "include", None)),
                               exclude=_split_terms(getattr(args, "exclude", None)))
        if as_json:
            out_json(res)
        else:
            print(R.format_screening(res))
        return 0
    if action == "prisma":
        ident = getattr(args, "identified", None)
        if ident is None:
            nums = _parse_numbers(text)
            ident = int(nums[0]) if nums else 0
        res = R.prisma_flow(int(ident), duplicates=int(getattr(args, "duplicates", 0) or 0),
                            excluded_title_abstract=int(getattr(args, "excluded", 0) or 0),
                            fulltext=getattr(args, "fulltext", None),
                            excluded_fulltext=int(getattr(args, "excluded_ft", 0) or 0),
                            included=getattr(args, "included", None))
        if as_json:
            out_json(res)
        else:
            print(R.prisma_markdown(res))
        return 0
    if action == "grade":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        res = R.grade_project(proj)
        if as_json:
            out_json(res)
        else:
            print(R.grade_markdown(res))
        return 0
    if action == "agenda":
        proj = R.load_project(config, getattr(args, "project", None) or "")
        items = R.next_questions(proj, limit=int(getattr(args, "limit", None) or 6))
        if as_json:
            out_json(items)
        else:
            print(R.agenda_markdown(items))
        return 0
    if action == "plot":
        file_ = getattr(args, "file", None) or text
        fp = _existing_file(file_)
        if fp is None:
            print("错误: 请给出 CSV 数据文件路径（--file）")
            return 1
        cols = _read_csv_columns(fp)
        if not cols:
            print("错误: CSV 文件没有表头或为空")
            return 1
        kind = str(getattr(args, "kind", None) or ("scatter" if (getattr(args, "x", None) and getattr(args, "y", None)) else "bar")).lower()
        vcol = getattr(args, "value", None) or next((c for c in cols if c != getattr(args, "group", None)), None)
        gcol = getattr(args, "group", None) or next((c for c in cols if c != vcol), None)

        def _to_f(xs):
            out_ = []
            for v in xs:
                try:
                    out_.append(float(v))
                except (TypeError, ValueError):
                    continue
            return out_

        title = fp.stem
        if kind == "scatter":
            xc = getattr(args, "x", None) or gcol
            yc = getattr(args, "y", None) or vcol
            pairs = []
            for a_, b_ in zip(cols.get(xc, []), cols.get(yc, [])):
                try:
                    pairs.append((float(a_), float(b_)))
                except (TypeError, ValueError):
                    continue
            svg = R.svg_scatter([p[0] for p in pairs], [p[1] for p in pairs], title=title, xlabel=str(xc), ylabel=str(yc))
        elif kind == "hist":
            svg = R.svg_hist(_to_f(cols.get(vcol, [])), title=title)
        else:
            groups: dict = {}
            for g_, v_ in zip(cols.get(gcol, []), cols.get(vcol, [])):
                try:
                    groups.setdefault(str(g_ or "—"), []).append(float(v_))
                except (TypeError, ValueError):
                    continue
            if kind == "box":
                svg = R.svg_box(groups, title=title)
            else:
                labels = list(groups.keys())
                vals = [sum(v) / len(v) if v else 0.0 for v in groups.values()]
                svg = R.svg_bar(labels, vals, title=title, ylabel=f"mean({vcol})")
        out = getattr(args, "out", None)
        if out:
            p = R.save_svg(svg, out)
            print(f"图表 SVG 已保存: {p}（{len(svg)} 字符）")
        else:
            print(svg)
        return 0
    print("错误: 未知的 research 动作")
    return 1


def _split_terms(s) -> list[str]:
    import re
    return [t.strip() for t in re.split(r"[,，;；]", str(s or "")) if t.strip()]


def _read_effect_table(path) -> list[dict]:
    """读取元分析效应量表（CSV/JSON）：effect/y/yi、se/ses/std_error、label/study。"""
    p = Path(path)
    raw = p.read_text(encoding="utf-8-sig", errors="replace")
    rows: list[dict] = []
    if p.suffix.lower() == ".json":
        data = json.loads(raw)
        items = data if isinstance(data, list) else (data.get("studies") or data.get("rows") or [])
        for it in items:
            if not isinstance(it, dict):
                continue
            eff = it.get("effect", it.get("y", it.get("yi", it.get("estimate"))))
            se = it.get("se", it.get("ses", it.get("sei", it.get("std_error"))))
            if eff is None or se is None:
                continue
            try:
                rows.append({"effect": float(eff), "se": float(se), "label": str(it.get("label") or it.get("study") or it.get("name") or "")})
            except (TypeError, ValueError):
                continue
        return rows
    import csv
    for it in csv.DictReader(raw.splitlines()):
        low = {str(k).strip().lower(): str(v or "").strip() for k, v in it.items() if k is not None}
        eff = next((low[k] for k in ("effect", "y", "yi", "es", "estimate", "r") if low.get(k)), "")
        se = next((low[k] for k in ("se", "ses", "sei", "std_error", "stderr") if low.get(k)), "")
        if not eff or not se:
            continue
        try:
            rows.append({"effect": float(eff), "se": float(se), "label": next((low[k] for k in ("label", "study", "name") if low.get(k)), "")})
        except ValueError:
            continue
    return rows


def _read_csv_columns(path) -> dict:
    import csv
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    reader = csv.DictReader(raw.splitlines())
    cols: dict = {name: [] for name in (reader.fieldnames or []) if name}
    for row in reader:
        for k in cols:
            cols[k].append((row.get(k) or "").strip())
    return cols


def _parse_numbers(text: str) -> list[float]:
    out: list[float] = []
    for tok in str(text or "").replace("，", ",").replace(";", ",").replace(" ", ",").split(","):
        tok = tok.strip()
        if not tok:
            continue
        try:
            out.append(float(tok))
        except ValueError:
            continue
    return out


def _existing_file(text):
    """若 text 是一个存在的文件路径则返回 Path，否则返回 None（对超长文本/非法路径安全）。"""
    s = str(text or "").strip()
    if not s or len(s) > 240 or "\n" in s:
        return None
    try:
        p = Path(s)
        return p if p.is_file() else None
    except OSError:
        return None


def cmd_presence(args) -> int:
    """0.34.0 身体投屏：status/devices/say/summon/dismiss/serve/daemon。"""
    import json as _json
    from . import presence_cast as pc
    act = args.action
    text = " ".join(args.text or []).strip()

    def emit(res):
        print(_json.dumps(res, ensure_ascii=False, indent=1, default=str)[:20000])
        return 0 if (not isinstance(res, dict) or res.get("ok", True)) else 1

    if act == "status":
        return emit(pc.presence_status())
    if act == "devices":
        return emit(pc.presence_targets(timeout=args.timeout))
    if act == "say":
        svc = pc.PresenceCastService(port=args.port)
        return emit(svc.handle_utterance(text or (args.target or ""), target_name=args.target,
                                         timeout=args.timeout, dry_run=bool(args.dry_run)))
    if act == "summon":
        return emit(pc.PresenceCastService(port=args.port).summon(target_name=args.target or (text or None),
                                                                  timeout=args.timeout))
    if act == "dismiss":
        return emit(pc.dismiss_now())
    if act == "serve":
        srv = pc.BodyCastServer(port=args.port)
        res = srv.start()
        res["ok"] = True
        res["hint"] = "Ctrl+C 停止；同一局域网的投屏设备或浏览器打开 urls.body"
        if args.json or True:
            print(_json.dumps(res, ensure_ascii=False, indent=1, default=str))
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            srv.stop()
            return 0
    if act == "daemon":
        return emit(pc.run_presence_daemon(port=args.port, max_loops=args.loops, target_name=args.target))
    return 1


def cmd_frontier(args) -> int:
    """0.33.0 前沿自研能力统一 CLI。"""
    import json as _json
    act = args.action; text = " ".join(args.text or []).strip(); out = args.out
    spec = None
    if args.spec:
        sp = _existing_file(args.spec)
        try:
            spec = _json.loads(sp.read_text(encoding="utf-8") if sp else args.spec)
        except Exception as exc:
            print(f"错误: --spec 不是合法 JSON: {exc}", file=sys.stderr); return 1
    def emit(res):
        if args.json or True:
            print(_json.dumps(res, ensure_ascii=False, indent=1, default=str)[:12000])
        return 0 if (not isinstance(res, dict) or res.get("ok", True)) else 1
    if act == "status":
        from . import __version__
        from .selfmodel.capabilities import CAPABILITY_SPECS
        from . import superrescue
        return emit({"ok": True, "version": __version__, "capabilities": len(CAPABILITY_SPECS),
                     "rescue_ready": superrescue.rescue_kernel_status({}).get("ready"),
                     "modules": ["selfmigrate", "frontier_agents", "frontier_studio", "frontier_office", "sand3d", "superrescue"]})
    if act.startswith("migrate-"):
        from . import selfmigrate as m
        sub = act.split("-", 1)[1]
        if sub == "plan":
            res = m.build_manifest(None, include_dirs=args.include_dirs, include_files=args.text[:1] if args.text else ())
            # 不把本机绝对路径清单直接打印过多
            return emit({"ok": True, "files": len(res["files"]), "total_bytes": res["total_bytes"], "software": len(res["software"]),
                         "host": res["host"], "sample": [f["arcname"] for f in res["files"][:12]]})
        if sub == "bundle":
            if not out: print("错误: migrate-bundle 需要 --out 输出 zip", file=sys.stderr); return 1
            res = m.create_bundle(out, include_dirs=args.include_dirs, include_files=args.text[:1] if args.text else ())
            return emit({"ok": True, "bundle": res["bundle"], "bytes": res["bytes"], "files": res["files"],
                         "software": res["software"], "sha256": res["sha256"]})
        if sub == "restore":
            if not args.text or not out: print("错误: migrate-restore <bundle.zip> --out <目标目录>", file=sys.stderr); return 1
            res = m.restore(args.text[0], out)
            return emit({k: res[k] for k in ("ok", "target", "restored", "skipped", "failed")} | {"software_plan_count": len(res["install_plan"])})
        if sub == "software":
            res = m.install_software(args.text[0] if args.text else (spec or {}), execute=bool(args.execute), limit=args.limit)
            return emit(res)
    if act in ("screen-plan", "screen-run"):
        from . import frontier_agents as fa
        if act == "screen-plan": return emit(fa.screen_agent_plan(spec.get("text", "") if isinstance(spec, dict) else text))
        src = spec.get("text") if isinstance(spec, dict) and "text" in spec else text
        return emit(fa.run_screen_agent(src, execute=bool(args.execute), approved=bool(args.approved)))
    if act == "lan-discover":
        from . import frontier_agents as fa
        return emit(fa.lan_discover())
    if act == "lan-panel":
        from . import frontier_api as fapi
        return emit(fapi.lan_panel(start=bool(args.execute)))
    if act == "reverse":
        from . import frontier_studio as fs
        src = args.text[0] if args.text else (spec or {}).get("target", "")
        if not src: print("错误: reverse <url|文件|目录>", file=sys.stderr); return 1
        mode = (spec or {}).get("mode", "cleanroom") if isinstance(spec, dict) else "cleanroom"
        res = fs.reverse_profile(src, mode=mode, out=out)
        if isinstance(spec, dict) and spec.get("compare"): res = fs.reverse_compare(src, spec["compare"], mode=mode)
        return emit(res)
    if act == "kanban":
        from . import frontier_studio as fs
        src = spec if isinstance(spec, dict) else (args.text[0] if args.text and _existing_file(args.text[0]) else text)
        return emit(fs.build_kanban(src, path=out))
    if act == "creator":
        from . import frontier_studio as fs
        if not text and isinstance(spec, dict): text = spec.get("brief", "")
        return emit(fs.creator_pipeline(text, kind=(spec or {}).get("kind", "video") if isinstance(spec, dict) else "video", transcript=(spec or {}).get("transcript") if isinstance(spec, dict) else None, out_dir=out))
    if act == "autoclip":
        from . import frontier_studio as fs
        src = spec if isinstance(spec, dict) else (args.text[0] if args.text else text)
        return emit(fs.autoclip(src))
    if act == "video":
        from . import frontier_studio as fs
        prompt = text or (spec or {}).get("prompt", "")
        return emit(fs.video_plan(prompt, mode=(spec or {}).get("mode", "t2v") if isinstance(spec, dict) else "t2v", duration=float((spec or {}).get("duration", 8) if isinstance(spec, dict) else 8)))
    if act == "lowcode":
        from . import frontier_studio as fs
        if not isinstance(spec, dict) or not out: print("错误: lowcode --spec <schema.json> --out app.html", file=sys.stderr); return 1
        return emit(fs.lowcode_app(spec, out))
    if act == "research":
        from . import frontier_studio as fs
        paper = _existing_file(args.text[0]).read_text(encoding="utf-8", errors="replace") if args.text and _existing_file(args.text[0]) else (text or json.dumps(spec or {}, ensure_ascii=False))
        return emit(fs.research_studio(paper, title=(spec or {}).get("title", "") if isinstance(spec, dict) else "", out_dir=out))
    if act in ("job", "uiux", "floorplan", "widgets", "gongwen", "ppt", "game", "cad", "office", "edge", "drama", "trade"):
        from . import frontier_office as fo
        if act == "job":
            if not isinstance(spec, dict) or not out: print("错误: job --spec <profile+jobs.json> --out result.json", file=sys.stderr); return 1
            res = fo.job_search(spec.get("profile") or {}, spec.get("jobs") or [], query=spec.get("query", ""))
            Path(out).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8"); res["path"] = out; return emit(res)
        if act == "uiux":
            return emit(fo.uiux_design(text or (spec or {}).get("brief", "产品"), project_type=(spec or {}).get("project_type", "landing") if isinstance(spec, dict) else "landing", style=(spec or {}).get("style", "minimal") if isinstance(spec, dict) else "minimal", out_html=out))
        if act == "floorplan":
            if not isinstance(spec, dict): print("错误: floorplan --spec rooms.json --out plan.html", file=sys.stderr); return 1
            return emit(fo.floorplan_design(spec.get("rooms") or [], furniture=spec.get("furniture"), materials=spec.get("materials"), out_html=out))
        if act == "widgets":
            return emit(fo.deskbox_widgets(spec if isinstance(spec, dict) else None, out_html=out))
        if act == "gongwen":
            if not isinstance(spec, dict) or not out: print("错误: gongwen --spec spec.json --out doc.docx", file=sys.stderr); return 1
            return emit(fo.gongwen_docx(spec, out))
        if act == "ppt":
            if not out: print("错误: ppt --out deck.pptx", file=sys.stderr); return 1
            content = spec.get("content", "") if isinstance(spec, dict) else (_existing_file(args.text[0]).read_text(encoding="utf-8", errors="replace") if args.text and _existing_file(args.text[0]) else text)
            return emit(fo.codex_ppt(content, out, title=(spec or {}).get("title") if isinstance(spec, dict) else None))
        if act == "game":
            if not out: print("错误: game --spec idea.json --out 目录", file=sys.stderr); return 1
            return emit(fo.game_studio(spec if isinstance(spec, dict) else {"title": text}, out))
        if act == "cad":
            if not out: print("错误: cad --spec params.json --out 目录", file=sys.stderr); return 1
            return emit(fo.solidcraft_cad(spec if isinstance(spec, dict) else {}, out))
        if act == "office":
            if not isinstance(spec, dict) or not out: print("错误: office --spec spec.json --out 文件", file=sys.stderr); return 1
            return emit(fo.genoffice_build(spec.get("kind", "docx"), spec.get("title", "文档"), spec.get("blocks", []), out, **{k: v for k, v in spec.items() if k not in ("kind", "title", "blocks")}))
        if act == "edge":
            if not isinstance(spec, dict): print("错误: edge --spec detections_rules.json", file=sys.stderr); return 1
            return emit(fo.cosmo_edge_analytics(spec.get("detections") or [], spec.get("rules") or [], platform_target=spec.get("platform", "x86")))
        if act == "drama":
            if not text and isinstance(spec, dict): text = spec.get("brief", "")
            return emit(fo.drama_studio(text, episodes=int((spec or {}).get("episodes", 3) if isinstance(spec, dict) else 3), out_dir=out))
        if act == "trade":
            prices = spec.get("prices") if isinstance(spec, dict) else _parse_numbers(text)
            return emit(fo.trade_research(prices or [], strategy=(spec or {}).get("strategy", "momentum") if isinstance(spec, dict) else "momentum"))
    if act == "convert":
        from . import frontier_office as fo
        if len(args.text) < 2 and not out: print("错误: convert <源> <目标> 或 convert <源> --out <目标>", file=sys.stderr); return 1
        return emit(fo.convert_files(args.text[0], out or args.text[1]))
    if act.startswith("rescue-"):
        from . import superrescue as sr
        if act == "rescue-status": return emit(sr.rescue_kernel_status({}))
        if act == "rescue-plan": return emit(sr.rescue_kernel_plan())
        specd = spec if isinstance(spec, dict) else {}
        return emit(sr.rescue_kernel_action(specd.get("action", text or "status"), specd.get("args") or {}, confirm=bool(args.confirm), allow_dangerous=bool(args.allow_dangerous), config={}))
    print(f"错误: 未知 frontier 动作 {act}", file=sys.stderr); return 1


def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]
        if not argv:
            argv = ["run"]  # 无参数 = 一体化启动（自举环境 + 网关 + 托盘 + 同传）
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except FileNotFoundError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())