"""蒸馏教师后端选择（0.22.0）：把 Microsoft Copilot（全部模型选项）与 DeepSeek 网页版
接成可被 ``selfmodel distill --topics`` 使用的教师模型，并记录来源元数据。

用法（Python）：
    from amika_ng.selfmodel.teacher import build_teacher
    router, meta = build_teacher(config, "copilot", model="claude-opus-5.5")
    # 或 build_teacher(config, "deepseek-web", model="deepseek-reasoner")
"""
from __future__ import annotations

from typing import Optional

COPILOT_ALIASES = {"copilot", "microsoft-copilot", "microsoft_copilot", "ms-copilot", "copilot-direct",
                   "copilot_direct", "copilot-edge", "microsoft copilot"}
DEEPSEEK_WEB_ALIASES = {"deepseek-web", "deepseek_web", "deepseekweb", "dsweb", "deepseek-web-login",
                        "deepseek网页版", "deepseek 网页版", "deepseek网页"}


class TeacherError(ValueError):
    """教师后端不可用或配置错误。"""


def canonical_provider(value: Optional[str]) -> str:
    raw = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not raw:
        return ""
    if raw in {a.replace("_", "-").replace(" ", "-") for a in COPILOT_ALIASES}:
        return "copilot"
    if raw in {a.replace("_", "-").replace(" ", "-") for a in DEEPSEEK_WEB_ALIASES} or "deepseek" in raw and "web" in raw:
        return "deepseek-web"
    return raw


