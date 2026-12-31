"""长期记忆入口：优先使用 AmikaAssistant 私有实现；缺失时回退到主库永久记忆桥接。

这样主库（cxzx/AmikaNG）可独立运行网关与永久记忆，不因四库拆分缺少私有包而导入失败。
"""
import importlib as _importlib
import sys as _sys

try:
    _cm = _importlib.import_module("amika_assistant.chat_memory")
    _sys.modules[__name__] = _cm
except Exception:  # pragma: no cover - 私有仓存在时走上面分支
    from .model_governance.memory_bridge import (  # type: ignore
        PermanentChatMemory as ChatMemory,
        get_chat_memory,
        last_user_text,
    )

    __all__ = ["ChatMemory", "get_chat_memory", "last_user_text"]
