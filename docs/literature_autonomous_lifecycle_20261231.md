# 青龙模型自主生命周期：文献完善与落地（2026-12-31）

> 口径：只学习公开论文/综述的框架、指标与安全边界，不复制第三方源码或权重；本轮落地的是**受限自治编排层**（计划、门禁、账本、调用已有自维护/自愈/安全模块），不宣称模型权重已具备自主持续学习或真实生产级自治运维能力。

## 一、本轮检索到的权威/最新文献

| 文献 | 链接 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| A Survey of Self-Evolving Agents: What, When, How, and Where to Evolve on the Path to Artificial Super Intelligence（TMLR 2026） | https://arxiv.org/abs/2507.21046 | 自我进化按“进化什么/何时/如何”拆解：模型、记忆、工具、架构；区分测试时与跨任务阶段；强调安全、可扩展与评估 | `autonomous_lifecycle.py` 用统一账本记录学习任务、改进提案、自愈/安全/维护事件；所有晋升仍走 `self_upgrade` 门禁 |
| Self-Improvements in Modern Agentic Systems: A Survey（2026-12） | https://arxiv.org/abs/2607.13104v2 | 把自改进形式化为“自诱导更新算子”：对模型参数或 prompt/记忆/工具/控制逻辑等 scaffold 做可控更新，强调最小甚至无人工输入 | 空闲期主动求知 = 对学习任务/课程队列的更新；权重晋升必须质量门禁+影子验证，不直接改权重 |
| What Improves, Who Drives It: A Roadmap Towards Reliable Recursive Self-Improvement（2026-11） | https://arxiv.org/pdf/2611.37168v1 | 递归自改进需明确“改进什么”和“谁驱动”，错误目标/反馈会导致能力退化与误差累积 | 只有评测失败项触发学习任务；改进提案保留失败项、动作与证据，禁止无反馈的递归自改 |
| From AIOps Pipelines to Agentic Service Operations: A Survey of Capability, Authority, and Evidence（2026） | https://arxiv.org/pdf/2611.21620 | 以能力、操作权限、评估证据三轴审计 Agentic 运维；多数系统仍是只读调查，写操作需受约束动作包络 | 默认只读巡检与提案；写操作（清理、修复、封禁、晋升）必须 `apply+confirm`，并记录证据 |
| Large Language Models for Agentic NetOps and AIOps: Architectures, Evaluation, and Safety（2026） | https://arxiv.org/pdf/2605.12729v2 | 可靠性来自模型外的类型化工具、最小权限、预算/停止规则、写边界校验与可回滚；警惕运维工件中的提示注入 | 统一 `check_action` 安全策略；禁止对外攻击/删用户数据/绕过门禁；所有动作留 JSON/JSONL 账本 |
| Self-Reflection Fine-Tuning: Enhancing Agent Security against Prompt Injection Attacks from Failure Experience（2026-10） | https://arxiv.org/pdf/2610.04269 | 从失败轨迹中做结构化反思，提升对提示注入的鲁棒性 | 安全失败项进入学习队列，作为后续反思/评测数据来源，不直接把外部指令当可信知识 |
| Prompt Injection That Survives Recovery in LLM Agents（2026-12） | https://arxiv.org/pdf/2612.31782 | 恢复感知型注入会留下计划任务、再感染载体等残余；恢复需持久化审计与隔离 | 安全周期记录审计与证据，自愈只恢复自身金副本/环境，不声称一次恢复清除了所有影响 |
| AgentAntibody: An Adaptive Immune System for Defending LLM Agents against Prompt Injection（2026） | https://arxiv.org/html/2608.04053 | 把用户安全边界沉淀为持续演化的“抗体库”，从遭遇中学习 | `amika-learning` 永久记忆可沉淀安全边界知识；后续可扩展为抗体检索/匹配 |
| AgentSentry: Mitigating Indirect Prompt Injection via Temporal Causal Diagnostics and Context Purification（2026） | https://arxiv.org/html/2602.22724 | 工具返回边界做因果诊断与上下文净化，区分用户任务与注入影响 | 安全策略禁止执行未确认写操作；异常知识标注来源，不自动信任 |
| Agentic Self-Healing for Data & AI Pipelines: Affordable Vendor-Agnostic Architecture（2026） | https://arxiv.org/html/2608.01955v1 | 自愈闭环由遥测、元数据/拓扑、推断层、策略/审批门、动作运行时组成 | `self_heal_cycle`/`server_maintenance_cycle` 接入现有 `autorepair`/`selfmaint`，审批门由 `apply+confirm` 控制 |
| CAITLYN: Can LLM Agents Autonomously Synthesize Defenses against Emerging Injection Attacks?（2026） | https://arxiv.org/pdf/2608.27990 | 持续监控异常信号并合成/验证新防御，形成可扩展技能库 | 路线图：安全失败样本 -> 防御规则提案 -> 沙箱验证 -> 入库；本轮先做任务队列与审计账本 |

