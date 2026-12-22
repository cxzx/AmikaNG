"""CLIP 风格预训练视觉编码器适配（纯 NumPy 推理，可选权重）。

* 实现 OpenAI CLIP ViT 视觉塔的标准推理结构：
  patch conv -> class token + positional embedding -> ln_pre ->
  N 层双向 Transformer block（LN/Attention/MLP，预归一化）-> ln_post -> class pooled -> proj；
* 支持读取 ``.safetensors``（纯 Python 解析，不依赖 safetensors 包）与 ``.npz`` 权重；
* 兼容 OpenAI CLIP（``visual.transformer.resblocks.N...``）与 OpenCLIP
  （``visual.patch_embedding`` / ``mlp.c_fc``）等常见键名；
* 本模块不内置、不联网下载预训练权重：用户通过 ``weights_path`` 或环境变量
  ``AMIKA_CLIP_WEIGHTS`` 提供权重；没有权重时如实报告不可用；
* 无反向传播，仅作为冻结视觉特征提取器；输出可直接送入自研
  ``MultimodalTransformerLM`` 的 image 分支（若输出 token 序列则取 ``return_tokens=True``）。
"""
from __future__ import annotations

import json
import os
import struct
from typing import Dict, Optional, Tuple

import numpy as np

CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float64)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float64)

_DTYPE_MAP = {
    "F16": np.float16, "F32": np.float32, "F64": np.float64,
    "I8": np.int8, "I16": np.int16, "I32": np.int32, "I64": np.int64,
    "U8": np.uint8, "U16": np.uint16, "U32": np.uint32, "U64": np.uint64,
    "BOOL": np.bool_,
}


def load_safetensors(path: str) -> Dict[str, np.ndarray]:
    """纯 Python 读取 .safetensors（支持 F32/F16/F64/I32/I64/U8/BOOL 等）。"""
    with open(path, "rb") as f:
        raw = f.read()
    if len(raw) < 8:
        raise ValueError("safetensors 文件过短")
    header_len = struct.unpack("<Q", raw[:8])[0]
    header = json.loads(raw[8:8 + header_len].decode("utf-8"))
    body = raw[8 + header_len:]
    out: Dict[str, np.ndarray] = {}
    for name, info in header.items():
        if name == "__metadata__":
            continue
        dtype_key = info.get("dtype")
        if dtype_key not in _DTYPE_MAP:
            raise ValueError(f"不支持的 safetensors dtype: {dtype_key} ({name})")
        dtype = _DTYPE_MAP[dtype_key]
        shape = tuple(int(x) for x in info["shape"])
        start, end = int(info["data_offsets"][0]), int(info["data_offsets"][1])
        arr = np.frombuffer(body[start:end], dtype=dtype).reshape(shape)
        out[name] = arr.astype(np.float64) if np.issubdtype(dtype, np.floating) else arr.copy()
    return out


def load_weight_file(path: str) -> Dict[str, np.ndarray]:
    if path.lower().endswith(".safetensors"):
        return load_safetensors(path)
    with np.load(path, allow_pickle=False) as z:
        return {k: np.asarray(z[k], dtype=np.float64) for k in z.files}


def _normalize_clip_keys(raw: Dict[str, np.ndarray]) -> Dict[str, np.ndarray]:
    """剥离常见前缀并统一 OpenAI CLIP / OpenCLIP 命名。"""
    out: Dict[str, np.ndarray] = {}
    for key, val in raw.items():
        k = key
        for prefix in ("module.", "vision_model.", "vision_tower."):
            if k.startswith(prefix):
                k = k[len(prefix):]
        if k.startswith("visual."):
            k = k[len("visual."):]
        k = k.replace("transformer.resblocks.", "blocks.")
        k = k.replace(".attn.in_proj_weight", ".attn.in_proj_weight")
        k = k.replace(".mlp.c.fc1.", ".mlp.fc1.")
        k = k.replace(".mlp.c.fc2.", ".mlp.fc2.")
        k = k.replace(".mlp.c_fc.", ".mlp.fc1.")
        k = k.replace(".mlp.c_proj.", ".mlp.fc2.")
        if k.endswith("patch_embedding.weight"):
            k = "conv1.weight"
        elif k.endswith("patch_embedding.bias"):
            k = "conv1.bias"
        elif k == "class_embedding":
            k = "class_embedding"
        elif k == "positional_embedding":
            k = "positional_embedding"
        out[k] = np.asarray(val, dtype=np.float64)
    return out


