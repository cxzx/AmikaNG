"""自研数据增强（纯 NumPy）的回归测试：形状、取值范围、可复现性、语义安全。"""
from __future__ import annotations

import numpy as np

from amika_ng.selfmodel.augment import (add_noise, augment_batch, augment_image, augment_texts,
                                        block_blur, color_jitter, insert_token, occlude,
                                        random_crop_shift, random_flip, swap_tokens)


def _img(seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.clip(rng.random((8, 8, 3)) * 0.3 + 0.5, 0.0, 1.0)


def test_flip_keeps_shape_and_range():
    img = _img()
    out = random_flip(img, np.random.default_rng(1), p=1.0)
    assert out.shape == img.shape
    assert out.min() >= 0.0 and out.max() <= 1.0
    assert np.allclose(out, img[:, ::-1, :])


def test_flip_off_returns_input_values():
    img = _img()
    out = random_flip(img, np.random.default_rng(1), p=0.0)
    assert np.allclose(out, img)


def test_crop_shift_keeps_shape():
    img = _img()
    for seed in range(5):
        out = random_crop_shift(img, np.random.default_rng(seed), max_shift=1)
        assert out.shape == img.shape
        assert out.dtype == img.dtype


def test_color_jitter_and_noise_stay_in_range():
    img = _img()
    for seed in range(5):
        j = color_jitter(img, np.random.default_rng(seed), strength=0.2)
        n = add_noise(img, np.random.default_rng(seed), sigma=0.2)
        assert j.min() >= 0.0 and j.max() <= 1.0
        assert n.min() >= 0.0 and n.max() <= 1.0


def test_augment_image_is_deterministic_per_seed():
    img = _img()
    a = augment_image(img, np.random.default_rng(42))
    b = augment_image(img, np.random.default_rng(42))
    assert np.allclose(a, b)
    assert a.shape == img.shape


def test_augment_batch_copies():
    imgs = np.stack([_img(0), _img(1), _img(2)])
    out = augment_batch(imgs, np.random.default_rng(3), copies=2)
    assert out.shape[0] == 9
    assert np.allclose(out[:3], imgs)          # 原样本保留在前
    assert augment_batch(imgs, np.random.default_rng(3), copies=0).shape[0] == 3


def test_block_blur_identity_and_smoothing():
    img = _img()
    assert np.allclose(block_blur(img, factor=1), img)
    blurred = block_blur(img, factor=2)
    assert blurred.shape == img.shape
    # 块内应被抹平：同一 2x2 块四个像素相同
    assert np.allclose(blurred[0:2, 0:2], blurred[0, 0])


def test_occlude_keeps_shape_and_is_deterministic():
    img = _img()
    a = occlude(img, np.random.default_rng(5), size=2, p=1.0)
    b = occlude(img, np.random.default_rng(5), size=2, p=1.0)
    assert a.shape == img.shape and np.allclose(a, b)
    assert not np.allclose(a, img)


def test_swap_tokens_only_touches_listed_ids_and_pad():
    seq = np.array([0, 3, 7, 9, 0], dtype=np.int64)
    out = swap_tokens(seq, np.random.default_rng(0), {3: 11}, p=1.0, pad_id=0)
    assert out[1] == 11
    assert out[3] == 9              # 不在映射表里，保持
    assert out[0] == 0 and out[4] == 0  # pad 不动


def test_insert_token_writes_inside_filled_region():
    seq = np.array([0, 0, 5, 6, 0], dtype=np.int64)
    out = insert_token(seq, np.random.default_rng(1), token_id=13, p=1.0, pad_id=0)
    assert out.shape == seq.shape
    assert (out != 0).sum() == (seq != 0).sum()   # 不增加有效长度，只替换已有位


def test_augment_texts_shape_and_pad_safety():
    texts = np.array([[0, 1, 9, 0], [0, 2, 10, 0]], dtype=np.int64)
    out = augment_texts(texts, np.random.default_rng(2), swaps={1: 4, 2: 6},
                        insert_id=12, p_swap=1.0, p_insert=0.5, pad_id=0)
    assert out.shape == texts.shape
    assert out[0, 3] == 0 and out[1, 3] == 0
    assert out[0, 1] == 4 and out[1, 1] == 6