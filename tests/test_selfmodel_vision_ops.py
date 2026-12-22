import amika_ng  # noqa: F401  # 先加载项目私有 numpy
import numpy as np
import pytest

from amika_ng.selfmodel.vision_ops import (
    analyze_frame_rgb,
    analyze_rgb_array,
    describe_stats,
    motion_score_arrays,
    motion_score_rgb,
    nearest_color,
)


def test_vision_ops_solid_and_noise_frames():
    solid = np.full((10, 8, 3), (210, 30, 30), dtype=np.uint8)
    stats = analyze_rgb_array(solid)
    assert stats["width"] == 8 and stats["height"] == 10
    assert stats["dominant"] == "红"
    assert stats["uniform"] is True
    assert stats["contrast"] == 0.0 and stats["sharpness"] == 0.0
    assert stats["brightness"] == round((0.299 * 210 + 0.587 * 30 + 0.114 * 30) / 255.0, 3)
    assert stats["mean_rgb"] == [210, 30, 30]

    rng = np.random.RandomState(11)
    noise = rng.randint(0, 256, (20, 30, 3), dtype=np.uint8)
    nstats = analyze_rgb_array(noise)
    assert nstats["contrast"] > 0.1 and nstats["sharpness"] > 0.05
    assert nstats["uniform"] is False and nstats["dark"] is False and nstats["bright"] is False


def test_vision_ops_rgba_ignores_alpha_and_raw_bytes_match():
    rng = np.random.RandomState(12)
    rgb = rng.randint(0, 256, (12, 16, 3), dtype=np.uint8)
    rgba = np.dstack([rgb, rng.randint(0, 256, (12, 16), dtype=np.uint8)])
    assert analyze_rgb_array(rgba) == analyze_rgb_array(rgb)
    raw = rgb.tobytes()
    assert analyze_frame_rgb(raw, 16, 12) == analyze_rgb_array(rgb)
    with pytest.raises(ValueError, match="字节数"):
        analyze_frame_rgb(raw[:-1], 16, 12)
    with pytest.raises(ValueError, match="尺寸无效"):
        analyze_frame_rgb(b"", 0, 4)
    with pytest.raises(ValueError, match="形状"):
        analyze_rgb_array(np.zeros((4, 4), dtype=np.uint8))


def test_vision_ops_motion_scores():
    rng = np.random.RandomState(13)
    a = rng.randint(0, 256, (24, 32, 3), dtype=np.uint8)
    assert motion_score_arrays(a, a) == 0.0
    shifted = np.roll(a, 3, axis=1)
    score = motion_score_arrays(a, shifted)
    assert 0.0 < score <= 1.0
    assert motion_score_arrays(a, a[:, :, :3]) == 0.0
    assert motion_score_arrays(a, a[:10]) == 0.0
    assert motion_score_arrays(None, a) == 0.0
    raw = a.tobytes()
    assert motion_score_rgb(raw, raw, 32, 24) == 0.0
    assert motion_score_rgb(raw, shifted.tobytes(), 32, 24) == pytest.approx(score)
    assert motion_score_rgb(raw, raw[:-3], 32, 24) == 0.0
    assert motion_score_rgb(None, raw, 32, 24) == 0.0


def test_vision_ops_describe_and_vision_module_delegates():
    stats = analyze_rgb_array(np.full((4, 4, 3), 5, dtype=np.uint8))
    text = describe_stats(stats, motion=0.06)
    assert "很暗" in text and "明显运动" in text and "几乎纯色" in text
    bright = analyze_rgb_array(np.full((4, 4, 3), 250, dtype=np.uint8))
    assert bright["bright"] is True
    assert "偏亮" in describe_stats(bright, motion=0.0)
    assert "画面静止" in describe_stats(bright, motion=0.0)
    assert "轻微变化" in describe_stats(bright, motion=0.02)
    # 颜色命名边界
    assert nearest_color(0, 0, 0) == "黑"
    assert nearest_color(255, 255, 255) == "白"

    # 上层 vision.py 保留原入口并委托给纯 NumPy 主核
    from amika_ng import vision
    rng = np.random.RandomState(14)
    raw = rng.randint(0, 256, (12, 16, 3), dtype=np.uint8)
    f1 = vision.ImageFrame(16, 12, raw.tobytes())
    f2 = vision.ImageFrame(16, 12, np.roll(raw, 2, axis=0).tobytes())
    assert vision.analyze_frame(f1) == analyze_frame_rgb(f1.rgb, 16, 12)
    assert vision.motion_score(f1, f2) == pytest.approx(motion_score_arrays(raw, np.roll(raw, 2, axis=0)))
    assert vision.describe_stats(vision.analyze_frame(f1), 0.05) == describe_stats(
        vision.analyze_frame(f1), 0.05)