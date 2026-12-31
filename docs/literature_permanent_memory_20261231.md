# 青龙模型永久记忆：文献完善与落地方案（2026-12-31）

> 口径：只学习公开论文的方法思想与指标，不复制第三方源码、权重或模型名称设定；本文件不宣称模型已在公开记忆基准上达标——本轮交付的是可审计的永久记忆层与受控自测证据。

## 一、本轮检索到的最新/权威文献

### A. 记忆机制综述与体系结构

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| Rethinking Memory in LLM based Agents: Representations, Operations, and Emerging Topics | arXiv:2505.00675v3 | 记忆=表示×操作（写入/读取/更新/删除/检索），需体系化治理 | 分层 schema + 显式 CRUD + 事件审计 |
| Learning to Remember: Advances in Memory Mechanisms for Large Language Models | arXiv:2610.35089 | 记忆机制需区分参数记忆与非参数记忆 | 永久记忆放在外部耐久层，不冒充权重原生能力 |
| Memory for Autonomous LLM Agents: Mechanisms, Evaluation, and Emerging Frontiers | arXiv:2603.07670 | 记忆要与评测、遗忘、迁移一起设计 | `PermanentMemory` + `eval_permanent_memory.py` |
| A Survey on the Memory Mechanism of Large Language Model based Agents | arXiv:2404.13501 | 长期记忆读写/反思/检索闭环 | recall + consolidate + build_context 闭环 |
| From Storage to Experience: A Survey on the Evolution of LLM Agent Memory Mechanisms | ACL 2026 Findings (2026.findings-acl.2069) | 记忆从“存文本”演化到“存经验” | episodic → semantic 固化 |
| Cognitive Memory in Large Language Models | arXiv:2504.02441 | 借鉴认知记忆分类（工作/情景/语义等） | 身份/偏好/语义/程序/情景五层 |
| Long Term Memory: The Foundation of AI Self-Evolution | arXiv:2410.15665 | 长期记忆是自我进化基础 | 记忆与 `SelfUpgradeManager` 版本账本配套 |
| From RAG to Memory: Non-Parametric Continual Learning | arXiv:2502.14802 (ICML) | 非参数记忆可持续学习，减轻对权重改写的依赖 | 跨模型版本的可迁移快照 |

### B. 自组织/自进化记忆架构

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| MemEvolve: Meta-Evolution of Agent Memory Systems | arXiv:2512.18746 | 记忆架构本身要被元评测与迭代 | 记忆快照带 model_version，升级/回滚可迁移 |
| EVOLVEMEM: Self-Evolving Memory Architecture via AutoResearch | arXiv:2605.13941v1 | 记忆结构可自动研究优化，但需评测约束 | 后续路线：记忆检索参数自动调优并过自测 |
| MemGen: Weaving Generative Latent Memory for Self-Evolving Agents | ICLR 2026 | 生成式/潜在记忆模块 | 路线图：潜在向量索引扩展，不替代当前可审计词法检索 |
| MemPro: Agentic Memory Systems as Evolvable Programs | EMNLP 2026 | 记忆系统可作为可演化程序 | 记忆治理代码独立模块、可版本化 |
| A-MEM: Agentic Memory for LLM Agents | arXiv:2502.12110 | 记忆条目可自组织、建立关联 | 通过 key/layer/时间线建立结构化关联 |
| MemOS: An Operating System for Memory-Augmented Generation | arXiv:2505.22101 | 记忆作为系统资源统一调度 | 统一 SQLite 库 + 快照导入导出 |
| Nemori: Self-Organizing Agent Memory Inspired by Cognitive Science | arXiv:2508.03341 | 自组织记忆需要整合与抽象 | `consolidate()` 将反复使用的情景记忆提升为语义记忆 |
| MARS: Memory-Enhanced Agents with Reflective Self-improvement | arXiv:2503.19271 | 反思+记忆增强自我改进 | 事件审计记录学习与固化轨迹 |

### C. 参数记忆/知识编辑与防遗忘（说明为何永久记忆先走外部耐久层）

| 文献 | 出处 | 可复用思想 | 青龙口径 |
| --- | --- | --- | --- |
| MEMORYLLM: Towards Self-Updatable Large Language Models | arXiv:2402.04624 | 可在权重内自更新记忆，但需专门训练 | 当前 80M 未具备该能力，不宣称权重内永久记忆 |
| MEMOIR: Lifelong Model Editing with Minimal Overwrite and Informed Retention | NeurIPS 2025 | 终身编辑要最小覆盖、保护旧知识 | 参数编辑必须过旧任务保持门禁；外部记忆先落地 |
| WISE: Rethinking the Knowledge Memory for Lifelong Model Editing | arXiv:2405.14768 | 知识编辑需兼顾可靠性与泛化 | 路线图：后续适配器/编辑实验走回滚与回归门禁 |
| Towards LifeSpan Cognitive Systems | arXiv:2409.13265 (TMLR) | 终身认知系统需要长期记忆与持续学习协同 | 记忆快照跨版本迁移 |
| Useful Memories Become Faulty When Continuously Updated by LLMs | arXiv:2605.12978v2 | 让 LLM 自动连续改写记忆会把有用记忆改坏；需防污染与验证 | 写入必须带 source/confidence/checksum，冲突按 key 显式 supersede，不静默覆盖；拒绝对抗性无来源改写 |

### D. 永久记忆评测基准（用于后续真实评测，不在本轮冒充成绩）

