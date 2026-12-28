# Profiling Batch-1 Serving for a Frozen 552B Sparse MoE: Bandwidth Walls, Routed-Expert Orthogonality, and Geometry-Aware Approximations

- arXiv：https://arxiv.org/abs/2612.38926v1
- 方向：moe
- 发表：2026-12-23
- 抓取：2026-12-26 00:49:48（study_engine 自动巡检）
- 原文摘要：Serving a frozen 552B sparse Mixture-of-Experts (MoE) model at batch size 1 with cold prompts and strict tail guarantees (slowest 5% of 1s windows, p05) exposes bottlenecks hidden by aggregate benchmarks. On a dual-socket DDR4 host (448 GiB RAM; 107.6 GB/s measured single-node, 145.5 GB/s theoretical dual-socket) with two Tesla P40 GPUs (48 GB VRAM) and a 1 GbE TCP external-table server, we run a pre-registered falsification campaign under 0 bit-diff gates, same-day ABBA timing, and 13-gram-deduplicated evaluation sets. We establish three empirical facts. First, after cutting external-table latency from 129.7 to 0.685 ms/token via batched TCP (lifting p05 decode from 3.95 to 11.49 tok/s at 0 bit-diff), exact batch-1 MoE serving hits a memory-bandwidth wall: oracle 8-token speculative verification saturates at 16.0-16.5 tok/s (13.275 GB/step at 107.6 GB/s), and 128-token prefill takes 10.07-10.29 s (routed 5.58 s, attention 4.04 s). Parallelizing the indexer with O(1) epoch membership yields a 14.5-16.3x speedup at 0 bit-diff (14.5-15.3x without gate fusion), while BF16 gate fusion regresses GPU wait by +53%. Second, zero-read linear surrogates fail: neither shared-expert activations (R=0.909-0.966) nor all 384 router logits (R=0.887-0.960) recover &gt;11% of routed-sum variance at layers 20 and 32, and pruned causal circuits underperform equal-read baselines while exposing late-body dominance at layer 36 (12/12 vs. 0/12 under swapped injection). Third, structured approximations succeed: restoring compressed long-range state reaches code KL 0.0486 (125/128 top-1), a LogSumExp gradient surface cuts layer-20 time by 15.1-28.5% (code top-1 99.22%, +1 hit; Japanese -6 hits), and a 4-layer causal core with one 128-strided head breaks the 509-token barrier at 0.9625 ms/token (dummy weights, core only; p05 1,043 tok/s). All code, raw logs, and negative results are public.

## 学习卡

### 东方青龙（龙女）｜MoE 论文精读学习卡

**【核心思想】** 
论文真正的新意是：**在严格输出一致性约束下，区分 MoE 推理中不可避免的内存搬运与可以结构化近似的计算。** 单纯减少专家计算量未必有效，必须先确定瓶颈究竟来自网络、内存带宽还是计算本身。

**【能借什么】** 
在 `amika_ng/` 的路由模块引入专家权重读取统计和批量读取机制，在注意力模块单独测量 KV Cache 访问成本。长期记忆模块可探索压缩历史状态及按需恢复；TTS/表达模块则借鉴尾延迟监控，避免模型加速却导致语音响应不稳定。

**【落地动作】** 
先定位 `amika_ng/` 实际负责 MoE 推理的文件，再新增 `tests/bench_moe_batch1.py`，对比逐专家读取与批量读取，保持模型权重、输入和路由结果不变。固定 `batch=1`，记录 p05 token/s、p95 首 Token 延迟、专家读取字节数及输出哈希；**只有输出完全一致、p05 提升且 p95 不恶化，才接受改动。**

**【风险与证据等级】** 
**暂定 A 级**：根据提供的摘要，论文包含公开代码、原始日志和对照实验，但本次未能独立核验仓库及复现结果。主要风险是实验依赖特定 DDR4、P40 和网络架构，性能结论不能直接迁移；尤其不能把专家线性近似直接用于龙女的情感表达与长期记忆生成，否则可能破坏角色人格和对话一致性。

flashcardturn1flashcard1

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
