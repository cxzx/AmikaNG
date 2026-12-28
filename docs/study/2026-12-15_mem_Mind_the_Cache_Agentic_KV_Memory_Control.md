# Mind the Cache: Agentic KV Memory Control for World Action Models

- arXiv：https://arxiv.org/abs/2612.24836v1
- 方向：mem
- 发表：2026-12-15
- 抓取：2026-12-26 02:00:21（study_engine 自动巡检）
- 原文摘要：World action models (WAMs) jointly predict future video and actions. Most WAMs act from the current observation or a short history. In memory-dependent manipulation, the information that a later step depends on disappears from view before it is needed. Memory-augmented WAMs keep a memory of past frames inside the WAM and learn from demonstrations to update and reason over this memory. Agentic approaches instead assign this reasoning to an agent, which instructs a policy through language, points or bounding boxes. However, the policy receives the past only through this instruction, from which it does not reliably recover fine visual details, such as the exact pose that an object held earlier, even when stated precisely. To connect the reasoning and prediction of an agent directly to the execution of the WAM, we propose agentic KV memory control, in which, instead of instructing the policy, a reasoning agent controls the memory of a WAM by writing into and manipulating its native keys and values (KV), the cache that the action expert attends to. In the proposed method, termed AMiND, the agent, a vision-language model, maintains a long-term memory in text, as the task state. It decides what to remember by grounding a task schema in each episode, and when to update this memory by verifying whether a step has succeeded. Before every action chunk, the agent reasons over its long-term memory and writes a working memory for the current step into the native KV in three parts: the progress as KV encoded from text, the keyframes as the WAM's own KV of past frames, and the regions as marks on the current frame's KV. The action expert reads the working memory with its own attention, as it reads the current observation. The agent's reasoning and prediction are thus connected directly to the WAM's execution. AMiND achieves average success rates of 95.8% on RMBench and 92.1% on RoboTwin-MeM.

## 学习卡

（模型不可用：HTTPError）
【核心思想】待补
【能借什么】待补
【落地动作】待补
【风险与证据等级】待评

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
