"""向后兼容转发：humanize_toolbox 已并入自研主核 amika_ng.selfmodel.humanize_toolbox（0.42.0）。"""
from __future__ import annotations
import sys as _sys
from .selfmodel import humanize_toolbox as _impl
from .selfmodel.humanize_toolbox import *  # noqa: F401,F403
_sys.modules[__name__] = _impl
