# Lambda Meta Genesis: A Self-Programming Agent Framework with Scoped Procedural Memory

- arXiv：https://arxiv.org/abs/2612.40671v1
- 方向：mem
- 发表：2026-12-24
- 抓取：2026-12-25 20:43:57（study_engine 自动巡检）
- 原文摘要：As large language model (LLM) agents increasingly undertake long-horizon tasks, their ability to accumulate and reuse executable experience across sessions becomes crucial for sustained task performance. Existing memory mechanisms often retain experience as textual records, leaving agents to reconstruct executable procedures for subsequent tasks. Although executable skill libraries enable direct reuse, previously acquired skills may depend on contextual information that is unavailable in new sessions. Moreover, successful execution in one context does not guarantee that a skill should be retained or shared across others. To address these challenges, we propose Lambda Meta Genesis (LMG), a self-programming agent framework that enables agents to accumulate and reuse executable skills and workflows across sessions without updating model parameters. LMG introduces Memory Continuation (MC), which organizes experience within hierarchical scopes and separates the assessment of immediate applicability from decisions about long-term retention and cross-session promotion. We evaluate the historical information retrieval and utilization capabilities of MC on two long-term memory benchmarks. With MC, the agent achieves 88.5% accuracy on 757 questions from four LoCoMo conversations and 91.2% on all 500 LongMemEval-S questions.

## 学习卡

### 【核心思想】
LMG 真正的创新不是让 Agent 保存可执行技能，而是**把“当前能否使用”“是否值得长期保留”“能否跨会话共享”拆成三个独立决策**。Memory Continuation（MC）通过 Session → Project → Root 分层管理记忆，先检索技能描述，再验证输入条件，最后按需加载可执行内容。这样既能复用经验，又能避免一次性上下文污染长期记忆。citeturn1view2

### 【能借什么】
**最值得借的是分层记忆与技能晋升机制，而不是整套自编程框架。** 建议映射到 `amika_ng/`：记忆模块增加 `scope、applicability、retention_score、promotion_status`；路由模块先检查记忆适用条件，再决定是否调用；注意力模块区分当前对话信息与长期稳定偏好。训练模块只将经过多次验证的稳定经验纳入训练候选集，TTS/表达模块将用户确认的表达偏好保存在用户级作用域，避免把单次情绪误判为永久偏好。这些是面向龙女的工程迁移建议，并非论文已经验证的数字人能力。

### 【落地动作】
**只做一个最小实验：给记忆检索增加作用域过滤。** 在 `amika_ng/` 的现有记忆检索入口增加 `scope_filter`，具体文件路径需以实际代码库为准；先实现 `session → user/project → global` 的可见性检查，不改模型权重。构造100条跨会话测试样本，包含正确偏好、过期偏好、临时情绪和其他用户信息，对比原始检索与作用域过滤版本。**验收标准：跨用户记忆泄漏率为0，正确记忆召回率不低于基线，过期记忆误召回率下降至少30%。**

### 【风险与证据等级】
**证据等级：B（有论文实验，尚未核实可复现的开源代码）。** 论文报告 LoCoMo 757题准确率88.5%、LongMemEval-S 500题准确率91.2%，但这些是历史信息问答结果，不能直接证明长期情感陪伴、人格一致性或跨会话技能晋升有效。citeturn1view1turn1view2 最大风险是把“执行成功”误当成“值得永久记住”，导致错误偏好固化、用户记忆串扰和表达僵化；此外，论文也明确指出当前跨用户授权机制尚不完整。【1-24718c】 **结论：龙女优先借鉴记忆作用域与晋升门控，不急于引入自生成可执行代码。**

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
