# GuardMem: A Risk-Aware Gated Long-Term Memory System for IoT Edge Agents

- arXiv：https://arxiv.org/abs/2612.12439v1
- 方向：mem
- 发表：2026-12-08
- 抓取：2026-12-26 05:02:25（study_engine 自动巡检）
- 原文摘要：Constrained by memory, Internet of Things (IoT) edge hubs and smart home gateways typically host a single 2B-4B small language model (SLM) process for both interactive queries and background memory maintenance. This setting faces three bottlenecks: compact models drop details and conflate permanent rules with temporary exceptions during free-form rewriting; cold utterances waste scarce idle compute while unguarded misclassifications corrupt downstream answers; and lightweight inference engines cannot be interrupted mid-prefill, causing background tasks to block bursty foreground queries. We present GuardMem, a risk-aware gated long-term memory system for IoT edge agents. Online writes append immutable raw logs and a hot buffer without model calls, while a bi-temporal state table tracks permanent replacement, temporary exceptions, coexisting facts, and tentative plans via raw-log pointers and merges scoped snapshots at read time. During idle cycles, GuardMem filters cold streams using causal mention frequency and write-time conflict priors, and gates state commits via per-model calibrated first-token log-probability margins. At the execution layer, dual-slot isolation and exact integer-token chunked prefill enable kernel-free foreground yielding with zero recomputation. Across 1.5B-3.8B quantized backbones, GuardMem outperforms lossy baselines on LongMemEval-S, improves semantic conflict accuracy by 20.7-27.6 percentage points over deterministic replacement, recalls 73.8% of active conflicts at 25% budget with 4.3% cold pass-through, and reduces Jetson AGX Orin 30W foreground TTFT P95 to 637.1 ms (54.5%-82.7% lower than blocking baselines) within 1.33 GiB peak memory.

## 学习卡

（模型不可用：HTTPError）
【核心思想】待补
【能借什么】待补
【落地动作】待补
【风险与证据等级】待评

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
