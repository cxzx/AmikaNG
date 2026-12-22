"""兼容薄入口：实时音频采集实现已并入 NumPy 主核 ``amika_ng.selfmodel.ears``。"""
from __future__ import annotations

from ..selfmodel.ears import (
    TARGET_RATE, CaptureError, CaptureUnavailable, AudioDevice,
    ensure_com_initialized, list_input_devices, list_loopback_devices,
    select_device, device_summary, _resample_pcm16, float_frames_to_pcm16,
    capture_mic_blocks, capture_loopback_blocks, capture_wasapi_blocks, capture_blocks,
)

__all__ = [
    "TARGET_RATE", "CaptureError", "CaptureUnavailable", "AudioDevice",
    "ensure_com_initialized", "list_input_devices", "list_loopback_devices",
    "select_device", "device_summary", "float_frames_to_pcm16",
    "capture_mic_blocks", "capture_loopback_blocks", "capture_wasapi_blocks", "capture_blocks",
]