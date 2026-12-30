# 青龙多模态模型 V3：时序差分、同时多模态组合与置信度（2026-12-30）

## 1. 本轮文献检索（clean-room：只登记思想与来源链接）

| 来源 | 可复用思想 | 在 V3 的落点 |
|---|---|---|
| 多模态 token 压缩综述 https://arxiv.org/abs/2507.20198 | 按图像/视频/音频的冗余特征选择压缩策略；视频重点在时空冗余 | 视频改为显式时序差分 token（首帧 + 相邻帧差），token 数不变但突出运动变化，不引入第三方实现 |
| 模态鸿沟理论 https://arxiv.org/html/2510.03268v2 | 模态鸿沟与表示维度坍缩有关，共享投影空间和配对对齐能改善跨模态对齐 | 图像与视频共享视觉投影器但各自持有激活缓存（同一批次可同时编码）；新增配对组合任务做跨模态对齐监督 |
| STORM https://arxiv.org/pdf/2503.04130v3 | 时序编码器 + 时序/空间池化压缩视频 token | 采用“帧级视觉 patch → 差分构造时序 token”的结构；本模型规模小，暂不加入额外池化层 |
| OmniVinci https://arxiv.org/pdf/2510.15870v2 | 视觉/音频统一 omni 空间、时间位置嵌入与时间分组 | 视频、音频、图像、事件、文本继续拼进同一统一序列，分别带模态嵌入和位置嵌入；新增 video+audio 同序列任务 |
| Audio-Visual Language Model https://arxiv.org/html/2508.16188 | 音视频联合建模可提升情绪/状态理解 | 用受控视频运动 × 音高组合验证视频与音频在同一模型内联合判别 |
| BLIP-3-Video https://arxiv.org/pdf/2410.16267 | 用紧凑视频 token 降低序列开销 | 维持 3 帧 × 16 patch = 48 个视频 token 的紧凑表示 |

## 2. V3 改动

### 2.1 模型与分词
- `MultimodalTransformerLM` 新增 `video_temporal_mode`：`frames`（V2 默认，兼容旧检查点）与 `diffs`（V3）。
  - `diffs` 模式把视频 token 变为 `[第0帧, 第1帧-第0帧, 第2帧-第1帧, ...]`，token 数量不变。
  - 反向传播按差分链式法则回传，已用有限差分数值梯度校验（diffs_video / image+video / video+audio / image+event 最大相对误差 0.0）。
- 视觉编码器支持同时缓存图像与视频激活：`forward_with_cache` / `backward_with_cache`，同一批次可同时喂入 image 与 video。
- V3 词表在原 V2 词表基础上加入提示词 `音画状态?`、`界面事件?` 及其答案字符。

### 2.2 新任务（受控合成数据，非真实大规模语料）
- 原有六任务：image_color、image_screen、audio_pitch、audio_command、video_motion、event。
- `omni_av`：视频运动方向（左/右/上/下）× 音高（低/中/高）= 12 类答案，如「右移高」；视频和音频同一序列输入。
- `omni_screen_event`：截图状态（正常/成功/警告/错误/登录/代码）× 事件（点头/摇头/开心/难过/生气/挥手）= 36 类答案，如「错误点头」；截图和事件 token 同一序列输入。
- 视频训练块尺度扩展为 3/4/5，验证集用 4；压力评测检查 3/5 块尺度的泛化。

### 2.3 置信度与鲁棒性
- `MultimodalBridge.score_answer`：对生成答案做教师强制，返回平均逐 token 概率（`confidence`）、平均对数概率与逐 token 概率；不参与反向。
- 后端 `multimodal_generate` 返回 `confidence`、`low_confidence`（阈值默认 0.55，可通过 meta 的 `confidence_threshold` 配置）、`token_probs`；原输出文本不变。
- 压力评测：`evaluate_stress_v3` 在块尺度 3/5 下评估 `video_motion` 与 `omni_av`；门禁对压力项要求 ≥0.65。

### 2.4 运行时路由
- `SelfModelBackend.chat` 与 `SuperModelBackend.chat`：视频 + 音频同时出现时走 `omni_av`；图片 + 事件 token 同时出现时走 `omni_screen_event`，返回对应中文结果。
- `multimodal_status` 返回 `video_temporal_mode`、`tasks`、`confidence_threshold`。

## 3. 训练与门禁

- 训练脚本：`experiments/train_multimodal_qinglong.py --arch v3`（默认 v3；`--arch v2` 保留旧流程）。
- 默认输出：`data/supermodel_mm_v3/model.npz`、`meta.json`、`train.log`；探针：`data/multimodal_qinglong_v3/probes/`。
- 门禁：八任务准确率（image_color ≥0.90、image_screen ≥0.85、audio_pitch ≥0.90、audio_command ≥0.75 且 CER ≤0.15、video_motion ≥0.90、event ≥0.95、omni_av ≥0.85、omni_screen_event ≥0.85）+ 压力项 ≥0.65。

### 3.1 实测结果（2026-12-30）

- V3 首跑 6000 步，参数 287,616，耗时 767.2s：`image_color/audio_pitch/audio_command/video_motion/event/omni_av` 及四项压力评测均 1.0，但 `image_screen=0.0`、`omni_screen_event=0.1667`，**V3 门禁未通过**。
- 诊断：组合任务大类稀释了屏幕/界面事件任务的训练步数；随后按任务加权随机调度重做训练管线并扩展为 V4，**V3 权重仅作为中间检查点保留，未部署、未上线**。
- 最终线上能力以 V4 为准（见 `docs/multimodal_qinglong_v4_20261230.md`）：V4 通过全部门禁并已部署；V3 的时序差分视频、音画/界面组合任务与置信度接口被 V4 完整继承。
- 所有能力声明仅限上述受控合成数据范围，不代表自然视频/真实人声的大规模预训练能力。

## 4. 诚实边界

- 语料仍为受控合成：纯色块、PIL 渲染界面截图、正弦音、Windows SAPI 三音色 TTS、彩色块运动序列、离散事件 token；没有使用真实用户数据或第三方数据集。
- 模型是纯 NumPy 自研小模型，不调用第三方模型/权重；文献只参考方法与结构思想，未复制任何第三方源码。
- 组合任务的跨模态能力仅限当前 12/36 个受控类别组合，不等于开放域多模态理解。
