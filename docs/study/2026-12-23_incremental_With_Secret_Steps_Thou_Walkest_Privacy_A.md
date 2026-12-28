# With Secret Steps, Thou Walkest: Privacy-Aware Continual Gait Recognition with Task-Specific Modulation and Wavelet Replay

- arXiv：https://arxiv.org/abs/2612.39364v2
- 方向：incremental
- 发表：2026-12-23
- 抓取：2026-12-25 20:45:56（study_engine 自动巡检）
- 原文摘要：Continual learning allows biometric identification systems to enroll new subjects without full retraining, but sequential fine-tuning causes catastrophic forgetting. Moreover, the shared parameters that retain old knowledge also expose information about the training samples to membership inference attacks (MIA). Code Division Modulation Layers (CDML) conceal task embeddings behind secret pseudo-random sequences reducing MIA success, but the limits introduced by a shared backbone decrease accuracy unless replay is used. This paper proposes a task-specific adapt-and-modulate strategy for continual gait identification: after the first task the backbone is frozen, each task trains only a Low-Rank Adaptation (LoRA) adapter pair, and a CDML layer modulates the embedding with a per-task secret; Wavelet Generative Replay (WGR) can further replace stored samples with synthetic ones. We evaluate the proposed configurations against replay, regularization, and MIA-defense baselines on three IMU gait datasets (whuGAIT, UCI-HAR, WISDM) with a convolutional and a selective state-space backbone (FB-Mamba), under six inference attacks. With the correct task configuration, adding adapters to CDML improves final mean identification accuracy by 20.5 to 51.5 percentage points across the six dataset--backbone combinations. Moreover, under four different adversarial scenarios with increasing levels of access, membership inference performance remains close to chance when the attacker lacks the task-specific components or possesses those of another task. In contrast, conventional CL adapters and replay-based strategies mitigate forgetting but, without CDML, exhibit greater information leakage.

## 学习卡

### 【核心思想】
论文真正的创新是：**把持续学习中的“知识适配”和“隐私隔离”拆成两个独立机制，再按任务组合使用。** LoRA 负责让冻结的主干网络学习新任务，CDML 利用任务专属秘密序列调制特征，使缺少正确配置的攻击者难以识别训练成员。关键启发是：**长期学习不必持续修改共享模型参数，可以通过任务专属组件实现增量适应与访问隔离。** 

### 【能借什么】
对「东方青龙（龙女）」最值得借鉴的是 **冻结人格主干 + 场景 LoRA + 受控记忆访问**，而不是步态识别本身。建议在 `amika_ng/` 的训练模块引入场景适配器，在路由模块根据任务选择 LoRA，在记忆模块为私密记忆增加独立访问控制；注意力模块维持共享语义理解，TTS/表达模块根据场景适配语气，但不改变龙女的核心人格。CDML 可作为私密记忆向量的实验性调制方案，不能直接替代权限校验或加密。

### 【落地动作】
**先做一个“冻结主干 + 场景 LoRA”的最小实验。** 在 `amika_ng/` 中定位现有训练入口和模型路由文件（具体路径尚未核实），增加两个场景适配器：日常陪伴、情绪安抚；对比全参数微调、单一 LoRA、双场景 LoRA 三组配置。使用固定的历史对话测试集，统计旧场景准确率下降幅度、新场景任务成功率和人格一致性评分；建议以**旧场景下降不超过 3 个百分点、新场景成功率提升至少 5 个百分点**作为进入下一阶段的工程门槛，这两个阈值是建议值，并非论文结论。

### 【风险与证据等级】
**证据等级：B（有论文实验，尚未确认官方开源代码）。** 论文报告，正确任务配置下，LoRA 与 CDML 结合使最终平均识别准确率提升 20.5～51.5 个百分点；缺少正确任务组件时，成员推断攻击表现接近随机猜测，但这些结果来自 IMU 步态识别，不代表对话模型也能获得同等收益。 最大风险是任务路由错误导致记忆调用失败、不同 LoRA 造成龙女人格漂移，以及将特征调制误认为真正的隐私保护。**建议优先验证增量学习与人格稳定性，再单独评估 CDML 的隐私收益；暂不引入 Wavelet Replay。**

> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。
