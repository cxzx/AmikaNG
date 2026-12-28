# One Bad Apple Spoils the Bunch: Tracing and Repairing Stealthily Poisoned Memory in LLM Agents

- arXiv：https://arxiv.org/abs/2612.13381v1
- 方向：mem
- 发表：2026-12-08
- 抓取：2026-12-26 04:02:12（study_engine 自动巡检）
- 原文摘要：Long-term memory has become a core component of large language model (LLM) agents, allowing them to carry knowledge across sessions and act on it in later tasks. However, attackers can poison this memory through ordinary inputs such as emails or web pages, tampering with stored knowledge and persistently steering the agent's later answers and actions. While defenses against such attacks have emerged, interception-based methods cannot remove stored poison, leaving it active whenever it evades a check, and repair-based methods can miss poison or delete benign memory. The key reason is that repair-based methods judge entries individually, which often overlooks disguised or redundant poison. Our key observation is that poison often spans a group of entries: copies, fragments, and derived entries jointly sustain an attack. Building on this, we propose MemSurgeon, a memory repair system that starts from a single alarm and traces this group rather than scoring entries one at a time. Specifically, it expands from the entries behind the alarm to related entries and identifies those that supply what the attack needs. It then selects the repair with the least benign loss and validates it on held-out test queries to statistically bound the remaining attack success rate (ASR). Extensive experiments across three testbeds and five attacks show that MemSurgeon reduces the ASR to 0%, with no more than 0.3% of benign entries removed. By comparison, existing repairs either leave up to 31.6% ASR or remove up to 75% of benign entries.

## 学习卡

（模型不可用：HTTPError）
【核心思想】待补
【能借什么】待补
【落地动作】待补
【风险与证据等级】待评

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
