"""AmikaNG 设置中心（自研一体化设置界面，tkinter/ttk 零额外依赖）。

四个页签：
  1. AI 接口：内置自研模型（Amika-Super，离线）/ 外接 OpenAI 兼容接口 / Microsoft Copilot（自研接入，后台无窗口）三选一；
      Copilot 直接在 AmikaNG 设置里登入：填微软帐号 → 点『登录此微软帐号』（登录窗口成功后自动关闭，之后全程后台无窗口运行），
      可退出登录/切换帐号、检查登录状态、测试对话，也保留可选的「从本机 Edge 同步登录态」；
  2. 本地模型：展示模型目录、按本机配置推荐的模型、下载进度（断点续传）与一键启用；
  3. 环境自检：Python 包 / Amika-Super / whisper.cpp / Silero VAD / Windows ML 运行时 / 模型 的检测与一键修复；
  4. 常规：界面语言、VAD 引擎（Silero ONNX / 能量兜底）、Windows ML 执行设备偏好（自动/NPU/GPU/CPU）。

入口：``python -m amika_ng settings``、托盘菜单「设置…」。``run`` 在启动网关与托盘后也会挂上托盘设置入口。
模块顶层不导入 tkinter，便于无界面环境做单元测试与 CLI 复用（load_settings / apply_form / save_config_file / test_ai_endpoint）。
"""
from __future__ import annotations

import copy
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .i18n import I18n, locale_dir, normalize_locale

LANGS = ["auto", "zh-CN", "en-US", "ru-RU"]
LANG_LABELS = {"auto": "跟随系统", "zh-CN": "简体中文", "en-US": "English", "ru-RU": "Русский"}
VAD_ENGINES = ["auto", "silero", "energy"]
VAD_LABELS = {"auto": "自动（有 Silero 模型就用 Silero ONNX，否则能量 VAD）",
              "silero": "强制 Silero ONNX（Windows ML）", "energy": "能量 VAD（零依赖兜底）"}
WINML_PREFS = ["auto", "npu", "gpu", "cpu"]
WINML_LABELS = {"auto": "自动（NPU → GPU/DirectML → CPU）", "npu": "优先 NPU（QNN / VitisAI / OpenVINO）",
                "gpu": "优先 GPU（DirectML）", "cpu": "仅 CPU"}
API_PROVIDER_NAME = "api"
COPILOT_PROVIDER_NAME = "copilot"
DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_API_MODEL = "deepseek-chat"
DEFAULT_COPILOT_URL = "https://copilot.com/"
INTERP_MODES = ["standard", "high_precision", "hybrid"]
INTERP_MODE_LABELS = {
    "standard": "标准离线（快 · whisper base，适合日常实时字幕）",
    "high_precision": "高精度离线（两遍识别 + 热词术语 + 自检重译，慢但准）",
    "hybrid": "高精度混合（标准/高精度按需，低置信片段强校正）",
}
COPILOT_THINKING_CHOICES = ["默认", "low", "medium", "high", "xhigh", "max"]
AUDIO_BACKENDS = ["auto", "wasapi", "sounddevice", "soundcard"]
AUDIO_BACKEND_LABELS = {"auto": "自动（优先自研 WASAPI）", "wasapi": "自研 WASAPI（纯 ctypes COM）",
                        "sounddevice": "sounddevice（兜底）", "soundcard": "soundcard（兜底）"}
TTS_ENGINES = ["auto", "piper", "windows"]
TTS_ENGINE_LABELS = {"auto": "自动（有 Piper 用 Piper，否则自研 Windows TTS）",
                     "piper": "强制 Piper", "windows": "强制自研 Windows 原生 TTS"}
LIVE2D_STYLES = ["auto", "3d", "2d"]
LIVE2D_STYLE_LABELS = {"auto": "自动（优先 3D 龙女）", "3d": "自研 3D 龙女（OpenGL GPU 优先，失败回退软件 3D）", "2d": "2D GDI 平面（兜底）"}
LIVE2D_RENDERERS = ["auto", "gl", "soft", "2d"]
LIVE2D_RENDERER_LABELS = {"auto": "自动（OpenGL GPU → 软件 3D → 2D）", "gl": "OpenGL GPU（高速硬件渲染）",
                          "soft": "软件 3D（CPU 光栅化）", "2d": "2D GDI 平面（兜底）"}
_COPILOT_STATE_TEXT = {
    "ready": "已登录，可直连对话（无浏览器 / 无窗口）",
    "need_login": "未登录：请在设置中心『AI 接口』的 Microsoft Copilot 区域填微软帐号并点『登录此微软帐号』",
    "signing_in": "等待完成微软帐号登录（设备码）",
    "loading": "正在连接 Microsoft Copilot…",
    "not_started": "尚未登录（首次使用需在设置中心登录一次）",
}

_UI_TEXT_CACHE: dict[str, dict[str, str]] = {}


def _ui_text_map(code: str) -> dict[str, str]:
    if code in _UI_TEXT_CACHE:
        return _UI_TEXT_CACHE[code]
    data: dict[str, str] = {}
    try:
        raw = json.loads((locale_dir() / f"{code}.json").read_text(encoding="utf-8"))
        if isinstance(raw.get("ui_text"), dict):
            data = {str(k): str(v) for k, v in raw["ui_text"].items() if isinstance(v, str)}
    except Exception:
        data = {}
    _UI_TEXT_CACHE[code] = data
    return data


def t_text(source: str, locale: Optional[str] = None, **kwargs) -> str:
    """把设置界面里的中文源文案按 locale 翻译（locale=None 时返回中文，便于单测稳定）。"""
    code = normalize_locale(locale) if locale else "zh-CN"
    if code is None:
        code = "zh-CN"
    text = source if code == "zh-CN" else _ui_text_map(code).get(source, source)
    if kwargs:
        try:
            return text.format(**kwargs)
        except Exception:
            return text
    return text


def _copilot_model_id(value: object) -> str:
    """把配置里的 Copilot 模型写法归一成目录 id（auto / claude-sonnet-5.5 / ...）。"""
    try:
        from .backends.copilot_direct import normalize_model_id
        return normalize_model_id(value)
    except Exception:
        return str(value or "auto").strip() or "auto"


def _copilot_models() -> list[dict]:
    """Copilot 可选模型（与 Office Copilot 模型选择器一致：自动 / Claude Sonnet 5.5 / Opus 5.5 / Fable 5 / GPT-6.2 Sol / GPT-6.1 Sol）。"""
    try:
        from .backends.copilot_direct import copilot_model_list
        return copilot_model_list()
    except Exception:
        return [{"id": "auto", "label": "自动", "display": "自动（Auto）", "vendor": "Microsoft",
                 "desc": "任务的最佳模型", "tone": "Magic", "credits": False,
                 "scenario": "OfficeWebFreeConsumerCopilot", "license_type": "Free",
                 "thinking_levels": [], "default_thinking": ""}]


def _copilot_model_options(locale: Optional[str] = None) -> list[tuple[str, str]]:
    """[(下拉框显示文本, 模型 id)]，顺序与 Office Copilot 选择器一致。"""
    out: list[tuple[str, str]] = []
    for m in _copilot_models():
        if m["id"] == "auto":
            label = t_text("自动（Auto）— 任务的最佳模型", locale)
        else:
            credits = t_text(" · 使用点数", locale) if m.get("credits") else ""
            label = t_text("{label}（{vendor}）{credits}", locale, label=m["label"], vendor=m["vendor"], credits=credits)
        out.append((label, m["id"]))
    return out


def copilot_model_summary(model_id: object, locale: Optional[str] = None) -> str:
    """单个模型的说明文本（给设置界面显示）。"""
    mid = _copilot_model_id(model_id)
    for m in _copilot_models():
        if m["id"] == mid:
            if mid == "auto":
                desc = t_text("任务的最佳模型", locale)
            else:
                desc = m.get("desc") or ""
            if mid == "auto":
                route = t_text("免费消费者版默认场景", locale)
            elif str(m.get("scenario", "")).endswith("PaidCopilot"):
                route = t_text("付费场景 Premium", locale)
            else:
                route = t_text("随订阅包含场景 Starter", locale)
            extra = ""
            if m.get("thinking_levels"):
                extra = t_text(" · 思考强度 low…max（默认 {default}）", locale,
                               default=m.get("default_thinking") or "high")
            body = t_text("通道 tone={tone} · {route}{extra}", locale,
                          tone=m.get("tone"), route=route, extra=extra)
            return f'{desc}  [{body}]'
    return ""


def _language_options(locale: Optional[str] = None):
    """全语种下拉：[(bcp47 值, 显示标签)]，来自 interpret.languages（whisper 100 种语言/方言）。"""
    try:
        from .interpret.languages import language_choices
        return language_choices(include_auto=True, locale=locale)
    except Exception:
        auto = {"en-US": "Auto detect (auto)", "ru-RU": "Автоопределение (auto)"}.get(
            normalize_locale(locale) or "zh-CN", "自动检测（auto）")
        return [("auto", auto), ("zh-CN", "中文（zh-CN）"), ("en-US", "English（en-US）"), ("ru-RU", "Русский（ru-RU）")]


# ====================================================================== 纯逻辑（可单测）
def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def settings_config_path(root: Optional[str | os.PathLike] = None) -> Path:
    """设置写入的配置文件路径：已有 config.json 用它，否则用项目根下 config.json。"""
    env = os.environ.get("AMIKA_NG_CONFIG")
    if env:
        return Path(env)
    base = Path(root) if root else project_root()
    return (base / "config.json").resolve()


def load_settings(root: Optional[str | os.PathLike] = None, config_path: Optional[str | os.PathLike] = None) -> tuple[dict, Path]:
    """读取当前设置，返回 (cfg, 写回路径)。不修改磁盘。"""
    from .config import load_config
    target = Path(config_path) if config_path else settings_config_path(root)
    if target.is_file():
        cfg = load_config(target, must_exist=True)
    else:
        example = (Path(root) if root else target.parent) / "config.example.json"
        if example.is_file():
            cfg = load_config(example)
        else:
            cfg = load_config(None) if target.is_file() else copy.deepcopy(_default_cfg())
    return cfg, target


def _default_cfg() -> dict:
    from .config import DEFAULT_CONFIG
    return copy.deepcopy(DEFAULT_CONFIG)


def _find_provider(providers: list, name: str) -> Optional[dict]:
    for item in providers:
        if isinstance(item, dict) and str(item.get("name")) == name:
            return item
    return None


def form_from_config(cfg: dict) -> dict:
    """把配置归一化成设置表单字段。"""
    providers = cfg.get("providers") or []
    local = _find_provider(providers, "local") or {}
    api = _find_provider(providers, API_PROVIDER_NAME) or {}
    if not api:
        for item in providers:
            if isinstance(item, dict) and item.get("type") in ("openai", "openai_compat", "remote") \
                    and str(item.get("name")) not in ("local", "deepseek"):
                api = item
                break
    copilot = _find_provider(providers, COPILOT_PROVIDER_NAME) or {}
    if not copilot:
        for item in providers:
            if isinstance(item, dict) and str(item.get("type") or "").lower() in ("copilot", "edge_copilot", "ms_copilot"):
                copilot = item
                break
    local_on = bool(local.get("enabled", True)) or not (api or copilot)
    api_on = bool(api.get("enabled", False))
    copilot_on = bool(copilot.get("enabled", False))
    if copilot_on:
        mode = "copilot"
    elif api_on and not local_on:
        mode = "api"
    else:
        mode = "local"
    ui = cfg.get("ui") or {}
    interp = cfg.get("interpret") or {}
    vad = interp.get("vad") or {}
    hot = interp.get("hotwords") or []
    hotwords_text = "，".join(str(h) for h in hot) if isinstance(hot, (list, tuple)) else str(hot)
    return {
        "mode": mode,
        "base_url": str(api.get("base_url") or DEFAULT_BASE_URL),
        "api_key": str(api.get("api_key") or ""),
        "api_key_env": str(api.get("api_key_env") or ""),
        "api_model": str(api.get("model") or DEFAULT_API_MODEL),
        "timeout_s": float(api.get("timeout_s") or 120),
        "copilot_url": str(copilot.get("url") or DEFAULT_COPILOT_URL),
        "copilot_account": str(copilot.get("account") or ""),
        "copilot_model": _copilot_model_id(copilot.get("model")),
        "copilot_thinking": str(copilot.get("thinking_level") or ""),
        "language": str(ui.get("locale") or "auto"),
        "vad_engine": str(vad.get("engine") or "auto"),
        "winml_provider": str(ui.get("winml_provider") or os.environ.get("AMIKA_WINML_PROVIDER") or "auto"),
        "interpret_mode": str(interp.get("mode") or "standard"),
        "interpret_source": str(interp.get("source_lang") or "auto"),
        "interpret_target": str(interp.get("target_lang") or "zh-CN"),
        "interpret_hotwords": hotwords_text,
        "audio_backend": str((interp.get("audio") or {}).get("backend") or "auto"),
        "audio_enhance": bool(((interp.get("audio") or {}).get("enhance") or {}).get("enabled", True)),
        "audio_gain": float(((interp.get("audio") or {}).get("enhance") or {}).get("input_gain_db", 0.0) or 0.0),
        "tts_engine": str((interp.get("tts") or {}).get("engine") or "auto"),
        "tts_enabled": bool((interp.get("tts") or {}).get("enabled", False)),
        "tts_rate": int((interp.get("tts") or {}).get("rate") or 0),
        "vision_camera": int((cfg.get("vision") or {}).get("camera") or 0),
        "vision_flip": bool((cfg.get("vision") or {}).get("camera_flip", True)),
        "live2d_style": str((cfg.get("live2d") or {}).get("style") or "auto"),
        "live2d_renderer": str((cfg.get("live2d") or {}).get("renderer") or "auto"),
        "live2d_roam": bool((cfg.get("live2d") or {}).get("roam", True)),
        "pet_auto_speak": bool((cfg.get("pet") or {}).get("auto_speak", True)),
        "agent_shell": bool((cfg.get("agent") or {}).get("allow_shell", False)),
        "longdoc_chunk_size": int((cfg.get("longdoc") or {}).get("chunk_size") or 900),
        "longdoc_chunk_overlap": int((cfg.get("longdoc") or {}).get("chunk_overlap") or 150),
        "longdoc_top_k": int((cfg.get("longdoc") or {}).get("top_k") or 5),
        "longdoc_max_context": int((cfg.get("longdoc") or {}).get("max_context_chars") or 6000),
        "longdoc_switch_tokens": int((cfg.get("longdoc") or {}).get("context_switch_tokens") or 6000),
        "longdoc_model": str((cfg.get("longdoc") or {}).get("long_context_model") or ""),
        "longdoc_retrieval_mode": str((cfg.get("longdoc") or {}).get("retrieval_mode") or "hybrid"),
        "longdoc_vector_weight": float((cfg.get("longdoc") or {}).get("vector_weight") if (cfg.get("longdoc") or {}).get("vector_weight") is not None else 0.35),
        "coding_skills_enabled": bool((cfg.get("coding_skills") or {}).get("enabled", True)),
        "coding_skills_auto_inject": bool((cfg.get("coding_skills") or {}).get("auto_inject", True)),
        "coding_skills_max_chars": int((cfg.get("coding_skills") or {}).get("max_inject_chars") or 9000),
        "coding_skills_max_skills": int((cfg.get("coding_skills") or {}).get("max_skills") or 2),
        "coding_skills_extra_dirs": "\n".join(str(x) for x in ((cfg.get("coding_skills") or {}).get("extra_dirs") or [])),
        "image_gen_enabled": bool((cfg.get("image_gen") or {}).get("enabled", True)),
        "image_gen_provider": str((cfg.get("image_gen") or {}).get("provider") or "auto"),
        "image_gen_base_url": str((cfg.get("image_gen") or {}).get("base_url") or ""),
        "image_gen_api_key": str((cfg.get("image_gen") or {}).get("api_key") or ""),
        "image_gen_model": str((cfg.get("image_gen") or {}).get("model") or ""),
        "image_gen_size": str((cfg.get("image_gen") or {}).get("size") or "1024x1024"),
        "image_gen_output_dir": str((cfg.get("image_gen") or {}).get("output_dir") or "data/image_gen"),
        "image_gen_comfyui_url": str((cfg.get("image_gen") or {}).get("comfyui_url") or "http://127.0.0.1:8188"),
        "image_gen_comfyui_workflow": str((cfg.get("image_gen") or {}).get("comfyui_workflow") or ""),
        "voice_studio_enabled": bool((cfg.get("voice_studio") or {}).get("enabled", True)),
        "voice_studio_base_url": str((cfg.get("voice_studio") or {}).get("base_url") or "http://127.0.0.1:3900"),
        "voice_studio_api_key": str((cfg.get("voice_studio") or {}).get("api_key") or ""),
        "voice_studio_default_voice": str((cfg.get("voice_studio") or {}).get("default_voice") or "alloy"),
        "voice_studio_default_model": str((cfg.get("voice_studio") or {}).get("default_model") or "tts-1"),
        "design_studio_enabled": bool((cfg.get("design_studio") or {}).get("enabled", True)),
        "design_studio_default_kind": str((cfg.get("design_studio") or {}).get("default_kind") or "web"),
        "design_studio_output_dir": str((cfg.get("design_studio") or {}).get("output_dir") or "data/design_studio"),
        "story_enabled": bool((cfg.get("story") or {}).get("enabled", True)),
        "story_workspace": str((cfg.get("story") or {}).get("workspace") or "data/story_projects"),
        "story_target_chars": int((cfg.get("story") or {}).get("target_chars") or 2200),
        "cad_enabled": bool((cfg.get("cad_viewer") or {}).get("enabled", True)),
        "cad_base_url": str((cfg.get("cad_viewer") or {}).get("base_url") or "http://127.0.0.1:3717"),
        "cad_repo_path": str((cfg.get("cad_viewer") or {}).get("repo_path") or ""),
        "cad_output_dir": str((cfg.get("cad_viewer") or {}).get("output_dir") or "data/cad_viewer"),
        "selfmodel_enabled": bool((cfg.get("selfmodel") or {}).get("enabled", True)),
        "selfmodel_mode": str((cfg.get("selfmodel") or {}).get("mode") or "complement"),
        "selfmodel_collect": bool((cfg.get("selfmodel") or {}).get("collect_data", True)),
        "selfmodel_auto_evolve": bool((cfg.get("selfmodel") or {}).get("auto_evolve", True)),
        "selfmodel_auto_evolve_every": int((cfg.get("selfmodel") or {}).get("auto_evolve_every") or 10),
        "selfmodel_auto_evolve_steps": int((cfg.get("selfmodel") or {}).get("auto_evolve_steps") or 30),
        "selfmodel_upgrade_logprob": float((cfg.get("selfmodel") or {}).get("upgrade_logprob") if (cfg.get("selfmodel") or {}).get("upgrade_logprob") is not None else -0.55),
        "selfmodel_store_dir": str((cfg.get("selfmodel") or {}).get("store_dir") or "data/selfmodel"),
        "research_enabled": bool((cfg.get("research") or {}).get("enabled", True)),
        "research_store_dir": str((cfg.get("research") or {}).get("store_dir") or "data/research"),
        "research_online_search": bool((cfg.get("research") or {}).get("online_search", True)),
        "research_max_sources": int((cfg.get("research") or {}).get("max_sources") or 5),
        "research_alpha": float((cfg.get("research") or {}).get("default_alpha") or 0.05),
        "research_power": float((cfg.get("research") or {}).get("default_power") or 0.8),
    }


