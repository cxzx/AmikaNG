# 青龙神经元级多模态模型：文献检索与工程落点（2026-12-31）

用户要求“青龙多模态模型需要达到神经元级”。本轮先检索 2026 年脉冲多模态/神经元级方向公开文献，再把可复用的方法思想以 clean-room 方式落为自研 NumPy 原型，未复制任何第三方源码或权重。

## 1. 检索到的关键文献与可复用思想

| 文献 | 来源 | 核心思想 | 对青龙的落点 |
|---|---|---|---|
| SpikeMLLM: Spike-based Multimodal Large Language Models via Modality-Specific Temporal Scales and Temporal Compression | https://arxiv.org/pdf/2604.18610v1 | 把 MLLM 量化到脉冲表示；模态特定时间尺度（MSTS）+ 时序压缩 LIF（TC-LIF），在 T=3/4 下相对 FP16 仅有 0.72%/1.19% 平均差距 | 神经元级多模态要按模态分配脉冲时间步，而不是所有模态统一时间尺度；后续给不同模态加独立 steps/decay |
| SMM Transformer: Leveraging Spiking Neural Networks for Multimodal Tasks | https://arxiv.org/abs/2608.01622 / https://arxiv.org/html/2608.01622 | PLMP 并行 LIF 神经元 + P-STBP 稳定训练；SMSA 用通道级脉冲共激活替代稠密注意力；SMoE 做模态感知融合 | 本轮采用通道级脉冲共激活门控作为跨模态融合原型；后续补多专家模态路由 |
| Spike-guided Distillation Enables Energy-Efficient Multimodal Reasoning（SpikeVLM） | https://arxiv.org/pdf/2612.28168 | 用连续多模态教师指导脉冲 VLM，保留 92.5% 推理表现、约 4.6% 参数、能耗降 84.3% | 后续用 V4 多模态模型做教师，蒸馏到脉冲学生；先做时间对齐与脉冲 token 蒸馏损失 |
| Spike-driven Vision–Language–Action Model | https://arxiv.org/html/2609.39514 | 脉冲视觉/指令编码 + Multi-Winner Spike Fusion 双向 top-k 赢家通吃 + 脉冲动作分块 | 用于数字人/视频动作输出的脉冲动作分支设计参考 |
| SpikeVLA: Vision-Language-Action Models with Spiking Neural Networks | https://arxiv.org/html/2606.27807 | 脉冲视觉编码器 + 多模态脉冲 LLM + 群体编码动作策略 | 为视频/数字人生成分支预留脉冲动作编码接口 |
| OmniMouse: Scaling properties of multi-modal, multi-task Brain Models on 150B Neural Tokens | https://arxiv.org/pdf/2604.18827 | 单神经元 tokenization + 视频/行为多模态统一建模，数据规模是当前瓶颈 | 提醒：神经元级能力需要真实大规模数据；不能只加架构不改数据和训练 |

## 2. 本轮已落地代码

新增 `amika_ng/selfmodel/neuron_level.py`（纯 NumPy、自研）：
- `LIFLayer`：多步泄漏积分点火神经元，`v_t = decay*v_{t-1} + x_t`，阈值发放、软重置；前向返回脉冲序列与发放率/活跃率/能量代理统计；反向使用 sigmoid 替代梯度做近似 BPTT。
- `rate_encode`：连续特征 → 固定随机种子可复现的脉冲序列。
- `NeuronLevelMultimodalEncoder`：每个模态独立线性投影 → 脉冲时间序列 → LIF → 通道级脉冲共激活门控融合（至少两个模态同时发放才保留），返回各模态脉冲与融合统计。
- `NeuronLevelReadout`：脉冲率特征 → 逻辑回归读出，用于验证脉冲特征可训练。
- `spiking_summary`：如实返回当前为工程原型，不宣称生物神经元级智能。

新增 `tests/test_neuron_level.py`，6 项测试全部通过（LIF 前向/稀疏性/确定性、近似反向有限且非零、脉冲编码、多模态共激活融合、可分离任务读出准确率 ≥0.9、诚实边界）。

## 3. 诚实边界与验收门禁
- **当前不是**生物神经元级智能或神经形态大模型：本轮只是 LIF 脉冲神经元级多模态原型（d_model 小、单层 LIF、NumPy 近似反向，未做大规模训练）。
- 研究文献里的“神经元级”强调脉冲时间动力学/事件驱动计算，不等同于达到人脑神经元数量或意识；对外不得把原型说成“已达到神经元级大模型”。
- 后续验收门禁（未通过前保持 `prototype`）：
  1. 脉冲稀疏度：平均发放率与静默通道比例有实测记录，非全 1 稠密退化；
  2. 梯度与训练稳定性：替代梯度反向有限，多步 BPTT 不爆炸，损失真实下降；
  3. 多模态下游任务：在 V4 的 11 类模态任务上脉冲模型准确率相对连续 V4 基线下降 ≤ 5%，否则不替换；
  4. 能耗代理：以脉冲率×时间步统计事件驱动计算量，与连续矩阵乘 MAC 对比有实测收益；
  5. 模态时间尺度：按 SpikeMLLM 思想实现模态独立 steps/decay 后复测；
  6. 教师蒸馏：按 SpikeVLM 思想做连续 V4 → 脉冲学生蒸馏，保留率单独报告。

## 4. 下一步
1. 将 `NeuronLevelMultimodalEncoder` 接入 `experiments/train_multimodal_qinglong.py` 的 V4 任务做对照实验（先离线，不改线上）。
2. 增加模态独立时间步/衰减参数和脉冲共激活注意力（SMSA 简化版）。
3. 用 V4 模型做教师做脉冲蒸馏，登记能耗代理与准确率差距。
4. 通过门禁后再决定是否把神经元级配置为默认多模态推理路径。