def _layer_norm(x: np.ndarray, weight: np.ndarray, bias: np.ndarray, eps: float = 1e-5) -> np.ndarray:
    mean = x.mean(axis=-1, keepdims=True)
    var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
    return (x - mean) / np.sqrt(var + eps) * weight + bias


def _softmax(x: np.ndarray, axis: int = -1) -> np.ndarray:
    m = np.max(x, axis=axis, keepdims=True)
    e = np.exp(x - m)
    return e / np.sum(e, axis=axis, keepdims=True)


def _gelu(x: np.ndarray) -> np.ndarray:
    c = np.sqrt(2.0 / np.pi)
    return 0.5 * x * (1.0 + np.tanh(c * (x + 0.044715 * x ** 3)))


class CLIPVisionEncoder:
    """CLIP ViT 视觉塔（NumPy 推理版）。"""

    def __init__(self, weights: Dict[str, np.ndarray], width: int, layers: int, heads: int,
                 patch_size: int, grid_size: Tuple[int, int], mlp_dim: int,
                 out_dim: Optional[int] = None, image_channels: int = 3,
                 image_mean: Optional[np.ndarray] = None,
                 image_std: Optional[np.ndarray] = None) -> None:
        self.w = _normalize_clip_keys(weights)
        self.width = int(width)
        self.layers = int(layers)
        self.heads = int(heads)
        self.patch_size = int(patch_size)
        self.grid_size = (int(grid_size[0]), int(grid_size[1]))
        self.mlp_dim = int(mlp_dim)
        self.out_dim = out_dim
        self.image_channels = int(image_channels)
        if image_mean is None:
            image_mean = CLIP_MEAN if image_channels == 3 else np.zeros(image_channels)
        if image_std is None:
            image_std = CLIP_STD if image_channels == 3 else np.ones(image_channels)
        self.image_mean = np.asarray(image_mean, dtype=np.float64)
        self.image_std = np.asarray(image_std, dtype=np.float64)
        self._validate_weights()

    # ---- 构建 ----
    @classmethod
    def from_pretrained(cls, weights_path: Optional[str] = None, heads: int = 12,
                        key_prefix: str = "", **overrides) -> "CLIPVisionEncoder":
        path = weights_path or os.environ.get("AMIKA_CLIP_WEIGHTS", "")
        if not path:
            raise FileNotFoundError(
                "未提供 CLIP 预训练权重路径；请设置 weights_path 或环境变量 AMIKA_CLIP_WEIGHTS"
            )
        raw = load_weight_file(path)
        if key_prefix:
            raw = {k[len(key_prefix):] if k.startswith(key_prefix) else k: v for k, v in raw.items()}
        w = _normalize_clip_keys(raw)
        required = ["class_embedding", "positional_embedding", "conv1.weight",
                    "ln_pre.weight", "ln_pre.bias", "ln_post.weight", "ln_post.bias"]
        missing = [k for k in required if k not in w]
        if missing:
            raise ValueError(f"CLIP 权重缺少必要键: {missing}")
        width = int(w["class_embedding"].shape[0])
        patch_weight = w["conv1.weight"]
        patch_size = int(patch_weight.shape[2])
        image_channels = int(patch_weight.shape[1])
        n_pos = int(w["positional_embedding"].shape[0]) - 1
        side = int(round(np.sqrt(n_pos)))
        if side * side != n_pos:
            raise ValueError(f"positional_embedding token 数 {n_pos} 不是完全平方数")
        grid = overrides.pop("grid_size", (side, side))
        layer_ids = sorted({int(k.split(".")[1]) for k in w
                            if k.startswith("blocks.") and k.split(".")[1].isdigit()})
        layers = int(overrides.pop("layers", len(layer_ids)))
        fc1_key = next((f"blocks.{i}.mlp.fc1.weight" for i in range(layers)
                        if f"blocks.{i}.mlp.fc1.weight" in w), None)
        if fc1_key is None:
            raise ValueError("CLIP 权重缺少 MLP 层")
        mlp_dim = int(w[fc1_key].shape[0])
        proj = w.get("proj")
        out_dim = int(overrides.pop("out_dim", proj.shape[1] if proj is not None else width))
        return cls(w, width=width, layers=layers, heads=int(overrides.pop("heads", heads)),
                   patch_size=patch_size, grid_size=grid, mlp_dim=mlp_dim,
                   out_dim=out_dim, image_channels=image_channels, **overrides)

    def _validate_weights(self) -> None:
        d = self.width
        need = {
            "class_embedding": (d,),
            "positional_embedding": (self.grid_size[0] * self.grid_size[1] + 1, d),
            "conv1.weight": (d, self.image_channels, self.patch_size, self.patch_size),
            "ln_pre.weight": (d,), "ln_pre.bias": (d,),
            "ln_post.weight": (d,), "ln_post.bias": (d,),
        }
        for i in range(self.layers):
            p = f"blocks.{i}"
            need.update({
                f"{p}.ln_1.weight": (d,), f"{p}.ln_1.bias": (d,),
                f"{p}.attn.in_proj_weight": (3 * d, d), f"{p}.attn.in_proj_bias": (3 * d,),
                f"{p}.attn.out_proj.weight": (d, d), f"{p}.attn.out_proj.bias": (d,),
                f"{p}.ln_2.weight": (d,), f"{p}.ln_2.bias": (d,),
                f"{p}.mlp.fc1.weight": (self.mlp_dim, d), f"{p}.mlp.fc1.bias": (self.mlp_dim,),
                f"{p}.mlp.fc2.weight": (d, self.mlp_dim), f"{p}.mlp.fc2.bias": (d,),
            })
        for key, shape in need.items():
            if key not in self.w:
                raise ValueError(f"CLIP 权重缺少键: {key}")
            if tuple(self.w[key].shape) != shape:
                raise ValueError(f"CLIP 权重 {key} 形状不符: {self.w[key].shape} != {shape}")

    # ---- 推理 ----
    def _patch_embed(self, image: np.ndarray) -> np.ndarray:
        x = np.asarray(image, dtype=np.float64)
        b, h, w, c = x.shape
        p = self.patch_size
        if h != self.grid_size[0] * p or w != self.grid_size[1] * p:
            raise ValueError(
                f"输入图像尺寸 {(h, w)} 与 patch 网格要求 "
                f"{(self.grid_size[0] * p, self.grid_size[1] * p)} 不一致"
            )
        gh, gw = self.grid_size
        patches = x.reshape(b, gh, p, gw, p, c).transpose(0, 1, 3, 2, 4, 5).reshape(b, gh * gw, p * p * c)
        weight = self.w["conv1.weight"].transpose(0, 2, 3, 1).reshape(self.width, p * p * c)
        bias = self.w.get("conv1.bias", np.zeros(self.width))
        return patches @ weight.T + bias

    def forward_tokens(self, image: np.ndarray, apply_preprocess: bool = True) -> np.ndarray:
        """返回全部 token 序列 (B, N+1, D)（含 class token）。"""
        x = np.asarray(image, dtype=np.float64)
        if x.ndim == 3:
            x = x[None, :, :, :]
        if x.ndim != 4:
            raise ValueError("image 形状应为 (B,H,W,C)")
        if apply_preprocess:
            x = (x - self.image_mean.reshape(1, 1, 1, -1)) / self.image_std.reshape(1, 1, 1, -1)
        b = x.shape[0]
        patches = self._patch_embed(x)
        cls = np.repeat(self.w["class_embedding"][None, None, :], b, axis=0)
        tokens = np.concatenate([cls, patches], axis=1)
        tokens = tokens + self.w["positional_embedding"][None, : tokens.shape[1], :]
        tokens = _layer_norm(tokens, self.w["ln_pre.weight"], self.w["ln_pre.bias"])
        d = self.width
        h = self.heads
        hd = d // h
        scale = 1.0 / np.sqrt(hd)
        for i in range(self.layers):
            p = f"blocks.{i}"
            # Attention（双向，无因果 mask）
            a = _layer_norm(tokens, self.w[f"{p}.ln_1.weight"], self.w[f"{p}.ln_1.bias"])
            qkv = a @ self.w[f"{p}.attn.in_proj_weight"].T + self.w[f"{p}.attn.in_proj_bias"]
            q, k, v = np.split(qkv, 3, axis=-1)
            q = q.reshape(b, -1, h, hd).transpose(0, 2, 1, 3)
            k = k.reshape(b, -1, h, hd).transpose(0, 2, 1, 3)
            v = v.reshape(b, -1, h, hd).transpose(0, 2, 1, 3)
            scores = (q @ k.transpose(0, 1, 3, 2)) * scale
            probs = _softmax(scores, axis=-1)
            attn = (probs @ v).transpose(0, 2, 1, 3).reshape(b, -1, d)
            attn = attn @ self.w[f"{p}.attn.out_proj.weight"].T + self.w[f"{p}.attn.out_proj.bias"]
            tokens = tokens + attn
            # MLP
            m = _layer_norm(tokens, self.w[f"{p}.ln_2.weight"], self.w[f"{p}.ln_2.bias"])
            m = _gelu(m @ self.w[f"{p}.mlp.fc1.weight"].T + self.w[f"{p}.mlp.fc1.bias"])
            m = m @ self.w[f"{p}.mlp.fc2.weight"].T + self.w[f"{p}.mlp.fc2.bias"]
            tokens = tokens + m
        return _layer_norm(tokens, self.w["ln_post.weight"], self.w["ln_post.bias"])

    def encode(self, image: np.ndarray, apply_preprocess: bool = True,
               return_tokens: bool = False) -> np.ndarray:
        """返回图像投影嵌入 (B,out_dim)；return_tokens=True 返回主干 token (B,N+1,D)。"""
        tokens = self.forward_tokens(image, apply_preprocess=apply_preprocess)
        if return_tokens:
            return tokens
        pooled = tokens[:, 0, :]
        proj = self.w.get("proj")
        if proj is not None:
            pooled = pooled @ proj
        return pooled

    def describe(self) -> dict:
        return {
            "type": "CLIPVisionEncoder", "width": self.width, "layers": self.layers,
            "heads": self.heads, "patch_size": self.patch_size,
            "grid_size": self.grid_size, "out_dim": self.out_dim,
            "image_channels": self.image_channels, "pretrained_weights_loaded": True,
        }


def clip_status(weights_path: Optional[str] = None) -> dict:
    """如实报告 CLIP 预训练权重状态；本程序不内置、不联网下载权重。"""
    path = weights_path or os.environ.get("AMIKA_CLIP_WEIGHTS", "")
    exists = bool(path) and os.path.isfile(path)
    return {
        "bundled_pretrained_weights": False,
        "network_download": False,
        "weights_path": path,
        "available": exists,
        "note": ("已找到用户提供的 CLIP 权重文件，可通过 CLIPVisionEncoder.from_pretrained 加载"
                 if exists else
                 "未提供 CLIP 预训练权重；设置 weights_path 或 AMIKA_CLIP_WEIGHTS 后即可加载，"
                 "在此之前使用自研 VisionEncoder"),
    }


__all__ = [
    "CLIPVisionEncoder", "clip_status", "load_safetensors", "load_weight_file",
    "CLIP_MEAN", "CLIP_STD",
]