# 青龙 80M 全能力补全：2026-12-31 文献补充与落地方案

> 口径：只学习公开论文的方法思想与指标，不复制第三方源码、权重或品牌设定。本文是研究与工程落地方案，**不代表 80M 已通过全部门禁或已上线**；所有能力以实际权重、探针与门禁 JSON 为准。

## 一、本轮检索到的文献与可复用思想

| 方向 | 文献/来源 | 可复用思想 | 对青龙 80M 的落点 |
|---|---|---|---|
| 课程顺序 | Generative Curriculum Learning, arXiv:2612.04319, https://arxiv.org/pdf/2612.04319 | 用分级 rubric 生成数学/代码课程，按难度从易到难顺序训练，对 0.6B/1.7B 模型优于均匀采样与逆序 | 80M 数据按基础算术→应用题→代码→逻辑排列，WSD 退火阶段上采样高质量推理/代码/行业样本 |
| 跨域桥接数据 | MobileLLM-R2, arXiv:2611.39870, https://arxiv.org/pdf/2611.39870 | 在预训练中混入跨域 bridge 文档（代码解释、数学事实化、百科推理），并按长度/重复/保真度过滤；混合比例约 15.78% | 构建“自然语言说明 + 步骤 + 代码/结果”的 bridge 样本，不用单一模板堆量，过滤重复与低质样本 |
| 小模型专用代理 | ZeroHero, arXiv:2611.34635, https://arxiv.org/pdf/2611.34635 | <50M 参数的小语言代理可从专家成功轨迹做监督预训练，再用环境奖励做 PPO 后训练；在受限任务环境接近专家 | 80M 先以可验证合成任务轨迹做 SFT，后续对工具/桌面/代码执行任务接可验证奖励，不以“参数小”作为放弃推理的理由 |
| 小模型综述 | Small Language Models (SLMs) Can Still Pack a Punch: A Living Survey, arXiv:2501.05465v3, https://arxiv.org/pdf/2501.05465v3 | 系统梳理 SLM 训练配方、蒸馏、缩放与有效容量；强调数据/课程/后训练组合而非只堆参数 | 将 80M 定位为可验证的专用/持续学习实验档，建立每类能力的独立课程与门禁，不把 80M 等同于通用大模型 |
| 新模态接入 | GUAVA: Guiding Adaptation to Virtually Any Modality, arXiv:2612.10961, https://arxiv.org/pdf/2612.10961 | 新模态接入时训练一致优于零样本/上下文示例；低数据预算下 projector/LoRA 等参数化适配更有效 | 11 类模态用轻量 adapter / 独立模态嵌入，先冻结文本骨干训 adapter；每类模态必须有独立 teacher-forcing + greedy 门禁 |
| 冻结文本保真 | Omni-Embed-Mini, arXiv:2610.02148, https://arxiv.org/pdf/2610.02148 | 冻结文本权重、只训练轻量 projector + 模态适配器，可扩展新模态并避免文本能力回退 | 80M 多模态先冻结 backbone 仅训 adapter；若解冻，必须同时跑文本回放与旧任务保持率 |
| 紧凑多模态对齐 | I-CVA, arXiv:2612.30038, https://arxiv.org/pdf/2612.30038 | 冻结骨干 + 适配器是紧凑多模态模型的可行路线，需做容量匹配与消融 | 记录 adapter 参数量、文本前后损失与行业任务分解，避免把 adapter 收益冒充骨干原生能力 |
| 自验证数据 | Self-Verified Distillation, arXiv:2605.26132, https://arxiv.org/html/2605.26132v1 | 用 cycle-consistency、事实性、正确性多级验证过滤自生成数据，能提升数学/科学/代码 | 80M 生成候选必须经过规则/执行器/独立验证器筛选后才可入训练集；不把未验证自生成文本回灌 |
| 过程验证 | Verified Self-Improvement (VSI), arXiv:2603.21558v2, https://arxiv.org/abs/2603.21558v2 | 仅看最终答案会保留“蒙对但推理错”的样本；用符号计算/中间步骤一致性校验更可靠 | 算术/代码/逻辑训练样本由程序生成标准步骤并复算校验；自改进进入下一轮前先过过程验证 |
| 多模态幻觉 | SVG-OPD, arXiv:2612.42597, https://arxiv.org/pdf/2612.42597 | 把自验证的原子证据回灌为教师信号，缓解多模态生成-验证差距 | 多模态门禁除准确率外记录 clean/证据一致率；行业任务答案为受控合成数据并标明边界 |

## 二、对 80M 的具体落地顺序

1. **课程数据 v2（clean-room 程序生成）**：基础算术/应用题/代码/逻辑/工具/身份/行业问答统一生成，标准步骤程序复算，精确去重，验证集与训练模板分布隔离，不抄第三方题库。
2. **训练配方**：继续使用两阶段 WSD（短序列 foundation → 长序列 hard/long），每 100 步保存 last/best，监控 loss/探针/旧任务保持率/顺序无关报告；NaN/Inf 与死梯度熔断保留。
3. **多模态 adapter**：冻结 80M 文本骨干，训练 10 类媒体 + 文本共 11 模态的轻量 adapter；训练后导出 `adapter.npz` 和 `mm_gate.json`，13 基础任务 + 6 行业任务 teacher-forcing≥0.90 且 greedy≥0.80 才算通过。
4. **能力门禁**：文本门禁（val_loss/token_acc/data tokens/生成探针/旧任务保持）、推理门禁（math/word_problem/code/tool/logic/chat）、多模态门禁（13+6 行业任务）分别判定；任何一项失败都只标记研究权重，不替换线上。
5. **诚实边界**：当前 1200 步权重已真实训练并在本地落盘，但 val_loss=3.0383、token_acc=0.3359、data tokens/param=0.117，文本门禁仍 FAIL；推理门禁 word_problem/code/logic 为 0；多模态 adapter 需以真实训练结果为准。

## 三、对应代码与验证入口

- 80M 门禁：`python scripts/80m_gate.py --stage 80m --model <model.npz> --json`
- 推理探针：`python （旧 80M Transformer 推理探针，已清理） --model <model.npz> ...`
- 多模态 adapter：`python （旧 80M Transformer 多模态脚本，已清理） --backbone <model.npz> --selflm （旧 PyTorch Transformer 实现，已清理） --tokenizer experiments/amika80_tokenizer.json --out-dir <dir> ...`
- 数据课程：`scripts/build_80m_dataset.py`（基础生成器；v2 扩展见 `scripts/build_80m_curriculum_v2.py`）
