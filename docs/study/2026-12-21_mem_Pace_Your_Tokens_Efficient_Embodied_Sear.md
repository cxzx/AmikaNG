# Pace Your Tokens: Efficient Embodied Search in Open-world Indoor Scenes

- arXiv：https://arxiv.org/abs/2612.35894v1
- 方向：mem
- 发表：2026-12-21
- 抓取：2026-12-25 22:59:08（study_engine 自动巡检）
- 原文摘要：Embodied search in unknown environments requires agents to reason about where a target is likely to be under partial observability and limited resources. Vision-language models (VLMs) supply this reasoning zero-shot, yet each decision incurs a model call whose cost grows with the evidence the agent must retain across searches. We introduce PacedNav, a search agent whose persistent scene memory serves as both its long-term memory and its interface to the VLM. The VLM reasons over a compact view of this memory, retrieves details on demand, and composes high-level actions into plans, so it also decides when it is next consulted. Across four VLMs on GOAT-Bench, PacedNav attains the highest success at near-minimal token cost; on a 20$\times$ cheaper VLM, it still surpasses prior zero-shot agents running on the expensive one. On HM3D-OVON, it outperforms the strongest trained policy on unseen categories. Effective and efficient VLM-based search thus depends not only on semantic reasoning, but also on how an agent represents and exposes its evidence.

## 学习卡

（模型不可用：TimeoutError）
【核心思想】待补
【能借什么】待补
【落地动作】待补
【风险与证据等级】待评

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
