"""自研纯 NumPy 数据增强：图像随机裁剪/翻转/颜色抖动 + 文本同义词替换与插词。

方法来源：《多模态大模型：从理论到实践》第 12 章提到"文本随机插入同义词/新词、图像随机裁剪/翻转/颜色变换"
可形成多样化增强数据。**只采用这一思想，不采用书中任何框架代码**：这里没有任何 nn/optimizer/DataLoader，
只用 NumPy 做像素与序列操作，输入输出都是 ndarray。

设计约束：
- 输入图像 HxWxC，取值范围 [0,1]；输出同形状，保证可以直接喂给自研编码器。
- 文本增强只改写"值"不改"标签"：同义色名/同义形名在外部映射表里给定，避免把语义改错。
- 所有随机性都走传入的 np.random.Generator，保证可复现。
"""
from __future__ import annotations

from typing import Callable, Optional

import numpy as np


def random_flip(img: np.ndarray, rng: np.random.Generator, p: float = 0.5) -> np.ndarray:
    """左右翻转（形状块翻转后，形状语义仍成立；颜色不变）。"""
    if rng.random() >= p:
        return img
    return img[:, ::-1, :].copy()


def random_crop_shift(img: np.ndarray, rng: np.random.Generator, max_shift: int = 1) -> np.ndarray:
    """随机平移（用边缘填充代替裁剪，保证输出尺寸不变）。"""
    if max_shift <= 0:
        return img
    dy = int(rng.integers(-max_shift, max_shift + 1))
    dx = int(rng.integers(-max_shift, max_shift + 1))
    if dy == 0 and dx == 0:
        return img
    out = np.full_like(img, float(np.median(img)))
    h, w = img.shape[:2]
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = img[ys, xs]
    return out


def color_jitter(img: np.ndarray, rng: np.random.Generator, strength: float = 0.08) -> np.ndarray:
    """整体亮度/对比度微扰 + 每通道小偏移，模拟拍摄条件差异。"""
    gain = 1.0 + float(rng.uniform(-strength, strength))
    bias = float(rng.uniform(-strength / 2, strength / 2))
    out = img * gain + bias
    out = out + rng.uniform(-strength / 2, strength / 2, size=(1, 1, img.shape[-1]))
    return np.clip(out, 0.0, 1.0)


def add_noise(img: np.ndarray, rng: np.random.Generator, sigma: float = 0.03) -> np.ndarray:
    return np.clip(img + rng.normal(0.0, sigma, size=img.shape), 0.0, 1.0)


def augment_image(img: np.ndarray, rng: np.random.Generator, *, max_shift: int = 1,
                  jitter: float = 0.08, noise: float = 0.03) -> np.ndarray:
    """组合增强：平移 → 翻转 → 颜色抖动 → 噪声。"""
    out = random_crop_shift(img, rng, max_shift=max_shift)
    out = random_flip(out, rng)
    out = color_jitter(out, rng, strength=jitter)
    out = add_noise(out, rng, sigma=noise)
    return out.astype(img.dtype, copy=False)


def augment_batch(imgs: np.ndarray, rng: np.random.Generator, copies: int = 1, **kwargs) -> np.ndarray:
    """把一批图扩成 copies 份增强版本，拼在最后返回（同标签）。"""
    if copies <= 0:
        return imgs
    chunks = [imgs]
    chunks += [np.stack([augment_image(im, rng, **kwargs) for im in imgs]) for _ in range(copies)]
    return np.concatenate(chunks, axis=0)


def swap_tokens(seq: np.ndarray, rng: np.random.Generator, swaps: dict[int, int],
                p: float = 0.5, pad_id: int = 0) -> np.ndarray:
    """按映射表做同义词替换（只替换表里给出的 id，pad 不动）。"""
    if not swaps:
        return seq
    out = seq.copy()
    for i, tok in enumerate(seq):
        if int(tok) == pad_id:
            continue
        if rng.random() < p and int(tok) in swaps:
            out[i] = swaps[int(tok)]
    return out


def insert_token(seq: np.ndarray, rng: np.random.Generator, token_id: int,
                 p: float = 0.3, pad_id: int = 0) -> np.ndarray:
    """在序列里已有位置随机插入一个词（插词增强），不写进 pad 区。"""
    if rng.random() >= p:
        return seq
    filled = np.flatnonzero(seq != pad_id)
    if filled.size == 0:
        return seq
    pos = int(filled[int(rng.integers(0, filled.size))])
    out = seq.copy()
    out[pos] = token_id
    return out


def augment_texts(texts: np.ndarray, rng: np.random.Generator, *, swaps: dict[int, int],
                  insert_id: Optional[int] = None, p_swap: float = 0.5,
                  p_insert: float = 0.3, pad_id: int = 0) -> np.ndarray:
    out = np.stack([swap_tokens(t, rng, swaps, p=p_swap, pad_id=pad_id) for t in texts])
    if insert_id is not None:
        out = np.stack([insert_token(t, rng, insert_id, p=p_insert, pad_id=pad_id) for t in out])
    return out


def apply_pairwise(fn: Callable[[np.ndarray], np.ndarray], imgs: np.ndarray) -> np.ndarray:
    """把单图函数作用到整批（便于在评测里复用同一扰动做对照）。"""
    return np.stack([fn(im) for im in imgs])


def block_blur(img: np.ndarray, factor: int = 2) -> np.ndarray:
    """块平均降采样再放大（模拟低分辨率/压缩），factor 为块边长。"""
    if factor <= 1:
        return img
    h, w = img.shape[:2]
    hh, ww = h // factor * factor, w // factor * factor
    core = img[:hh, :ww]
    hb, wb = hh // factor, ww // factor
    blocks = core.reshape(hb, factor, wb, factor, -1).mean(axis=(1, 3))
    up = np.repeat(np.repeat(blocks, factor, axis=0), factor, axis=1)
    out = img.copy()
    out[:hh, :ww] = up
    return out


def occlude(img: np.ndarray, rng: np.random.Generator, size: int = 2, p: float = 0.6) -> np.ndarray:
    """随机贴一块遮挡（模拟物体局部被挡住）。"""
    if rng.random() >= p:
        return img
    h, w = img.shape[:2]
    size = min(size, h, w)
    y = int(rng.integers(0, h - size + 1))
    x = int(rng.integers(0, w - size + 1))
    out = img.copy()
    out[y:y + size, x:x + size] = float(np.median(img))
    return out