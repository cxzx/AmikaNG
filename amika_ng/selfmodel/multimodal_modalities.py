"""青龙多模态统一模态注册表（2026-12-31）。

把“视频生成”“数字人生成”正式纳入多模态体系：两者都是多模态模型的输出模态，
而不是独立于多模态之外的旁路工具。
- 输入模态（V4 已训练/门禁）：text, image, audio, video, event, depth, thermal, imu, tactile, env, physio
- 输出模态：text, image, audio, video, digital_human（数字人是视频+音频+口型/表情/动作的复合输出模态）
- grade 字段如实标注当前能力等级，禁止把原型标为 trained。
"""
from __future__ import annotations

from typing import Any

MODALITIES: list[dict[str, Any]] = [
    # ---- V4 已纳入输入的 11 类模态 ----
    {"id": "text", "name": "文本", "direction": "input/output", "grade": "trained_v4"},
    {"id": "image", "name": "图像", "direction": "input/output", "grade": "input_trained_v4; output_prototype"},
    {"id": "audio", "name": "音频/语音", "direction": "input/output", "grade": "input_trained_v4; output_prototype"},
    {"id": "video", "name": "视频", "direction": "input/output", "grade": "input_trained_v4; output_procedural_prototype"},
    {"id": "event", "name": "事件序列", "direction": "input", "grade": "trained_v4"},
    {"id": "depth", "name": "深度图", "direction": "input", "grade": "trained_v4"},
    {"id": "thermal", "name": "热成像", "direction": "input", "grade": "trained_v4"},
    {"id": "imu", "name": "IMU 惯性", "direction": "input", "grade": "trained_v4"},
    {"id": "tactile", "name": "触觉", "direction": "input", "grade": "trained_v4"},
    {"id": "env", "name": "环境传感", "direction": "input", "grade": "trained_v4"},
    {"id": "physio", "name": "生理信号", "direction": "input", "grade": "trained_v4"},
    # ---- 本轮新增/明确的输出模态 ----
    {"id": "digital_human", "name": "数字人（视频+语音+口型/表情/动作复合模态）",
     "direction": "output", "grade": "2.5d_prototype"},
]

CAPABILITY_TO_MODALITY: dict[str, str] = {
    "video_generation": "video",
    "digital_human_generation": "digital_human",
    "text_generation": "text",
    "image_generation": "image",
    "speech_synthesis": "audio",
}


def list_modalities(direction: str | None = None) -> list[dict[str, Any]]:
    if direction:
        return [dict(m) for m in MODALITIES if direction in str(m["direction"]).split("/")]
    return [dict(m) for m in MODALITIES]


def modality_for_capability(capability: str) -> dict[str, Any] | None:
    mid = CAPABILITY_TO_MODALITY.get(str(capability))
    if not mid:
        return None
    for m in MODALITIES:
        if m["id"] == mid:
            return dict(m)
    return None


def status() -> dict[str, Any]:
    inputs = [m["id"] for m in MODALITIES if "input" in str(m["direction"]).split("/")]
    outputs = [m["id"] for m in MODALITIES if "output" in str(m["direction"]).split("/")]
    return {"ok": True, "input_modalities": inputs, "output_modalities": outputs,
            "total": len(MODALITIES),
            "video_generation": {"modality": "video", "grade": "procedural_prototype"},
            "digital_human_generation": {"modality": "digital_human", "grade": "2.5d_prototype"},
            "honesty": "视频/数字人属于多模态输出模态；当前为可运行原型，非神经大模型达标"}
