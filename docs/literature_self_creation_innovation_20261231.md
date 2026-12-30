# 青龙模型自我创造与创新能力：文献与落地（2026-12-31）

> 口径：只学习公开论文/综述的方法、指标与安全边界，不复制第三方代码或权重；本轮落地的是**可审计的受限创造/创新编排层**（种子组合、代理筛选、验证任务入队），不是宣称模型权重已具备真实世界首创能力。

## 一、检索到的权威/最新文献

| 文献 | 链接 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| Autonomous Research Agents: A Survey of AI Scientists and the Verification Gap（2026） | https://arxiv.org/html/2608.05179 | 区分“被评审认为新颖”和“经事实验证为真”；LLM 评委与专家相关性不稳定，存在重复想法与自评失效 | 所有候选标注 `unvalidated_proxy_only`；代理新颖度只相对本地语料，必须经独立评审/真实实验验证 |
| Recursive Self-Improvement in AI: From Bounded Self-Refinement to Autonomous Research Loops（2026） | https://arxiv.org/html/2607.07663 | 自改进强弱取决于评估信号层级；自证循环、多样性坍塌和模型坍塌来自评估器失效 | 创造引擎把自我评分与外部反馈分离，`evaluate_idea()` 只接受测试/评审等外部反馈；禁止用自评分宣布“已验证” |
| Heuresis: Search Strategies for Autonomous AI Research Agents Across Quality, Diversity and Novelty（2026） | https://arxiv.org/html/2606.25198 | 同时看质量、多样性、新颖性；完全新颖的想法稀少，且智能体会编造结果/奖励黑客 | 过滤器同时要求 grounding、可证伪评估计划、安全；保留失败样本，不把高新颖度等同于高价值 |
| Inducing Sustained Creativity and Diversity in LLMs（2026） | https://arxiv.org/html/2603.19519 | 常规解码趋向高频答案，随机/发散策略能扩大独特答案覆盖 | 模板轮换 + 多种子组合 + 代理新颖度去重，避免反复生成同一想法；后续可接自研模型发散解码钩子 |
| MindFlow: Mind Supernet Powered Thinking Flows for Research Idea Innovation（2026） | https://arxiv.org/pdf/2610.11966 | 研究想法需要同时平衡新颖性、合理性与可行性；用相对排序而非单点打分 | `screen_idea()` 多轴评分（novelty_proxy / groundedness / feasibility / safety），不达标给出拒绝原因 |
| Nomad: Autonomous Exploration and Discovery（2026） | https://arxiv.org/pdf/2603.29353v3 | 先建探索地图，候选洞见必须经独立验证器后才能进入报告 | 从生命周期文献/学习任务导入种子；候选进入 `creation_validation` 研究任务队列，验证前不宣称能力 |

## 二、本轮实际落地

新增 `amika_ng/model_governance/self_creation.py`（纯标准库，clean-room）：

1. **知识种子库**：`add_seed(text, source, tags, domain)` 强制要求来源，拒绝无来源种子；`ingest_lifecycle()` 从 `autonomous_lifecycle` 账本导入真实文献题录与学习任务。
2. **候选生成**：`compose_ideas()` 支持两种方式：
   - 本地确定性模板组合（跨域迁移、瓶颈反转、组合创新、约束松弛），可复现、可审计；
   - `generator` 钩子接入自研模型/Agent，要求每个候选给出 `seed_ids`，无效引用会被剔除。
3. **多轴筛选**：`score_idea()` 计算本地代理新颖度、来源 grounding、评估计划可行性、安全关键词检查；`screen_idea()` 通过则 `shortlisted`，否则 `rejected` 并写原因。
4. **验证优先**：`innovation_cycle()` 记录账本 `self_creation.json` 与 `events.jsonl`；候选默认 `unvalidated_proxy_only`。`evaluate_idea()` 只接受外部测试/评审反馈并更新为 `validated` / `invalidated`，避免自证循环。
5. **接入自主生命周期**：`AutonomousLifecycle.self_creation_cycle()` 在空闲时运行；`implement_creation` 属于确认动作，只有 `apply+confirm` 才把 shortlisted 候选转为 `creation_validation` 验证任务，不自动实现/上线/改权重。

## 三、测试与边界

- 新增 `tests/test_self_creation.py` 5 项：无来源拒绝、grounded 周期、外部生成器钩子+外部验证、危险/无依据候选拒绝、代理新颖度边界、生命周期确认门禁。
- 代理新颖度是相对本地语料的最大 Jaccard 距离，不是世界首创判定；任何“创新”结论必须经独立验证。
- 尚未接入真实 80M 模型权重做生成质量评测；`generator` 钩子已预留，待模型通过门禁后可接自研推理。

## 四、来源链接

- https://arxiv.org/html/2608.05179
- https://arxiv.org/html/2607.07663
- https://arxiv.org/html/2606.25198
- https://arxiv.org/html/2603.19519
- https://arxiv.org/pdf/2610.11966
- https://arxiv.org/pdf/2603.29353v3

## 五、自研模型 generator 接入（同轮补齐）

- 新增 `amika_ng/model_governance/self_model_generator.py`：`SelfModelIdeaGenerator` 只调用自研 `SelfModelBackend`（纯 NumPy `amika-tiny-1`，当前内置 248,928 参数），不接第三方云端模型；提示要求输出 JSON（title/hypothesis/approach/evaluation_plan/seed_ids），解析器兼容代码块，字段不全或非结构化输出会被筛选门禁拒绝。
- `AutonomousLifecycle.self_creation_cycle(use_self_model=True)` 优先走自研模型生成；若模型候选没有 shortlisted，记录 `self_model_attempt` 与 `fallback="template_after_self_model_no_shortlist"`，再回退确定性模板组合，避免把空结果伪装成创造成功；CLI 增加 `--use-self-model`。
- 真实运行实测（内置 `amika-tiny-1`，最大 80 token）：模型只输出 `{` 一个 token，`structured=false`，候选被门禁拒绝；随后模板回退得到 2 个 shortlisted 候选（未验证、未上线）。结论：钩子与回退链路已真实跑通，但当前小模型本体还不具备结构化创新生成能力，需等 80M/更强权重通过质量门禁后再评估模型生成质量。
- 新增 `tests/test_self_model_generation.py` 4 项：结构化 JSON 接受并 shortlist、非结构化输出保留但拒绝、后端不可用回退模板、空输出拒绝。
