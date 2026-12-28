# ProFiMoE: Promotion-Aware Multi-Fidelity Inference for Mixture-of-Experts Models

- arXiv：https://arxiv.org/abs/2612.38535v1
- 方向：moe
- 发表：2026-12-23
- 抓取：2026-12-25 20:55:32（study_engine 自动巡检）
- 原文摘要：Sparse mixture-of-experts (MoE) models expand parameter capacity while routing each token through only a small subset of experts. Existing post-routing compression methods further reduce inference cost, but typically retain a binary execution space in which each routed expert either runs in Full or contributes nothing. We study a richer full-or-light execution space, where experts not assigned Full computation still execute a low-cost Light Subnet. This changes the allocation objective: once a nonzero Light response is available, an expert's Full Contribution no longer reflects the marginal value of upgrading it from Light to Full. We formalize this marginal value as Promotion Utility and introduce ProFiMoE, a post-routing multi-fidelity inference framework for frozen pretrained MoE models. ProFiMoE combines Promotion-Aware Allocation (PAA), which estimates Promotion Utility before Full execution and adaptively assigns Full/Light fidelity, with Observed-Mass Rescaling (OMR), which calibrates the resulting mixed-fidelity aggregate using Prefix Coverage. We further analytically characterize the promotion residual, equal-cost cumulative allocation, Promotion-Utility proxy error, and first-order OMR correction. Across three MoE architectures and effective FFN pruning ratios from 10% to 60%, ProFiMoE consistently improves quality under matched channel-equivalent FFN budgets, with the largest gains under aggressive compression. At 50% and 60% pruning, ProFiMoE improves the seven-task average over ACE by 2.83 and 2.81 points on Qwen3, while achieving gains up to 0.81 points on Qwen3.6 and 1.25 points on Gemma4. On an NVIDIA A100, ProFiMoE further achieves up to 50.7% lower TTFT and 22.7% lower TPOT relative to the BF16 baseline at 60% effective FFN pruning.

## 学习卡

flashcardturn1flashcard1

### 【核心思想】
ProFiMoE 的关键创新是：**专家不再只有“完整执行”和“跳过”两种选择，而是先保留轻量计算，再按升级收益分配完整计算预算。** 评价专家价值时，重点不是它本身贡献多少，而是从 Light 升级到 Full 能额外带来多少收益。

### 【能借什么】
优先映射到 `amika_ng/` 的 **MoE 路由与 FFN 推理模块**，引入 Full/Light 双精度执行和增量收益排序。长期记忆、注意力、TTS/情感表达暂不直接修改，但应纳入回归测试，防止推理压缩影响龙女的人格一致性和情感响应。

### 【落地动作】
先定位 `amika_ng/` 中真实的专家路由及 FFN 前向文件，目前没有仓库内容，不能编造具体文件名。新增可开关的 Full/Light 分配实验，在相同等效 FFN 预算下比较原始方案与增量收益排序，记录**任务准确率、TTFT、TPOT、显存峰值**；同时用固定多轮对话检查记忆召回与表达一致性，只有质量不下降且延迟改善才考虑保留。

### 【风险与证据等级】
**暂定 B 级：有实验结果描述，尚未核实开源代码。** 用户提供的摘要报告了跨模型性能提升，但原始论文页面未能成功读取，因此不能认定结果已独立复现。最大风险是龙女底座的专家结构与论文假设不一致，以及 Light 子网的计算开销、升级收益估计误差和混合输出校准导致实际收益缩水。

**结论：值得做独立推理实验，但不应直接改动长期记忆或情感表达主链路。**

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
