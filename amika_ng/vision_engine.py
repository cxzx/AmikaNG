"""兼容薄入口：图文视觉引擎实现已并入 NumPy 主核 ``amika_ng.selfmodel.eyes``。"""
from __future__ import annotations

from .selfmodel.eyes import (
    VisionEngineError, DecodedImage, _load_with_pillow, _array_to_decoded,
    np_repeat, _decode_with_core, decode_bytes, load_image, _tesseract_languages,
    _optional_ocr, analyze_image, describe_image, format_analysis,
    make_test_image, analyze_image_arrays, detect_scripts,
)

__all__ = [
    "VisionEngineError", "DecodedImage", "decode_bytes", "load_image",
    "analyze_image", "describe_image", "format_analysis", "make_test_image",
    "analyze_image_arrays", "detect_scripts",
]