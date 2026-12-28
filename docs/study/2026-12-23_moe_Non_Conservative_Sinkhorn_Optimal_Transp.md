# Non-Conservative Sinkhorn: Optimal Transport with Dissipation

- arXiv：https://arxiv.org/abs/2612.40052v1
- 方向：moe
- 发表：2026-12-23
- 抓取：2026-12-25 20:44:22（study_engine 自动巡检）
- 原文摘要：Optimal transport (OT) assumes mass is conserved, yet in many settings, including portfolio rebalancing with transaction costs, Mixture-of-Experts routing, and logistics with spoilage, mass dissipates in transit. We develop NC-Sinkhorn, the first scalable Sinkhorn-type solver for discrete non-conservative OT (NC-OT), where an edge-dependent preservation map $m_{ij} \le 1$ encodes edge-dependent mass loss while hard marginal constraints are maintained. Edge-dependent mass loss breaks the rank-one factorization that makes classical Sinkhorn efficient; we identify a dual consistency condition unique to NC-OT and enforce it via a coupled Newton step that preserves $O(NM)$ per-iteration cost. We establish convergence for exact column projections and a safeguarded finite-Newton variant, and give a separate $O(δ^{-2})$ feasibility bound for a sequential variant. Structured preservation maps admit progressively cheaper updates, including an $O(N+M)$ closed form in the separable cost-aligned case $c = 1 - m$. On benchmarks up to $N = 5000$, NC-Sinkhorn achieves over 600x speedup versus LP solvers. We demonstrate two applications: portfolio rebalancing with transaction costs and taxes, where the separable bid-ask structure yields real-time solves for large portfolios; and Mixture-of-Experts routing, where the converged NC-OT transport plan is exactly quality-weighted balanced, without auxiliary losses or token dropping, while matching or exceeding standard baselines.

## 学习卡

### 【核心思想】
论文真正的新东西是：**将 Token 到 Expert 的质量损耗纳入最优传输约束，用耦合牛顿更新实现质量加权的专家负载均衡**。关键不是增加辅助均衡损失，而是让路由结果本身满足质量加权的硬约束。cite

### 【能借什么】
优先映射到 `amika_ng/` 的 **MoE 路由模块**：建立 Token×Expert 质量矩阵，用保留系数 `m_ij` 表示不同专家处理 Token 的预期质量。长期记忆模块可借鉴质量感知分配思想，但注意力、训练及 TTS/情感表达暂不直接套用求解器。核心目标是提升东方青龙自研模型的专家协作质量，而不是实现第三方角色化身。

### 【落地动作】
先定位 `amika_ng/` 中实际负责专家路由的文件，新增独立 `nc_sinkhorn_routing` 实验，不直接替换原实现。固定训练数据、模型参数与专家容量，对比原路由和 NC-Sinkhorn，记录 **质量加权负载最大偏差、Token 丢弃率、任务损失、路由耗时**。验收标准：负载偏差降低、任务损失不恶化，且额外耗时处于预设预算内。

### 【风险与证据等级】
**B 级：有论文实验，尚未确认作者公开可运行代码。** 论文报告了相对 LP 求解器的显著加速及 MoE 实验结果，但不能据此认定优于现有 GPU 路由实现。【1-d0fa3b】 最大风险是质量系数估计不准，以及质量加权均衡不等于实际 GPU 计算负载均衡；建议先离线验证，再考虑训练集成。

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
