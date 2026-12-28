# Setting, Topic, Target, and Goal: Modeling Contextual Applicability for Preference Memory Retrieval in LLM Agents

- arXiv：https://arxiv.org/abs/2612.10557v1
- 方向：mem
- 发表：2026-12-07
- 抓取：2026-12-26 06:02:30（study_engine 自动巡检）
- 原文摘要：Long-term memory enables large language model (LLM) agents to retain user preferences and personalize assistance across interactions. However, a preference supported by historical dialogue may remain valid while requiring different treatment as the recipient, task, or goal changes. Preference retrieval therefore needs to account for both historical evidence and the conditions under which a preference should guide the current response. This study examines how explicitly representing these conditions can improve contextual preference selection. We introduce a framework for contextual preference applicability built around four dimensions: setting, topic, target, and goal. The framework connects historical context mapping, current-context identification, and preference-use planning through a shared representation. It specifies how preferences can be applied, restricted, omitted, or resolved through clarification, providing an explicit interface between memory retrieval and response generation. We evaluate contextual preference selection on 756 CUPID instances using an adapted protocol, comparing raw memory, evidence-based preference retrieval, scene-guided preference retrieval, and raw memory augmented with current-context identification. Scene-guided retrieval achieves the highest precision and F1 among the four configurations: 60.24% and 56.78%, respectively, improving over raw memory by 20.62 and 7.59 percentage points. It also achieves the lowest cross-context mismatch rate, 3.97%, in LLM-based diagnostics. Current-context identification alone improves preference inference, while scene-guided selection provides a stronger gain in precision and F1. These results demonstrate the value of scene-guided preference selection for contextually relevant retrieval. The accompanying reduction in recall identifies a central design trade-off between contextual selectivity and preference coverage.

## 学习卡

（模型不可用：HTTPError）
【核心思想】待补
【能借什么】待补
【落地动作】待补
【风险与证据等级】待评

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
