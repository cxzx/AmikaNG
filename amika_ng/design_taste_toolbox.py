"""向后兼容转发：design_taste_toolbox 已并入自研主核 amika_ng.selfmodel.design_taste_toolbox（0.42.0）。"""
from __future__ import annotations
import sys as _sys
from .selfmodel import design_taste_toolbox as _impl
from .selfmodel.design_taste_toolbox import *  # noqa: F401,F403
_sys.modules[__name__] = _impl