def apply_form(cfg: dict, form: dict) -> dict:
    """把表单写回配置字典（不落盘），返回同一个 cfg。"""
    mode = str(form.get("mode") or "local")
    if mode not in ("local", "api", "copilot"):
        mode = "local"
    base_url = str(form.get("base_url") or "").strip() or DEFAULT_BASE_URL
    model = str(form.get("api_model") or "").strip() or DEFAULT_API_MODEL
    copilot_url = str(form.get("copilot_url") or "").strip() or DEFAULT_COPILOT_URL
    copilot_account = str(form.get("copilot_account") or "").strip()
    api_key = str(form.get("api_key") or "").strip()
    try:
        timeout_s = float(form.get("timeout_s") or 120)
    except (TypeError, ValueError):
        timeout_s = 120.0

    providers = [p for p in (cfg.get("providers") or []) if isinstance(p, dict)]
    local = _find_provider(providers, "local")
    if local is None:
        local = {"name": "local", "type": "amika_super"}
        providers.insert(0, local)
    api = _find_provider(providers, API_PROVIDER_NAME)
    if api is None:
        api = {"name": API_PROVIDER_NAME, "type": "openai"}
        providers.append(api)
    copilot = _find_provider(providers, COPILOT_PROVIDER_NAME)
    if copilot is None:
        for item in providers:
            if str(item.get("type") or "").lower() in ("copilot", "edge_copilot", "ms_copilot"):
                copilot = item
                break
    if copilot is None:
        copilot = {"name": COPILOT_PROVIDER_NAME, "type": "copilot"}
        providers.append(copilot)

    local["type"] = "amika_super"
    local["enabled"] = mode == "local"
    api["type"] = "openai"
    api["enabled"] = mode == "api"
    copilot["name"] = COPILOT_PROVIDER_NAME
    copilot["type"] = "copilot"
    copilot["enabled"] = mode == "copilot"
    copilot["url"] = copilot_url
    copilot["account"] = copilot_account
    copilot_model = _copilot_model_id(form.get("copilot_model"))
    copilot["model"] = copilot_model
    # 思考强度只对支持它的模型（Claude Fable 5）生效；其它模型不写入，避免发送无效字段
    think = str(form.get("copilot_thinking") or "").strip().lower()
    levels: list[str] = []
    for m in _copilot_models():
        if m["id"] == copilot_model:
            levels = list(m.get("thinking_levels") or [])
            break
    if think and think in levels:
        copilot["thinking_level"] = think
    else:
        copilot.pop("thinking_level", None)
    if "profile_dir" not in copilot:
        copilot["profile_dir"] = "data/copilot"
    api["base_url"] = base_url
    api["model"] = model
    api["timeout_s"] = timeout_s
    if api_key:
        api["api_key"] = api_key
        api.pop("api_key_env", None)          # 填了具体 Key 就不再依赖环境变量
    else:
        api.pop("api_key", None)
        if form.get("api_key_env") and not api.get("api_key_env"):
            api["api_key_env"] = str(form["api_key_env"]).strip()
    # 排序：内置 local 最前，其次外部 api / copilot，其余保留原顺序
    ordered = [local, api, copilot] + [p for p in providers if p is not local and p is not api and p is not copilot]
    cfg["providers"] = ordered

    ui = cfg.setdefault("ui", {})
    lang = str(form.get("language") or "auto")
    ui["locale"] = lang if lang in LANGS else "auto"
    pref = str(form.get("winml_provider") or "auto")
    ui["winml_provider"] = pref if pref in WINML_PREFS else "auto"

    interp = cfg.setdefault("interpret", {})
    vad = interp.setdefault("vad", {})
    eng = str(form.get("vad_engine") or "auto")
    vad["engine"] = eng if eng in VAD_ENGINES else "auto"
    imode = str(form.get("interpret_mode") or "standard")
    interp["mode"] = imode if imode in INTERP_MODES else "standard"
    src = str(form.get("interpret_source") or "auto").strip() or "auto"
    interp["source_lang"] = src
    tgt = str(form.get("interpret_target") or "zh-CN").strip() or "zh-CN"
    interp["target_lang"] = tgt
    if form.get("interpret_hotwords") is not None:
        raw = str(form.get("interpret_hotwords") or "").replace("，", ",").replace("、", ",").replace("；", ",").replace(";", ",")
        words, seen = [], set()
        for item in raw.split(","):
            w = " ".join(item.split())
            if w and w not in seen:
                seen.add(w)
                words.append(w)
        interp["hotwords"] = words
    audio = interp.setdefault("audio", {})
    ab = str(form.get("audio_backend") or "auto")
    audio["backend"] = ab if ab in AUDIO_BACKENDS else "auto"
    enh = audio.setdefault("enhance", {})
    if "audio_enhance" in form:
        enh["enabled"] = bool(form.get("audio_enhance"))
    try:
        enh["input_gain_db"] = max(-24.0, min(36.0, float(form.get("audio_gain") or 0.0)))
    except (TypeError, ValueError):
        pass
    tts = interp.setdefault("tts", {})
    te = str(form.get("tts_engine") or "auto")
    tts["engine"] = te if te in TTS_ENGINES else "auto"
    if "tts_enabled" in form:
        tts["enabled"] = bool(form.get("tts_enabled"))
    try:
        tts["rate"] = max(-10, min(10, int(float(form.get("tts_rate") or 0))))
    except (TypeError, ValueError):
        pass
    vis = cfg.setdefault("vision", {})
    try:
        vis["camera"] = max(0, min(8, int(form.get("vision_camera") or 0)))
    except (TypeError, ValueError):
        pass
    if "vision_flip" in form:
        vis["camera_flip"] = bool(form.get("vision_flip"))
    l2 = cfg.setdefault("live2d", {})
    ls = str(form.get("live2d_style") or "auto")
    l2["style"] = ls if ls in LIVE2D_STYLES else "auto"
    lr = str(form.get("live2d_renderer") or "auto")
    if lr in LIVE2D_RENDERERS:
        l2["renderer"] = lr
    if "live2d_roam" in form:
        l2["roam"] = bool(form.get("live2d_roam"))
    if "pet_auto_speak" in form:
        cfg.setdefault("pet", {})["auto_speak"] = bool(form.get("pet_auto_speak"))
    ag = cfg.setdefault("agent", {})
    if "agent_shell" in form:
        ag["allow_shell"] = bool(form.get("agent_shell"))
    ld = cfg.setdefault("longdoc", {})
    for key, form_key, lo, hi, default in (
        ("chunk_size", "longdoc_chunk_size", 120, 4000, 900),
        ("chunk_overlap", "longdoc_chunk_overlap", 0, 1000, 150),
        ("top_k", "longdoc_top_k", 1, 20, 5),
        ("max_context_chars", "longdoc_max_context", 800, 60000, 6000),
        ("context_switch_tokens", "longdoc_switch_tokens", 500, 200000, 6000),
    ):
        if form_key in form:
            try:
                ld[key] = max(lo, min(hi, int(float(form.get(form_key) or default))))
            except (TypeError, ValueError):
                pass
    if "longdoc_model" in form:
        ld["long_context_model"] = str(form.get("longdoc_model") or "").strip()
    if "longdoc_retrieval_mode" in form:
        rm = str(form.get("longdoc_retrieval_mode") or "hybrid").strip().lower()
        ld["retrieval_mode"] = rm if rm in ("hybrid", "bm25", "vector") else "hybrid"
    if "longdoc_vector_weight" in form:
        try:
            ld["vector_weight"] = max(0.0, min(1.0, float(form.get("longdoc_vector_weight") or 0.35)))
        except (TypeError, ValueError):
            pass
    csk = cfg.setdefault("coding_skills", {})
    if "coding_skills_enabled" in form:
        csk["enabled"] = bool(form.get("coding_skills_enabled"))
    if "coding_skills_auto_inject" in form:
        csk["auto_inject"] = bool(form.get("coding_skills_auto_inject"))
    for key, form_key, lo, hi, default in (
        ("max_inject_chars", "coding_skills_max_chars", 1500, 24000, 9000),
        ("max_skills", "coding_skills_max_skills", 1, 6, 2),
    ):
        if form_key in form:
            try:
                csk[key] = max(lo, min(hi, int(float(form.get(form_key) or default))))
            except (TypeError, ValueError):
                pass
    if "coding_skills_extra_dirs" in form:
        raw_dirs = form.get("coding_skills_extra_dirs") or ""
        if isinstance(raw_dirs, (list, tuple)):
            items = [str(x).strip() for x in raw_dirs if str(x).strip()]
        else:
            items = [x.strip() for x in re.split(r"[\n;]+", str(raw_dirs)) if x.strip()]
        csk["extra_dirs"] = items
    ig = cfg.setdefault("image_gen", {})
    if "image_gen_enabled" in form:
        ig["enabled"] = bool(form.get("image_gen_enabled"))
    for key, form_key in (("provider", "image_gen_provider"), ("base_url", "image_gen_base_url"),
                          ("api_key", "image_gen_api_key"), ("model", "image_gen_model"),
                          ("size", "image_gen_size"), ("output_dir", "image_gen_output_dir"),
                          ("comfyui_url", "image_gen_comfyui_url"), ("comfyui_workflow", "image_gen_comfyui_workflow")):
        if form_key in form:
            ig[key] = str(form.get(form_key) or "").strip()
    if ig.get("provider") not in ("auto", "openai", "gemini", "comfyui", "mock"):
        ig["provider"] = "auto"
    if not ig.get("size"):
        ig["size"] = "1024x1024"
    if not ig.get("output_dir"):
        ig["output_dir"] = "data/image_gen"
    vs = cfg.setdefault("voice_studio", {})
    if "voice_studio_enabled" in form:
        vs["enabled"] = bool(form.get("voice_studio_enabled"))
    for key, form_key in (("base_url", "voice_studio_base_url"), ("api_key", "voice_studio_api_key"),
                          ("default_voice", "voice_studio_default_voice"), ("default_model", "voice_studio_default_model")):
        if form_key in form:
            vs[key] = str(form.get(form_key) or "").strip()
    if not vs.get("base_url"):
        vs["base_url"] = "http://127.0.0.1:3900"
    if not vs.get("default_voice"):
        vs["default_voice"] = "alloy"
    if not vs.get("default_model"):
        vs["default_model"] = "tts-1"
    ds = cfg.setdefault("design_studio", {})
    if "design_studio_enabled" in form:
        ds["enabled"] = bool(form.get("design_studio_enabled"))
    for key, form_key in (("default_kind", "design_studio_default_kind"), ("output_dir", "design_studio_output_dir")):
        if form_key in form:
            ds[key] = str(form.get(form_key) or "").strip()
    if not ds.get("default_kind"):
        ds["default_kind"] = "web"
    if not ds.get("output_dir"):
        ds["output_dir"] = "data/design_studio"
    st = cfg.setdefault("story", {})
    if "story_enabled" in form:
        st["enabled"] = bool(form.get("story_enabled"))
    if "story_workspace" in form:
        st["workspace"] = str(form.get("story_workspace") or "").strip() or "data/story_projects"
    if "story_target_chars" in form:
        try:
            st["target_chars"] = max(200, min(10000, int(float(form.get("story_target_chars") or 2200))))
        except (TypeError, ValueError):
            pass
    cad = cfg.setdefault("cad_viewer", {})
    if "cad_enabled" in form:
        cad["enabled"] = bool(form.get("cad_enabled"))
    for key, form_key in (("base_url", "cad_base_url"), ("repo_path", "cad_repo_path"), ("output_dir", "cad_output_dir")):
        if form_key in form:
            cad[key] = str(form.get(form_key) or "").strip()
    if not cad.get("base_url"):
        cad["base_url"] = "http://127.0.0.1:3717"
    if not cad.get("output_dir"):
        cad["output_dir"] = "data/cad_viewer"
    sm = cfg.setdefault("selfmodel", {})
    if "selfmodel_enabled" in form:
        sm["enabled"] = bool(form.get("selfmodel_enabled"))
    if "selfmodel_mode" in form:
        sm["mode"] = (str(form.get("selfmodel_mode") or "complement").strip().lower()
                      if str(form.get("selfmodel_mode") or "complement").strip().lower() in ("complement", "own", "remote") else "complement")
    if "selfmodel_collect" in form:
        sm["collect_data"] = bool(form.get("selfmodel_collect"))
    if "selfmodel_auto_evolve" in form:
        sm["auto_evolve"] = bool(form.get("selfmodel_auto_evolve"))
    for key, form_key, lo, hi, default in (("auto_evolve_every", "selfmodel_auto_evolve_every", 1, 1000, 10),
                                           ("auto_evolve_steps", "selfmodel_auto_evolve_steps", 1, 5000, 30)):
        if form_key in form:
            try:
                sm[key] = max(lo, min(hi, int(float(form.get(form_key) or default))))
            except (TypeError, ValueError):
                pass
    if "selfmodel_upgrade_logprob" in form:
        try:
            sm["upgrade_logprob"] = max(-5.0, min(0.0, float(form.get("selfmodel_upgrade_logprob"))))
        except (TypeError, ValueError):
            pass
    if "selfmodel_store_dir" in form:
        sm["store_dir"] = str(form.get("selfmodel_store_dir") or "").strip() or "data/selfmodel"
    rs = cfg.setdefault("research", {})
    if "research_enabled" in form:
        rs["enabled"] = bool(form.get("research_enabled"))
    if "research_store_dir" in form:
        rs["store_dir"] = str(form.get("research_store_dir") or "").strip() or "data/research"
    if "research_online_search" in form:
        rs["online_search"] = bool(form.get("research_online_search"))
    if "research_max_sources" in form:
        try:
            rs["max_sources"] = max(1, min(50, int(float(form.get("research_max_sources") or 5))))
        except (TypeError, ValueError):
            pass
    if "research_alpha" in form:
        try:
            rs["default_alpha"] = max(0.001, min(0.2, float(form.get("research_alpha"))))
        except (TypeError, ValueError):
            pass
    if "research_power" in form:
        try:
            rs["default_power"] = max(0.5, min(0.99, float(form.get("research_power"))))
        except (TypeError, ValueError):
            pass
    return cfg