| 文献/基准 | 出处 | 关注能力 |
| --- | --- | --- |
| LongMemEval | ICLR 2025 | 长期交互记忆的信息抽取、多会话推理、时间推理、知识更新、拒答 |
| Evaluating Memory in LLM Agents via Incremental Multi-Turn Interactions | arXiv:2507.05257v3 | 增量多轮交互中的记忆评测 |
| LONGMINT | arXiv:2605.18565v1 | 长程多目标干扰下的记忆 |
| RECON | arXiv:2607.16716v2 | 长上下文组合推理 |
| AMA-Bench | arXiv:2602.22769 | 长程 Agent 应用记忆 |
| DynamicMem | arXiv:2606.22877v1 | 真实场景长程记忆 |
| Memoria-Bench | ICML 2026 | 长程自主 Agent 记忆综合基准 |
| OrgMemBench | GitHub paper | 组织长期记忆 |
| TReMu | ACL 2025 Findings (2025.findings-acl.972) | 多会话对话的神经符号时间推理 |

## 二、本轮实际落地

新增 `amika_ng/model_governance/permanent_memory.py`：

- **五层记忆**：`identity`、`preference`、`semantic`、`procedural`、`episodic`；SQLite + WAL + `synchronous=FULL`，重启不丢。
- **防重复/防污染**：规范化内容哈希去重；重复写入只强化重要度/置信度/访问计数；每条记录带 sha256 checksum，可校验完整性。
- **冲突与时间线**：同 `key` 的新事实会把旧 active 记录标为 `superseded` 并闭合 `valid_to`，保留 `history(key)`；`get(key, as_of=t)` 可按时间点回溯；召回与提示词上下文永不注入已废止版本。
- **检索**：中文二元组+英文词项词法匹配，叠加重要度、置信度、新近度、访问强化；`build_context()` 按字符预算生成可注入提示词的记忆块。
- **固化与遗忘**：`consolidate()` 将反复访问或高重要度 episodic 提升为 semantic（复用已有语义记忆去重），并归档陈旧低价值 episodic；`forget()` 支持软归档与硬删除并审计。
- **跨模型版本迁移**：`export_snapshot()`/`import_snapshot()` 带 schema、digest、逐条 checksum、model_version；快照被篡改会拒绝导入。模型晋级/回滚时记忆独立保留。
- **CLI**：`python -m amika_ng.model_governance.permanent_memory --db ... add|recall|context|consolidate|export|import|stats|check|history|forget`。

新增 `experiments/eval_permanent_memory.py`：受控自测覆盖信息检索、冲突更新时间线、去重强化、固化归档、上下文预算、重启持久化、快照迁移与篡改检测。

## 三、测试与结果

- `python -m unittest tests.test_permanent_memory -v`：7 tests OK。
- `python experiments/eval_permanent_memory.py`：27/27 通过（受控自测，非公开基准）。
- `python scripts/audit_architecture.py`：OK，外部 ML 框架违规 0，跨层违规 0。

## 四、真实边界与下一步

1. 永久记忆目前是**模型外部的耐久记忆层**（工具/上下文注入），不是权重内参数记忆；权重内记忆需走 `MemoryLLM/WISE/MEMOIR` 类训练与编辑路线，并过旧任务保持与幻觉门禁。
2. 27/27 是受控合成自测，不能当作 LongMemEval/LONGMINT 等公开基准成绩；下一步应构造/接入公开基准格式的真实会话集，输出可复核报告。
3. `consolidate()` 目前按重复访问/重要度/时间规则固化，尚未接入 LLM 语义抽取；为了避免“LLM 连续改写把记忆改坏”，任何自动抽取必须带来源、置信度、冲突确认与回滚。
4. 尚未与私有 `AmikaQinglong` 仓及网关对话记忆（`chat_memory` / `MemoryStore`）打通；下一步在主库网关侧增加开关，把 `PermanentMemory` 作为可选耐久记忆后端，并补 PII 脱敏/加密与多用户隔离。

## 五、来源链接

- https://arxiv.org/pdf/2505.00675v3
- https://arxiv.org/pdf/2610.35089.pdf
- https://arxiv.org/pdf/2603.07670.pdf
- https://arxiv.org/pdf/2404.13501
- https://aclanthology.org/2026.findings-acl.2069.pdf
- https://arxiv.org/pdf/2504.02441
- https://arxiv.org/pdf/2410.15665
- https://arxiv.org/pdf/2502.14802
- https://web3.arxiv.org/pdf/2512.18746
- https://arxiv.org/pdf/2605.13941v1
- https://proceedings.iclr.cc/paper_files/paper/2026/file/26407588dfb08e48c459c074ab6adb7d-Paper-Conference.pdf
- https://aclanthology.org/2026.emnlp-main.1364.pdf
- https://arxiv.org/pdf/2502.12110
- https://arxiv.org/pdf/2505.22101
- https://arxiv.org/pdf/2508.03341
- https://arxiv.org/pdf/2503.19271
- https://arxiv.org/pdf/2402.04624
- https://proceedings.neurips.cc/paper_files/paper/2025/file/809a560bf60984be05180c071c352eaa-Paper-Conference.pdf
- https://web3.arxiv.org/pdf/2405.14768
- https://arxiv.org/pdf/2409.13265
- https://arxiv.org/pdf/2605.12978v2
- https://proceedings.iclr.cc/paper_files/paper/2025/file/d813d324dbf0598bbdc9c8e79740ed01-Paper-Conference.pdf
- https://arxiv.org/pdf/2507.05257v3
- https://arxiv.org/pdf/2605.18565v1.pdf
- https://arxiv.org/pdf/2607.16716v2
- https://arxiv.org/pdf/2602.22769
- https://arxiv.org/pdf/2606.22877v1
- https://palm.seu.edu.cn/zhangml/files/ICML%2726a.pdf
- https://github.com/PandelisZ/OrgMemBench/blob/main/paper/OrgMemBench.pdf
- https://aclanthology.org/2025.findings-acl.972.pdf
