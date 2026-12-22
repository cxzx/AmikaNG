"""兼容薄入口：视觉采集与画面理解实现已并入 NumPy 主核 ``amika_ng.selfmodel.eye_capture``。"""
from __future__ import annotations

from .selfmodel.eye_capture import (
    VisionError, VisionUnavailable, ImageFrame, COLOR_NAMES, _nearest_color,
    capture_screen, _guid, _mfcall, _mf_release, _hr_ok, _MF, MF_VERSION,
    MFSTARTUP_LITE, GUID_SOURCE_TYPE, GUID_VIDCAP, GUID_FRIENDLY_NAME,
    GUID_MT_MAJOR_TYPE, GUID_MT_SUBTYPE, GUID_MEDIATYPE_VIDEO, GUID_RGB32,
    GUID_FRAME_SIZE, GUID_READER_VIDEO_PROCESSING, MF_FIRST_VIDEO_STREAM,
    _cv2, list_cameras, CameraGrabber, _np, analyze_frame, motion_score,
    describe_stats, VisionModule, status,
)

__all__ = [
    "VisionError", "VisionUnavailable", "ImageFrame", "COLOR_NAMES",
    "capture_screen", "list_cameras", "CameraGrabber", "analyze_frame",
    "motion_score", "describe_stats", "VisionModule", "status",
]