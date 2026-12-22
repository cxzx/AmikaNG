"""Amika 混动训练/推理引擎：NumPy 主核心 + 可插拔加速后端。

设计原则：
  * NumPy 主核心（``selfmodel.nn``）始终可用，不依赖 GPU、不依赖第三方框架；
  * PyTorch / JAX / TensorFlow 仅作为可选加速/规模化训练后端，检测不到时明确报告不可用；
  * C++/CUDA、Vulkan、DirectML 等底层算子由外部插件承担，本模块只负责后端探测与统一编排；
  * 对外统一接口：创建模型、训练一步、评测、生成、保存/加载检查点、状态描述。

本模块的 NumPy 后端已经完整实现并通过测试；外部后端适配器以能力探测和能力描述为主，
没有安装对应框架的机器上不会尝试导入或伪造可用状态。
"""
from __future__ import annotations

import ctypes.util
import importlib.util
import os
import platform
import shutil
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from . import nn

PRIMARY_BACKEND = "numpy_primary"
OPTIONAL_BACKENDS = ("torch", "jax", "tensorflow")


def _find_spec_safe(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _dll_present(*names: str) -> bool:
    """尽量不加载 DLL，只检查常见系统/驱动路径或 find_library；用于硬件能力提示。"""
    for name in names:
        try:
            if shutil.which(name):
                return True
            if os.name == "nt":
                root = os.environ.get("SystemRoot", r"C:\Windows")
                for sub in ("System32", "SysWOW64"):
                    if os.path.exists(os.path.join(root, sub, name)):
                        return True
            if ctypes.util.find_library(name.rsplit(".", 1)[0]) if "." in name else ctypes.util.find_library(name):
                return True
        except Exception:
            continue
    return False


def detect_hardware() -> Dict[str, object]:
    """返回硬件/加速能力提示（启发式，不冒充真实设备枚举）。"""
    cpu_count = int(os.cpu_count() or 1)
    hints = {
        "cpu_count": cpu_count,
        "processor": platform.processor() or platform.machine(),
        "system": platform.system(),
        "machine": platform.machine(),
        "cuda_runtime_present": _dll_present("nvcuda.dll", "nvcuda"),
        "nvidia_smi_present": bool(shutil.which("nvidia-smi")),
        "vulkan_present": _dll_present("vulkan-1.dll", "libvulkan.so.1", "libvulkan.dylib"),
        "directml_present": _dll_present("DirectML.dll", "libDirectML.dll"),
        "rocm_present": _dll_present("amdhip64.dll", "libamdhip64.so"),
        "mps_hint": sys.platform == "darwin" and platform.machine() in ("arm64", "aarch64"),
    }
    hints["suggested_backend"] = (
        "torch" if hints["cuda_runtime_present"] and _find_spec_safe("torch") else
        "jax" if _find_spec_safe("jax") else
        PRIMARY_BACKEND
    )
    return hints


def probe_backends() -> Dict[str, dict]:
    """探测所有后端；NumPy 主核心恒可用，外部框架只报告真实安装状态。"""
    out: Dict[str, dict] = {}
    out[PRIMARY_BACKEND] = {
            "available": True,
            "role": "primary",
            "tensor_type": "numpy.ndarray",
            "description": "Amika 自研 NumPy/ndarray 主核心：手写前向/反向、优化器、Transformer、ndcore 原语与检查点",
            "device": "cpu",
        }
    out["torch_compat"] = {
        "available": True,
        "role": "compat_accelerator",
        "compat": "torch_state_dict",
        "requires_install": False,
        "description": "自研 PyTorch 兼容层：纯 NumPy 实现 torch state_dict/调用约定，无需本地安装 torch",
        "device": "cpu(numpy-compat)",
    }
    out["jax_compat"] = {
        "available": True,
        "role": "compat_accelerator",
        "compat": "jax_pytree",
        "requires_install": False,
        "description": "自研 JAX/Flax 兼容层：纯 NumPy 实现 pytree 导入导出与后端接口，无需本地安装 jax",
        "device": "cpu(numpy-compat)",
    }
    try:
        from .native_ops import backend_info
        native = backend_info()
    except Exception as exc:  # pragma: no cover
        native = {"backend": "numpy", "implementation": "numpy", "loading_error": str(exc)}
    out["native_ops"] = {
        "available": True,
        "role": "native_operator_layer",
        "backend": native.get("backend"),
        "implementation": native.get("implementation"),
        "library": native.get("library"),
        "description": "自研 C++/CUDA C ABI 底层算子（可选加速，默认 NumPy 主核；需显式开启原生库）",
    }
    for name in OPTIONAL_BACKENDS:
        present = _find_spec_safe(name)
        out[name] = {
            "available": bool(present),
            "role": "optional_accelerator",
            "description": {
                "torch": "PyTorch 规模化训练/推理加速后端（可选）",
                "jax": "JAX 研发与训练加速后端（可选）",
                "tensorflow": "TensorFlow 研发与训练加速后端（可选）",
            }[name],
            "reason": "" if present else "未安装该框架；主核心照常运行，不强制依赖",
        }
    return out


def resolve_backend(name: str = "auto", fallback: bool = True) -> str:
    """解析目标后端名称。

    py/torch/jax 名称优先映射到纯 NumPy 自研兼容层（无需本地安装对应框架）；
    未知后端按 fallback 回退 NumPy 主核心或抛错。
    """
    name = (name or "auto").strip().lower()
    if name == "auto":
        return PRIMARY_BACKEND
    if name in (PRIMARY_BACKEND, "numpy", "selfmodel"):
        return PRIMARY_BACKEND
    if name in ("torch", "torch_compat", "pytorch"):
        return "torch_compat"
    if name in ("jax", "jax_compat", "flax"):
        return "jax_compat"
    probe = probe_backends()
    if name in probe and probe[name]["available"]:
        return name
    if fallback:
        return PRIMARY_BACKEND
    raise RuntimeError(f"后端 {name} 不可用；可用后端: {[k for k, v in probe.items() if v['available']]}")


class NumpyBackend:
    """NumPy 主核心后端：自研 TransformerLM + AdamW + 余弦退火 + 检查点。"""

    name = PRIMARY_BACKEND
    device = "cpu"

    def __init__(self, vocab_size: int, d_model: int = 64, num_layers: int = 2,
                 num_heads: int = 4, ffn_dim: int = 160, max_seq: int = 128,
                 dropout: float = 0.0, tie_weights: bool = True,
                 lr: float = 3e-4, weight_decay: float = 0.01,
                 total_steps: Optional[int] = None, seed: int = 0,
                 ffn_type: str = "swiglu", residual_mode: str = "standard",
                 mixer_type: str = "attn", use_engram: bool = False,
                 engram_slots: int = 97) -> None:
        self.config = {
            "vocab_size": int(vocab_size), "d_model": int(d_model), "num_layers": int(num_layers),
            "num_heads": int(num_heads), "ffn_dim": int(ffn_dim), "max_seq": int(max_seq),
            "dropout": float(dropout), "tie_weights": bool(tie_weights),
            "lr": float(lr), "weight_decay": float(weight_decay), "seed": int(seed),
            "ffn_type": ffn_type, "residual_mode": residual_mode, "mixer_type": mixer_type,
            "use_engram": bool(use_engram), "engram_slots": int(engram_slots),
        }
        self.model = nn.TransformerLM(
            vocab_size=vocab_size, d_model=d_model, num_layers=num_layers,
            num_heads=num_heads, ffn_dim=ffn_dim, max_seq=max_seq,
            dropout=dropout, tie_weights=tie_weights, rng=np.random.default_rng(seed),
            ffn_type=ffn_type, residual_mode=residual_mode, mixer_type=mixer_type,
            use_engram=use_engram, engram_slots=engram_slots,
        )
        self.optimizer = nn.AdamW(self.model, lr=lr, weight_decay=weight_decay)
        self.scheduler = nn.CosineAnnealingLR(self.optimizer, total_steps=total_steps) \
            if total_steps and total_steps > 0 else None
        self.step = 0

    def _param_list(self) -> List[nn.Param]:
        return [p for _, p in self.model.parameters()]

    def backward_step(self, input_ids: np.ndarray, targets: np.ndarray) -> float:
        """前向 + 反向并按累加方式写入参数梯度，不更新权重；用于梯度累积。"""
        self.model.train(True)
        logits = self.model.forward(input_ids)
        loss, dlogits = nn.softmax_cross_entropy(logits, targets)
        self.model.backward(dlogits)
        return float(loss)

    def apply_gradients(self, grad_clip: float = 1.0, divisor: int = 1) -> Dict[str, float]:
        """把已累加的梯度除以微批次数后裁剪并更新参数。"""
        div = max(1, int(divisor))
        if div > 1:
            for p in self._param_list():
                p.grad /= float(div)
        grad_norm = nn.clip_grad_norm(self._param_list(), float(grad_clip)) if grad_clip else 0.0
        self.optimizer.step()
        self.optimizer.zero_grad()
        if self.scheduler is not None:
            self.scheduler.step()
        self.step += 1
        return {"grad_norm": float(grad_norm), "step": float(self.step),
                "lr": float(self.optimizer.lr)}

    def train_step(self, input_ids: np.ndarray, targets: np.ndarray,
                   grad_clip: float = 1.0) -> Dict[str, float]:
        self.optimizer.zero_grad()
        loss = self.backward_step(input_ids, targets)
        info = self.apply_gradients(grad_clip=grad_clip, divisor=1)
        return {"loss": float(loss), **info}

    def evaluate(self, batches: Iterable[Tuple[np.ndarray, np.ndarray]]) -> Dict[str, float]:
        self.model.eval()
        total_loss, total_tokens = 0.0, 0
        for input_ids, targets in batches:
            logits = self.model.forward(input_ids)
            loss, _ = nn.softmax_cross_entropy(logits, targets)
            n = int(np.asarray(targets).size)
            total_loss += float(loss) * n
            total_tokens += n
        self.model.train(True)
        return {"loss": total_loss / max(1, total_tokens), "tokens": float(total_tokens)}

    def generate(self, prompt_ids: np.ndarray, max_new_tokens: int = 32,
                 temperature: float = 0.8, top_k: Optional[int] = None,
                 seed: int = 0) -> np.ndarray:
        self.model.eval()
        out = self.model.generate(prompt_ids, max_new_tokens=max_new_tokens,
                                  temperature=temperature, top_k=top_k,
                                  rng=np.random.default_rng(seed))
        self.model.train(True)
        return out

    def state_dict(self) -> dict:
        return nn.state_dict(self.model)

    def load_state_dict(self, state: dict, strict: bool = True) -> None:
        nn.load_state_dict(self.model, state, strict=strict)

    def save(self, path: str, extra: Optional[dict] = None) -> str:
        meta = {"backend": self.name, "config": self.config, "step": self.step,
                "parameter_count": self.model.num_parameters()}
        if extra:
            meta.update(extra)
        return nn.save_checkpoint(path, self.model, metadata=meta)

    @classmethod
    def from_checkpoint(cls, path: str) -> "NumpyBackend":
        state, meta = nn.load_checkpoint(path, None, strict=False)
        cfg = dict(meta.get("config") or {})
        if not cfg:
            raise ValueError("检查点缺少 config 元信息，无法恢复 TransformerLM 结构")
        obj = cls(**cfg)
        obj.load_state_dict(state, strict=True)
        obj.step = int(meta.get("step", 0))
        return obj

    def describe(self) -> dict:
        return {
            "backend": self.name,
            "device": self.device,
            "model": "TransformerLM",
            "parameter_count": self.model.num_parameters(),
            "config": dict(self.config),
            "step": self.step,
            "lr": self.optimizer.lr,
            "scheduler": type(self.scheduler).__name__ if self.scheduler is not None else None,
        }


class ExternalBackendUnavailable(RuntimeError):
    """请求的外部加速后端未安装或尚未提供适配器。"""


class HybridEngine:
    """统一混动入口：默认 NumPy 主核心，支持按能力选择外部加速后端。"""

    def __init__(self, backend: str = "auto", fallback: bool = True, **config) -> None:
        requested = (backend or "auto").strip().lower()
        self.backend_name = resolve_backend(requested, fallback=fallback)
        self.requested_backend = requested
        self.fallback_reason = ""
        if self.backend_name == PRIMARY_BACKEND:
            self.impl = NumpyBackend(**config)
        elif self.backend_name == "torch_compat":
            from .compat import TorchCompatBackend
            self.impl = TorchCompatBackend(**config)
        elif self.backend_name == "jax_compat":
            from .compat import JaxCompatBackend
            self.impl = JaxCompatBackend(**config)
        else:
            probe = probe_backends().get(self.backend_name, {})
            reason = (f"后端 {self.backend_name} 尚未提供适配器 "
                      f"({probe.get('description', '')})")
            if not fallback:
                raise ExternalBackendUnavailable(
                    f"{reason}；可用 fallback=True 回退 NumPy 主核心")
            self.fallback_reason = reason
            self.requested_backend = requested
            self.backend_name = PRIMARY_BACKEND
            self.impl = NumpyBackend(**config)

    @property
    def model(self) -> nn.TransformerLM:
        return self.impl.model

    @property
    def config(self) -> dict:
        return dict(self.impl.config)

    @property
    def step(self) -> int:
        return int(self.impl.step)

    def train_step(self, input_ids: np.ndarray, targets: np.ndarray,
                   grad_clip: float = 1.0) -> Dict[str, float]:
        return self.impl.train_step(input_ids, targets, grad_clip=grad_clip)

    def backward_step(self, input_ids: np.ndarray, targets: np.ndarray) -> float:
        """微批前向+反向并累加梯度（不更新参数）。"""
        return float(self.impl.backward_step(input_ids, targets))

    def apply_gradients(self, grad_clip: float = 1.0, divisor: int = 1) -> Dict[str, float]:
        """对累加梯度做缩放/裁剪并更新一次参数。"""
        return self.impl.apply_gradients(grad_clip=grad_clip, divisor=divisor)

    def switch_backend(self, backend: str, fallback: bool = True) -> "HybridEngine":
        """把当前权重与步数无损迁移到另一个后端（NumPy 主核/兼容层互通）。"""
        new_engine = HybridEngine(backend=backend, fallback=fallback, **self.config)
        new_engine.impl.load_state_dict(self.impl.state_dict(), strict=True)
        new_engine.impl.step = int(self.step)
        return new_engine

    def fit(self, batches: Sequence[Tuple[np.ndarray, np.ndarray]], epochs: int = 1,
            grad_clip: float = 1.0) -> List[Dict[str, float]]:
        history: List[Dict[str, float]] = []
        for _ in range(int(epochs)):
            for input_ids, targets in batches:
                history.append(self.train_step(input_ids, targets, grad_clip=grad_clip))
        return history

    def evaluate(self, batches: Iterable[Tuple[np.ndarray, np.ndarray]]) -> Dict[str, float]:
        return self.impl.evaluate(batches)

    def generate(self, prompt_ids: np.ndarray, max_new_tokens: int = 32,
                 temperature: float = 0.8, top_k: Optional[int] = None,
                 seed: int = 0) -> np.ndarray:
        return self.impl.generate(prompt_ids, max_new_tokens=max_new_tokens,
                                  temperature=temperature, top_k=top_k, seed=seed)

    def save(self, path: str, extra: Optional[dict] = None) -> str:
        return self.impl.save(path, extra=extra)

    def load(self, path: str) -> None:
        state, meta = nn.load_checkpoint(path, None, strict=False)
        self.impl.load_state_dict(state, strict=True)
        self.impl.step = int(meta.get("step", self.impl.step))

    @classmethod
    def from_checkpoint(cls, path: str, fallback: bool = True) -> "HybridEngine":
        state, meta = nn.load_checkpoint(path, None, strict=False)
        cfg = dict(meta.get("config") or {})
        if not cfg:
            raise ValueError("检查点缺少 config 元信息")
        engine = cls(backend=meta.get("backend", PRIMARY_BACKEND), fallback=fallback, **cfg)
        engine.impl.load_state_dict(state, strict=True)
        engine.impl.step = int(meta.get("step", 0))
        return engine

    def describe(self) -> dict:
        info = self.impl.describe()
        info["requested_backend"] = self.requested_backend
        if self.fallback_reason:
            info["fallback_reason"] = self.fallback_reason
        info["backends"] = probe_backends()
        return info


__all__ = [
    "PRIMARY_BACKEND", "OPTIONAL_BACKENDS", "detect_hardware", "probe_backends",
    "resolve_backend", "NumpyBackend", "HybridEngine", "ExternalBackendUnavailable",
]