"""注册表门面：把 package 级实现暴露成 registry 模块，便于 `from . import registry as reg`。"""
from . import (  # noqa: F401
    REGISTRY,
    TEAM,
    cfg,
    enabled,
    get,
    journal,
    load,
    save,
    set_enabled,
    status,
)

__all__ = ["REGISTRY", "TEAM", "load", "save", "get", "cfg", "enabled", "set_enabled", "status", "journal"]