def save_config_file(cfg: dict, path: str | os.PathLike) -> Path:
    """原子写回 config.json（不写入运行时内部键 _config_path）。"""
    target = Path(path)
    data = {k: v for k, v in cfg.items() if not str(k).startswith("_")}
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return target


def ai_url(base_url: str) -> str:
    import urllib.parse
    url = str(base_url or "").strip().rstrip("/") or DEFAULT_BASE_URL
    parts = urllib.parse.urlsplit(url)
    path = parts.path.rstrip("/")
    if path.endswith("/chat/completions"):
        return url
    if path in ("", "/"):
        path = "/v1/chat/completions"       # 只填了域名（如 https://api.openai.com）→ 默认走 /v1
    else:
        path = path + "/chat/completions"   # 已带版本前缀（/v1、/compatible-mode/v1）→ 直接拼 /chat/completions
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def test_ai_endpoint(base_url: str, api_key: str = "", model: str = "", *, timeout: float = 15.0,
                     locale: Optional[str] = None) -> dict:
    """向 OpenAI 兼容接口发一条最小请求，验证地址 / Key / 模型是否可用。"""
    url = ai_url(base_url)
    body = {
        "model": (model or DEFAULT_API_MODEL).strip(),
        "messages": [{"role": "user", "content": "ping"}],
        "max_tokens": 8,
        "stream": False,
    }
    headers = {"Content-Type": "application/json", "User-Agent": "AmikaNG-settings/0.5"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read(256 * 1024)
            code = getattr(resp, "status", 200) or 200
        elapsed = int((time.time() - t0) * 1000)
        sample = ""
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
            choices = data.get("choices") or []
            if choices:
                msg = choices[0].get("message") or {}
                sample = str(msg.get("content") or choices[0].get("text") or "")[:40]
        except Exception:
            pass
        msg = t_text("连接成功（HTTP {code}，{ms} ms）", locale, code=code, ms=elapsed)
        if sample:
            msg = t_text("连接成功（HTTP {code}，{ms} ms）：{sample}", locale, code=code, ms=elapsed, sample=sample)
        return {"ok": True, "status": code, "latency_ms": elapsed, "url": url, "message": msg}
    except urllib.error.HTTPError as exc:
        elapsed = int((time.time() - t0) * 1000)
        detail = ""
        try:
            detail = exc.read(400).decode("utf-8", errors="replace")
        except Exception:
            pass
        hint = {
            401: t_text("API Key 无效", locale),
            403: t_text("无权限或余额不足", locale),
            404: t_text("地址或模型名错误", locale),
            429: t_text("请求过于频繁", locale),
        }.get(exc.code, "")
        return {"ok": False, "status": exc.code, "latency_ms": elapsed, "url": url,
                "message": t_text("失败 HTTP {code} {hint} {detail}", locale,
                                  code=exc.code, hint=hint, detail=detail[:160]).strip()}
    except Exception as exc:
        elapsed = int((time.time() - t0) * 1000)
        return {"ok": False, "status": 0, "latency_ms": elapsed, "url": url,
                "message": t_text("连接失败：{detail}", locale, detail=f"{type(exc).__name__}: {exc}")}


# ====================================================================== 图形界面
class SettingsWindow:
    """设置窗口（需要 tkinter）。所有耗时操作在后台线程执行，经队列回到 UI 线程。"""

    def __init__(self, root_dir: Optional[str | os.PathLike] = None, config_path: Optional[str | os.PathLike] = None):
        import tkinter as tk
        from tkinter import ttk
        self._tk, self._ttk = tk, ttk
        self.root_dir = Path(root_dir) if root_dir else project_root()
        self.cfg, self.config_path = load_settings(self.root_dir, config_path)
        self.form = form_from_config(self.cfg)
        self.i18n = I18n(self.form.get("language") or "auto")
        self._events: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._job_running = False
        self._presets: dict[str, dict] = {}

        self.win = tk.Tk()
        self.win.title(self._T("AmikaNG 设置中心"))
        self.win.geometry("1040x880")
        self.win.minsize(940, 760)
        try:
            self.win.iconbitmap(default="")
        except Exception:
            pass
        self._build()
        self.win.after(100, self._drain)
        self.win.protocol("WM_DELETE_WINDOW", self.close)

    def _T(self, source: str, **kwargs) -> str:
        """当前界面语言的文案；缺翻译时回退中文原文。"""
        return t_text(source, self.i18n.locale, **kwargs)

    def _localize_tree(self, widget=None) -> None:
        """把静态控件文本按当前 locale 翻译（保留前后空白，如页签与分组框的内边距）。"""
        if widget is None:
            widget = self.win
        try:
            children = widget.winfo_children()
        except Exception:
            return
        for child in children:
            try:
                keys = child.keys()
            except Exception:
                keys = ()
            if "text" in keys:
                try:
                    raw = str(child.cget("text"))
                    core = raw.strip()
                    if core:
                        translated = self._T(core)
                        if translated != core:
                            lead = raw[: len(raw) - len(raw.lstrip())]
                            trail = raw[len(raw.rstrip()):]
                            child.configure(text=lead + translated + trail)
                except Exception:
                    pass
            self._localize_tree(child)

    def _rebuild_ui(self, form: Optional[dict] = None) -> None:
        """切换界面语言后立即重建界面（保留当前未保存的表单内容）。"""
        self.form = dict(form) if form is not None else self._current_form()
        for child in self.win.winfo_children():
            try:
                child.destroy()
            except Exception:
                pass
        self.win.title(self._T("AmikaNG 设置中心"))
        self._build()

    def _on_language_combo(self, _event=None) -> None:
        labels = self._lang_display_labels()
        raw = self.var_lang.get()
        if raw in labels:
            code = self._lang_display_codes[labels.index(raw)]
        else:
            code = "auto"
        form = self._current_form()          # 旧语言下先收集表单，避免标签对照错位
        self.i18n.set_locale(code)
        self._rebuild_ui(form)

    def _lang_display_labels(self) -> list[str]:
        labels = [self._T("{label}（{code}）", label=self._T(LANG_LABELS[c]), code=c) for c in LANGS]
        self._lang_display_codes = list(LANGS)
        return labels

    def _vad_display_labels(self) -> list[str]:
        return [self._T(VAD_LABELS[e]) for e in VAD_ENGINES]

    def _winml_display_labels(self) -> list[str]:
        return [self._T(WINML_LABELS[p]) for p in WINML_PREFS]

    def _interp_mode_display_labels(self) -> list[str]:
        return [self._T(INTERP_MODE_LABELS[m]) for m in INTERP_MODES]

    def _thinking_display_labels(self) -> list[str]:
        return [self._T("默认") if c == "默认" else c for c in COPILOT_THINKING_CHOICES]

    # ------------------------------------------------------------------ 构建
    def _build(self) -> None:
        tk, ttk = self._tk, self._ttk
        self.nb = ttk.Notebook(self.win)
        self.nb.pack(fill="both", expand=True, padx=10, pady=(10, 4))
        self.tab_ai = ttk.Frame(self.nb, padding=16)
        self.tab_models = ttk.Frame(self.nb, padding=12)
        self.tab_env = ttk.Frame(self.nb, padding=12)
        self.tab_general = ttk.Frame(self.nb, padding=16)
        self.tab_modules = ttk.Frame(self.nb, padding=16)
        self.tab_creative = ttk.Frame(self.nb, padding=12)
        self.nb.add(self.tab_ai, text="  " + self._T("AI 接口") + "  ")
        self.nb.add(self.tab_models, text="  " + self._T("本地模型") + "  ")
        self.nb.add(self.tab_env, text="  " + self._T("环境自检") + "  ")
        self.nb.add(self.tab_general, text="  " + self._T("常规") + "  ")
        self.nb.add(self.tab_modules, text="  " + self._T("模块 · 0.8") + "  ")
        self.nb.add(self.tab_creative, text="  " + self._T("创作 · 0.9") + "  ")
        self._build_ai()
        self._build_models()
        self._build_env()
        self._build_general()
        self._build_modules()
        self._build_creative()

        bar = ttk.Frame(self.win, padding=(12, 4, 12, 10))
        bar.pack(fill="x")
        self.lbl_status = ttk.Label(bar, text=self._T("配置文件：{path}", path=self.config_path), anchor="w")
        self.lbl_status.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text=self._T("关闭"), command=self.close).pack(side="right", padx=(8, 0))
        ttk.Button(bar, text=self._T("保存设置"), command=self.save).pack(side="right")
        self._localize_tree(self.win)

    # ---------------------------- AI 接口
    def _build_ai(self) -> None:
        tk, ttk = self._tk, self._ttk
        f = self.form
        ttk.Label(self.tab_ai, text="AI 接口", font=("Segoe UI", 13, "bold")).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(self.tab_ai, text="选择 AmikaNG 的对话 / 翻译 / 纪要由谁来推理。默认使用内置本地模型（完全离线，不依赖任何外部服务）。",
                  wraplength=860, foreground="#555").grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 12))

        self.var_mode = tk.StringVar(value=f["mode"])
        box = ttk.LabelFrame(self.tab_ai, text=" 推理后端 ", padding=12)
        box.grid(row=2, column=0, columnspan=3, sticky="ew")
        ttk.Radiobutton(box, text="内置自研模型 Amika-Super（NumPy 主核 · 离线可用）", value="local",
                        variable=self.var_mode, command=self._on_mode_change).grid(row=0, column=0, sticky="w", pady=3)
        ttk.Radiobutton(box, text="外部 / 云端 OpenAI 兼容接口（在线，质量更高）", value="api",
                        variable=self.var_mode, command=self._on_mode_change).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Radiobutton(box, text="Microsoft Copilot（自研接入 · 使用你登录的微软帐号）", value="copilot",
                        variable=self.var_mode, command=self._on_mode_change).grid(row=2, column=0, sticky="w", pady=3)

        self.frm_api = ttk.LabelFrame(self.tab_ai, text=" 外部 AI 接口（OpenAI 兼容） ", padding=12)
        self.frm_api.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.frm_api.columnconfigure(1, weight=1)
        self.var_base = tk.StringVar(value=f["base_url"])
        self.var_key = tk.StringVar(value=f["api_key"])
        self.var_model = tk.StringVar(value=f["api_model"])
        self.var_timeout = tk.StringVar(value=str(int(float(f["timeout_s"]))))
        self.var_show_key = tk.BooleanVar(value=False)

        ttk.Label(self.frm_api, text="接口地址").grid(row=0, column=0, sticky="w", pady=5)
        ttk.Entry(self.frm_api, textvariable=self.var_base, width=60).grid(row=0, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Label(self.frm_api, text="API Key").grid(row=1, column=0, sticky="w", pady=5)
        self.ent_key = ttk.Entry(self.frm_api, textvariable=self.var_key, show="•", width=60)
        self.ent_key.grid(row=1, column=1, columnspan=2, sticky="ew", padx=8)
        ttk.Checkbutton(self.frm_api, text="显示", variable=self.var_show_key, command=self._toggle_key).grid(row=1, column=3, sticky="w")
        ttk.Label(self.frm_api, text="模型名称").grid(row=2, column=0, sticky="w", pady=5)
        ttk.Entry(self.frm_api, textvariable=self.var_model, width=36).grid(row=2, column=1, sticky="w", padx=8)
        ttk.Label(self.frm_api, text="超时（秒）").grid(row=2, column=2, sticky="e")
        ttk.Entry(self.frm_api, textvariable=self.var_timeout, width=8).grid(row=2, column=3, sticky="w", padx=6)
        self.lbl_api_test = ttk.Label(self.frm_api, text="提示：Key 只保存在本机 config.json 中，不会上传。常见地址：https://api.deepseek.com/v1、https://api.openai.com/v1、https://dashscope.aliyuncs.com/compatible-mode/v1",
                                     wraplength=840, foreground="#666")
        self.lbl_api_test.grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Button(self.frm_api, text="测试连接", command=self._test_api).grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.lbl_api_result = ttk.Label(self.frm_api, text="", wraplength=760)
        self.lbl_api_result.grid(row=3, column=1, columnspan=3, sticky="w", padx=8, pady=(8, 0))

        # ---- Microsoft Copilot（自研直连引擎 · 不依赖浏览器/Edge） ----
        self.frm_copilot = ttk.LabelFrame(self.tab_ai, text=" Microsoft Copilot（自研直连引擎 · 你的微软帐号 · 不依赖 Edge / 浏览器） ", padding=12)
        self.frm_copilot.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        self.frm_copilot.columnconfigure(1, weight=1)
        ttk.Label(self.frm_copilot,
                  text="原理：AmikaNG 自研的 Copilot 直连引擎，直接内置在 AmikaNG 进程里（纯 Python 标准库线程，零第三方依赖，"
                       "不启动、不依赖任何浏览器 / Edge / 窗口 / 子进程）："
                       "① 登录用 OAuth 2.0 设备码流程——点『登录此微软帐号』后这里会显示 8 位验证码，你在手机或任意电脑打开微软验证码页登录一次即可，"
                       "AmikaNG 后台自动保存并续期令牌（私有文件 data\\copilot\\token.json）；"
                       "② 对话由进程内的直连引擎走 Copilot 官方聊天通道（SignalR WebSocket）流式返回，作为与本地模型 / 外部 API 并列的 AI 推理后端接入网关、对话、翻译和纪要，无需 API Key。",
                  wraplength=840, foreground="#555", justify="left").grid(row=0, column=0, columnspan=4, sticky="w")
        self.var_copilot_url = tk.StringVar(value=f.get("copilot_url") or DEFAULT_COPILOT_URL)
        ttk.Label(self.frm_copilot, text="Copilot 网址").grid(row=1, column=0, sticky="w", pady=(8, 4))
        ttk.Entry(self.frm_copilot, textvariable=self.var_copilot_url, width=44).grid(row=1, column=1, columnspan=2, sticky="w", padx=8, pady=(8, 4))
        # ---- 模型选择（与 Office Copilot 模型选择器一致） ----
        ttk.Label(self.frm_copilot, text="模型").grid(row=2, column=0, sticky="w", pady=(2, 2))
        self._copilot_model_opts = _copilot_model_options(self.i18n.locale)
        self._copilot_model_labels = [lb for lb, _ in self._copilot_model_opts]
        self._copilot_model_values = [mid for _, mid in self._copilot_model_opts]
        cur_mid = _copilot_model_id(f.get("copilot_model"))
        cur_idx = self._copilot_model_values.index(cur_mid) if cur_mid in self._copilot_model_values else 0
        self.var_copilot_model = tk.StringVar(value=self._copilot_model_labels[cur_idx])
        self.cmb_copilot_model = ttk.Combobox(self.frm_copilot, textvariable=self.var_copilot_model, state="readonly",
                                              width=46, values=self._copilot_model_labels)
        self.cmb_copilot_model.grid(row=2, column=1, sticky="w", padx=8, pady=(2, 2))
        self.cmb_copilot_model.bind("<<ComboboxSelected>>", self._on_copilot_model_change)
        ttk.Label(self.frm_copilot, text="思考强度").grid(row=2, column=2, sticky="e", pady=(2, 2))
        cur_think = str(f.get("copilot_thinking") or "")
        self._default_thinking = self._T("默认")
        self.var_copilot_thinking = tk.StringVar(value=cur_think if cur_think in COPILOT_THINKING_CHOICES else self._default_thinking)
        self.cmb_copilot_thinking = ttk.Combobox(self.frm_copilot, textvariable=self.var_copilot_thinking, state="readonly",
                                                 width=14, values=self._thinking_display_labels())
        self.cmb_copilot_thinking.grid(row=2, column=3, sticky="w", padx=(6, 0), pady=(2, 2))
        self.lbl_copilot_model_desc = ttk.Label(self.frm_copilot, text="", wraplength=840, foreground="#666", justify="left")
        self.lbl_copilot_model_desc.grid(row=3, column=0, columnspan=4, sticky="w", pady=(0, 6))
        self._on_copilot_model_change()
        # ---- 微软帐号登录选项 ----
        ttk.Label(self.frm_copilot, text="微软帐号").grid(row=4, column=0, sticky="w", pady=(2, 4))
        self.var_copilot_account = tk.StringVar(value=f.get("copilot_account") or "")
        ttk.Entry(self.frm_copilot, textvariable=self.var_copilot_account, width=36).grid(row=4, column=1, sticky="w", padx=8, pady=(2, 4))
        ttk.Label(self.frm_copilot, text="填写要登录的微软帐号（邮箱，如 xxx@outlook.com）；登录时在微软验证码页用该帐号确认，留空则在验证码页自行选择帐号",
                  foreground="#777").grid(row=4, column=2, columnspan=2, sticky="w", pady=(2, 4))
        self.lbl_copilot_status = ttk.Label(self.frm_copilot, text="登录状态：未检查", wraplength=840, foreground="#1a4f8b")
        self.lbl_copilot_status.grid(row=5, column=0, columnspan=4, sticky="w", pady=(4, 6))
        bar_c = ttk.Frame(self.frm_copilot)
        bar_c.grid(row=6, column=0, columnspan=4, sticky="w", pady=(2, 0))
        ttk.Button(bar_c, text="登录此微软帐号", command=self._copilot_login).pack(side="left")
        ttk.Button(bar_c, text="退出登录 / 切换帐号", command=self._copilot_logout).pack(side="left", padx=(8, 0))
        ttk.Button(bar_c, text="检查登录状态", command=self._copilot_refresh).pack(side="left", padx=(8, 0))
        ttk.Button(bar_c, text="测试对话", command=self._copilot_test).pack(side="left", padx=(8, 0))
        self.lbl_copilot_result = ttk.Label(self.frm_copilot, text="", wraplength=840, foreground="#444")
        self.lbl_copilot_result.grid(row=7, column=0, columnspan=4, sticky="w", pady=(6, 0))

        self.lbl_ai_note = ttk.Label(self.tab_ai, text="", foreground="#1a6b2d", wraplength=860)
        self.lbl_ai_note.grid(row=5, column=0, columnspan=3, sticky="w", pady=(12, 0))
        self._on_mode_change()

    def _toggle_key(self) -> None:
        self.ent_key.configure(show="" if self.var_show_key.get() else "•")

    def _on_mode_change(self) -> None:
        mode = self.var_mode.get()
        state = "normal" if mode == "api" else "disabled"
        for child in self.frm_api.winfo_children():
            try:
                if child.winfo_class() in ("TEntry", "TCheckbutton"):
                    child.configure(state=state)
                elif child.winfo_class() == "TButton":
                    pass
            except Exception:
                pass
        self.lbl_ai_note.configure(
            text=self._T("当前：内置自研模型 —— 全部推理在本机完成（Amika-Super + NumPy 主核），断网可用，数据不出本机。")
            if mode == "local" else
            self._T("当前：Microsoft Copilot（自研接入）—— 已融入 AmikaNG 的 AI 推理后端，和本地模型 / 外部 API 用法一致；在下方填好微软帐号并点『登录此微软帐号』登录一次即可（之后长期自动保持）。")
            if mode == "copilot" else
            self._T("当前：外部接口 —— 请求将发送到上面配置的服务商；本地模型仍可用于离线同传兜底。"))

    # ---------------------------- Microsoft Copilot（自研接入 · 后台无窗口）
    def _selected_copilot_model(self) -> str:
        """当前下拉框选中的模型 id。"""
        raw = self.var_copilot_model.get() if hasattr(self, "var_copilot_model") else ""
        if raw in getattr(self, "_copilot_model_labels", []):
            return self._copilot_model_values[self._copilot_model_labels.index(raw)]
        return _copilot_model_id(raw)

    def _on_copilot_model_change(self, _event=None) -> None:
        """模型下拉框变化：更新说明文字，并按该模型是否支持思考强度启用/禁用『思考强度』。"""
        mid = self._selected_copilot_model()
        levels: list[str] = []
        for m in _copilot_models():
            if m["id"] == mid:
                levels = list(m.get("thinking_levels") or [])
                break
        if hasattr(self, "cmb_copilot_thinking"):
            self.cmb_copilot_thinking.configure(state="readonly" if levels else "disabled")
            default_label = self._T("默认")
            if not levels:
                self.var_copilot_thinking.set(default_label)
            elif self.var_copilot_thinking.get() in ("默认", default_label):
                pass
        if hasattr(self, "lbl_copilot_model_desc"):
            self.lbl_copilot_model_desc.configure(
                text=self._T("当前模型：{summary}。可用性取决于登录的微软帐号实际拥有的 Copilot 权益；切换后点『测试对话』验证。",
                             summary=copilot_model_summary(mid, self.i18n.locale)))

    def _copilot_ctx(self) -> tuple[dict, dict]:
        """返回 (当前表单对应的配置副本, copilot provider 配置)。"""
        tmp = copy.deepcopy(self.cfg)
        apply_form(tmp, self._current_form())
        pcfg = _find_provider(tmp.get("providers") or [], COPILOT_PROVIDER_NAME) or {}
        return tmp, dict(pcfg)

    def _copilot_refresh(self) -> None:
        self.lbl_copilot_status.configure(text=self._T("登录状态：检查中…"), foreground="#444")

        def work():
            try:
                from .backends import copilot_edge as ce
                _tmp, pcfg = self._copilot_ctx()
                info = ce.copilot_status(self.root_dir, {"providers": [pcfg]})
                state_src = _COPILOT_STATE_TEXT.get(str(info.get("state") or ""))
                label = self._T(state_src) if state_src else (info.get("state_label") or info.get("state"))
                text = self._T("登录状态：{label}", label=label)
                if info.get("account"):
                    text += self._T("  |  帐号：{account}", account=info["account"])
                if info.get("logged_in"):
                    remain = int(info.get("token_remaining_s") or 0)
                    if remain:
                        text += self._T("  |  令牌剩余约 {minutes} 分钟（过期自动续期）", minutes=max(1, remain // 60))
                    if info.get("has_refresh_token"):
                        text += self._T("  |  可自动续期")
                color = "#1a6b2d" if info.get("logged_in") else ("#b3261e" if info.get("state") == "need_login" else "#444")
                self._post(lambda: self.lbl_copilot_status.configure(text=text, foreground=color))
            except Exception as exc:
                msg = self._T("检查失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_copilot_status.configure(text=msg, foreground="#b3261e"))

        threading.Thread(target=work, daemon=True, name="amika-copilot-status").start()

    def _copilot_login(self) -> None:
        """设备码登录：在设置里直接显示验证码，用户用手机/任意浏览器登录一次，全程不打开浏览器窗口。"""
        acct = self.var_copilot_account.get().strip()
        who = self._T("微软帐号 {account}", account=acct) if acct else self._T("你的微软帐号")
        cancel = threading.Event()
        self._copilot_login_cancel = cancel
        self.lbl_copilot_result.configure(
            text=self._T("正在向微软申请登录验证码（设备码登录 {who}，不打开任何窗口 / 不依赖 Edge）…", who=who),
            foreground="#444")
        _tmp, pcfg = self._copilot_ctx()

        def work():
            try:
                from .backends import copilot_edge as ce
                res = ce.open_login_window(self.root_dir, {"providers": [pcfg]}, account=acct, wait_ready_s=0.0)
                if not res.get("ok"):
                    msg, color = self._T("登录失败：{detail}", detail=res.get("error")), "#b3261e"
                    self._post(lambda: (self.lbl_copilot_result.configure(text=msg, foreground=color),
                                        self.lbl_copilot_status.configure(text=self._T("登录状态：未登录"), foreground=color)))
                    return
                code = res.get("user_code") or ""
                uri = res.get("verification_uri") or "https://www.microsoft.com/link"
                mins = max(1, int(round(float(res.get("expires_in") or 900) / 60.0)))
                msg = self._T("① 在手机或任意电脑打开 {uri}  ② 输入验证码 {code}  ③ 用{who}登录并确认授权（{minutes} 分钟内有效）。完成后这里会自动显示“已登录”，无需再点其他按钮。",
                              uri=uri, code=code, who=who, minutes=mins)
                self._post(lambda: (self.lbl_copilot_result.configure(text=msg, foreground="#1a4f8b"),
                                    self.lbl_copilot_status.configure(
                                        text=self._T("登录状态：等待完成设备码登录（验证码 {code}）", code=code),
                                        foreground="#1a4f8b")))
                deadline = time.time() + float(res.get("expires_in") or 900)
                interval = max(2.0, float(res.get("interval") or 5))
                while time.time() < deadline and not cancel.is_set():
                    time.sleep(min(interval, 5.0))
                    if cancel.is_set():
                        return
                    out = ce.copilot_poll_login(self.root_dir, {"providers": [pcfg]})
                    st = out.get("state")
                    if st == "ready":
                        acc = out.get("account") or acct
                        suffix = self._T("（帐号：{account}）", account=acc) if acc else ""
                        ok_msg = self._T("✓ 已登录 Microsoft Copilot{account_suffix}。直连引擎内置在 AmikaNG 进程里，不依赖 Edge / 浏览器；可以点『测试对话』验证",
                                         account_suffix=suffix)
                        self._post(lambda: (self.lbl_copilot_result.configure(text=ok_msg, foreground="#1a6b2d"),
                                            self.lbl_copilot_status.configure(
                                                text=self._T("登录状态：已登录，可直连对话（无浏览器 / 无窗口）"),
                                                foreground="#1a6b2d")))
                        return
                    if not out.get("ok"):
                        err = out.get("error") or self._T("登录失败：{detail}", detail="")
                        self._post(lambda: (self.lbl_copilot_result.configure(
                                                text=self._T("登录未完成：{detail}", detail=err), foreground="#b3261e"),
                                            self.lbl_copilot_status.configure(text=self._T("登录状态：未登录"), foreground="#b3261e")))
                        return
                if not cancel.is_set():
                    self._post(lambda: self.lbl_copilot_result.configure(
                        text=self._T("登录验证码已超时，请重新点『登录此微软帐号』获取新验证码"), foreground="#b3261e"))
            except Exception as exc:
                msg = self._T("登录失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_copilot_result.configure(text=msg, foreground="#b3261e"))

        threading.Thread(target=work, daemon=True, name="amika-copilot-login").start()

    def _copilot_logout(self) -> None:
        try:
            if getattr(self, "_copilot_login_cancel", None) is not None:
                self._copilot_login_cancel.set()
        except Exception:
            pass
        self.lbl_copilot_result.configure(
            text=self._T("正在退出 Copilot 登录并删除本地保存的令牌…（只影响 AmikaNG 私有目录）"), foreground="#444")
        _tmp, pcfg = self._copilot_ctx()

        def work():
            try:
                from .backends import copilot_edge as ce
                res = ce.copilot_sign_out(self.root_dir, {"providers": [pcfg]})
                if res.get("ok"):
                    msg, color = (self._T("✓ 已退出登录并删除本地保存的 Copilot 令牌；在『微软帐号』里填另一个帐号再点『登录此微软帐号』即可切换"), "#1a6b2d")
                    st_txt = self._T("登录状态：已退出，需要重新登录")
                else:
                    msg, color = self._T("退出失败：{detail}", detail=res.get("error")), "#b3261e"
                    st_txt = self._T("登录状态：未知")
                self._post(lambda: (self.lbl_copilot_result.configure(text=msg, foreground=color),
                                    self.lbl_copilot_status.configure(text=st_txt, foreground=color)))
            except Exception as exc:
                msg = self._T("退出失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_copilot_result.configure(text=msg, foreground="#b3261e"))

        threading.Thread(target=work, daemon=True, name="amika-copilot-logout").start()

    def _copilot_test(self) -> None:
        model_id = self._selected_copilot_model()
        self.lbl_copilot_result.configure(
            text=self._T("正在通过 Microsoft Copilot（模型：{model} · 自研直连引擎 · 内置进程 · 不依赖浏览器）发送测试消息…", model=model_id),
            foreground="#444")
        tmp, pcfg = self._copilot_ctx()

        def work():
            try:
                from .backends.copilot_edge import CopilotEdgeBackend
                backend = CopilotEdgeBackend(COPILOT_PROVIDER_NAME, pcfg, root=self.root_dir)
                prompt = self._T("请只回复一句话：AmikaNG 已接入 Microsoft Copilot")
                try:
                    res = backend.chat([{"role": "user", "content": prompt}])
                finally:
                    backend.close()
                sample = " ".join(str(res.content or "").split())[:160]
                msg = self._T("✓ 测试成功：{sample}", sample=sample) if sample else self._T("已发送，但 Copilot 没有返回内容")
                color = "#1a6b2d" if sample else "#b3261e"
                self._post(lambda: self.lbl_copilot_result.configure(text=msg, foreground=color))
            except Exception as exc:
                msg = self._T("测试失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_copilot_result.configure(text=msg, foreground="#b3261e"))

        threading.Thread(target=work, daemon=True, name="amika-copilot-test").start()

    def _test_api(self) -> None:
        base, key, model = self.var_base.get().strip(), self.var_key.get().strip(), self.var_model.get().strip()
        self.lbl_api_result.configure(text=self._T("正在测试连接…"), foreground="#444")
        try:
            timeout = float(self.var_timeout.get() or 15)
        except ValueError:
            timeout = 15.0

        def work():
            res = test_ai_endpoint(base, key, model, timeout=min(max(timeout, 5.0), 30.0), locale=self.i18n.locale)
            color = "#1a6b2d" if res["ok"] else "#b3261e"
            self._post(lambda: self.lbl_api_result.configure(text=res["message"], foreground=color))
        threading.Thread(target=work, daemon=True, name="amika-settings-test-api").start()

    # ---------------------------- 本地模型
    def _build_models(self) -> None:
        tk, ttk = self._tk, self._ttk
        self.lbl_hw = ttk.Label(self.tab_models, text=self._T("正在读取本机硬件配置…"), font=("Segoe UI", 10, "bold"))
        self.lbl_hw.pack(anchor="w")
        self.lbl_rec = ttk.Label(self.tab_models, text="", wraplength=920, foreground="#1a4f8b")
        self.lbl_rec.pack(anchor="w", pady=(2, 8))

        cols = ("size", "min", "state", "desc")
        self.tv_models = ttk.Treeview(self.tab_models, columns=cols, show="tree headings", height=10, selectmode="browse")
        self.tv_models.heading("#0", text=self._T("模型"))
        self.tv_models.column("#0", width=260, stretch=False)
        for cid, title, width, stretch in (("size", self._T("大小"), 70, False), ("min", self._T("建议显存"), 90, False),
                                           ("state", self._T("状态"), 110, False), ("desc", self._T("说明"), 380, True)):
            self.tv_models.heading(cid, text=title)
            self.tv_models.column(cid, width=width, stretch=stretch)
        self.tv_models.tag_configure("installed", foreground="#1a6b2d")
        self.tv_models.tag_configure("recommended", background="#eaf3ff")
        self.tv_models.pack(fill="both", expand=True)
        self.tv_models.bind("<<TreeviewSelect>>", lambda _e: self._on_model_select())

        btns = ttk.Frame(self.tab_models)
        btns.pack(fill="x", pady=(8, 4))
        self.btn_dl = ttk.Button(btns, text="下载所选模型", command=self._download_selected)
        self.btn_dl.pack(side="left")
        self.btn_rec = ttk.Button(btns, text="按本机配置自动下载推荐模型", command=self._download_recommended)
        self.btn_rec.pack(side="left", padx=6)
        self.btn_use = ttk.Button(btns, text="启用所选模型", command=self._use_selected)
        self.btn_use.pack(side="left", padx=6)
        ttk.Button(btns, text="刷新", command=self._refresh_models).pack(side="left", padx=6)
        ttk.Button(btns, text="打开模型目录", command=self._open_model_dir).pack(side="right")

        prog = ttk.Frame(self.tab_models)
        prog.pack(fill="x", pady=(4, 4))
        self.pb = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.pb.pack(side="left", fill="x", expand=True)
        self.lbl_prog = ttk.Label(prog, text="空闲", width=42, anchor="w")
        self.lbl_prog.pack(side="left", padx=(8, 0))

        self.txt_log = tk.Text(self.tab_models, height=7, wrap="word", state="disabled", font=("Consolas", 9))
        self.txt_log.pack(fill="both", expand=False)
        self._refresh_models()

    def _hw_info(self):
        try:
            from .hardware import detect_hardware
            return detect_hardware()
        except Exception:
            return None

    def _localized_rec_reason(self, rec: dict) -> str:
        key = rec.get("reason_key")
        templates = {
            "gpu": "独显 {gpu}（{vram} GB 显存）+ {ram} GB 内存 + {threads} 线程",
            "gpu_small": "独显 {gpu}（{vram} GB 显存）放不下更大模型，选 {params} 轻量型号（{threads} 线程 / {ram} GB 内存）",
            "cpu": "无可用独显，纯 CPU（{threads} 线程 / {ram} GB 内存）",
            "low": "配置较低（{threads} 线程 / {ram} GB 内存），先用最小模型兜底",
        }
        if key in templates:
            try:
                return self._T(templates[key], **(rec.get("reason_args") or {}))
            except Exception:
                pass
        return str(rec.get("reason") or "")

    def _refresh_models(self) -> None:
        from . import catalog
        hw = self._hw_info()
        info = catalog.hardware_summary(hw)
        self.lbl_hw.configure(text=self._T(
            "本机配置：独立显卡 {gpu}（显存 {vram} GB） · 内存 {ram} GB · CPU {threads} 线程 · 模型目录剩余 {free} GB",
            gpu=info['gpu_name'] or self._T("未检测到独显"), vram=info['vram_gb'], ram=info['ram_gb'],
            threads=info['cpu_threads'], free=f"{catalog.disk_free_gb(catalog.model_dir(self.root_dir)):.1f}"))
        rec = catalog.recommend_model(hw)
        rec_id = rec["model"]["id"]
        rec_name = self._T(rec["model"]["name"])
        self.lbl_rec.configure(text=self._T(
            "按本机配置推荐：{name}（{size} GB）—— {reason}。 评分依据：显存 ≥ {vram} GB、内存 ≥ {ram} GB、线程 ≥ {threads}。",
            name=rec_name, size=rec["model"]["size_gb"], reason=self._localized_rec_reason(rec),
            vram=rec["model"]["min_vram_gb"], ram=rec["model"]["min_ram_gb"], threads=rec["model"]["min_threads"]))
        active = str((self.cfg.get("local") or {}).get("model_id") or "")
        for iid in self.tv_models.get_children():
            self.tv_models.delete(iid)
        self._presets.clear()
        for preset in catalog.CATALOG:
            pid = preset["id"]
            self._presets[pid] = preset
            installed = catalog.is_installed(self.root_dir, preset)
            tags = []
            state = self._T("已安装") if installed else self._T("未下载")
            if pid == rec_id:
                tags.append("recommended")
                state += self._T(" · 推荐")
            if installed:
                tags.append("installed")
            if pid == active:
                state += self._T(" · 当前启用")
            disp_name = self._T(preset["name"])
            self.tv_models.insert("", "end", iid=pid, text=("● " if pid == active else "   ") + disp_name,
                                  values=(f"{preset['size_gb']} GB", f"≥{preset['min_vram_gb']} GB", state,
                                          self._T(preset["description"])), tags=tuple(tags))
        self.tv_models.selection_set(rec_id if rec_id in self._presets else catalog.CATALOG[0]["id"])

    def _selected_model(self) -> Optional[dict]:
        sel = self.tv_models.selection()
        if not sel:
            return None
        return self._presets.get(sel[0])

    def _on_model_select(self) -> None:
        preset = self._selected_model()
        if preset:
            from . import catalog
            paths = catalog.file_paths(self.root_dir, preset)
            self.lbl_prog.configure(text=f"{preset['id']} → {paths[0].parent}")

    def _open_model_dir(self) -> None:
        from . import catalog
        folder = catalog.model_dir(self.root_dir)
        folder.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(folder))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as exc:
            self._log(self._T("无法打开目录：{detail}", detail=exc))

    def _append_log(self, text: str) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", str(text).rstrip() + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    def _log(self, text: str) -> None:
        self._post(lambda: self._append_log(text))

    def _set_progress(self, done: int, total: int) -> None:
        pct = (float(done) / float(total) * 100.0) if total and total > 0 else 0.0
        pct = max(0.0, min(100.0, pct))
        text = self._T("下载中 {done} MB", done=f"{done / 1048576:.1f}")
        if total:
            text += self._T(" / {total} MB（{pct}%）", total=f"{total / 1048576:.1f}", pct=f"{pct:.0f}")

        def ui():
            self.pb.configure(value=pct)
            self.lbl_prog.configure(text=text)
        self._post(ui)

    def _set_job_buttons(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for b in (self.btn_dl, self.btn_rec, self.btn_use):
            try:
                b.configure(state=state)
            except Exception:
                pass
        self._job_running = not enabled

    def _start_job(self, title: str, work: Callable[[], None]) -> None:
        if self._job_running:
            return
        self._set_job_buttons(False)
        self.lbl_prog.configure(text=title)
        self._log(f"=== {title} ===")

        def runner():
            try:
                work()
            except Exception as exc:
                self._log(self._T("[失败] {detail}", detail=f"{type(exc).__name__}: {exc}"))
            finally:
                self._post(lambda: (self._set_job_buttons(True), self.lbl_prog.configure(text=self._T("空闲"))))

        threading.Thread(target=runner, daemon=True, name="amika-settings-job").start()

    def _download_selected(self) -> None:
        from . import catalog
        preset = self._selected_model()
        if not preset:
            return
        free = catalog.disk_free_gb(catalog.model_dir(self.root_dir))
        need = float(preset["size_gb"])
        if free and free < need + 1.0:
            self._log(self._T("[警告] 磁盘剩余 {free} GB，小于模型体积 {need} GB + 1 GB，可能下载失败",
                              free=f"{free:.1f}", need=need))
        self._start_job(self._T("下载模型：{name}（{size} GB）", name=self._T(preset["name"]), size=need),
                        lambda: self._do_download(preset))

    def _do_download(self, preset: dict) -> None:
        from . import catalog
        self._log(self._T("模型：{name} → {path}", name=self._T(preset["name"]), path=catalog.model_dir(self.root_dir)))
        path = catalog.download_model(self.root_dir, preset, progress=self._set_progress, log=self._log)
        self._log(self._T("[完成] 已下载并校验：{path}", path=path))

        def after():
            self.pb.configure(value=100)
            self._refresh_models()
        self._post(after)

    def _download_recommended(self) -> None:
        from . import catalog
        hw = self._hw_info()
        rec = catalog.recommend_model(hw)["model"]
        self._start_job(self._T("按本机配置下载推荐模型：{name}", name=self._T(rec["name"])),
                        lambda: self._do_recommended(rec))

    def _do_recommended(self, preset: dict) -> None:
        from . import catalog
        hw = self._hw_info()
        result = catalog.ensure_recommended_model(self.root_dir, hw, log=self._log, progress=self._set_progress,
                                                  only_if_none=False)
        model = result["model"]
        self._log(self._T("[完成] 推荐模型就绪：{name} → {path}", name=self._T(model["name"]), path=result["path"]))
        catalog.set_active_model(self.cfg, model)
        save_config_file(self.cfg, self.config_path)
        self._log(self._T("[完成] 已写入配置并启用：{id}（重启 AmikaNG 后生效）", id=model["id"]))

        def after():
            self.pb.configure(value=100)
            self.lbl_status.configure(text=self._T("已保存到 {path}，推荐模型已启用", path=self.config_path))
            self._refresh_models()
        self._post(after)

    def _use_selected(self) -> None:
        from . import catalog
        preset = self._selected_model()
        if not preset:
            return
        if not catalog.is_installed(self.root_dir, preset):
            self._log(self._T("[提示] {name} 尚未下载完整，请先点「下载所选模型」", name=self._T(preset["name"])))
            return
        catalog.set_active_model(self.cfg, preset)
        save_config_file(self.cfg, self.config_path)
        self._log(self._T("[完成] 已启用模型：{name}（{path}），重启 AmikaNG 后生效",
                          name=self._T(preset["name"]), path=catalog.file_paths(self.root_dir, preset)[0]))
        self.lbl_status.configure(text=self._T("已保存到 {path}（切换模型重启后生效）", path=self.config_path))
        self._refresh_models()

    # ---------------------------- 环境自检
    def _build_env(self) -> None:
        ttk, tk = self._ttk, self._tk
        self.lbl_env_sum = ttk.Label(self.tab_env, text=self._T("正在检测环境…"), font=("Segoe UI", 10, "bold"), wraplength=920)
        self.lbl_env_sum.pack(anchor="w")
        cols = ("required", "ok", "detail")
        self.tv_env = ttk.Treeview(self.tab_env, columns=cols, show="tree headings", height=14, selectmode="browse")
        self.tv_env.heading("#0", text=self._T("组件"))
        self.tv_env.column("#0", width=320, stretch=False)
        for cid, title, width, stretch in (("required", self._T("必需"), 60, False), ("ok", self._T("状态"), 80, False),
                                           ("detail", self._T("详情"), 430, True)):
            self.tv_env.heading(cid, text=title)
            self.tv_env.column(cid, width=width, stretch=stretch)
        self.tv_env.tag_configure("ok", foreground="#1a6b2d")
        self.tv_env.tag_configure("bad", foreground="#b3261e")
        self.tv_env.tag_configure("opt", foreground="#777")
        self.tv_env.pack(fill="both", expand=True, pady=(8, 6))
        row = ttk.Frame(self.tab_env)
        row.pack(fill="x")
        self.btn_env_check = ttk.Button(row, text="重新检测", command=self._env_check)
        self.btn_env_check.pack(side="left")
        self.btn_env_fix = ttk.Button(row, text="一键修复并补齐环境（自动安装缺失组件）", command=self._env_fix)
        self.btn_env_fix.pack(side="left", padx=8)
        self.lbl_env_state = ttk.Label(row, text="", foreground="#444")
        self.lbl_env_state.pack(side="left", padx=8)
        # 复用模型页日志框前，单独给环境页一个小日志
        self.txt_env_log = tk.Text(self.tab_env, height=6, wrap="word", state="disabled", font=("Consolas", 9))
        self.txt_env_log.pack(fill="both", expand=False, pady=(6, 0))
        self._env_check()

    def _env_log(self, text: str) -> None:
        def ui():
            self.txt_env_log.configure(state="normal")
            self.txt_env_log.insert("end", str(text).rstrip() + "\n")
            self.txt_env_log.see("end")
            self.txt_env_log.configure(state="disabled")
        self._post(ui)

    def _env_check(self) -> None:
        def work():
            from . import bootstrap
            try:
                comps = bootstrap.inspect_environment(self.root_dir, self.cfg)
            except Exception as exc:
                self._post(lambda: self.lbl_env_sum.configure(
                    text=self._T("环境检测失败：{detail}", detail=f"{type(exc).__name__}: {exc}")))
                return
            ok_n, total, missing, missing_opt = bootstrap.env_summary(comps)

            def ui():
                for iid in self.tv_env.get_children():
                    self.tv_env.delete(iid)
                for c in comps:
                    tag = "ok" if c.ok else ("bad" if c.required else "opt")
                    self.tv_env.insert("", "end", text=self._T(c.title), values=(
                        self._T("是") if c.required else self._T("可选"),
                        self._T("✓ 就绪") if c.ok else (self._T("✗ 缺失") if c.required else self._T("— 未安装")),
                        c.detail), tags=(tag,))
                try:
                    from .backends.winml import status as winml_status
                    w = winml_status()
                    win = w.get("windows") or {}
                    wtext = self._T(
                        "Windows ML：{state} · onnxruntime {version} · 执行提供器 {providers} · Windows 版本 {build}{suffix}",
                        state=self._T("已就绪") if w['ok'] else self._T("未就绪"),
                        version=w.get('version') or '-',
                        providers=', '.join(w.get('providers') or []) or self._T("无"),
                        build=win.get('windows_build') or '?',
                        suffix=self._T("（自带 Windows ML）") if win.get("windows_ml_os") else "")
                except Exception as exc:
                    wtext = self._T("Windows ML 状态读取失败：{detail}", detail=exc)
                summary = self._T("必需组件 {ok}/{total} 就绪", ok=ok_n, total=total)
                if missing:
                    summary += self._T("，缺少 {count} 项：{items}", count=len(missing),
                                      items=", ".join(self._T(c.title) for c in missing))
                else:
                    summary += self._T("，全部就绪")
                summary += self._T("。{winml}", winml=wtext)
                self.lbl_env_sum.configure(text=summary)
                self.lbl_env_state.configure(text=self._T("空闲"))
            self._post(ui)
        threading.Thread(target=work, daemon=True, name="amika-settings-env").start()

    def _env_fix(self) -> None:
        if self._job_running:
            return
        self.btn_env_fix.configure(state="disabled")
        self.btn_env_check.configure(state="disabled")
        self.lbl_env_state.configure(text=self._T("正在自动修复/补齐环境（可能在下载依赖与模型，请稍候）…"))

        def work():
            from . import bootstrap
            try:
                report = bootstrap.ensure_environment(self.root_dir, self.cfg, auto=True, log=self._env_log)
                self._env_log(bootstrap.format_report_text(report, only_problems=report.ok))
            except Exception as exc:
                self._env_log(self._T("[失败] {detail}", detail=f"{type(exc).__name__}: {exc}"))

            def done():
                self.btn_env_fix.configure(state="normal")
                self.btn_env_check.configure(state="normal")
                self.lbl_env_state.configure(text=self._T("修复流程结束，重新检测中…"))
                self._env_check()
            self._post(done)
        threading.Thread(target=work, daemon=True, name="amika-settings-envfix").start()

    # ---------------------------- 常规
    def _build_general(self) -> None:
        tk, ttk = self._tk, self._ttk
        f, cfg = self.form, self.cfg
        ttk.Label(self.tab_general, text="常规设置", font=("Segoe UI", 13, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        self.var_lang = tk.StringVar(value=f["language"])
        self.var_vad = tk.StringVar(value=f["vad_engine"])
        self.var_winml = tk.StringVar(value=f["winml_provider"])
        lang_labels = self._lang_display_labels()
        rows = [
            ("界面语言", "language", "ttk.Combobox", lang_labels, LANGS),
            ("断句 VAD 引擎", "vad", "ttk.Combobox", self._vad_display_labels(), VAD_ENGINES),
            ("Windows ML / ONNX 执行设备", "winml", "ttk.Combobox", self._winml_display_labels(), WINML_PREFS),
        ]
        for i, (label, key, widget, labels, values) in enumerate(rows, start=1):
            ttk.Label(self.tab_general, text=label).grid(row=i, column=0, sticky="w", pady=8, padx=(0, 12))
            var = {"language": self.var_lang, "vad": self.var_vad, "winml": self.var_winml}[key]
            var.set(labels[values.index(var.get() if var.get() in values else values[0])])
            cb = ttk.Combobox(self.tab_general, textvariable=var, values=labels, state="readonly", width=58)
            cb.grid(row=i, column=1, sticky="w", pady=8)
            if key == "language":
                cb.bind("<<ComboboxSelected>>", self._on_language_combo)

        # ---- 离线同传：高精度模块 + 全语种 ----
        box = ttk.LabelFrame(self.tab_general, text=" 离线同传（高精度模块 · 全语种） ", padding=12)
        box.grid(row=len(rows) + 1, column=0, columnspan=2, sticky="ew", pady=(16, 0), padx=4)
        box.columnconfigure(1, weight=1)
        imode_labels = self._interp_mode_display_labels()
        imode_val = f.get("interpret_mode") if f.get("interpret_mode") in INTERP_MODES else "standard"
        self.var_interp_mode = tk.StringVar(value=imode_labels[INTERP_MODES.index(imode_val)])
        self.var_interp_src = tk.StringVar()
        self.var_interp_tgt = tk.StringVar()
        self.var_interp_hotwords = tk.StringVar(value=f.get("interpret_hotwords") or "")
        self._lang_opts = _language_options(self.i18n.locale)
        self._lang_labels = [label for _v, label in self._lang_opts]
        self._lang_values = [v for v, _label in self._lang_opts]

        def _lang_label(code: str) -> str:
            for value, label in self._lang_opts:
                if value.lower() == str(code or "").lower() or value.split("-")[0].lower() == str(code or "").lower().split("-")[0]:
                    return label
            return self._lang_labels[0]

        self.var_interp_src.set(_lang_label(f.get("interpret_source") or "auto"))
        self.var_interp_tgt.set(_lang_label(f.get("interpret_target") or "zh-CN"))
        ttk.Label(box, text="离线同传模式").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Combobox(box, textvariable=self.var_interp_mode, values=imode_labels,
                     state="readonly", width=64).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Label(box, text="源语言（ASR）").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Combobox(box, textvariable=self.var_interp_src, values=self._lang_labels,
                     state="readonly", width=44).grid(row=1, column=1, sticky="w", pady=4)
        ttk.Label(box, text="目标语言（译文）").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Combobox(box, textvariable=self.var_interp_tgt, values=self._lang_labels,
                     state="readonly", width=44).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(box, text="热词 / 术语（逗号分隔）").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box, textvariable=self.var_interp_hotwords, width=66).grid(row=3, column=1, sticky="ew", pady=4)

        acfg = (cfg.get("interpret") or {}).get("asr") or {}
        high_name = Path(str(acfg.get("model_high") or "")).name or self._T("未配置")
        base = Path(str(acfg.get("model") or "")) if acfg.get("model") else None
        high = Path(str(acfg.get("model_high") or "")) if acfg.get("model_high") else None
        base_ok = bool(base and base.is_file())
        high_ok = bool(high and high.is_file())
        info = []
        info.append(self._T(
            "ASR：whisper.cpp 离线识别；标准模型 {base}（{base_state}）；高精度大模型 {high}（{high_state}）",
            base=base.name if base else self._T("(未配置)"),
            base_state=self._T("已安装") if base_ok else self._T("缺失"),
            high=high_name,
            high_state=self._T("已安装") if high_ok else self._T("未安装，运行 setup --all 下载约 0.6GB")))
        info.append(self._T(
            "语言：识别 / 翻译覆盖 whisper 全部 {count} 种语言/方言（含中、英、俄、日、韩、德、法、西、阿、印地等）；Piper TTS 语音目录 30 种，可按需在 config.json 的 interpret.tts.voices 中扩展。",
            count=len([x for x in self._lang_opts if x[0] != 'auto'])))
        info.append(self._T("高精度模式：两遍识别（标准小模型 + large-v3-turbo 大模型复校）+ 热词/术语注入 ASR 与翻译 + 数字/日期/编号保护自动重译 + 回译复核 + 领域记忆 + 人工修正写回术语表。"))
        info.append(self._T("本地 ASR：{model}，whisper.cpp 离线识别",
                            model=((cfg.get('interpret') or {}).get('asr') or {}).get('model') or self._T("(未配置)")))
        try:
            g = cfg.get("local") or {}
            layers = g.get('max_gpu_layers') if g.get('max_gpu_layers') is not None else self._T("自动（按显存规划，非 fp16 Vulkan 保留余量）")
            info.append(self._T("本地模型目录：{dir}；独显层数上限：{layers}",
                                dir=g.get('model_dir') or 'models', layers=layers))
        except Exception:
            pass
        info.append(self._T("Windows ML：Silero VAD 与嵌入式 ONNX 模型经 onnxruntime-directml 运行，自动优先 NPU → DirectML GPU → CPU；强制方式也可用环境变量 AMIKA_WINML_PROVIDER。"))
        info.append(self._T("说明：以上设置保存到 config.json，下次启动 AmikaNG（run / live / serve / tray）时生效。"))
        ttk.Label(self.tab_general, text="\n".join(info), wraplength=880, foreground="#555", justify="left").grid(
            row=len(rows) + 2, column=0, columnspan=2, sticky="w", pady=(16, 0))

    # ---------------------------- 0.7 模块（音频 / TTS / 视觉 / 3D 桌宠 / 工具 Agent）
    def _build_modules(self) -> None:
        tk, ttk = self._tk, self._ttk
        f, cfg = self.form, self.cfg
        ttk.Label(self.tab_modules, text=self._T("0.8 模块设置"), font=("Segoe UI", 13, "bold")).grid(row=0, column=0, columnspan=2, sticky="w")
        self.var_audio_backend = tk.StringVar(value=f.get("audio_backend", "auto"))
        self.var_audio_enhance = tk.BooleanVar(value=bool(f.get("audio_enhance", True)))
        self.var_audio_gain = tk.StringVar(value=str(f.get("audio_gain", 0.0)))
        self.var_tts_engine = tk.StringVar(value=f.get("tts_engine", "auto"))
        self.var_tts_enabled = tk.BooleanVar(value=bool(f.get("tts_enabled", False)))
        self.var_tts_rate = tk.StringVar(value=str(f.get("tts_rate", 0)))
        self.var_vision_camera = tk.StringVar(value=str(f.get("vision_camera", 0)))
        self.var_vision_flip = tk.BooleanVar(value=bool(f.get("vision_flip", True)))
        self.var_live2d_style = tk.StringVar(value=f.get("live2d_style", "auto"))
        self.var_live2d_renderer = tk.StringVar(value=f.get("live2d_renderer", "auto"))
        self.var_live2d_roam = tk.BooleanVar(value=bool(f.get("live2d_roam", True)))
        self.var_pet_auto_speak = tk.BooleanVar(value=bool(f.get("pet_auto_speak", True)))
        self.var_agent_shell = tk.BooleanVar(value=bool(f.get("agent_shell", False)))
        self.var_ld_chunk = tk.StringVar(value=str(f.get("longdoc_chunk_size", 900)))
        self.var_ld_overlap = tk.StringVar(value=str(f.get("longdoc_chunk_overlap", 150)))
        self.var_ld_topk = tk.StringVar(value=str(f.get("longdoc_top_k", 5)))
        self.var_ld_ctx = tk.StringVar(value=str(f.get("longdoc_max_context", 6000)))
        self.var_ld_switch = tk.StringVar(value=str(f.get("longdoc_switch_tokens", 6000)))
        self.var_ld_model = tk.StringVar(value=f.get("longdoc_model", ""))
        self.var_ld_mode = tk.StringVar(value=f.get("longdoc_retrieval_mode", "hybrid"))
        self.var_ld_vw = tk.StringVar(value=str(f.get("longdoc_vector_weight", 0.35)))
        self.var_cs_enabled = tk.BooleanVar(value=bool(f.get("coding_skills_enabled", True)))
        self.var_cs_auto = tk.BooleanVar(value=bool(f.get("coding_skills_auto_inject", True)))
        self.var_cs_chars = tk.StringVar(value=str(f.get("coding_skills_max_chars", 9000)))
        self.var_cs_skills = tk.StringVar(value=str(f.get("coding_skills_max_skills", 2)))
        self.var_cs_dirs = tk.StringVar(value=str(f.get("coding_skills_extra_dirs", "")).replace("\n", "; "))
        self.var_sm_enabled = tk.BooleanVar(value=bool(f.get("selfmodel_enabled", True)))
        self.var_sm_mode = tk.StringVar(value=str(f.get("selfmodel_mode", "complement")))
        self.var_sm_collect = tk.BooleanVar(value=bool(f.get("selfmodel_collect", True)))
        self.var_sm_auto = tk.BooleanVar(value=bool(f.get("selfmodel_auto_evolve", True)))
        self.var_sm_every = tk.StringVar(value=str(f.get("selfmodel_auto_evolve_every", 10)))
        self.var_sm_steps = tk.StringVar(value=str(f.get("selfmodel_auto_evolve_steps", 30)))
        self.var_sm_lp = tk.StringVar(value=str(f.get("selfmodel_upgrade_logprob", -0.55)))
        self.var_sm_dir = tk.StringVar(value=str(f.get("selfmodel_store_dir", "data/selfmodel")))
        self.var_rs_enabled = tk.BooleanVar(value=bool(f.get("research_enabled", True)))
        self.var_rs_online = tk.BooleanVar(value=bool(f.get("research_online_search", True)))
        self.var_rs_sources = tk.StringVar(value=str(f.get("research_max_sources", 5)))
        self.var_rs_alpha = tk.StringVar(value=str(f.get("research_alpha", 0.05)))
        self.var_rs_power = tk.StringVar(value=str(f.get("research_power", 0.8)))
        self.var_rs_dir = tk.StringVar(value=str(f.get("research_store_dir", "data/research")))

        box1 = ttk.LabelFrame(self.tab_modules, text=" 音频采集 · 麦克风增强 · TTS ", padding=12)
        box1.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(12, 0), padx=4)
        box1.columnconfigure(1, weight=1)
        ttk.Label(box1, text="音频采集后端").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 12))
        ab_labels = [self._T(AUDIO_BACKEND_LABELS[b]) for b in AUDIO_BACKENDS]
        self.var_audio_backend.set(ab_labels[AUDIO_BACKENDS.index(f.get("audio_backend", "auto") if f.get("audio_backend") in AUDIO_BACKENDS else "auto")])
        ttk.Combobox(box1, textvariable=self.var_audio_backend, values=ab_labels, state="readonly", width=58).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Checkbutton(box1, text="开启麦克风增强（STFT 降噪 + 80Hz 高通 + AGC + 限幅）", variable=self.var_audio_enhance).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(box1, text="麦克风输入增益（dB，-24..36）").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box1, textvariable=self.var_audio_gain, width=10).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(box1, text="TTS 引擎").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        te_labels = [self._T(TTS_ENGINE_LABELS[e]) for e in TTS_ENGINES]
        self.var_tts_engine.set(te_labels[TTS_ENGINES.index(f.get("tts_engine", "auto") if f.get("tts_engine") in TTS_ENGINES else "auto")])
        ttk.Combobox(box1, textvariable=self.var_tts_engine, values=te_labels, state="readonly", width=58).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Checkbutton(box1, text="实时同传时自动朗读译文（TTS）", variable=self.var_tts_enabled).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(box1, text="自研 Windows TTS 语速（-10..10）").grid(row=5, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box1, textvariable=self.var_tts_rate, width=10).grid(row=5, column=1, sticky="w", pady=4)

        box2 = ttk.LabelFrame(self.tab_modules, text=" 视觉 · 3D 龙女桌宠 · 工具栏 ", padding=12)
        box2.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0), padx=4)
        box2.columnconfigure(1, weight=1)
        ttk.Label(box2, text="摄像头序号").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box2, textvariable=self.var_vision_camera, width=10).grid(row=0, column=1, sticky="w", pady=4)
        ttk.Checkbutton(box2, text="摄像头画面水平镜像", variable=self.var_vision_flip).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(box2, text="龙女桌宠形象").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 12))
        ls_labels = [self._T(LIVE2D_STYLE_LABELS[x]) for x in LIVE2D_STYLES]
        self.var_live2d_style.set(ls_labels[LIVE2D_STYLES.index(f.get("live2d_style", "auto") if f.get("live2d_style") in LIVE2D_STYLES else "auto")])
        ttk.Combobox(box2, textvariable=self.var_live2d_style, values=ls_labels, state="readonly", width=58).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(box2, text="3D 渲染器").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        lr_labels = [self._T(LIVE2D_RENDERER_LABELS[x]) for x in LIVE2D_RENDERERS]
        self.var_live2d_renderer.set(lr_labels[LIVE2D_RENDERERS.index(f.get("live2d_renderer", "auto") if f.get("live2d_renderer") in LIVE2D_RENDERERS else "auto")])
        ttk.Combobox(box2, textvariable=self.var_live2d_renderer, values=lr_labels, state="readonly", width=58).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Checkbutton(box2, text="桌面漫游（龙女在工作区底部慢慢散步）", variable=self.var_live2d_roam).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(box2, text="AI 回复自动语音播报（TTS + 口型同步）", variable=self.var_pet_auto_speak).grid(row=5, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(box2, text="允许工具 Agent 调用 shell（默认关闭）", variable=self.var_agent_shell).grid(row=6, column=0, columnspan=2, sticky="w", pady=4)

        box4 = ttk.LabelFrame(self.tab_modules, text=" 长文处理（longdoc：分块检索 · 带引用问答 · 分段摘要 · 长文写作） ", padding=12)
        box4.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0), padx=4)
        box4.columnconfigure(1, weight=1)
        ttk.Label(box4, text="分块大小（字符）/ 重叠").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 12))
        row0 = ttk.Frame(box4); row0.grid(row=0, column=1, sticky="w", pady=4)
        ttk.Entry(row0, textvariable=self.var_ld_chunk, width=8).pack(side="left")
        ttk.Label(row0, text=" / ").pack(side="left")
        ttk.Entry(row0, textvariable=self.var_ld_overlap, width=8).pack(side="left", padx=(0, 18))
        ttk.Label(row0, text="检索块数 top_k").pack(side="left")
        ttk.Entry(row0, textvariable=self.var_ld_topk, width=8).pack(side="left")
        ttk.Label(box4, text="注入上下文上限（字符）").grid(row=1, column=0, sticky="w", pady=4, padx=(0, 12))
        row1 = ttk.Frame(box4); row1.grid(row=1, column=1, sticky="w", pady=4)
        ttk.Entry(row1, textvariable=self.var_ld_ctx, width=8).pack(side="left")
        ttk.Label(row1, text="  自动切换阈值（token）").pack(side="left")
        ttk.Entry(row1, textvariable=self.var_ld_switch, width=8).pack(side="left")
        ttk.Label(box4, text="长上下文模型名（留空=不切换）").grid(row=2, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box4, textvariable=self.var_ld_model, width=40).grid(row=2, column=1, sticky="w", pady=4)
        ttk.Label(box4, text="检索模式 / 向量权重（0~1）").grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        row3 = ttk.Frame(box4); row3.grid(row=3, column=1, sticky="w", pady=4)
        ttk.Label(row3, text="hybrid=BM25+向量  bm25=纯词面  vector=纯向量").pack(side="left", padx=(0, 10))
        self.cb_ld_mode = ttk.Combobox(row3, textvariable=self.var_ld_mode, values=["hybrid", "bm25", "vector"],
                                       state="readonly", width=10)
        self.cb_ld_mode.pack(side="left")
        ttk.Label(row3, text="  向量权重").pack(side="left")
        ttk.Entry(row3, textvariable=self.var_ld_vw, width=8).pack(side="left")
        self.lbl_ld = ttk.Label(box4, text="", foreground="#555", wraplength=860)
        self.lbl_ld.grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        self.btn_ld = ttk.Button(box4, text="刷新长文库状态", command=self._refresh_longdoc)
        self.btn_ld.grid(row=5, column=0, sticky="w", pady=4)
        ttk.Label(box4, text="导入：python -m amika_ng longdoc import 论文.pdf；问答：longdoc ask \"问题\"；摘要：longdoc summarize <doc_id>；写作：longdoc write \"主题\"",
                  foreground="#555", wraplength=860).grid(row=6, column=0, columnspan=2, sticky="w", pady=(2, 0))

        box5 = ttk.LabelFrame(self.tab_modules, text=self._T(" 编程能力（Matt Pocock Skills：TDD · 诊断 · PRD · 任务拆分 · 架构改进 · 代码审查） "), padding=12)
        box5.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(12, 0), padx=4)
        box5.columnconfigure(1, weight=1)
        ttk.Checkbutton(box5, text=self._T("启用内置编程技能库（随程序收编 24 个工程技能，离线可用）"),
                        variable=self.var_cs_enabled).grid(row=0, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Checkbutton(box5, text=self._T("识别到编程任务时自动注入匹配技能（也可在对话里用 /tdd、/diagnose 等显式调用）"),
                        variable=self.var_cs_auto).grid(row=1, column=0, columnspan=3, sticky="w", pady=4)
        ttk.Label(box5, text=self._T("注入预算（字符）/ 最多技能数")).grid(row=2, column=0, sticky="w", pady=4, padx=(0, 12))
        row_cs = ttk.Frame(box5); row_cs.grid(row=2, column=1, columnspan=2, sticky="w", pady=4)
        ttk.Entry(row_cs, textvariable=self.var_cs_chars, width=8).pack(side="left")
        ttk.Label(row_cs, text="  /  ").pack(side="left")
        ttk.Entry(row_cs, textvariable=self.var_cs_skills, width=6).pack(side="left")
        ttk.Label(box5, text=self._T("额外技能目录（自定义 SKILL.md 所在目录，多个用分号分隔）")).grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box5, textvariable=self.var_cs_dirs, width=58).grid(row=3, column=1, columnspan=2, sticky="ew", pady=4)
        self.lbl_cs = ttk.Label(box5, text="", foreground="#555", wraplength=860)
        self.lbl_cs.grid(row=4, column=0, columnspan=3, sticky="w", pady=4)
        self.btn_cs = ttk.Button(box5, text=self._T("刷新编程技能库状态"), command=self._refresh_coding_skills)
        self.btn_cs.grid(row=5, column=0, sticky="w", pady=4)
        ttk.Label(box5, text=self._T("命令行：python -m amika_ng skills list / show tdd / prompt \"任务\" / setup 项目目录；Agent：agent --skill tdd \"任务\""),
                  foreground="#555", wraplength=860).grid(row=6, column=0, columnspan=3, sticky="w", pady=(2, 0))

        box6 = ttk.LabelFrame(self.tab_modules, text=self._T(" 自研 AI 模型（Amika 原创 Transformer · 进程内训练与推理 · 与大模型互补） "), padding=12)
        box6.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(12, 0), padx=4)
        box6.columnconfigure(1, weight=1)
        ttk.Checkbutton(box6, text=self._T("启用自研模型（暂与本地大模型互补，质量不足自动升级，未来可切换为独立运行）"),
                        variable=self.var_sm_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(box6, text=self._T("工作模式")).grid(row=1, column=0, sticky="w", pady=4, padx=(0, 12))
        self.cb_sm_mode = ttk.Combobox(box6, textvariable=self.var_sm_mode, values=["complement", "own", "remote"],
                                       state="readonly", width=20)
        self.cb_sm_mode.grid(row=1, column=1, sticky="w", pady=4)
        ttk.Label(box6, text=self._T("complement=互补（推荐）  own=全部由自研模型回答  remote=只用外部大模型"),
                  foreground="#555", wraplength=860).grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Checkbutton(box6, text=self._T("收集真实对话作为自我进化的训练语料"), variable=self.var_sm_collect).grid(row=3, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(box6, text=self._T("自动进化：每 N 轮对话在后台续训一次，验证集变差自动回滚"), variable=self.var_sm_auto).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(box6, text=self._T("自动进化间隔（轮）/ 每次续训步数")).grid(row=5, column=0, sticky="w", pady=4, padx=(0, 12))
        row_sm = ttk.Frame(box6); row_sm.grid(row=5, column=1, sticky="w", pady=4)
        ttk.Entry(row_sm, textvariable=self.var_sm_every, width=8).pack(side="left")
        ttk.Label(row_sm, text="  /  ").pack(side="left")
        ttk.Entry(row_sm, textvariable=self.var_sm_steps, width=8).pack(side="left", padx=(0, 18))
        ttk.Label(row_sm, text=self._T("升级阈值 logprob（-5..0，越高越保守）")).pack(side="left")
        ttk.Entry(row_sm, textvariable=self.var_sm_lp, width=8).pack(side="left")
        ttk.Label(box6, text=self._T("模型存储目录")).grid(row=6, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box6, textvariable=self.var_sm_dir, width=40).grid(row=6, column=1, sticky="w", pady=4)
        ttk.Label(box6, text=self._T("命令行：python -m amika_ng selfmodel status / train / chat \"你好\" / evolve / evolve-code \"目标\""),
                  foreground="#555", wraplength=860).grid(row=7, column=0, columnspan=2, sticky="w", pady=(2, 0))

        box7 = ttk.LabelFrame(self.tab_modules, text=self._T(" 独立学术 + 独立科研（文献检索 · 论文精读 · 实验设计 · 统计分析 · 报告写作 · 同行评议） "), padding=12)
        box7.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0), padx=4)
        box7.columnconfigure(1, weight=1)
        ttk.Checkbutton(box7, text=self._T("启用独立科研模块（台账式项目管理，可从失败样本中做自科研并反哺自研模型）"),
                        variable=self.var_rs_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Checkbutton(box7, text=self._T("允许联网检索文献（arXiv / Semantic Scholar）"), variable=self.var_rs_online).grid(row=1, column=0, columnspan=2, sticky="w", pady=4)
        ttk.Label(box7, text=self._T("每轮最多入库文献 / 显著性水平 α / 检验功效 1-β")).grid(row=2, column=0, sticky="w", pady=4, padx=(0, 12))
        row_rs = ttk.Frame(box7); row_rs.grid(row=2, column=1, sticky="w", pady=4)
        ttk.Entry(row_rs, textvariable=self.var_rs_sources, width=6).pack(side="left")
        ttk.Label(row_rs, text="  /  ").pack(side="left")
        ttk.Entry(row_rs, textvariable=self.var_rs_alpha, width=6).pack(side="left")
        ttk.Label(row_rs, text="  /  ").pack(side="left")
        ttk.Entry(row_rs, textvariable=self.var_rs_power, width=6).pack(side="left")
        ttk.Label(box7, text=self._T("科研台账目录")).grid(row=3, column=0, sticky="w", pady=4, padx=(0, 12))
        ttk.Entry(box7, textvariable=self.var_rs_dir, width=40).grid(row=3, column=1, sticky="w", pady=4)
        ttk.Label(box7, text=self._T("命令行：python -m amika_ng research status / new / run \"研究问题\" / lit 关键词 / paper 论文.pdf / design / stats / write / review；对话：/研究 /paper"),
                  foreground="#555", wraplength=860).grid(row=4, column=0, columnspan=2, sticky="w", pady=(2, 0))

        ttk.Label(self.tab_modules, text="提示：保存后需重启 AmikaNG 生效。主程序（桌宠模式）：python -m amika_ng run；单独启动龙女：python -m amika_ng live2d --renderer gl；麦克风增强自测：python -m amika_ng mic；自研 TTS：python -m amika_ng tts --list",
                  foreground="#555", wraplength=880).grid(row=8, column=0, columnspan=2, sticky="w", pady=(14, 0))

    def _build_creative(self) -> None:
        tk, ttk = self._tk, self._ttk
        f = self.form
        self.tab_creative.columnconfigure(0, weight=1)
        self.tab_creative.columnconfigure(1, weight=1)
        ttk.Label(self.tab_creative, text=self._T("创作能力设置（图像 · 语音 · 设计 · 故事 · CAD）"),
                  font=("Segoe UI", 13, "bold")).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        self.var_ig_enabled = tk.BooleanVar(value=bool(f.get("image_gen_enabled", True)))
        self.var_ig_provider = tk.StringVar(value=f.get("image_gen_provider", "auto"))
        self.var_ig_base = tk.StringVar(value=f.get("image_gen_base_url", ""))
        self.var_ig_key = tk.StringVar(value=f.get("image_gen_api_key", ""))
        self.var_ig_model = tk.StringVar(value=f.get("image_gen_model", ""))
        self.var_ig_size = tk.StringVar(value=f.get("image_gen_size", "1024x1024"))
        self.var_ig_out = tk.StringVar(value=f.get("image_gen_output_dir", "data/image_gen"))
        self.var_ig_comfy_url = tk.StringVar(value=f.get("image_gen_comfyui_url", "http://127.0.0.1:8188"))
        self.var_ig_comfy_wf = tk.StringVar(value=f.get("image_gen_comfyui_workflow", ""))
        self.var_vs_enabled = tk.BooleanVar(value=bool(f.get("voice_studio_enabled", True)))
        self.var_vs_base = tk.StringVar(value=f.get("voice_studio_base_url", "http://127.0.0.1:3900"))
        self.var_vs_key = tk.StringVar(value=f.get("voice_studio_api_key", ""))
        self.var_vs_voice = tk.StringVar(value=f.get("voice_studio_default_voice", "alloy"))
        self.var_vs_model = tk.StringVar(value=f.get("voice_studio_default_model", "tts-1"))
        self.var_ds_enabled = tk.BooleanVar(value=bool(f.get("design_studio_enabled", True)))
        self.var_ds_kind = tk.StringVar(value=f.get("design_studio_default_kind", "web"))
        self.var_ds_out = tk.StringVar(value=f.get("design_studio_output_dir", "data/design_studio"))
        self.var_st_enabled = tk.BooleanVar(value=bool(f.get("story_enabled", True)))
        self.var_st_ws = tk.StringVar(value=f.get("story_workspace", "data/story_projects"))
        self.var_st_target = tk.StringVar(value=str(f.get("story_target_chars", 2200)))
        self.var_cad_enabled = tk.BooleanVar(value=bool(f.get("cad_enabled", True)))
        self.var_cad_base = tk.StringVar(value=f.get("cad_base_url", "http://127.0.0.1:3717"))
        self.var_cad_repo = tk.StringVar(value=f.get("cad_repo_path", ""))
        self.var_cad_out = tk.StringVar(value=f.get("cad_output_dir", "data/cad_viewer"))

        box_ig = ttk.LabelFrame(self.tab_creative, text=self._T("图像生成（dsh-image-gen）"), padding=10)
        box_ig.grid(row=1, column=0, sticky="nsew", padx=(4, 6), pady=4)
        box_ig.columnconfigure(1, weight=1)
        ttk.Checkbutton(box_ig, text=self._T("启用图像生成"), variable=self.var_ig_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(box_ig, text=self._T("提供商")).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Combobox(box_ig, textvariable=self.var_ig_provider, values=["auto", "openai", "gemini", "comfyui", "mock"],
                     state="readonly", width=26).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(box_ig, text=self._T("接口地址（base_url）")).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_ig, textvariable=self.var_ig_base, width=30).grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Label(box_ig, text=self._T("API Key")).grid(row=3, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_ig, textvariable=self.var_ig_key, width=30).grid(row=3, column=1, sticky="ew", pady=3)
        ttk.Label(box_ig, text=self._T("模型")).grid(row=4, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_ig, textvariable=self.var_ig_model, width=30).grid(row=4, column=1, sticky="ew", pady=3)
        ttk.Label(box_ig, text=self._T("尺寸 / 输出目录")).grid(row=5, column=0, sticky="w", padx=(0, 8), pady=3)
        row_ig = ttk.Frame(box_ig); row_ig.grid(row=5, column=1, sticky="ew", pady=3)
        ttk.Entry(row_ig, textvariable=self.var_ig_size, width=10).pack(side="left")
        ttk.Entry(row_ig, textvariable=self.var_ig_out, width=17).pack(side="left", padx=(6, 0), fill="x", expand=True)
        ttk.Label(box_ig, text=self._T("ComfyUI 地址")).grid(row=6, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_ig, textvariable=self.var_ig_comfy_url, width=30).grid(row=6, column=1, sticky="ew", pady=3)
        ttk.Label(box_ig, text=self._T("ComfyUI 工作流 JSON")).grid(row=7, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_ig, textvariable=self.var_ig_comfy_wf, width=30).grid(row=7, column=1, sticky="ew", pady=3)

        box_vs = ttk.LabelFrame(self.tab_creative, text=self._T("语音工作室（VoiceStudio）"), padding=10)
        box_vs.grid(row=1, column=1, sticky="nsew", padx=(6, 4), pady=4)
        box_vs.columnconfigure(1, weight=1)
        ttk.Checkbutton(box_vs, text=self._T("启用语音工作室"), variable=self.var_vs_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(box_vs, text=self._T("VoiceStudio 地址")).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_vs, textvariable=self.var_vs_base, width=34).grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Label(box_vs, text=self._T("VoiceStudio API Key")).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_vs, textvariable=self.var_vs_key, width=34).grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Label(box_vs, text=self._T("默认声音")).grid(row=3, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_vs, textvariable=self.var_vs_voice, width=34).grid(row=3, column=1, sticky="ew", pady=3)
        ttk.Label(box_vs, text=self._T("默认模型")).grid(row=4, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_vs, textvariable=self.var_vs_model, width=34).grid(row=4, column=1, sticky="ew", pady=3)

        box_cad = ttk.LabelFrame(self.tab_creative, text=self._T("CAD 图纸（NewbimAI-CADViewer）"), padding=10)
        box_cad.grid(row=2, column=0, sticky="nsew", padx=(4, 6), pady=4)
        box_cad.columnconfigure(1, weight=1)
        ttk.Checkbutton(box_cad, text=self._T("启用 CAD 图纸模块"), variable=self.var_cad_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(box_cad, text=self._T("CADViewer 服务地址")).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_cad, textvariable=self.var_cad_base, width=30).grid(row=1, column=1, sticky="ew", pady=3)
        ttk.Label(box_cad, text=self._T("上游仓库路径（可选）")).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_cad, textvariable=self.var_cad_repo, width=30).grid(row=2, column=1, sticky="ew", pady=3)
        ttk.Label(box_cad, text=self._T("CAD 输出目录")).grid(row=3, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_cad, textvariable=self.var_cad_out, width=30).grid(row=3, column=1, sticky="ew", pady=3)

        box_ds = ttk.LabelFrame(self.tab_creative, text=self._T("设计工作台（ui-design）"), padding=10)
        box_ds.grid(row=2, column=1, sticky="nsew", padx=(6, 4), pady=4)
        box_ds.columnconfigure(1, weight=1)
        ttk.Checkbutton(box_ds, text=self._T("启用设计工作台"), variable=self.var_ds_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=3)
        ttk.Label(box_ds, text=self._T("默认界面类型")).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Combobox(box_ds, textvariable=self.var_ds_kind, state="readonly", width=26,
                     values=["web", "app", "tablet", "miniprogram", "desktop", "embedded", "poster", "slides",
                             "email", "resume", "document", "bigscreen", "diagram", "dshplugin", "framed", "homeassistant"]
                     ).grid(row=1, column=1, sticky="w", pady=3)
        ttk.Label(box_ds, text=self._T("设计工程目录")).grid(row=2, column=0, sticky="w", padx=(0, 8), pady=3)
        ttk.Entry(box_ds, textvariable=self.var_ds_out, width=30).grid(row=2, column=1, sticky="ew", pady=3)

        box_st = ttk.LabelFrame(self.tab_creative, text=self._T("故事创作（inkos）"), padding=10)
        box_st.grid(row=3, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        box_st.columnconfigure(1, weight=1)
        ttk.Checkbutton(box_st, text=self._T("启用故事创作"), variable=self.var_st_enabled).grid(row=0, column=0, columnspan=3, sticky="w", pady=3)
        row_st = ttk.Frame(box_st); row_st.grid(row=1, column=0, columnspan=3, sticky="ew", pady=3)
        ttk.Label(row_st, text=self._T("项目目录")).pack(side="left")
        ttk.Entry(row_st, textvariable=self.var_st_ws, width=32).pack(side="left", padx=(6, 18))
        ttk.Label(row_st, text=self._T("每章目标字数")).pack(side="left")
        ttk.Entry(row_st, textvariable=self.var_st_target, width=8).pack(side="left", padx=(6, 0))

        row_btns = ttk.Frame(self.tab_creative)
        row_btns.grid(row=4, column=0, columnspan=2, sticky="w", padx=4, pady=(8, 2))
        self.btn_creative = ttk.Button(row_btns, text=self._T("刷新创作能力状态"), command=self._refresh_creative)
        self.btn_creative.pack(side="left")
        self.lbl_creative = ttk.Label(self.tab_creative, text="", foreground="#555", wraplength=900)
        self.lbl_creative.grid(row=5, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        ttk.Label(self.tab_creative, text=self._T("提示：保存后需重启 AmikaNG 生效。命令行：image generate \"提示词\" / voice speech \"文本\" / design scaffold 名称 / story create 书名 / cad summary 图纸.dxf"),
                  foreground="#555", wraplength=900).grid(row=6, column=0, columnspan=2, sticky="w", padx=4, pady=(2, 0))

    def _refresh_creative(self) -> None:
        def work() -> None:
            try:
                from . import cad_viewer, design_studio, image_gen, inkos_story, voice_studio
                ig = image_gen.status(self.cfg)
                dst = design_studio.status(self.cfg)
                sto = inkos_story.status(self.cfg)
                cad = cad_viewer.status(self.cfg)
                try:
                    vst = voice_studio.status(self.cfg)
                    vs_txt = self._T("可用") if (vst.get("backend") or {}).get("reachable") else self._T("本地回退")
                except Exception:
                    vs_txt = self._T("本地回退")
                img_txt = self._T("已配置") if (ig.get("api_key_configured") or ig.get("providers_ready", {}).get("comfyui")) else self._T("离线占位")
                cad_txt = self._T("完整") if (cad.get("capabilities") or {}).get("dwg") else self._T("DXF 原生")
                txt = self._T("创作能力：图像 {img} · 语音 {vs} · 设计 {ds} · 故事 {st}（{np} 个故事项目）· CAD {cad}",
                              img=img_txt, vs=vs_txt, ds=self._T("就绪"), st=self._T("就绪"),
                              np=sto.get("project_count", 0), cad=cad_txt)
                self._post(lambda: self.lbl_creative.configure(text=txt, foreground="#1a6b2d"))
            except Exception as exc:
                msg = self._T("读取创作能力状态失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_creative.configure(text=msg, foreground="#b91c1c"))
        threading.Thread(target=work, daemon=True, name="amika-settings-creative").start()

    def _refresh_coding_skills(self) -> None:
        def work() -> None:
            try:
                from . import coding_skills as cs
                st = cs.status(self.cfg)
                cats = "、".join(f"{cs.CATEGORY_LABELS.get(k, k)} {v}" for k, v in (st.get("categories") or {}).items())
                txt = self._T("编程技能库：{n} 个技能（{cats}）；启用={on}，自动注入={auto}，预算 {mc} 字 / 最多 {ms} 个；示例：{names}",
                              n=st.get("count"), cats=cats, on=st.get("enabled"), auto=st.get("auto_inject"),
                              mc=st.get("max_inject_chars"), ms=st.get("max_skills"),
                              names="、".join("/" + n for n in (st.get("skills") or [])[:8]))
                self._post(lambda: self.lbl_cs.configure(text=txt, foreground="#1a6b2d"))
            except Exception as exc:
                msg = self._T("读取编程技能库失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_cs.configure(text=msg, foreground="#b91c1c"))
        threading.Thread(target=work, daemon=True, name="amika-settings-coding-skills").start()

    def _refresh_longdoc(self) -> None:
        def work() -> None:
            try:
                from . import longdoc as ld
                store = ld.store_from_config(self.cfg)
                st = store.status()
                cfg = ld.longdoc_cfg(self.cfg)
                txt = self._T("长文库：{n} 篇文档 · {c} 个块 · {w} 字；块大小 {cs} / 重叠 {ov}；top_k {k}；检索 {rm}（向量权重 {vw}）；上下文上限 {mc} 字；切换阈值 {sw} token；长上下文模型：{m}",
                              n=st["doc_count"], c=st["chunk_count"], w=st["chars"],
                              cs=cfg.get("chunk_size"), ov=cfg.get("chunk_overlap"), k=cfg.get("top_k"),
                              rm=cfg.get("retrieval_mode"), vw=cfg.get("vector_weight"),
                              mc=cfg.get("max_context_chars"), sw=cfg.get("context_switch_tokens"),
                              m=cfg.get("long_context_model") or self._T("未配置"))
                if st.get("docs"):
                    txt += "\n" + "；".join(f"{d.get('doc_id')} 《{d.get('title')}》{d.get('chunk_count')}块" for d in st["docs"][:6])
                self._post(lambda: self.lbl_ld.configure(text=txt, foreground="#1a6b2d"))
            except Exception as exc:
                msg = self._T("读取长文库失败：{detail}", detail=f"{type(exc).__name__}: {exc}")
                self._post(lambda: self.lbl_ld.configure(text=msg, foreground="#b91c1c"))
        threading.Thread(target=work, daemon=True, name="amika-settings-longdoc").start()

    # ------------------------------------------------------------------ 事件泵 / 保存
    def _post(self, fn: Callable[[], None]) -> None:
        self._events.put(fn)

    def _drain(self) -> None:
        try:
            while True:
                fn = self._events.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        except Exception:
            pass
        try:
            self.win.after(80, self._drain)
        except Exception:
            pass

    def _current_form(self) -> dict:
        lang_raw = self.var_lang.get()
        vad_raw = self.var_vad.get()
        winml_raw = self.var_winml.get()
        lang_labels = self._lang_display_labels()
        vad_labels = self._vad_display_labels()
        winml_labels = self._winml_display_labels()
        imode_labels = self._interp_mode_display_labels()
        lang = LANGS[next((i for i, l in enumerate(lang_labels) if l == lang_raw), 0)]
        vad = VAD_ENGINES[next((i for i, l in enumerate(vad_labels) if l == vad_raw), 0)]
        wp = WINML_PREFS[next((i for i, l in enumerate(winml_labels) if l == winml_raw), 0)]
        imode_raw = self.var_interp_mode.get()
        imode = INTERP_MODES[next((i for i, l in enumerate(imode_labels) if l == imode_raw), 0)]
        src_raw = self.var_interp_src.get()
        tgt_raw = self.var_interp_tgt.get()
        src = self._lang_values[next((i for i, l in enumerate(self._lang_labels) if l == src_raw), 0)]
        tgt = self._lang_values[next((i for i, l in enumerate(self._lang_labels) if l == tgt_raw), self._lang_values.index("zh-CN") if "zh-CN" in self._lang_values else 0)]
        default_think = self._T("默认")
        think_raw = self.var_copilot_thinking.get() if hasattr(self, "var_copilot_thinking") else default_think
        ab_raw = self.var_audio_backend.get()
        ab_labels = [self._T(AUDIO_BACKEND_LABELS[b]) for b in AUDIO_BACKENDS]
        ab = AUDIO_BACKENDS[next((i for i, l in enumerate(ab_labels) if l == ab_raw), 0)]
        te_raw = self.var_tts_engine.get()
        te_labels = [self._T(TTS_ENGINE_LABELS[e]) for e in TTS_ENGINES]
        te = TTS_ENGINES[next((i for i, l in enumerate(te_labels) if l == te_raw), 0)]
        ls_raw = self.var_live2d_style.get()
        ls_labels = [self._T(LIVE2D_STYLE_LABELS[x]) for x in LIVE2D_STYLES]
        ls = LIVE2D_STYLES[next((i for i, l in enumerate(ls_labels) if l == ls_raw), 0)]
        lr_raw = self.var_live2d_renderer.get()
        lr_labels = [self._T(LIVE2D_RENDERER_LABELS[x]) for x in LIVE2D_RENDERERS]
        lr = LIVE2D_RENDERERS[next((i for i, l in enumerate(lr_labels) if l == lr_raw), 0)]
        return {
            "mode": self.var_mode.get(),
            "base_url": self.var_base.get(),
            "api_key": self.var_key.get(),
            "api_key_env": self.form.get("api_key_env", ""),
            "api_model": self.var_model.get(),
            "timeout_s": self.var_timeout.get(),
            "copilot_url": self.var_copilot_url.get(),
            "copilot_account": self.var_copilot_account.get().strip(),
            "copilot_model": self._selected_copilot_model(),
            "copilot_thinking": "" if think_raw in ("", "默认", default_think) else think_raw,
            "language": lang,
            "vad_engine": vad,
            "winml_provider": wp,
            "interpret_mode": imode,
            "interpret_source": src,
            "interpret_target": tgt,
            "interpret_hotwords": self.var_interp_hotwords.get(),
            "audio_backend": ab,
            "audio_enhance": bool(self.var_audio_enhance.get()),
            "audio_gain": self.var_audio_gain.get(),
            "tts_engine": te,
            "tts_enabled": bool(self.var_tts_enabled.get()),
            "tts_rate": self.var_tts_rate.get(),
            "vision_camera": self.var_vision_camera.get(),
            "vision_flip": bool(self.var_vision_flip.get()),
            "live2d_style": ls,
            "live2d_renderer": lr,
            "live2d_roam": bool(self.var_live2d_roam.get()),
            "pet_auto_speak": bool(self.var_pet_auto_speak.get()),
            "agent_shell": bool(self.var_agent_shell.get()),
            "longdoc_chunk_size": self.var_ld_chunk.get().strip(),
            "longdoc_chunk_overlap": self.var_ld_overlap.get().strip(),
            "longdoc_top_k": self.var_ld_topk.get().strip(),
            "longdoc_max_context": self.var_ld_ctx.get().strip(),
            "longdoc_switch_tokens": self.var_ld_switch.get().strip(),
            "longdoc_model": self.var_ld_model.get().strip(),
            "longdoc_retrieval_mode": self.var_ld_mode.get().strip(),
            "longdoc_vector_weight": self.var_ld_vw.get().strip(),
            "coding_skills_enabled": bool(self.var_cs_enabled.get()),
            "coding_skills_auto_inject": bool(self.var_cs_auto.get()),
            "coding_skills_max_chars": self.var_cs_chars.get().strip(),
            "coding_skills_max_skills": self.var_cs_skills.get().strip(),
            "coding_skills_extra_dirs": self.var_cs_dirs.get().strip(),
            "image_gen_enabled": bool(self.var_ig_enabled.get()),
            "image_gen_provider": self.var_ig_provider.get().strip(),
            "image_gen_base_url": self.var_ig_base.get().strip(),
            "image_gen_api_key": self.var_ig_key.get().strip(),
            "image_gen_model": self.var_ig_model.get().strip(),
            "image_gen_size": self.var_ig_size.get().strip(),
            "image_gen_output_dir": self.var_ig_out.get().strip(),
            "image_gen_comfyui_url": self.var_ig_comfy_url.get().strip(),
            "image_gen_comfyui_workflow": self.var_ig_comfy_wf.get().strip(),
            "voice_studio_enabled": bool(self.var_vs_enabled.get()),
            "voice_studio_base_url": self.var_vs_base.get().strip(),
            "voice_studio_api_key": self.var_vs_key.get().strip(),
            "voice_studio_default_voice": self.var_vs_voice.get().strip(),
            "voice_studio_default_model": self.var_vs_model.get().strip(),
            "design_studio_enabled": bool(self.var_ds_enabled.get()),
            "design_studio_default_kind": self.var_ds_kind.get().strip(),
            "design_studio_output_dir": self.var_ds_out.get().strip(),
            "story_enabled": bool(self.var_st_enabled.get()),
            "story_workspace": self.var_st_ws.get().strip(),
            "story_target_chars": self.var_st_target.get().strip(),
            "cad_enabled": bool(self.var_cad_enabled.get()),
            "cad_base_url": self.var_cad_base.get().strip(),
            "cad_repo_path": self.var_cad_repo.get().strip(),
            "cad_output_dir": self.var_cad_out.get().strip(),
            "selfmodel_enabled": bool(self.var_sm_enabled.get()),
            "selfmodel_mode": self.var_sm_mode.get().strip(),
            "selfmodel_collect": bool(self.var_sm_collect.get()),
            "selfmodel_auto_evolve": bool(self.var_sm_auto.get()),
            "selfmodel_auto_evolve_every": self.var_sm_every.get().strip(),
            "selfmodel_auto_evolve_steps": self.var_sm_steps.get().strip(),
            "selfmodel_upgrade_logprob": self.var_sm_lp.get().strip(),
            "selfmodel_store_dir": self.var_sm_dir.get().strip(),
            "research_enabled": bool(self.var_rs_enabled.get()),
            "research_online_search": bool(self.var_rs_online.get()),
            "research_max_sources": self.var_rs_sources.get().strip(),
            "research_alpha": self.var_rs_alpha.get().strip(),
            "research_power": self.var_rs_power.get().strip(),
            "research_store_dir": self.var_rs_dir.get().strip(),
        }

    def save(self) -> None:
        try:
            form = self._current_form()
            apply_form(self.cfg, form)
            target = save_config_file(self.cfg, self.config_path)
            self.form = form_from_config(self.cfg)
            if form["mode"] == "local":
                mode_txt = self._T("内置本地模型（离线）")
            elif form["mode"] == "copilot":
                mode_txt = self._T("Microsoft Copilot（自研接入，微软帐号，后台无窗口）")
            else:
                mode_txt = self._T("外部接口 {url} / {model}", url=form['base_url'], model=form['api_model'])
            self.lbl_status.configure(text=self._T("已保存到 {path}（{mode}；重启 AmikaNG 后生效）",
                                                   path=target, mode=mode_txt))
        except Exception as exc:
            self.lbl_status.configure(text=self._T("保存失败：{detail}", detail=f"{type(exc).__name__}: {exc}"))

    def close(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass

    def run(self) -> int:
        self.win.mainloop()
        return 0


def run_settings_ui(root_dir: Optional[str | os.PathLike] = None, config_path: Optional[str | os.PathLike] = None) -> int:
    """打开设置窗口（阻塞直到窗口关闭）；无图形环境时抛出带说明的 RuntimeError。"""
    try:
        import tkinter  # noqa: F401
    except Exception as exc:
        raise RuntimeError(t_text("设置界面需要 tkinter（Windows 官方 Python 自带；Linux 请安装 python3-tk）")) from exc
    win = SettingsWindow(root_dir, config_path)
    return win.run()


def can_open_gui() -> bool:
    """粗略判断当前环境是否有可用图形界面。"""
    try:
        import tkinter  # noqa: F401
    except Exception:
        return False
    if os.name == "nt" or sys.platform == "darwin":
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))