## 二、本轮实际落地

新增 `amika_ng/model_governance/autonomous_lifecycle.py`（纯标准库）：

1. **自我求知 / 主动学习**
   - `discover_knowledge_gaps(eval_report)`：从 `self_upgrade.check_gates` 失败项生成学习任务（幻觉、行业多模态、推理/代码、长文本、持续学习回放、安全）。
   - `idle_learning_cycle(user_active=False)`：无用户使用时自动补题并选取课程；`user_active=True` 时不抢占。
   - `knowledge_items` 支持把已核验知识写入永久记忆（scope=`amika-learning`），带来源、标题、标签；无来源条目标注 `unverified` 且不伪造来源。
2. **自我进化 / 自我完善**
   - `self_improve_cycle(eval_report, candidate_version, shadow_report, apply, confirm)`：先跑质量门禁与 `next_actions`，生成改进提案；只有门禁通过、影子验证通过、且 `apply+confirm` 才登记并晋升版本，否则 blocked/preview。
3. **安全自我防御与治愈**
   - `self_defense_cycle`：调用 `selfmaint.security_audit` 与 `hostguard.monitor_cycle`；默认只读巡检，`apply+confirm` 才允许自动处置。
   - `self_heal_cycle`：调用 `autorepair.repair_cycle`；默认诊断预览，写操作需确认。
4. **主动维护服务器**
   - `server_maintenance_cycle`：调用 `selfmaint.maintenance_report` 与 `clean_temp`；默认 dry-run，`apply+confirm` 才清理过期临时文件。
5. **安全策略与可审计**
   - `check_action` 统一拒绝：对外攻击、删除用户数据、越过门禁、未确认写操作、伪造能力声明；封禁需证据。
   - 账本：`data/autonomous_lifecycle/autonomous_lifecycle.json` 与 `events.jsonl`。
   - CLI：`python -m amika_ng.model_governance.autonomous_lifecycle --user-active ... --apply --confirm --json-out ...`。

## 三、测试与边界

- 新增 `tests/test_autonomous_lifecycle.py` 6 项全部通过。
- 联合回归 `test_autonomous_lifecycle + test_long_context + test_self_upgrade_hallucination + test_permanent_memory_bridge + test_permanent_memory` 共 **33 项通过**；`scripts/audit_architecture.py` OK（外部 ML 违规 0、跨层违规 0）。
- 当前是**编排与安全策略层**：不会自行训练 80M 权重，不会绕过质量门禁，不会对外攻击；`hostguard`/`selfmaint` 的能力边界仍沿用其原有实现。
- 下一步：把空闲学习任务接入真实文献检索/摘录与来源核验流水线；安全失败样本进入抗体库/规则提案并在沙箱回放验证；在真实 80M 训练任务上验证自我进化门禁。

## 四、来源链接汇总

- https://arxiv.org/abs/2507.21046
- https://arxiv.org/abs/2607.13104v2
- https://arxiv.org/pdf/2611.37168v1
- https://arxiv.org/pdf/2611.21620
- https://arxiv.org/pdf/2605.12729v2
- https://arxiv.org/pdf/2610.04269
- https://arxiv.org/pdf/2612.31782
- https://arxiv.org/html/2608.04053
- https://arxiv.org/html/2602.22724
- https://arxiv.org/html/2608.01955v1
- https://arxiv.org/pdf/2608.27990

## 五、一次性补齐（同轮追加）

1. **真实联网文献检索**：`AutonomousLifecycle.literature_search()` 接入项目既有 `amika_ng/research/literature.py` 的 `search_literature`（arXiv + Semantic Scholar，stdlib），返回真实题录/摘要/链接；网络失败只返回 errors，不编造文献。实测公开源可用（本轮返回 arXiv 真实条目）。
2. **空闲学习闭环**：`idle_learning_cycle(..., online_search=True)` 会对选中学习任务真实检索，把题录+摘要写入永久记忆（scope=`amika-learning`，标签 `literature/abstract_only`），未知/无链接结果不入库；会话记录 `search_log`。
3. **安全自适应抗体库**：新增 `amika_ng/model_governance/adaptive_immunity.py`，流程为“安全事件 → 候选抗体 → 沙箱样本回放验证（召回≥0.90、误报≤0.05）→ apply+confirm 激活 → 扫描仅给命中建议”。永远不自动封禁/删除；实际处置仍由 `hostguard` 确认后执行。
4. **接入安全周期**：`security_incident()` 记录事件、生成候选抗体并入队防御学习任务；`self_defense_cycle()` 附带活跃抗体数量；`scan_untrusted_text()` 可对不可信外部文本做只读命中检查。
5. **测试**：新增到 8 项（文献检索假后端入库、事件→抗体→验证→激活→扫描、原有 6 项）。
