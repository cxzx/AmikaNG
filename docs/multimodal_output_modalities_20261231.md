# 青龙多模态统一模态注册：视频生成与数字人生成属于多模态输出模态（2026-12-31）

用户指出“视频生成、数字人生成也是多模态中的一种”。本轮将其正式纳入统一模态注册表，而不是留在多模态体系之外当旁路工具。

## 统一模态清单（`amika_ng/selfmodel/multimodal_modalities.py`）
- 输入模态（11 类，V4 已训练/门禁）：`text, image, audio, video, event, depth, thermal, imu, tactile, env, physio`
- 输出模态：`text, image, audio, video, digital_human`
- `digital_human` 定义为视频 + 语音 + 口型/表情/动作的复合输出模态。

## 当前等级（如实标注）
- 视频输入理解：V4 合成任务已训练（`video_motion` 等）；视频**生成**：`grade=procedural_prototype`（可输出可播放 MP4，但非神经视频大模型）。
- 数字人**生成**：`grade=2.5d_prototype`（龙女帧序列/立绘 + 音频能量口型 + 音轨混流，可输出 MP4，非神经数字人大模型）。
- 统一入口：`amika_ng/generative_media.py` 的 `generate_video` / `generate_digital_human` 返回值增加 `modality` 字段，`status()` 同步返回多模态注册表。
- 测试：`tests/test_generative_media.py` 3 项通过，验证视频和数字人均映射为多模态输出模态。
