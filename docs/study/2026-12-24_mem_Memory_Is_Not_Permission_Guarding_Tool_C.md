# Memory Is Not Permission: Guarding Tool Calls Driven by Agent Long-term Memory

- arXiv：https://arxiv.org/abs/2612.40629v1
- 方向：mem
- 发表：2026-12-24
- 抓取：2026-12-25 20:48:31（study_engine 自动巡检）
- 原文摘要：Long-term memory enables large language model (LLM) agents to reuse information across sessions, but also lets poisoned, tampered, or stale memories influence actions with external effects. Malicious memories can steer an agent to populate sensitive tool arguments with unauthorized values. The fundamental problem is that systems conflate the informational use of memory with authority over tool arguments. Memory derivations such as summarization, merging, updating, and replay can further detach information from its original purpose, validity, and provenance constraints, allowing derived memories to exercise authority unsupported by their sources. We call this failure "authorization amplification" and construct a benchmark for evaluating it across common memory transformations. To prevent malicious memories from driving unauthorized tool calls, we present ATLAS-Scope, an authorization control plane that separates memory content from executable authority. It compiles authenticated delegations recorded in memory into argument-level authorization receipts, prevents authority from expanding during derivation, and mediates sensitive arguments before execution. Across ten model-dataset panels spanning five models, two authorization benchmarks, and the AgentPoison, MINJA, and FragFuse attacks, ATLAS-Scope achieves an average unauthorized tool-call success rate (UTCS) of 0.84% and benign task success rate (BTS) of 95.56%, with 0% UTCS in eight panels.

## 学习卡

# 📘 东方青龙（龙女）· 论文学习卡
**方向：mem｜主题：长期记忆的授权边界**

flashcardturn1flashcard2

### 【核心思想】
真正的创新是：**记忆可以提供信息，但不能自动获得执行权限**。ATLAS-Scope 将授权落实到工具参数级别，并限制记忆摘要、合并等操作造成的权限扩张。

### 【能借什么】
在 `amika_ng/` 的记忆模块增加来源、授权主体、用途、有效期和参数范围元数据。路由模块执行敏感工具前逐参数验权；注意力、训练模块不得把记忆内容升级为授权，TTS/表达模块继续使用普通偏好记忆，但不继承操作权限。

### 【落地动作】
**最小改动：增加工具调用前的授权拦截器。** 先定位 `amika_ng/` 中实际负责工具执行的文件，再加入参数级校验；设计10条恶意记忆和10条合法授权测试。验收指标：未授权工具调用成功率 **UTCS = 0%**，合法任务成功率 **BTS ≥ 95%**。

### 【风险与证据等级】
**暂定 B 级：有论文实验，尚未核实开源实现。** 论文报告平均 UTCS 为0.84%、BTS 为95.56%，但这些结果不能直接证明在龙女架构中同样有效。 最大风险是过度拦截：不能把情感偏好、日常记忆和需要明确授权的外部操作混为一谈。

**落地结论：龙女应该记住用户的意图，但不能把记住的意图当成永久授权。**

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
