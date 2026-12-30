# 青龙自研多模态 V2 交付记录（2026-12-30）

## 范围
V2 把自研多模态从「颜色图 + 单音音高」扩展到五个非文本模态，所有权重均在 `amika_ng/selfmodel/multimodal_core.py` 的纯 NumPy 模型内训练并可加载：

| 模态 | 输入 | 输出类别 |
|---|---|---|
| image_color | RGB 主色图（32×32） | 红 / 绿 / 蓝 / 黄 |
| image_screen | 渲染界面截图（96×96 渲染后 32×32） | 正常 / 成功 / 警告 / 错误 / 登录 / 代码 |
| audio_pitch | 音频 log-mel（128×32） | 低 / 中 / 高 |
| audio_command | 中文语音（SAPI 三音色，128×32） | 打开文件 / 关闭文件 / 开始训练 / 报告进度 |
| video_motion | 3 帧 16×16 序列 | 左移 / 右移 / 上移 / 下移 |
| event | 11 类表情/手势/视线/口型事件 token | 11 类中文标签 + 结构化事件 |

## 检查点与门禁
- 输出：`data/supermodel_mm_v2/model.npz`、`meta.json`，参数 **274,944**，已部署到 `data/supermodel/multimodal/` 与运行目录 `runtime/amika_cp/data/supermodel/multimodal/`。
- 训练：6000 步，余弦退火到基础学习率 5%，batch 16，lr 0.003。
- 验证集门禁：全部通过，`overall_accuracy=1.0`。
  - image_color 1.0、image_screen 1.0、audio_pitch 1.0、audio_command 1.0（CER 0.0）、video_motion 1.0、event 1.0。
- 修复的关键问题：
  1. 视频运动块与 patch_unshuffle=4 网格错位导致只输出单一方向；改为 4px 色块依次占据 4/8/12 三个 patch 后学习成功。
  2. 登录截图增加深青侧栏与人像轮廓，和普通状态页形成明显布局区分。
  3. 音高训练 mel 与运行时 `media.load_audio` 的 `fmax` 不一致；统一为默认 Nyquist，并让纯音训练覆盖零噪声样本。
  4. `MultimodalBridge.from_checkpoint` 改为从 meta 读取 image_size/audio_frames/audio_n_mels/sample_rate，保证训练与推理特征链路一致。

## 接入
- `SelfModelBackend` 与 `SuperModelBackend.chat` 新增截图状态、语音指令、视频动作、事件识别路由；原有颜色、音高、语音对话保持兼容。
- 网关保留 `video_path/gif_path/mp4_path/events/event_tokens/event_ids` 以及 content part 的多模态字段。
- 真实 HTTP（5800）复测：红、截图错误、音高、中文语音指令、右移 GIF、点头事件全部返回正确结果。

## 边界
- 语音指令训练语料为 Windows SAPI 合成三音色的受控 WAV，不是大规模真人语音预训练；截图来自 PIL 合成界面；视频为受控块运动；事件为显式状态 token。
- V2 是多模态条件小模型（274,944 参数），不能等同于大规模真实多模态基础模型；当前指标仅代表受控验证集。
