"""CLI 共享小工具（ADR-006 第二阶段）：与命令组无关的薄辅助。"""
from __future__ import annotations

from .router import ProviderRouter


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

