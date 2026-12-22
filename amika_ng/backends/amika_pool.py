"""自研本地推理池（AmikaNG 0.38.0）。

完全基于 NumPy 主核与 ``amika_super``，不再扫描 GGUF、不加载 llama.cpp / GGML，
也不启动 llama-server 或加载 llama.dll。保留池式接口（切换、卸载、状态、列表）
便于网关与 CLI 统一调用。
"""
from __future__ import annotations

from typing import Iterator, Optional

from ..supermode import SuperModelBackend


class LocalAmikaPool:
    """自研超模型的本地池封装（单模型自管理，接口与旧池保持兼容）。"""

    provider_type = "amika_super"

    def __init__(self, name: str = "local", config: Optional[dict] = None, *,
                 hardware=None, loader=None, full_config: Optional[dict] = None):
        self.name = name or "local"
        self.config = dict(config or {})
        self.hardware = hardware
        # loader 仅为旧调用签名兼容保留，不再用于加载任何第三方推理库。
        self.loader = None
        self.backend = SuperModelBackend(self.name, self.config, full_config=full_config, hardware=hardware)
        self.model_id = getattr(self.backend, "model_id", "amika-super")

    # ------------------------------------------------------------------ 模型管理
    def resolve_id(self, model: Optional[str]) -> Optional[str]:
        if model is None:
            return self.model_id
        text = str(model).strip()
        if not text:
            return self.model_id
        low = text.lower()
        if low in ("auto", "local", "amika", "amika-super", "amika_super", self.name.lower(), self.model_id.lower()):
            return self.model_id
        return None

    def owns_model(self, model: Optional[str]) -> bool:
        return self.resolve_id(model) is not None

    def list_models(self) -> list[dict]:
        status = self.backend.status()
        return [{
            "id": self.model_id,
            "provider": self.name,
            "type": self.provider_type,
            "active": True,
            "loaded": bool(status.get("loaded", status.get("ready", False))),
            "engine": status.get("engine", "selfmodel"),
        }]

    def model_info(self, model: str) -> Optional[dict]:
        if self.resolve_id(model) is None:
            return None
        rows = self.list_models()
        return rows[0] if rows else None

    def select_model(self, model: str, *, preload: bool = False) -> dict:
        if self.resolve_id(model) is None:
            raise ValueError(f"未知的本地模型 '{model}'，当前仅提供自研模型 {self.model_id}")
        if preload:
            try:
                self.backend.chat([{"role": "user", "content": "ping"}], max_tokens=1)
            except Exception:
                pass
        return {"ok": True, "active_model": self.model_id, "status": self.backend.status()}

    def unload(self) -> dict:
        try:
            self.backend.close()
        except Exception:
            pass
        return {"ok": True, "unloaded": True}

    # ------------------------------------------------------------------ 推理
    def chat(self, messages, **kwargs):
        return self.backend.chat(messages, **kwargs)

    def stream_chat(self, messages, **kwargs) -> Iterator:
        return self.backend.stream_chat(messages, **kwargs)

    def status(self) -> dict:
        st = self.backend.status()
        return {
            "name": self.name,
            "type": self.provider_type,
            "engine": st.get("engine", "selfmodel"),
            "model_count": 1,
            "active_model": self.model_id,
            "models": self.list_models(),
            "active": st,
            "loaded": bool(st.get("loaded", st.get("ready", False))),
            "mode": st.get("mode", "selfmodel"),
            "last_error": st.get("last_error"),
        }

    def close(self) -> None:
        try:
            self.backend.close()
        except Exception:
            pass