# 青龙多模态模型 V4：从 5 模态扩展到 11 类输入（2026-12-30）

## 1. 追加文献检索（clean-room：只登记思想与来源链接）

用户指出“多模态不止 5 个模态”。本轮围绕 Omni-MLLM / 多感官智能继续检索，选出以下与自研小模型可落地部分相关的文献：

| 来源 | 可复用思想 | 在 V4 的落点 |
|---|---|---|
| Omni-MLLMs 综述 https://arxiv.org/pdf/2412.11694 | 把任意非语言模态映射进同一嵌入空间，扩展模态种类并支持任意模态组合 | 统一模态嵌入表扩展为 11 类输入；新模态与旧模态共享同一 Transformer 序列与训练目标 |
| HoloLLM https://www.shturl.cc/4ff059e13b60d80c4b351adae4b61b6b | LiDAR、红外、mmWave、WiFi 等稀有传感模态用专用编码器 + 通用模态注入投影对齐到文本 | 深度/热成像共享视觉编码器但用独立模态嵌入和位置嵌入；传感器用单独投影器 |
| A Vision for Multisensory Intelligence https://arxiv.org/pdf/2601.04563 | 多感官智能覆盖生理、触觉、环境与社会信号，而非仅数字视觉/音频 | 增加 IMU、触觉、环境（温度/湿度/气压/风速/光照/时刻/降水）、生理（心电/脉搏/皮电/呼吸）信号 |
| Beyond Omni: A Unified MLLM for Embodied Sensory Understanding https://arxiv.org/html/2610.26751v1 | 统一处理雷达、骨骼运动、气味传感器阵列等异构感官序列，按固定窗口切分并归一化 | 传感器统一为 32×8 时间窗，输入共享传感器投影器，用 `sensor_type` 区分模态类型 |
| ANYTOUCH https://arxiv.org/pdf/2502.12191v1 | 静态/动态触觉统一为图像/视频表示；用通用传感器 token 支持多传感器 | 触觉以 32×8 压力/滑动时间序列输入；共享编码器 + 每种传感器独立模态嵌入 |
| OmniDecVAEs https://arxiv.org/pdf/2608.07385v2 | 单一共享编解码器可扩展到任意数量可穿戴时序模态，参数不随模态数线性增长 | 4 类传感器共用一个 ChunkProjector，只增加少量模态嵌入，避免每模态一套大网络 |
| PainFormer https://arxiv.org/pdf/2505.01571v1 | 联合建模 RGB、深度、热成像、ECG、EMG、GSR 等行为与生理模态 | 深度/热成像与生理序列同时纳入统一模型与门禁 |
| Sensor-based HAR 综述 https://arxiv.org/html/2604.02711v2 | IMU + 生理多模态、传感器-语言对齐、时序 token 化 | IMU/生理任务采用固定窗口传感器 token 与文本答案监督 |
| Modality Generalization https://arxiv.org/pdf/2412.18277 | 未见模态泛化是独立问题，需要显式划分模态与评测 | 本轮只对所训练 11 类模态负责，未把“任意新模态零样本泛化”写成已实现能力 |

## 2. V4 模态与任务（全部为受控合成数据，非真实传感器/相机采集）

在 V3 的文本、图像、音频、视频、事件 + 两个组合任务基础上，新增：

| 模态/任务 | 输入 | 类别（答案） | 提示词 |
|---|---|---|---|
| 深度 `depth_state` | 32×32×3 灰度复制深度图，走共享视觉编码器 + 独立深度模态嵌入 | 左/右/中/无 | 深度位置? |
| 热成像 `thermal_state` | 32×32×3 高斯热源热图 + 独立热成像模态嵌入 | 左/右/中/无 | 热源位置? |
| IMU `imu_state` | 32×8 三轴加速度+三轴角速度+辅助通道 | 静止/左倾/右倾/前倾 | 运动传感? |
| 触觉 `tactile_state` | 32×8 压力/滑动时间序列 | 轻触/重压/滑动/离开 | 触觉状态? |
| 环境 `env_state` | 32×8 温度/湿度/气压/风速/光照/时刻正弦/降水 | 晴昼/雨昼/雪夜/晴夜 | 环境传感? |
| 生理 `physio_state` | 32×8 心电/脉搏/皮电/呼吸/体温 | 平静/紧张/运动/休息 | 生理状态? |

合计 11 类输入：`text, image, audio, video, event, depth, thermal, imu, tactile, env, physio`，另保留 `omni_av`（video+audio）与 `omni_screen_event`（image+event）两个同时组合任务。

