"""生物信号窗口读数编码器（clean-room 自研，纯标准库）。

方法来源（只借鉴公开思想，不复制第三方源码或数据）：
  https://www.brainintelli.com/research.html

设计目标：
- 把一个时间窗口内按通道组织的脉冲时间序列压缩为 4 个可解释读数：
  1) 选定通道的 log1p 脉冲数；
  2) 有放电通道比例；
  3) 脉冲时间集中度（最大时间桶占比）；
  4) 跨通道分布熵（按 log(通道数) 归一化到 0..1）。
- 用校准窗口的中位数 / 中位绝对偏差（MAD）做鲁棒归一化，再裁剪到有界范围。
- 默认标记 source_kind="simulated" 且 hardware_verified 恒为 False。

边界：
- 不依赖任何外部脉冲神经网络库、硬件 SDK 或第三方实现；
- 不声称真实生物硬件验证、意识、情绪或认知能力；
- 本模块只做离线/模拟器读数编码，不接入线上自主决策链。
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from statistics import median
from typing import Any, Iterable, Mapping, Optional, Sequence

FEATURE_NAMES: tuple[str, ...] = (
    "log_spike_count",
    "active_channel_ratio",
    "temporal_concentration",
    "cross_channel_entropy",
)
DEFAULT_TIME_BINS = 10
DEFAULT_CLIP = 4.0


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _validate_duration(duration_s: Any) -> float:
    if not _is_finite_number(duration_s) or float(duration_s) <= 0.0:
        raise ValueError("duration_s 必须是有限正数")
    return float(duration_s)


def _validate_time_bins(time_bins: Any) -> int:
    if not isinstance(time_bins, int) or isinstance(time_bins, bool) or time_bins <= 0:
        raise ValueError("time_bins 必须是正整数")
    return int(time_bins)


def _selected_channel_list(
    selected_channels: Optional[Iterable[int]], n_channels: int
) -> list[int]:
    if selected_channels is None:
        return list(range(n_channels))
    selected = list(selected_channels)
    if not selected:
        raise ValueError("selected_channels 不能为空")
    for idx in selected:
        if not isinstance(idx, int) or isinstance(idx, bool) or not (0 <= idx < n_channels):
            raise ValueError(f"selected_channels 越界: {idx!r} (n_channels={n_channels})")
    return sorted(set(selected))


def extract_biosignal_readout(
    channels: Sequence[Sequence[float]],
    *,
    duration_s: float = 1.0,
    time_bins: int = DEFAULT_TIME_BINS,
    selected_channels: Optional[Iterable[int]] = None,
) -> dict[str, Any]:
    """从单窗口脉冲时间序列提取 4 个原始读数。

    ``channels[i]`` 是第 i 个通道在窗口内的脉冲时刻（秒）。窗口约定为
    ``[0, duration_s)``；窗口外或负数时刻被忽略并记入 ignored_out_of_window。
    """
    duration = _validate_duration(duration_s)
    bins = _validate_time_bins(time_bins)
    if channels is None or isinstance(channels, (str, bytes)):
        raise ValueError("channels 必须是按通道组织的脉冲时间序列")
    channel_list = list(channels)
    if not channel_list:
        raise ValueError("channels 至少需要 1 个通道")
    selected = _selected_channel_list(selected_channels, len(channel_list))

    counts: list[int] = []
    bin_counts = [0] * bins
    ignored = 0
    for ch in channel_list:
        if ch is None or isinstance(ch, (str, bytes)):
            raise ValueError("每个通道必须是脉冲时刻序列")
        count = 0
        for raw_t in ch:
            if not _is_finite_number(raw_t):
                raise ValueError(f"脉冲时刻必须为有限数值: {raw_t!r}")
            t = float(raw_t)
            if 0.0 <= t < duration:
                count += 1
                bin_idx = min(int(t / duration * bins), bins - 1)
                bin_counts[bin_idx] += 1
            else:
                ignored += 1
        counts.append(count)

    n_channels = len(counts)
    total_spikes = sum(counts)
    selected_spikes = sum(counts[i] for i in selected)
    active_channels = sum(1 for c in counts if c > 0)
    active_ratio = active_channels / n_channels
    concentration = (max(bin_counts) / total_spikes) if total_spikes > 0 else 0.0

    entropy = 0.0
    if total_spikes > 0 and n_channels > 1:
        h = 0.0
        for c in counts:
            if c > 0:
                p = c / total_spikes
                h -= p * math.log(p)
        entropy = h / math.log(n_channels)
    entropy = max(0.0, min(1.0, entropy))

    features = {
        "log_spike_count": math.log1p(selected_spikes),
        "active_channel_ratio": float(active_ratio),
        "temporal_concentration": float(concentration),
        "cross_channel_entropy": float(entropy),
    }
    return {
        "features": features,
        "raw_vector": [features[name] for name in FEATURE_NAMES],
        "n_channels": n_channels,
        "n_spikes": total_spikes,
        "selected_spike_count": selected_spikes,
        "ignored_out_of_window": ignored,
        "duration_s": duration,
        "time_bins": bins,
        "selected_channels": selected,
    }


def _feature_mapping(item: Mapping[str, Any]) -> Mapping[str, Any]:
    if not isinstance(item, Mapping):
        raise ValueError("校准输入必须是读数或特征映射")
    if isinstance(item.get("features"), Mapping):
        return item["features"]
    if isinstance(item.get("features_raw"), Mapping):
        return item["features_raw"]
    return item


def _validate_feature_mapping(features: Mapping[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for name in FEATURE_NAMES:
        value = features.get(name)
        if not _is_finite_number(value):
            raise ValueError(f"特征缺失或非有限: {name}")
        out[name] = float(value)
    return out


@dataclass(frozen=True)
class RobustCalibrator:
    """按特征做 median/MAD 校准，并把归一化结果裁剪到 [-clip, +clip]。"""

    centers: tuple[float, ...] = (0.0,) * len(FEATURE_NAMES)
    scales: tuple[float, ...] = (1.0,) * len(FEATURE_NAMES)
    clip: float = DEFAULT_CLIP
    fitted: bool = False

    def __post_init__(self) -> None:
        if len(self.centers) != len(FEATURE_NAMES) or len(self.scales) != len(FEATURE_NAMES):
            raise ValueError("centers/scales 长度必须等于特征数")
        if not _is_finite_number(self.clip) or float(self.clip) <= 0.0:
            raise ValueError("clip 必须是有限正数")
        for value in (*self.centers, *self.scales):
            if not _is_finite_number(value):
                raise ValueError("centers/scales 必须为有限数值")
        for scale in self.scales:
            if float(scale) <= 0.0:
                raise ValueError("scales 必须为正数")

    @classmethod
    def fit(
        cls,
        readouts: Iterable[Any],
        *,
        clip: float = DEFAULT_CLIP,
        fallback_scale: float = 1.0,
    ) -> "RobustCalibrator":
        if not _is_finite_number(clip) or float(clip) <= 0.0:
            raise ValueError("clip 必须是有限正数")
        if not _is_finite_number(fallback_scale) or float(fallback_scale) <= 0.0:
            raise ValueError("fallback_scale 必须是有限正数")
        rows = []
        for item in readouts:
            if isinstance(item, Mapping):
                features = _feature_mapping(item)
            else:
                raise ValueError("校准样本必须是包含读数值的映射")
            rows.append(_validate_feature_mapping(features))
        if not rows:
            raise ValueError("至少需要 1 个校准窗口")

        centers: list[float] = []
        scales: list[float] = []
        for name in FEATURE_NAMES:
            values = [row[name] for row in rows]
            center = float(median(values))
            deviations = [abs(v - center) for v in values]
            mad = float(median(deviations))
            scale = mad if mad > 1e-12 else float(fallback_scale)
            centers.append(center)
            scales.append(scale)
        return cls(
            centers=tuple(centers),
            scales=tuple(scales),
            clip=float(clip),
            fitted=True,
        )

    def normalize(self, readout_or_features: Any) -> dict[str, float]:
        if not self.fitted:
            raise RuntimeError("calibrator_not_fitted: 请先拟合校准器")
        features = _validate_feature_mapping(_feature_mapping(readout_or_features))
        out: dict[str, float] = {}
        bound = float(self.clip)
        for idx, name in enumerate(FEATURE_NAMES):
            value = (features[name] - self.centers[idx]) / self.scales[idx]
            out[name] = max(-bound, min(bound, float(value)))
        return out

    def normalize_vector(self, readout_or_features: Any) -> list[float]:
        features = self.normalize(readout_or_features)
        return [features[name] for name in FEATURE_NAMES]

    def to_dict(self) -> dict[str, Any]:
        return {
            "centers": {name: self.centers[i] for i, name in enumerate(FEATURE_NAMES)},
            "scales": {name: self.scales[i] for i, name in enumerate(FEATURE_NAMES)},
            "clip": float(self.clip),
            "fitted": bool(self.fitted),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RobustCalibrator":
        if not isinstance(data, Mapping):
            raise ValueError("calibrator 数据必须是映射")
        centers_map = data.get("centers", {})
        scales_map = data.get("scales", {})
        if not isinstance(centers_map, Mapping) or not isinstance(scales_map, Mapping):
            raise ValueError("centers/scales 必须是特征名到数值的映射")
        centers = tuple(float(centers_map.get(name, 0.0)) for name in FEATURE_NAMES)
        scales = tuple(float(scales_map.get(name, 1.0)) for name in FEATURE_NAMES)
        return cls(
            centers=centers,
            scales=scales,
            clip=float(data.get("clip", DEFAULT_CLIP)),
            fitted=bool(data.get("fitted", True)),
        )


class BiosignalReadoutEncoder:
    """单窗口读数编码器；默认标记为模拟来源，不冒充真实硬件。"""

    def __init__(
        self,
        *,
        duration_s: float = 1.0,
        time_bins: int = DEFAULT_TIME_BINS,
        selected_channels: Optional[Iterable[int]] = None,
        clip: float = DEFAULT_CLIP,
        source_kind: str = "simulated",
        calibrator: Optional[RobustCalibrator] = None,
    ) -> None:
        self.duration_s = _validate_duration(duration_s)
        self.time_bins = _validate_time_bins(time_bins)
        self.selected_channels = (
            None if selected_channels is None else list(selected_channels)
        )
        if not _is_finite_number(clip) or float(clip) <= 0.0:
            raise ValueError("clip 必须是有限正数")
        self.clip = float(clip)
        if not isinstance(source_kind, str) or not source_kind.strip():
            raise ValueError("source_kind 必须是非空字符串")
        self.source_kind = source_kind.strip()
        self.calibrator = calibrator or RobustCalibrator(clip=self.clip, fitted=False)

    @property
    def calibrated(self) -> bool:
        return bool(self.calibrator.fitted)

    def encode_window(
        self,
        channels: Sequence[Sequence[float]],
        *,
        calibrate: bool = True,
    ) -> dict[str, Any]:
        readout = extract_biosignal_readout(
            channels,
            duration_s=self.duration_s,
            time_bins=self.time_bins,
            selected_channels=self.selected_channels,
        )
        normalized: Optional[dict[str, float]] = None
        normalized_vector: Optional[list[float]] = None
        if calibrate:
            if not self.calibrated:
                raise RuntimeError(
                    "calibrator_not_fitted: 先调用 fit_calibration / calibrate_from_windows，"
                    "或显式传入 calibrate=False"
                )
            normalized = self.calibrator.normalize(readout["features"])
            normalized_vector = [normalized[name] for name in FEATURE_NAMES]
        return {
            "feature_names": list(FEATURE_NAMES),
            "features_raw": dict(readout["features"]),
            "features_normalized": normalized,
            "raw_vector": list(readout["raw_vector"]),
            "normalized_vector": normalized_vector,
            "calibrated": bool(calibrate),
            "source_kind": self.source_kind,
            "hardware_verified": False,
            "n_channels": readout["n_channels"],
            "n_spikes": readout["n_spikes"],
            "selected_spike_count": readout["selected_spike_count"],
            "ignored_out_of_window": readout["ignored_out_of_window"],
            "duration_s": readout["duration_s"],
            "time_bins": readout["time_bins"],
            "selected_channels": list(readout["selected_channels"]),
        }

    def fit_calibration(self, readouts: Iterable[Any]) -> RobustCalibrator:
        """用一组已提取读数或特征映射拟合 median/MAD 校准器。"""
        self.calibrator = RobustCalibrator.fit(readouts, clip=self.clip)
        return self.calibrator

    def calibrate_from_windows(
        self, windows: Iterable[Sequence[Sequence[float]]]
    ) -> RobustCalibrator:
        """直接从一组原始窗口拟合校准器（不要求先手工提取读数）。"""
        raw_readouts = [
            extract_biosignal_readout(
                window,
                duration_s=self.duration_s,
                time_bins=self.time_bins,
                selected_channels=self.selected_channels,
            )
            for window in windows
        ]
        if not raw_readouts:
            raise ValueError("至少需要 1 个校准窗口")
        self.calibrator = RobustCalibrator.fit(raw_readouts, clip=self.clip)
        return self.calibrator

    def to_dict(self) -> dict[str, Any]:
        return {
            "duration_s": self.duration_s,
            "time_bins": self.time_bins,
            "selected_channels": self.selected_channels,
            "clip": self.clip,
            "source_kind": self.source_kind,
            "hardware_verified": False,
            "calibrator": self.calibrator.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BiosignalReadoutEncoder":
        if not isinstance(data, Mapping):
            raise ValueError("encoder 数据必须是映射")
        calibrator_data = data.get("calibrator")
        calibrator = (
            RobustCalibrator.from_dict(calibrator_data)
            if isinstance(calibrator_data, Mapping)
            else None
        )
        return cls(
            duration_s=float(data.get("duration_s", 1.0)),
            time_bins=int(data.get("time_bins", DEFAULT_TIME_BINS)),
            selected_channels=data.get("selected_channels"),
            clip=float(data.get("clip", DEFAULT_CLIP)),
            source_kind=str(data.get("source_kind", "simulated")),
            calibrator=calibrator,
        )
