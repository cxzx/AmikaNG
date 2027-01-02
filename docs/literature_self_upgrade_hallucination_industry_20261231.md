# 青龙模型：自我更新、幻觉 15% 红线与行业多模态文献完善（2026-12-31）

> 口径：只学习公开论文的方法思想与指标，不复制第三方源码、权重或模型名称设定；所有落地代码为 AmikaNG 自研 clean-room 实现。本文件不宣称当前模型已达到 15% 幻觉率——它定义并强制的是**未达标不得晋级**的门禁。

## 一、检索结论（最新/权威文献）

### A. 自我更新 / 自我进化 / 持续学习

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| Self-Improvement of LLMs: A Technical Overview and Future Outlook | arXiv:2603.25681 | 自我改进需区分数据/训练/推理/评测闭环 | `self_upgrade.py` 候选→门禁→影子评测→晋级→回滚 |
| Language Models Can Rewrite Their Own Weights | arXiv:2611.21885 | 权重自改写必须可验证、可回滚 | 只允许带评测报告的版本登记，禁止无证据热替换 |
| A Survey of Self-Evolving Agents | arXiv:2507.21046 | 自进化覆盖模型、记忆、工具、提示、拓扑，每处都要评测 | 账本区分候选、晋级、回滚事件 |
| A Survey of Agent Memory in the Second Half | arXiv:2602.06052 | 长程自进化依赖可审计记忆 | 账本落盘 `self_upgrade_ledger.json` |
| MemEvolve: Meta-Evolution of Agent Memory Systems | arXiv:2512.18746 | 记忆系统本身要被元评测迭代 | 评测报告与晋级历史作为下一轮计划输入 |
| Self-Evolving Multi-Agent Systems via Decentralized Memory | arXiv:2605.22721 | 去中心化记忆仍需版本证据 | 版本账本支持回滚与历史审计 |
| Truly Self-Improving Agents Require Intrinsic Metacognitive Learning | arXiv:2506.05109 | 自改进需要元认知，知道哪里不会 | `next_actions()` 按失败门禁生成课程/修复动作 |
| Mitigating Catastrophic Forgetting with Self-Synthesized Rehearsal | ACL 2024 (2024.acl-long.77) | 自合成回放缓解灾难性遗忘 | retention/regression 失败时强制旧任务回放 ≥15% |
| LOIRE: Lifelong Learning on Incremental Data via Pre-trained LM Growth | ICLR 2025 | 增量数据持续生长兼顾旧能力 | 生长/续训必须带旧任务保持门禁 |
| Control LLM: Controlled Evolution for Intelligence Retention | arXiv:2501.10979 | 可控演化、保留原智能 | 回滚与保留历史权重；未过门禁不切换 current |
| Understanding the Limits of Lifelong Knowledge Editing in LLMs | arXiv:2503.05683 | 长期知识编辑存在极限 | 知识更新走评测与回滚，不直接改线上权重 |
| Gradient Localization Improves Lifelong Pretraining | EMNLP 2024 (2024.findings-emnlp.949) | 梯度定位减少遗忘 | 后续增量训练优先低秩/适配器与重要参数保护 |
| Dynamic Rank-Selective LoRA for CL VLM | arXiv:2412.01004 | 动态秩 LoRA 降低多模态持续学习遗忘 | 多模态 adapter 路线与回放门禁 |

### B. 幻觉评测、检测与 15% 红线

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| Hallucination of Multimodal Large Language Models: A Survey | arXiv:2404.18930 | 幻觉分类型，需分类型评测 | 同时统计样本级与 claim 级幻觉率 |
| A Survey of Multimodal Hallucination Evaluation and Detection | arXiv:2507.19024 | 检测需证据对齐与基准质量审查 | 确定性证据核验器 + JSONL 审计 CLI |
| Generate, but Verify: Retrospective Resampling | arXiv:2504.13169 | 生成后回看证据并重采样 | 低覆盖断言触发 guard 拒答；后续接解码器重采样 |
| Dynamic Correction Decoding for Hallucination Mitigation | ICLR 2025, arXiv:2410.11779 | 解码阶段动态校正 | 记为后续推理期校正接口 |
| CounterSign: Selective Correction Using Internal Signals | arXiv:2612.33263 | 用内部信号选择性纠错 | 后续接入内部置信信号，不盲改全局输出 |
| The Curse of Multi-Modalities | NeurIPS 2025 | 多模态冲突会放大幻觉 | 行业多模态按领域与模态分开计分 |
| Modular Attribution and Intervention for LVLM Hallucination | ICLR 2025 | 模块归因定位幻觉来源 | 失败时定位数据/适配器/解码层 |

**关于“AI 幻觉只有 15%”**：文献并未给出所有模型通用的 15% 定理；本项目把用户要求的 **≤15%** 作为硬红线（默认 `MAX_HALLUCINATION_RATE=0.15`），要求 `n≥20`，同时报告 Wilson 上界；无样本或样本不足一律不算通过。当前 1200 步 80M 尚无可审计的证据标注集，因此不能宣称已达到 15%，只能先建门禁再评测。

