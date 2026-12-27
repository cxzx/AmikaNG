"""推理路由（AmikaNG 0.38.0 自研后端架构）。

已移除 llama.cpp / GGML / GGUF 推理路径。默认与旧 ``local*`` provider 类型
统一路由到 Amika 自研超模型（``amika_super``，NumPy 主核）。
"""

from __future__ import annotations

import inspect
import logging
import threading
import time
from typing import Iterator, Optional

from .backends.base import ChatResult
from .backends.amika_pool import LocalAmikaPool
from .backends.openai_compat import OpenAICompatBackend
from .hardware import HardwareProfile, detect_hardware

log = logging.getLogger("amika_ng.router")

# auto 模式的单次尝试最低预算：剩余预算比这还少就不必再开一个新通道，
# 否则会出现"打开了却必然超时"的空转，用户体感是卡死。
MIN_ATTEMPT_S = 5.0


class RouterError(Exception):
    """所有可用后端都调用失败。"""


class ProviderRouter:
    def __init__(self, backends: list, *, hardware: Optional[HardwareProfile] = None,
                 auto_deadline_s: float = 0.0, auto_reserve_s: float = 0.0,
                 tail_backends: Optional[list] = None):
        if not backends:
            raise ValueError("至少需要一个推理后端")
        self.backends = list(backends)
        self.hardware = hardware
        # auto 模式总预算（秒）。0 表示不限（保持旧行为）。
        # 意义：云端 12 条通道挨个 120s 超时最坏能拖 20 分钟，DSH 侧体感就是死卡。
        self.auto_deadline_s = float(auto_deadline_s or 0.0)
        # 给兜底通道预留的预算（秒）：云端拖到最后也不许把本地托底的份额吃光，
        # 否则"云端挂了"和"本地也不可用"会变成同一件事。
        self.auto_reserve_s = float(auto_reserve_s or 0.0)
        self.tail_names = {str(n) for n in (tail_backends or []) if str(n)}
        self._lock = threading.RLock()
        self._last_errors: dict[str, str] = {}
        self._last_success: Optional[str] = None
        self._last_success_at: Optional[float] = None

    # ------------------------------------------------------------------ 构建
    @classmethod
    def from_config(cls, config: dict, *, hardware: Optional[HardwareProfile] = None,
                    loader=None) -> "ProviderRouter":
        hw = hardware or detect_hardware()
        local_cfg = dict(config.get("local") or {})
        local_cfg["_config_path"] = config.get("_config_path")
        backends: list = []
        for item in config.get("providers") or []:
            if not isinstance(item, dict):
                continue
            if item.get("enabled") is False:
                continue
            ptype = str(item.get("type") or "").strip().lower()
            name = str(item.get("name") or "").strip()
            if not ptype:
                ptype = "amika_super" if name in ("", "local") else "openai"
            if ptype in ("local_llama", "local", "llama", "llama_cpp"):
                if local_cfg.get("enabled") is False:
                    continue
                backends.append(LocalAmikaPool(name or "local", dict(config.get("supermode") or {}), hardware=hw, full_config=config))
            elif ptype in ("openai", "openai_compat", "remote"):
                merged = dict(item)
                merged.setdefault("timeout_s", 120)
                backends.append(OpenAICompatBackend(name or "openai", merged))
            elif ptype in ("copilot", "edge_copilot", "ms_copilot", "microsoft_copilot"):
                from .backends.copilot_direct import CopilotDirectBackend
                merged = dict(item)
                merged.setdefault("timeout_s", 180)
                root = None
                cp = config.get("_config_path")
                if cp:
                    from pathlib import Path
                    root = Path(str(cp)).resolve().parent
                backends.append(CopilotDirectBackend(name or "copilot", merged, root=root))
            elif ptype in ("deepseek_web", "deepseek-web", "dsweb", "deepseek_web_login", "deepseek-web-login"):
                # 0.22.0：DeepSeek 网页版非官方客户端（userToken + PoW），供路由与蒸馏教师调用
                from .backends.deepseek_web import DeepSeekWebBackend
                merged = dict(item)
                merged.setdefault("timeout_s", 180)
                cp = config.get("_config_path")
                base_dir = None
                if cp:
                    from pathlib import Path
                    base_dir = Path(str(cp)).resolve().parent
                backends.append(DeepSeekWebBackend(name or "deepseek-web", merged, full_config=config,
                                                   base_dir=base_dir))
            elif ptype in ("amika_super", "amika-super", "supermode", "amika_supermodel", "amika-ultra"):
                # Amika-Super 自研超模型（0.21.0）：内置神经核 / Lite 纯 Python 后备，零本地大模型依赖
                from .supermode import SuperModelBackend
                sc = dict(config.get("supermode") or {})
                sc.update({k: v for k, v in item.items() if k not in ("type", "name")})
                backends.append(SuperModelBackend(name or "amika-super", sc, full_config=config, hardware=hw))
            elif ptype in ("amika_self", "amika", "amika-self", "selfmodel", "self", "self_model"):
                # Amika 自研小模型（原创实现，纯 NumPy，进程内加载）
                from .selfmodel.backend import SelfModelBackend
                sc = dict(config.get("selfmodel") or {})
                sc.update({k: v for k, v in item.items() if k not in ("type", "name")})
                backends.append(SelfModelBackend(name or str(sc.get("provider_name") or "amika"), sc, full_config=config))
            elif ptype in ("amika_p1", "amika-p1", "p1", "qinglong_p1", "qinglong-p1"):
                # 东方青龙（龙女）P1 云端训练检查点：纯 NumPy 内核直接加载 best.npz / model.npz
                from .backends.p1_backend import P1Backend
                sc = dict(config.get("p1") or {})
                sc.update({k: v for k, v in item.items() if k not in ("type", "name")})
                backends.append(P1Backend(name or "qinglong-p1", sc,
                                          store_dir=sc.get("store_dir"), full_config=config))
            else:
                log.warning("跳过未知类型的 provider: %s (%s)", name, ptype)
        # 自研模型自动接线：配置里 selfmodel.enabled=true 且没有显式声明 amika_self provider 时自动追加/前置。
        #   complement / remote 模式 → 追加在末尾兜底（优先本地大模型，失败或低置信度时才轮到它）；
        #   own 模式 → 放到最前面（自研模型优先，逐步去除对本地大模型的依赖）。
        sc = config.get("selfmodel") or {}
        sup = config.get("supermode") or {}
        has_super = any(str(getattr(b, "provider_type", "")) == "amika_super" for b in backends)
        if (isinstance(sup, dict) and sup and sup.get("enabled") is True and not has_super):
            # 0.21.0：配置启用 supermode 但未显式声明 provider → 自动放到最前，作为自包含主后端
            from .supermode import SuperModelBackend
            backends.insert(0, SuperModelBackend("amika-super", dict(sup), full_config=config, hardware=hw))
            has_super = True
        if isinstance(sc, dict) and sc and sc.get("enabled", True) is not False:
            has_self = any(str(getattr(b, "provider_type", "")) in ("amika_self", "amika_super") for b in backends)
            if not has_self:
                from .selfmodel.backend import SelfModelBackend
                be = SelfModelBackend(str(sc.get("provider_name") or "amika"), sc, full_config=config)
                if str(sc.get("mode") or "complement").strip().lower() == "own":
                    backends.insert(0, be)
                else:
                    backends.append(be)
        if not backends:
            raise ValueError("配置里没有可用的推理后端（检查 providers 与 local.enabled）")
        # 自研模型只用于测评/训练，不当线上主脑：product_line.self_serving=false 时，
        # 把 amika_super / amika_self / amika_p1 从**线上**主链剔除（离线训练/测评另走 eval/，不受影响）。
        pl = config.get("product_line") or {}
        if isinstance(pl, dict) and pl.get("self_serving") is False:
            from .product_policy import ProductPolicyError, SELF_PROVIDER_TYPES
            kept = [b for b in backends if str(getattr(b, "provider_type", "")) not in SELF_PROVIDER_TYPES]
            dropped = [str(getattr(b, "name", "")) or str(getattr(b, "provider_type", ""))
                       for b in backends if b not in kept]
            if dropped:
                log.info("线上主链剔除自研模型（仅测评/训练用）：%s", ", ".join(dropped))
            if not kept:
                raise ProductPolicyError(
                    "线上主链不能只剩自研模型：自研仅用于测评与训练，请配置第三方通道或本地算力。"
                )
            backends = kept
        router_cfg = config.get("router") or {}
        return cls(
            backends, hardware=hw,
            auto_deadline_s=float(router_cfg.get("auto_deadline_s") or config.get("auto_deadline_s") or 0.0),
            auto_reserve_s=float(router_cfg.get("auto_reserve_s") or 0.0),
            tail_backends=list(router_cfg.get("tail_backends") or ["local-qwen", "amika-super"]),
        )

    # ------------------------------------------------------------------ 模型匹配
    def _owns(self, backend, model: Optional[str]) -> bool:
        if not model:
            return False
        owns = getattr(backend, "owns_model", None)
        if callable(owns):
            try:
                return bool(owns(model))
            except Exception:
                return False
        names = {str(getattr(backend, "model_id", "") or ""), str(getattr(backend, "name", "") or "")}
        return str(model) in names

    def _candidates(self, model: Optional[str]) -> list:
        order = list(self.backends)
        if model and str(model).strip().lower() not in ("", "auto", "amika-auto"):
            matching = [b for b in order if self._owns(b, model)]
            if matching:
                # 指定了模型就只走认领它的后端：不允许偷偷换别的通道出答案，
                # 否则用户选 DeepSeek 却拿到别的模型的回复（"回复不正确"的根源）。
                return matching
            # 请求了一个没有后端认领的模型（例如通道已停用/令牌失效已下线）：
            # 不能默默退回到自研核出碎片，交给上层走"整体兜底链"。
            log.info("请求的模型 '%s' 没有对应后端，交由上层兜底", model)
            raise RouterError(f"未知模型: {model}（没有可用后端认领该模型）")
        return order

    def list_models(self) -> list[dict]:
        rows: list[dict] = []
        for backend in self.backends:
            lister = getattr(backend, "list_models", None)
            if callable(lister):
                try:
                    rows.extend(lister())
                    continue
                except Exception as exc:
                    log.warning("列出 %s 模型失败: %s", backend.name, exc)
            rows.append({
                "id": getattr(backend, "model_id", backend.name),
                "provider": backend.name,
                "type": getattr(backend, "provider_type", "openai"),
                "active": False,
                "loaded": bool((backend.status() if hasattr(backend, "status") else {}).get("loaded", False)),
            })
        return rows

    def get_model_info(self, model: str) -> Optional[dict]:
        if not model:
            return None
        for backend in self.backends:
            getter = getattr(backend, "model_info", None)
            if callable(getter):
                try:
                    info = getter(model)
                    if info:
                        return info
                except Exception:
                    pass
            if self._owns(backend, model):
                status = backend.status() if hasattr(backend, "status") else {}
                return {
                    "id": model,
                    "provider": backend.name,
                    "type": getattr(backend, "provider_type", "openai"),
                    "plan_mode": "remote",
                    "n_ctx": None,
                    "block_count": 0,
                    "context_length": None,
                    "status": status,
                }
        return None

    # ------------------------------------------------------------------ 调用记录
    def _mark_ok(self, backend) -> None:
        with self._lock:
            self._last_errors.pop(backend.name, None)
            self._last_success = backend.name
            self._last_success_at = time.time()

    def _mark_error(self, backend, exc: BaseException) -> None:
        with self._lock:
            self._last_errors[backend.name] = f"{type(exc).__name__}: {exc}"[:400]

    # ------------------------------------------------------------------ 预算
    def _auto_budget(self, model: Optional[str]) -> float:
        """auto 模式的总预算（秒）；指定具体模型时返回 0（不做总预算裁剪）。"""
        if model and str(model).strip().lower() not in ("", "auto", "amika-auto"):
            return 0.0
        return float(getattr(self, "auto_deadline_s", 0.0) or 0.0)

    @staticmethod
    def _accepts_deadline(backend) -> bool:
        """后端是否接受 deadline_s（显式参数或 **kwargs）。"""
        try:
            params = inspect.signature(backend.chat).parameters
        except (TypeError, ValueError):
            return False
        if "deadline_s" in params:
            return True
        return any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())

    def _ordered(self, candidates: list) -> list:
        """把兜底通道排到最后：云端再挂，本地托底也要排在"最后一道"位置。"""
        if not self.tail_names:
            return list(candidates)
        head = [b for b in candidates if getattr(b, "name", "") not in self.tail_names]
        tail = [b for b in candidates if getattr(b, "name", "") in self.tail_names]
        return head + tail

    def _plan(self, backend, budget: float, elapsed: float) -> tuple[str, Optional[float]]:
        """决定这次要不要试这个后端：返回 ('go', 截止秒) / ('skip', None)。

        关键规则：**非兜底通道的截止时间不能吃掉预留额度**，否则第一条云端通道
        慢一点就把本地托底的份额耗光，"云端挂了"直接等于"彻底没答案"。
        """
        if budget <= 0:
            return "go", None
        left = budget - elapsed
        is_tail = getattr(backend, "name", "") in self.tail_names
        if not is_tail:
            allowance = left - max(0.0, self.auto_reserve_s)
            if allowance <= MIN_ATTEMPT_S:
                # 预算所剩不多：不再开新的云端通道，把时间留给本地托底。
                return "skip", None
            deadline = round(min(left, allowance), 1) if self._accepts_deadline(backend) else None
            return "go", deadline
        if left <= MIN_ATTEMPT_S:
            return "skip", None
        return "go", (round(left, 1) if self._accepts_deadline(backend) else None)

    # ------------------------------------------------------------------ 推理
    def chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
             temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> ChatResult:
        errors: list[str] = []
        budget = self._auto_budget(model)
        t0 = time.monotonic()
        candidates = self._ordered(self._candidates(model))
        for idx, backend in enumerate(candidates):
            extra = dict(kw)
            action, deadline = self._plan(backend, budget, time.monotonic() - t0)
            if action == "skip":
                if budget > 0 and time.monotonic() - t0 >= budget:
                    skipped = [getattr(b, "name", "?") for b in candidates[idx:]]
                    errors.append(
                        f"总预算 {budget:.0f}s 已用尽，跳过 {len(skipped)} 个通道：{'、'.join(skipped)}"
                    )
                else:
                    errors.append(f"{getattr(backend, 'name', '?')}: 预算不足，已跳过（留给兜底通道）")
                continue
            if deadline:
                extra["deadline_s"] = deadline
            try:
                result = backend.chat(
                    messages, model=model, max_tokens=max_tokens,
                    temperature=temperature, tools=tools, **extra,
                )
                self._mark_ok(backend)
                return result
            except Exception as exc:
                self._mark_error(backend, exc)
                errors.append(f"{backend.name}: {type(exc).__name__}: {exc}")
                log.warning("后端 %s 调用失败: %s", backend.name, exc)
        raise RouterError("所有推理后端均失败 —— " + "；".join(errors[-4:]))

    def stream_chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
                    temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> Iterator:
        errors: list[str] = []
        budget = self._auto_budget(model)
        t0 = time.monotonic()
        candidates = self._ordered(self._candidates(model))
        for idx, backend in enumerate(candidates):
            extra = dict(kw)
            action, deadline = self._plan(backend, budget, time.monotonic() - t0)
            if action == "skip":
                if budget > 0 and time.monotonic() - t0 >= budget:
                    skipped = [getattr(b, "name", "?") for b in candidates[idx:]]
                    errors.append(
                        f"总预算 {budget:.0f}s 已用尽，跳过 {len(skipped)} 个通道：{'、'.join(skipped)}"
                    )
                else:
                    errors.append(f"{getattr(backend, 'name', '?')}: 预算不足，已跳过（留给兜底通道）")
                continue
            if deadline:
                extra["deadline_s"] = deadline
            iterator = None
            try:
                iterator = backend.stream_chat(
                    messages, model=model, max_tokens=max_tokens,
                    temperature=temperature, tools=tools, **extra,
                )
                first = next(iterator)  # 在产生任何输出前失败，可以安全切换下一个后端
            except StopIteration:
                self._mark_ok(backend)
                return
            except Exception as exc:
                self._mark_error(backend, exc)
                errors.append(f"{backend.name}: {type(exc).__name__}: {exc}")
                log.warning("后端 %s 流式调用失败: %s", backend.name, exc)
                continue
            self._mark_ok(backend)
            yield first
            try:
                yield from iterator
            except Exception as exc:
                self._mark_error(backend, exc)
                raise RouterError(f"{backend.name} 流式输出中断: {type(exc).__name__}: {exc}") from exc
            return
        raise RouterError("所有推理后端均失败 —— " + "；".join(errors[-4:]))

    # ------------------------------------------------------------------ 管理
    def select_local_model(self, model: str, *, preload: bool = True) -> dict:
        for backend in self.backends:
            if isinstance(backend, LocalAmikaPool) and backend.owns_model(model):
                if model.strip().lower() in ("local", "auto", "amika-auto", backend.name.lower()) and not backend.resolve_id(model):
                    continue
                return backend.select_model(model, preload=preload)
        local_ids = [row["id"] for row in self.list_models() if row.get("type") == "amika_super"]
        raise ValueError(f"找不到本地模型 '{model}'。可选：{'、'.join(local_ids) or '（无）'}")

    def unload_local(self) -> dict:
        results = []
        for backend in self.backends:
            if isinstance(backend, LocalAmikaPool):
                results.append(backend.unload())
        return {"ok": True, "results": results}

    def status(self) -> dict:
        providers = []
        for backend in self.backends:
            try:
                providers.append(backend.status())
            except Exception as exc:
                providers.append({"name": getattr(backend, "name", "?"), "error": str(exc)})
        with self._lock:
            return {
                "active_provider": self._last_success,
                "last_success_at": self._last_success_at,
                "last_errors": dict(self._last_errors),
                "providers": providers,
                "models": self.list_models(),
            }

    def close(self) -> None:
        for backend in self.backends:
            closer = getattr(backend, "close", None)
            if callable(closer):
                try:
                    closer()
                except Exception:
                    pass
