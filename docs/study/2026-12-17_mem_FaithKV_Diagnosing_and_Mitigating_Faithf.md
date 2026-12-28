# FaithKV: Diagnosing and Mitigating Faithfulness Collapse in Heterogeneous KV-Cache Collaboration

- arXiv：https://arxiv.org/abs/2612.28330v1
- 方向：mem
- 发表：2026-12-17
- 抓取：2026-12-25 23:59:45（study_engine 自动巡检）
- 原文摘要：Device-edge collaborative LLM inference under KV-only interfaces, where an on-device small language model shares precomputed key-value caches from long, noisy private histories with a stronger edge LLM while raw text remains local, has become an important paradigm for personalized assistants. Within this collaboration, directly transferring precomputed caches avoids redundant edge prefilling while keeping raw histories on-device. However, through disjoint-donor counterfactual tests and device-unique subset stratification, we reveal that existing cross-model KV baselines readily degenerate into content-insensitive soft prompts on noisy histories, a phenomenon we term faithfulness collapse, while device-edge KV collaboration also faces cross-hop retrieval blind spots and constrained wireless bandwidth. We propose FaithKV, a framework for frozen heterogeneous LLMs centered on restoring faithful, content-dependent KV collaboration. Asymmetric dual-view handshaking and bandwidth-adaptive sparse low-bit uploading deliver relevant cross-hop evidence within wireless budgets, while a manifold-locked anti-shortcut edge translator combining ridge warm-start, native-projection subspace locking, and donor-contrastive training promotes content-dependent reading of transferred states. Across two model families, three heterogeneous model pairs, and five benchmarks, FaithKV uses tens to a few hundred KiB of traffic to deliver the strongest counterfactual faithfulness $Δ_d$ across all open-ended and multiple-choice benchmarks and substantial accuracy gains on multi-hop QA and long-term memory, while clarifying binary-prior and cross-family boundaries.

## 学习卡

### 【核心思想】
FaithKV 真正的新意，是把**“模型是否真的读取了记忆”**变成可测量、可训练的目标，而不只追求回答准确率。通过将真实 KV 替换为无关供体 KV，测量反事实忠实度 Δd，再利用供体对比训练抑制模型绕过记忆、依赖自身先验猜答案的捷径。cite

### 【能借什么】
映射到 `amika_ng/`：**记忆模块**借鉴反事实验证，**路由模块**借鉴按查询选择证据块，**注意力模块**参考双视图证据匹配。**训练模块**可引入 donor-contrastive loss，让模型学会区分真实记忆和错配记忆；**TTS/表达模块**则只使用经过验证的记忆事实，避免错误记忆影响龙女的情感表达。

### 【落地动作】
建议新增 `amika_ng/tests/test_memory_counterfactual.py`（暂定路径，尚未读取仓库），针对同一问题分别注入真实记忆、异人记忆、空记忆，固定解码参数并记录答案和引用证据。核心指标为 **Δd = 真实记忆准确率 − 异人记忆准确率**，同时监测证据引用命中率；初步验收标准为 Δd > 0，且真实记忆准确率不低于原基线。

### 【风险与证据等级】
**B 级：有论文实验，尚未核实官方开源代码。**论文报告了两个模型家族、三个异构模型组合及五项基准测试的结果，但这些结果不能直接证明其适用于龙女的长期记忆架构。cite 最大风险是照搬异构 KV 翻译器：如果当前采用文本检索或单模型推理，应优先迁移**反事实记忆评测机制**，而不是立即重构注意力与 KV 缓存。

flashcardturn1flashcard7

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
