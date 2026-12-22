"""自研底层算子桥（C++/CUDA C ABI + NumPy 回退）。

- 优先加载环境变量 ``AMIKA_NATIVE_OPS`` 指定的动态库，或 ``runtime/native/amika_ops.dll``；
- 动态库导出与 ``native/amika_ops.cpp`` / ``native/amika_ops.cu`` 一致的 C ABI；
- 找不到可加载的原生库时自动使用纯 NumPy/ndarray 实现，行为保持一致；
- 所有接口接受/返回 ``numpy.ndarray``，float32 连续内存。
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
from typing import Optional

import numpy as np

_LIB: Optional[ctypes.CDLL] = None
_LIB_PATH: Optional[str] = None
_LIB_ERROR: Optional[str] = None
_LOADED = False
_IMPL = "numpy"


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _candidate_paths() -> list[Path]:
    out: list[Path] = []
    env = os.environ.get("AMIKA_NATIVE_OPS", "").strip()
    if env:
        out.append(Path(env))
    root = _project_root()
    out.extend([
        root / "runtime" / "native" / "amika_ops.dll",
        root / "runtime" / "native" / "libamika_ops.so",
        root / "native" / "bin" / "amika_ops.dll",
        root / "native" / "bin" / "libamika_ops.so",
    ])
    return out


def _bind(lib: ctypes.CDLL) -> None:
    f = lib.amika_matmul_f32
    f.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                  ctypes.c_int, ctypes.c_int, ctypes.c_int]
    f.restype = None
    lib.amika_add_f32.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    lib.amika_relu_f32.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
    lib.amika_softmax_f32.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    lib.amika_layernorm_f32.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_int, ctypes.c_int, ctypes.c_float,
    ]
    if hasattr(lib, "amika_ops_impl_name"):
        lib.amika_ops_impl_name.restype = ctypes.c_char_p


def _ensure_loaded() -> None:
    """NumPy 主核为默认实现；原生算子库需显式开启后才加载。"""
    global _LOADED, _LIB, _LIB_PATH, _LIB_ERROR, _IMPL
    if _LOADED:
        return
    _LOADED = True
    env_path = os.environ.get("AMIKA_NATIVE_OPS", "").strip()
    enabled = os.environ.get("AMIKA_ENABLE_NATIVE_OPS", "").strip().lower() in ("1", "true", "yes", "on")
    if not enabled and not env_path:
        _IMPL = "numpy"
        return
    for path in _candidate_paths():
        if not path.is_file():
            continue
        try:
            lib = ctypes.CDLL(str(path))
            _bind(lib)
            _LIB = lib
            _LIB_PATH = str(path)
            if hasattr(lib, "amika_ops_impl_name"):
                name = lib.amika_ops_impl_name()
                _IMPL = name.decode("utf-8", "replace") if isinstance(name, bytes) else str(name)
            else:
                _IMPL = "native_c_abi"
            return
        except Exception as exc:  # pragma: no cover - depends on local build
            _LIB_ERROR = f"{type(exc).__name__}: {exc}"
    _IMPL = "numpy"


def backend_info() -> dict:
    """返回当前底层算子实现信息（不触发任何外部框架加载）。"""
    _ensure_loaded()
    return {
        "backend": "native" if _LIB is not None else "numpy",
        "implementation": _IMPL,
        "primary_mode": "numpy_primary",
        "native_opt_in": bool(os.environ.get("AMIKA_ENABLE_NATIVE_OPS", "").strip() or os.environ.get("AMIKA_NATIVE_OPS", "").strip()),
        "library": _LIB_PATH,
        "loading_error": _LIB_ERROR,
        "cpp_source": str(_project_root() / "native" / "amika_ops.cpp"),
        "cuda_source": str(_project_root() / "native" / "amika_ops.cu"),
        "cuda_compiled": False,
        "abi": "float32-row-major-c",
    }


def _f32(value) -> np.ndarray:
    return np.ascontiguousarray(np.asarray(value, dtype=np.float32))


def matmul(a, b) -> np.ndarray:
    """矩阵乘 C = A @ B（float32，二维）。"""
    a = _f32(a)
    b = _f32(b)
    if a.ndim != 2 or b.ndim != 2 or a.shape[1] != b.shape[0]:
        raise ValueError(f"matmul 形状不匹配: {a.shape} @ {b.shape}")
    m, k = a.shape
    n = b.shape[1]
    _ensure_loaded()
    if _LIB is not None:
        out = np.empty((m, n), dtype=np.float32)
        _LIB.amika_matmul_f32(a.ctypes.data, b.ctypes.data, out.ctypes.data, m, k, n)
        return out
    return (a @ b).astype(np.float32, copy=False)


def add(a, b) -> np.ndarray:
    """逐元素相加（支持 NumPy 广播；原生路径要求同形状）。"""
    a_arr = _f32(a)
    b_arr = _f32(b)
    _ensure_loaded()
    if _LIB is not None and a_arr.shape == b_arr.shape:
        out = np.empty_like(a_arr)
        _LIB.amika_add_f32(a_arr.ctypes.data, b_arr.ctypes.data, out.ctypes.data, a_arr.size)
        return out
    return (a_arr + b_arr).astype(np.float32, copy=False)


def relu(x) -> np.ndarray:
    arr = _f32(x)
    _ensure_loaded()
    if _LIB is not None:
        out = np.empty_like(arr)
        _LIB.amika_relu_f32(arr.ctypes.data, out.ctypes.data, arr.size)
        return out
    return np.maximum(arr, 0.0).astype(np.float32, copy=False)


def softmax(x, axis: int = -1) -> np.ndarray:
    arr = _f32(x)
    _ensure_loaded()
    if _LIB is not None and arr.ndim == 2 and axis in (-1, 1):
        rows, cols = arr.shape
        out = np.empty_like(arr)
        _LIB.amika_softmax_f32(arr.ctypes.data, out.ctypes.data, rows, cols)
        return out
    if arr.ndim == 1 and _LIB is not None:
        out = np.empty_like(arr)
        _LIB.amika_softmax_f32(arr.ctypes.data, out.ctypes.data, 1, arr.size)
        return out.reshape(arr.shape)
    shifted = arr - np.max(arr, axis=axis, keepdims=True)
    exp = np.exp(shifted)
    return (exp / np.sum(exp, axis=axis, keepdims=True)).astype(np.float32, copy=False)


def layernorm(x, weight=None, bias=None, eps: float = 1e-5) -> np.ndarray:
    arr = _f32(x)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
        squeeze = True
    else:
        squeeze = False
    rows, cols = arr.shape[-2], arr.shape[-1]
    flat = _f32(arr.reshape(rows, cols))
    w = _f32(weight).reshape(-1) if weight is not None else None
    b = _f32(bias).reshape(-1) if bias is not None else None
    if w is not None and w.size != cols:
        raise ValueError(f"权重长度 {w.size} 与列数 {cols} 不一致")
    if b is not None and b.size != cols:
        raise ValueError(f"偏置长度 {b.size} 与列数 {cols} 不一致")
    _ensure_loaded()
    if _LIB is not None:
        out = np.empty_like(flat)
        wp = w.ctypes.data if w is not None else None
        bp = b.ctypes.data if b is not None else None
        _LIB.amika_layernorm_f32(flat.ctypes.data, wp, bp, out.ctypes.data, rows, cols, float(eps))
    else:
        mean = flat.mean(axis=1, keepdims=True)
        var = ((flat - mean) ** 2).mean(axis=1, keepdims=True)
        out = (flat - mean) / np.sqrt(var + eps)
        if w is not None:
            out = out * w
        if b is not None:
            out = out + b
        out = out.astype(np.float32, copy=False)
    result = out.reshape(arr.shape)
    return result.reshape(-1) if squeeze else result