### C. 行业多模态与领域评测

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| MME-Industry | arXiv:2501.16688 | 跨行业多模态评测需领域拆分 | 6 类行业任务单独计分 |
| MMAD: Industrial Anomaly Detection Benchmark | ICLR 2025 | 工业异常检测是行业核心场景 | `industry_industrial` 缺陷/良好任务 |
| Domain Specific Benchmarks for Evaluating MLLMs | arXiv:2506.12958 | 通用榜单不能替代领域评测 | 行业任务独立门禁 ≥0.90 TF / ≥0.80 greedy |
| UniFinEval | arXiv:2601.22162 | 金融跨文本/图像/视频统一评测 | `industry_finance` 图表涨跌任务 |
| FinMTM | arXiv:2602.03130 | 金融多轮多模态推理与 Agent 评测 | 路线图：后续多轮金融图表任务 |
| SMMILE | arXiv:2506.21355 | 医学多模态专家驱动、上下文学习 | `industry_medical` 异常/正常任务（受控合成冒烟） |
| IndustryBench-MIPU | arXiv:2606.14383 | 工业商品多图属性抽取 | 路线图：多图商品属性任务 |
| Continual Learning for VLMs: A Survey | arXiv:2508.04227 | 多模态持续学习兼顾防遗忘与可塑性 | 行业任务与旧模态回放一起入账 |
| LLaVA-c: Continual Improved Visual Instruction Tuning | arXiv:2506.08666 | 持续视觉指令微调 | 后续多模态增量训练采用指令回放与适配器 |
| MMMU / MMT-Bench | CVPR 2024 / arXiv:2404.16006 | 多学科专家级多模态推理评测 | 路线图：学科/行业细分评测门禁 |

## 二、本轮实际落地

1. `amika_ng/model_governance/hallucination_gate.py`：样本级+claim 级幻觉率、拒答率、Wilson 上界；≤15% 且 n≥20 才通过；`HallucinationGuard` 低覆盖拒答。
2. `amika_ng/model_governance/self_upgrade.py`：候选登记→门禁→影子评测→晋级→回滚；门禁含幻觉≤15%、旧任务保持≥0.75、回归≥0.90、行业多模态≥0.80、推理≥0.70、代码≥0.50（有则检查）、安全=0；`next_actions` 按失败项给修复动作。
3. `experiments/eval_hallucination.py`：JSONL 幻觉门禁 CLI。
4. `（旧 80M Transformer 多模态脚本，已清理）`：新增医疗/工业/金融/零售/农业/施工六个行业图像任务，行业单独统计并纳入通过条件（TF≥0.90、greedy≥0.80）。
5. 测试：`tests/test_self_upgrade_hallucination.py` 7 passed；`（旧 80M Transformer 多模态测试，已清理）` 2 passed。

## 三、真实边界与下一步

- 上述为治理与评测代码 + 行业受控合成任务，不是已训练好的行业多模态权重；80M 仍须过文本/推理/多模态/幻觉全部门禁才可替换线上 10M。
- 15% 幻觉红线只有在带证据标注的真实评测集上跑出报告后才可宣称达标；当前没有该报告，故不宣称。
- 下一步：用 `eval_hallucination.py` 对 10M/80M 做真实 JSONL 评测；扩充真实行业图文指令数据（过滤去重）；训练 80M 多模态 adapter 并跑行业门禁；把评测报告喂给 `SelfUpgradeManager`。

## 四、来源链接

- https://arxiv.org/pdf/2603.25681v1
- https://arxiv.org/pdf/2611.21885v3
- https://arxiv.org/pdf/2507.21046v4
- https://arxiv.org/pdf/2602.06052v4
- https://arxiv.org/pdf/2512.18746
- https://arxiv.org/pdf/2605.22721.pdf
- https://arxiv.org/pdf/2506.05109
- https://aclanthology.org/anthology-files/anthology-files/anthology-files/pdf/acl/2024.acl-long.77.pdf
- https://proceedings.iclr.cc/paper_files/paper/2025/file/03945380ca5af0dc80782d8e0b72a8d7-Paper-Conference.pdf
- https://arxiv.org/pdf/2501.10979
- https://arxiv.org/pdf/2503.05683
- https://aclanthology.org/2024.findings-emnlp.949.pdf
- https://arxiv.org/pdf/2412.01004
- https://arxiv.org/pdf/2404.18930v3
- https://arxiv.org/pdf/2507.19024v2
- https://arxiv.org/pdf/2504.13169v3
- https://arxiv.org/pdf/2410.11779
- https://arxiv.org/pdf/2612.33263
- https://papers.nips.cc/paper_files/paper/2025/file/9b0b18a77421d45d26c3df5612caefe7-Paper-Datasets_and_Benchmarks_Track.pdf
- https://proceedings.iclr.cc/paper_files/paper/2025/file/8001c3568152d134d821cd46d4d84768-Paper-Conference.pdf
- https://arxiv.org/pdf/2501.16688
- https://proceedings.iclr.cc/paper_files/paper/2025/file/d91ffbe9c126765755ff52d36b715683-Paper-Conference.pdf
- https://export.arxiv.org/pdf/2506.12958
- https://arxiv.org/pdf/2601.22162
- https://www.arxiv.org/pdf/2602.03130
- https://arxiv.org/pdf/2506.21355
- https://arxiv.org/pdf/2606.14383v1
- https://arxiv.org/pdf/2508.04227
- https://arxiv.org/pdf/2506.08666
- https://openaccess.thecvf.com/content/CVPR2024/papers/Yue_MMMU_A_Massive_Multi-discipline_Multimodal_Understanding_and_Reasoning_Benchmark_for_CVPR_2024_paper.pdf
- https://arxiv.org/pdf/2404.16006
