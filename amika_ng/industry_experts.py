"""向后兼容转发：industry_experts 已并入自研主核 amika_ng.selfmodel.industry_experts（0.42.0）。"""
from __future__ import annotations
import sys as _sys
from .selfmodel import industry_experts as _impl
from .selfmodel.industry_experts import *  # noqa: F401,F403
_sys.modules[__name__] = _impl
