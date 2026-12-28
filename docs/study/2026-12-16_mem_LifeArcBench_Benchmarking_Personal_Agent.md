# LifeArcBench: Benchmarking Personal Agents on Long-Horizon Everyday Life Delegation

- arXiv：https://arxiv.org/abs/2612.26010v1
- 方向：mem
- 发表：2026-12-16
- 抓取：2026-12-26 01:00:15（study_engine 自动巡检）
- 原文摘要：Large language models are becoming personal agents that run everyday errands for one user over months. Such delegation requires inferring the unstated premises of a terse request from bills, messages, and conversations that span months; respecting the permission boundary of each channel; and deciding when to intervene proactively. We present LifeArcBench, a benchmark for personal agents in the Chinese everyday-services ecosystem. Agents act in an environment with transactional service ledgers, seven read-only connectors, and household long-term memory. Ten fictional personas in eight cities yield 600 consecutive episodes over 825 days, while each persona's searchable history grows from 9.2K to 166.8K tokens. Scoring is two-stage: deterministic code checks hard constraints, and a fine-tuned 4B option-judge scores the remaining semantics (86.33% accuracy, $κ=0.647$ on 300 doubly annotated trajectories). Across 12 models (7,200 trajectories) the best success rate is 78.00%. On 60 unprompted long-range episodes, a stronger BM25+dense retriever adds 11.7-15.0 points on two models, placing all past assistant conversations ($\le$60K tokens) in context lifts them to 56.7-75.0%, and handing over the 1-2 source records raises four representative models from 13.3-35.0% to 61.7-86.7%: the main bottleneck is proactive cross-domain query planning, followed by multi-constraint accounting. Models also diverge on pre-authorized direct handling, completing writes after consent, and proactive reminder timing.

## 学习卡

## 📘 LifeArcBench｜东方青龙（龙女）论文学习卡
**方向：mem｜长期记忆 × 主动检索 × 授权决策**

### 【核心思想】
真正的新意是把长期记忆评估从“能否记住历史事实”推进到“能否主动跨来源寻找证据，并据此完成受约束的行动”。论文的关键启示是：**记忆检索失败往往不是找不到信息，而是模型不知道应该主动查什么。** 

### 【能借什么】
建议在 `amika_ng/` 的记忆模块前增加“缺失前提识别 → 跨域查询规划 → 证据归并”机制，由路由模块选择记忆来源，注意力模块优先处理带时间戳和来源的证据。训练模块加入多约束判断与授权边界样本，TTS/表达模块则区分“准备执行”和“已经完成”，避免龙女用确定语气表达尚未完成的行动。

### 【落地动作】
建议新增 `amika_ng/tests/test_memory_cross_domain.py`（建议路径，尚未核实仓库结构），构造20条合成跨域记忆任务，对比“单次语义检索”和“先规划再检索”两种方案。记录**证据召回率@5、全部约束满足率、越权行动次数**，以约束满足率提升至少10个百分点且越权次数为0作为初步通过标准。

### 【风险与证据等级】
**B级：有实验结果，暂未确认可运行的开源代码。** 论文报告了12个模型、7200条轨迹及多组检索消融实验，具有较强的任务级实验证据，但不能直接证明其机制适用于情感数字人。 最大风险是把生活服务代理的主动执行逻辑直接移植到龙女身上，因此必须分离**主动关怀、主动建议、授权执行**三种行为。

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