class PinnedTeacherRouter:
    """只调用指定教师后端的轻量 router，接口与 ProviderRouter 兼容。"""

    def __init__(self, backend, meta: dict):
        self.backend = backend
        self.meta = dict(meta)
        self.backends = [backend]
        self._last_error: Optional[str] = None

    def chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
             temperature: Optional[float] = None, tools: Optional[list] = None, **kw):
        use_model = model or self.meta.get("model")
        kwargs = {}
        if use_model:
            kwargs["model"] = use_model
        if self.meta.get("thinking_level"):
            kwargs["thinking_level"] = self.meta["thinking_level"]
        try:
            return self.backend.chat(messages, max_tokens=max_tokens, temperature=temperature,
                                     tools=tools, **kwargs, **kw)
        except TypeError:
            # 某些第三方 OpenAI 兼容后端不接受 model/thinking_level 关键字
            kwargs.pop("thinking_level", None)
            try:
                return self.backend.chat(messages, max_tokens=max_tokens, temperature=temperature,
                                         tools=tools, **kwargs, **kw)
            except TypeError:
                return self.backend.chat(messages, max_tokens=max_tokens, temperature=temperature,
                                         tools=tools, **kw)

    def close(self) -> None:
        close = getattr(self.backend, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def status(self) -> dict:
        fn = getattr(self.backend, "status", None)
        base = fn() if callable(fn) else {}
        try:
            base = dict(base)
        except Exception:
            base = {"raw": str(base)}
        base["teacher"] = dict(self.meta)
        return base

    def list_models(self) -> list:
        fn = getattr(self.backend, "list_models", None)
        return fn() if callable(fn) else []


def _provider_cfg(config: Optional[dict], canonical: str) -> dict:
    for p in (config or {}).get("providers") or []:
        if not isinstance(p, dict):
            continue
        if canonical_provider(str(p.get("type") or p.get("name") or "")) == canonical:
            return dict(p)
    return {}


def build_copilot_teacher(config: Optional[dict], model: Optional[str] = None,
                          thinking_level: Optional[str] = None, *, root=None, ws_factory=None):
    from ..backends import copilot_direct as cd
    cfg = _provider_cfg(config or {}, "copilot")
    requested = str(model or cfg.get("model") or "auto").strip()
    norm = cd.normalize_model_id(requested)
    if norm == cd.AUTO_MODEL:
        low = requested.lower().replace("_", "-").replace(" ", "-")
        auto_ok = low in ("", "auto", "automatic", "copilot", "m365-copilot", "magic", "自动", "默认")
        if not auto_ok:
            names = " / ".join(m["id"] for m in cd.COPILOT_MODELS)
            raise TeacherError(f"未知的 Copilot 模型：{requested!r}；可选：{names}")
    if norm == cd.AUTO_MODEL:
        requested = "auto"
    else:
        requested = norm
    cfg["model"] = requested
    cfg["enabled"] = True
    level = str(thinking_level or cfg.get("thinking_level") or "").strip()
    info = cd.model_info(requested)
    if level and info.get("thinking_levels"):
        if level.lower() not in info["thinking_levels"]:
            raise TeacherError(f"模型 {info['label']} 的思考强度只支持：{'/'.join(info['thinking_levels'])}")
        cfg["thinking_level"] = level.lower()
    elif level and not info.get("thinking_levels"):
        raise TeacherError(f"模型 {info['label']} 不支持思考强度设置（仅 Claude Fable 5 支持 low/medium/high/xhigh/max）")
    if root is None and isinstance((config or {}).get("copilot"), dict):
        root = (config or {})["copilot"].get("root")
    if root is not None:
        cfg["root"] = str(root)
    backend = cd.CopilotDirectBackend("copilot", cfg, root=root, ws_factory=ws_factory)
    routing = cd.resolve_model_routing(requested, thinking_level=cfg.get("thinking_level"))
    meta = {
        "provider": "copilot", "provider_label": "Microsoft Copilot（自研直连）",
        "model": requested, "model_label": info["label"], "vendor": info["vendor"],
        "tone": routing["tone"], "scenario": routing["scenario"], "license_type": routing["license_type"],
        "thinking_level": routing.get("thinking_level") or "", "credits": bool(info.get("credits")),
        "requires": "已登录的 Microsoft Copilot 帐号；具体可用模型取决于帐号拥有的 Copilot 权益",
    }
    return PinnedTeacherRouter(backend, meta)


def build_deepseek_web_teacher(config: Optional[dict], model: Optional[str] = None,
                               thinking_level: Optional[str] = None, *, base_dir=None, transport=None):
    from ..backends import deepseek_web as dw
    cfg = _provider_cfg(config or {}, "deepseek-web")
    mid = dw.normalize_web_model(model or cfg.get("model") or "deepseek-web-chat")
    cfg["model"] = mid
    cfg["enabled"] = True
    if str(thinking_level or "").strip():
        cfg["thinking_enabled"] = str(thinking_level).strip().lower() in ("1", "true", "yes", "on", "reason", "deep", "深度思考")
    if cfg.get("token_file") and base_dir is None:
        try:
            root = (config or {}).get("_config_path")
            if root:
                base_dir = str(__import__("pathlib").Path(str(root)).resolve().parent)
        except Exception:
            pass
    backend = dw.DeepSeekWebBackend("deepseek-web", cfg, full_config=config or {}, base_dir=base_dir, transport=transport)
    info = dw.web_model_info(mid)
    meta = {
        "provider": "deepseek-web", "provider_label": "DeepSeek 网页版（非官方客户端）",
        "model": mid, "model_label": info["label"], "vendor": "DeepSeek",
        "thinking_enabled": bool(info["thinking"]) if "thinking_enabled" not in cfg else bool(cfg["thinking_enabled"]),
        "official_api": False,
        "requires": "chat.deepseek.com 网页登录态 userToken（LocalStorage）",
    }
    return PinnedTeacherRouter(backend, meta)


def build_teacher(config: Optional[dict], provider: Optional[str] = None, model: Optional[str] = None,
                  thinking_level: Optional[str] = None, *, router=None, root=None, ws_factory=None,
                  transport=None):
    """构建指定教师的 pinned router，返回 ``(router, meta)``。

    provider 为空时如传入 router 则原样使用；否则从 config 的第一个可用 provider 构建。
    """
    canonical = canonical_provider(provider)
    if canonical == "copilot":
        r = build_copilot_teacher(config, model=model, thinking_level=thinking_level, root=root, ws_factory=ws_factory)
        return r, dict(r.meta)
    if canonical == "deepseek-web":
        r = build_deepseek_web_teacher(config, model=model, thinking_level=thinking_level, transport=transport)
        return r, dict(r.meta)
    if not canonical:
        if router is not None:
            return router, {"provider": "router", "provider_label": "已配置推理路由", "model": model or ""}
        from .. import api as api_mod
        # 用配置第一个可用 provider（跳过自研自身，避免教师=学生）
        r = api_mod.build_router(config or {}) if hasattr(api_mod, "build_router") else None
        if r is None:
            from ..router import ProviderRouter
            r = ProviderRouter.from_config(config or {})
        return r, {"provider": "router", "provider_label": "已配置推理路由", "model": model or ""}
    # 其他 OpenAI 兼容 / 本地 provider：从完整路由里选名字匹配的后端
    from ..router import ProviderRouter
    full = ProviderRouter.from_config(config or {})
    target = None
    for b in full.backends:
        if canonical in (str(getattr(b, "name", "")).lower(), str(getattr(b, "provider_type", "")).lower()):
            target = b
            break
    if target is None:
        full.close()
        raise TeacherError(f"配置里没有名为 {provider!r} 的推理后端；可选：copilot / deepseek-web / "
                           f"{', '.join(str(getattr(b, 'name', '?')) for b in (config or {}).get('providers') or [])}")
    meta = {"provider": str(getattr(target, "name", canonical)),
            "provider_label": f"{getattr(target, 'name', canonical)} ({getattr(target, 'provider_type', '')})",
            "model": model or str(getattr(target, "model_id", "")), "vendor": ""}
    return PinnedTeacherRouter(target, meta), meta


def teacher_catalog() -> list[dict]:
    """列出全部可作教师的模型选项（Copilot 六项 + DeepSeek 网页版两项）。"""
    from ..backends import copilot_direct as cd
    from ..backends import deepseek_web as dw
    rows = []
    for m in cd.copilot_model_list():
        rows.append({"provider": "copilot", "provider_label": "Microsoft Copilot",
                     "model": m["id"], "label": m["label"], "display": m["display"], "vendor": m["vendor"],
                     "group": m["group"], "tone": m["tone"], "thinking_levels": m["thinking_levels"],
                     "default_thinking": m["default_thinking"], "credits": m["credits"], "desc": m["desc"]})
    for m in dw.deepseek_web_model_list():
        rows.append({"provider": "deepseek-web", "provider_label": "DeepSeek 网页版",
                     "model": m["id"], "label": m["label"], "display": m["label"], "vendor": "DeepSeek",
                     "group": "DeepSeek 网页版", "tone": "thinking" if m["thinking"] else "chat",
                     "thinking_levels": [], "default_thinking": "", "credits": False,
                     "desc": "非官方网页接口，使用 chat.deepseek.com userToken"})
    return rows