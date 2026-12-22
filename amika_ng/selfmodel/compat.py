"""Amika 自研框架兼容层：无需本地安装 PyTorch / JAX 即可读写其权重约定。

* ``to_torch_state_dict`` / ``from_torch_state_dict``：在自研 ``TransformerLM`` 与
  PyTorch ``state_dict`` 命名/形状约定之间转换（线性层权重默认转成 ``(out, in)``）；
* ``save_torch_state_dict_npz`` / ``load_torch_state_dict_npz``：以纯 NumPy ``.npz``
  保存/读取 torch 风格 state_dict，不依赖 torch 包；
* ``to_jax_pytree`` / ``from_jax_pytree``：导出/导入 JAX/Flax 风格嵌套 pytree；
* ``TorchCompatBackend`` / ``JaxCompatBackend``：在 NumPy 主核心上提供同名后端接口，
  没有安装 torch/jax 也能运行训练、评测、生成与兼容权重导出。

所有转换都只依赖 NumPy；如果对象本身是 torch.Tensor / JAX Array，也可通过
``.detach().cpu().numpy()`` 或 ``__array__`` 鸭子类型直接传入。
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np

from . import nn
from .hybrid import NumpyBackend

# 自研参数名 -> PyTorch 风格 state_dict 名
_TORCH_TRANSPOSE_SUFFIXES = (".Wq", ".Wk", ".Wv", ".Wo", ".Wg", ".Wu", ".Wd", "head")
_JAX_SCHEMA = "amika-jax-pytree-v1"


def _to_ndarray(value) -> np.ndarray:
    """兼容 torch.Tensor / JAX Array / 普通 ndarray。"""
    if hasattr(value, "detach"):
        try:
            value = value.detach()
        except Exception:
            pass
    if hasattr(value, "cpu"):
        try:
            value = value.cpu()
        except Exception:
            pass
    if hasattr(value, "numpy") and not isinstance(value, np.ndarray):
        try:
            value = value.numpy()
        except Exception:
            pass
    return np.asarray(value, dtype=np.float64)


def _torch_key_from_self(name: str, num_layers: int) -> str:
    """把自研参数名翻译为 PyTorch 风格命名。"""
    if name == "pos_emb":
        return "pos_emb"
    if name == "head":
        return "lm_head.weight"
    if name == "0.W":
        return "token_emb.weight"
    parts = name.split(".")
    if len(parts) == 2 and parts[0].isdigit() and parts[1] == "gamma":
        if int(parts[0]) == num_layers + 1:
            return "ln_f.weight"
    if len(parts) == 3 and parts[0].isdigit():
        idx = int(parts[0])
        if idx == num_layers + 1 and parts[1:] == ["gamma"]:
            return "ln_f.weight"
        if 1 <= idx <= num_layers:
            b = idx - 1
            sub, leaf = parts[1], parts[2]
            if sub == "0":
                return f"blocks.{b}.ln1.weight"
            if sub == "1":
                return f"blocks.{b}.attn.{leaf}"
            if sub == "2":
                return f"blocks.{b}.ln2.weight"
            if sub == "3":
                return f"blocks.{b}.ffn.{leaf}"
    raise ValueError(f"无法映射的自研参数名: {name}")


def _should_transpose(self_name: str) -> bool:
    return self_name == "head" or self_name.endswith(_TORCH_TRANSPOSE_SUFFIXES[0:7])


def torch_key_map(model: nn.TransformerLM) -> Dict[str, str]:
    """返回 {自研参数名: torch 风格键} 映射。"""
    out: Dict[str, str] = {}
    for name, _ in model.parameters():
        out[name] = _torch_key_from_self(name, model.num_layers)
    return out


def to_torch_state_dict(model: nn.TransformerLM, transpose_linear: bool = True,
                        dtype=np.float32) -> Dict[str, np.ndarray]:
    """导出自研模型为 torch 风格 state_dict（权重为 ndarray，无需 torch）。"""
    out: Dict[str, np.ndarray] = {}
    for name, p in model.parameters():
        key = _torch_key_from_self(name, model.num_layers)
        arr = p.data
        if transpose_linear and _should_transpose(name):
            arr = arr.T
        out[key] = np.asarray(arr, dtype=dtype).copy()
    return out


def from_torch_state_dict(model: nn.TransformerLM, state: Dict[str, object],
                          transpose_linear: bool = True, strict: bool = True) -> None:
    """把 torch 风格 state_dict 载入自研模型；不要求安装 torch。"""
    expected = {_torch_key_from_self(n, model.num_layers): n for n, _ in model.parameters()}
    provided = dict(state)
    missing = [k for k in expected if k not in provided]
    unexpected = [k for k in provided if k not in expected and k not in ("__meta__", "meta", "_metadata")]
    if strict and (missing or unexpected):
        raise ValueError(f"torch state_dict 不匹配: missing={missing}, unexpected={unexpected}")
    for key, self_name in expected.items():
        if key not in provided:
            continue
        arr = _to_ndarray(provided[key])
        if transpose_linear and _should_transpose(self_name):
            arr = arr.T
        target = dict(model.parameters())[self_name]
        if arr.shape != target.data.shape:
            if strict:
                raise ValueError(f"参数 {key} 形状不匹配: state={arr.shape}, model={target.data.shape}")
            continue
        target.data[...] = arr


def save_torch_state_dict_npz(path: str, model: nn.TransformerLM,
                              transpose_linear: bool = True, dtype=np.float32,
                              metadata: Optional[dict] = None) -> str:
    """用纯 NumPy .npz 保存 torch 风格 state_dict（不依赖 torch.save）。"""
    state = to_torch_state_dict(model, transpose_linear=transpose_linear, dtype=dtype)
    arrays = {f"sd::{k}": v for k, v in state.items()}
    meta = {"format": "amika-torch-compat-npz-v1", **(metadata or {})}
    arrays["__meta__"] = np.array(str(meta))
    np.savez_compressed(path, **arrays)
    return str(path)


def load_torch_state_dict_npz(path: str, model: nn.TransformerLM,
                              transpose_linear: bool = True, strict: bool = True) -> dict:
    state: Dict[str, np.ndarray] = {}
    with np.load(path, allow_pickle=False) as z:
        for key in z.files:
            if key.startswith("sd::"):
                state[key[len("sd::"):]] = z[key]
    from_torch_state_dict(model, state, transpose_linear=transpose_linear, strict=strict)
    return state


def to_jax_pytree(model: nn.TransformerLM, dtype=np.float32) -> dict:
    """导出 JAX/Flax 风格嵌套 pytree；线性核采用自研布局 (in, out)。"""
    blocks: List[dict] = []
    for blk in model.blocks:
        blocks.append({
            "ln1": {"scale": np.asarray(blk.ln1.gamma.data, dtype=dtype).copy()},
            "attn": {
                "Wq": np.asarray(blk.attn.Wq.data, dtype=dtype).copy(),
                "Wk": np.asarray(blk.attn.Wk.data, dtype=dtype).copy(),
                "Wv": np.asarray(blk.attn.Wv.data, dtype=dtype).copy(),
                "Wo": np.asarray(blk.attn.Wo.data, dtype=dtype).copy(),
            },
            "ln2": {"scale": np.asarray(blk.ln2.gamma.data, dtype=dtype).copy()},
            "ffn": {
                "Wg": np.asarray(blk.ffn.Wg.data, dtype=dtype).copy(),
                "Wu": np.asarray(blk.ffn.Wu.data, dtype=dtype).copy(),
                "Wd": np.asarray(blk.ffn.Wd.data, dtype=dtype).copy(),
            },
        })
    tree = {
        "schema": _JAX_SCHEMA,
        "params": {
            "token_emb": {"embedding": np.asarray(model.token_emb.W.data, dtype=dtype).copy()},
            "pos_emb": np.asarray(model.pos_emb.data, dtype=dtype).copy(),
            "blocks": blocks,
            "ln_f": {"scale": np.asarray(model.ln_f.gamma.data, dtype=dtype).copy()},
        },
    }
    if model.head is not None:
        tree["params"]["lm_head"] = {"kernel": np.asarray(model.head.data, dtype=dtype).copy()}
    return tree


def _flatten_pytree(tree, prefix: str = "") -> Dict[str, np.ndarray]:
    """把嵌套 dict/list 摊平成点分路径（忽略 schema 等元信息）。"""
    out: Dict[str, np.ndarray] = {}
    if isinstance(tree, dict):
        for k, v in tree.items():
            if k in ("schema", "__meta__", "meta"):
                continue
            p = f"{prefix}.{k}" if prefix else str(k)
            out.update(_flatten_pytree(v, p))
    elif isinstance(tree, (list, tuple)):
        for i, v in enumerate(tree):
            p = f"{prefix}.{i}" if prefix else str(i)
            out.update(_flatten_pytree(v, p))
    elif not isinstance(tree, (str, bytes)):
        if prefix:
            out[prefix] = _to_ndarray(tree)
    return out


def _jax_flat_map(model: nn.TransformerLM) -> Dict[str, str]:
    """{JAX 摊平键: 自研参数名}。"""
    out = {
        "params.token_emb.embedding": "0.W",
        "params.pos_emb": "pos_emb",
        f"params.ln_f.scale": f"{model.num_layers + 1}.gamma",
    }
    for b in range(model.num_layers):
        idx = b + 1
        p = f"params.blocks.{b}"
        out[f"{p}.ln1.scale"] = f"{idx}.0.gamma"
        out[f"{p}.attn.Wq"] = f"{idx}.1.Wq"
        out[f"{p}.attn.Wk"] = f"{idx}.1.Wk"
        out[f"{p}.attn.Wv"] = f"{idx}.1.Wv"
        out[f"{p}.attn.Wo"] = f"{idx}.1.Wo"
        out[f"{p}.ln2.scale"] = f"{idx}.2.gamma"
        out[f"{p}.ffn.Wg"] = f"{idx}.3.Wg"
        out[f"{p}.ffn.Wu"] = f"{idx}.3.Wu"
        out[f"{p}.ffn.Wd"] = f"{idx}.3.Wd"
    if model.head is not None:
        out["params.lm_head.kernel"] = "head"
    return out


def from_jax_pytree(model: nn.TransformerLM, tree, strict: bool = True) -> None:
    """从 JAX/Flax 风格嵌套 pytree 或点分扁平字典载入自研模型。"""
    if isinstance(tree, dict) and "params" not in tree:
        # 允许直接传 params 子树或扁平点分键
        if any("." in str(k) for k in tree.keys()):
            flat = {str(k): _to_ndarray(v) for k, v in tree.items()}
        else:
            flat = _flatten_pytree({"params": tree})
    else:
        flat = _flatten_pytree(tree)
    expected = _jax_flat_map(model)
    if strict:
        missing = [k for k in expected if k not in flat]
        unexpected = [k for k in flat if k not in expected]
        if missing or unexpected:
            raise ValueError(f"jax pytree 不匹配: missing={missing}, unexpected={unexpected}")
    params = dict(model.parameters())
    for key, self_name in expected.items():
        if key not in flat:
            continue
        target = params[self_name]
        arr = flat[key]
        if arr.shape != target.data.shape:
            if strict:
                raise ValueError(f"参数 {key} 形状不匹配: tree={arr.shape}, model={target.data.shape}")
            continue
        target.data[...] = arr


class TorchCompatBackend(NumpyBackend):
    """纯 NumPy 实现的 PyTorch 兼容后端：无需本地安装 torch。"""

    name = "torch_compat"
    device = "cpu(numpy-compat)"

    def torch_state_dict(self, dtype=np.float32) -> Dict[str, np.ndarray]:
        return to_torch_state_dict(self.model, dtype=dtype)

    def load_torch_state_dict(self, state: Dict[str, object], strict: bool = True) -> None:
        from_torch_state_dict(self.model, state, strict=strict)

    def save_torch_compat(self, path: str, metadata: Optional[dict] = None) -> str:
        return save_torch_state_dict_npz(path, self.model, metadata=metadata)

    def describe(self) -> dict:
        info = super().describe()
        info.update({"compat": "torch_state_dict", "requires_torch": False,
                     "mode": "self_developed_numpy_compat"})
        return info


class JaxCompatBackend(NumpyBackend):
    """纯 NumPy 实现的 JAX/Flax 兼容后端：无需本地安装 jax。"""

    name = "jax_compat"
    device = "cpu(numpy-compat)"

    def jax_pytree(self, dtype=np.float32) -> dict:
        return to_jax_pytree(self.model, dtype=dtype)

    def load_jax_pytree(self, tree, strict: bool = True) -> None:
        from_jax_pytree(self.model, tree, strict=strict)

    def describe(self) -> dict:
        info = super().describe()
        info.update({"compat": "jax_pytree", "requires_jax": False,
                     "mode": "self_developed_numpy_compat"})
        return info


__all__ = [
    "torch_key_map", "to_torch_state_dict", "from_torch_state_dict",
    "save_torch_state_dict_npz", "load_torch_state_dict_npz",
    "to_jax_pytree", "from_jax_pytree",
    "TorchCompatBackend", "JaxCompatBackend",
]