## 3. 模型与路由改动

- `MultimodalTransformerLM` 新增可选配置（默认关闭，旧 V2/V3 检查点完全兼容）：`max_depth_tokens`、`max_thermal_tokens`、`max_sensor_tokens`、`sensor_channels`、`sensor_chunk`、`sensor_types`。
- 深度/热成像复用共享 `VisionEncoder` 的缓存前反向，但各自持有独立位置嵌入、独立模态嵌入与激活缓存；无新增卷积参数，只加位置/模态嵌入。
- 传感器共享一个 `ChunkProjectorAudio`（32×8→按 4 帧分块→8 个 token），`sensor_type` 选择 `imu/tactile/env/physio` 的独立模态嵌入。
- 后端 `multimodal_generate` 支持 depth/thermal/sensor/sensor_type，返回 confidence/low_confidence/token_probs；聊天路由新增深度、热成像、传感器分支，网关保留对应字段。
- 数值梯度校验：depth、thermal、sensor_mixed、all_vision（同批 image+video+depth+thermal）、all_modalities（11 类同批）相对误差均为 0.0。

## 4. 训练与门禁

- 训练脚本：`experiments/train_multimodal_qinglong.py --arch v4`（默认 v4；v2/v3 保留）。
- V4 门禁在 V3 八任务 + 压力评测基础上，新增 6 个新模态任务准确率 ≥0.90。
- 训练调度按任务权重随机抽样 batch（截图与界面事件组合权重 2.5），避免大类任务淹没小任务。

### 4.1 实测结果（2026-12-30）

- **首次 9000 步训练门禁失败**：旧 8 任务全 1.0，新 6 任务仅 0.21–0.38。定位到根因：训练封装 `multimodal_training._batch_inputs` 只转发 text/image/audio/video/event，把 `depth/thermal/sensor/sensor_type` 静默丢弃，导致新模态训练时模型根本没看到传感器输入。已修复并新增回归测试 `test_training_batch_inputs_forward_new_modalities`。
- **修复后从头重训 9000 步**：参数 **298,080**，耗时 685.3s，batch 16，余弦退火，检查点 `data/supermodel_mm_v4/model.npz` / `meta.json`，`gate.passed=true`。
- **验证集 14 任务全部 1.0**（平均答案置信度 0.9967–0.9996）：
  image_color 1.0、image_screen 1.0、audio_pitch 1.0、audio_command 1.0（CER 0.0）、video_motion 1.0、event 1.0、omni_av 1.0、omni_screen_event 1.0、depth_state 1.0、thermal_state 1.0、imu_state 1.0、tactile_state 1.0、env_state 1.0、physio_state 1.0。
- **压力评测全 1.0**：video_block3/block5、omni_av_block3/block5 均 1.0。
- **部署与真实 HTTP 复测（网关 5800）**：V4 权重已部署到 `data/supermodel/multimodal/` 与运行目录 `runtime/amika_cp/data/supermodel/multimodal/`（V2 权重保留为 `model.v2.bak`/`meta.v2.bak`），网关重启加载 V4。真实 `/v1/chat/completions`（model=`amika-super-1`）六路探针全部正确且 `amika.self_model=true`、`fallback_model=null`：
  - 深度图 → “深度位置：左。”
  - 热成像 → “热源位置：右。”
  - 环境传感（雨昼）→ “传感器状态：雨昼。”
  - IMU（左倾）→ “传感器状态：左倾。”
  - 触觉（重压）→ “传感器状态：重压。”
  - 生理（紧张）→ “传感器状态：紧张。”
- 回归：多模态相关 9 个测试套件 **67 passed**；`scripts/audit_architecture.py` OK（外部 ML 违规 0、跨层违规 0）。

所有能力仅限上述 11 类受控合成模态，不代表真实相机/传感器数据或开放域感知能力。

## 5. 诚实边界

- 深度图、热成像、IMU、触觉、环境、生理序列全部由数学模板合成，不是真实设备采集；模型学到的是模板判别，不等于真实传感器校准或真实世界泛化。
- 4 类传感器共享一个轻量线性块投影器，仅模态嵌入不同；这是为小参数量做的取舍，不宣称具备大规模多模态预训练的语义理解。
- 未实现的模态方向：3D 点云/LiDAR、mmWave 雷达、WiFi CSI、电子鼻/味觉传感器、fNIRS/EMG 高通道生理；本轮只在文献与路线图中登记，不冒充已支持。
