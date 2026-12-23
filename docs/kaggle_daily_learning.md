# Kaggle 社区每日学习与项目改进日志

## 目标与边界

- 每天在 Kaggle 社区学习公开的 Datasets / Notebooks / Models / Discussions，把可验证的思想用于完善 AmikaNG。
- 研发方向对标华智冰项目的持续学习、按阶段成长、创作/推理/编程/情感交互能力目标；产品身份和实体**只仅仅是东方青龙（龙女）**，不是华智冰、不称虚拟学生、不做任何第三方人物/项目的化身或复刻。
- clean-room 硬约束：只借鉴公开思想并登记来源链接，不复制、不引用第三方源码，不把未验证的收益写成已达成能力。
- 登录态与凭据只复用本机已有配置，不把密码、token、cookie 或 `kaggle.json` 内容写入仓库、日志或回复。

## 每日流程（定时任务：每天 11:15，用户本地时区）

1. 浏览 Kaggle 公开内容，筛选与项目当前目标相关的 2–3 个主题（小模型训练/持续学习/课程学习/评测/量化/多模态/Agent/情感交互）。
2. 记录来源 URL、核心思想、可迁移点、风险与 clean-room 合规判断。
3. 能安全落地的小改进直接写代码 + 单元测试；暂不能落地的进入待办，不夸大。
4. 运行相关单元测试与 `scripts/audit_architecture.py`，确认外部 ML 违规 0、跨层违规 0。
5. 追加当日日志并把改动提交推送到 `main`。

## 日志

### 2026-12-23

- 状态：已完成首次 Kaggle 社区学习并落地一个小改进（手动提前执行；每日 11:15 定时任务保留）。
- 学习主题与来源：
  1. **PRISM 提示词可靠性基准**（Kaggle notebook）：同一道题用最小/直接/结构/角色/谨慎分析 5 种提示写法分别评测，分开统计正确率、答复恢复率、指令遵循、一致性与提示敏感性、稳定错误率。
     来源：https://www.kaggle.com/code/shinesword/prism-notebook/input
  2. **持续学习临床 NER 讨论**：多任务序列训练时保留旧任务少量回放样本，可缓解灾难性遗忘；评价需同时看旧任务保持、前向/后向迁移，并与联合训练基线比较。
     来源：https://www.kaggle.com/discussions/accomplishments/528531
  3. **LLM Benchmark Item Response Matrix**：单次基准判定噪声很大（重复评测中有 18.7% 判定翻转）；指令约束越多遵循率越低，评测应保留样例级明细而非只看一个总分。
     来源：https://www.kaggle.com/datasets/kylefengkfeng209/llm-benchmark-item-response-matrix
  4. **SmolLM3 小模型公开训练配方**：3B 级小模型用“网页→代码→数学→推理”分阶段课程数据，再做推理中训与对齐；说明课程阶段化对小模型同样有效。
     来源：https://www.kaggle.com/refs/hf-model/HuggingFaceTB/SmolLM3-3B
- 落地项：
  - 新增主核模块 `amika_ng/selfmodel/prompt_eval.py`：自研实现选项解析 + 提示可靠性汇总（`recovery_rate` / `accuracy` / `agreement` / `prompt_sensitivity` / `consistent_wrong_rate` / `variant_accuracy`），纯标准库 + NumPy，未复制 Kaggle notebook 源码。
  - 能力调度器新增 `eval.prompt_reliability`（低风险），供 Agent 直接调用。
  - 新增 `tests/test_selfmodel_prompt_eval.py` 5 项测试；与成长账本测试合计 15 项通过；架构审计 216 模块（70 主核 + 146 工具箱），覆盖率 100%，外部 ML 违规 0、跨层违规 0。
- 待办（未执行，避免过度宣称）：
  - 用真实 P1 模型跑 PRISM 式多提示评测并把结果写入成长账本（需先补固定选择题集）。
  - 给成长账本补充前向/后向迁移字段（当前仅有 `retention_ratio` 保持红线）。
  - 建设“提示写法变体”评测清单，与现有 `experiments/eval_harness.py` 的配对统计合并报告。

### 2026-12-23（定时轮次）

- 状态：完成本轮 Kaggle 公开内容学习与一个小改进；未复制任何第三方源码，来源仅登记思想与链接。
- 学习主题与来源：
  1. **Clinical Trial NER 持续学习讨论/Notebook**：按任务序列训练并在后续阶段保留旧任务少量样本；评测同时看旧知识保持、前向/后向迁移、固定模型容量，并与合并数据联合训练基线对比；除整体加权 F1 外还看实体级/稀有类别 F1。
     来源：https://www.kaggle.com/discussions/accomplishments/528531 · https://www.kaggle.com/code/krishna2308/continual-learning-ner-clinic-trail
  2. **Selective Synaptic Dampening (SSD) 机器遗忘 Notebook**：NeurIPS 2023 Machine Unlearning 赛题的公开 notebook，核心是对特定参数做选择性抑制以实现定向遗忘，而不是全模型重训。
     来源：https://www.kaggle.com/code/luispintoc/selective-synaptic-dampening-ssd
  3. **SimpleQA 短答案事实性基准**：答案被显式分为 correct / incorrect / not attempted；理想行为是“有把握时答对、没把握时不作答”，强调模型知道自己知道什么，而不是只统计正确率。
     来源：https://www.kaggle.com/datasets/open-benchmarks/simpleqa-measuring-short-form-factuality-in-llms
- 对 AmikaNG 的启发：
  - 成长账本已经有 `retention_ratio` 保持红线，但缺少阶段×任务的迁移/遗忘量化；仅有 loss 或单一平均分无法区分“学会了新任务但忘了旧任务”。
  - 迁移指标必须来自真实评测矩阵，且没有 baseline 时不伪造 FWT；未通过能力门的学生仍记录真实指标，不自动晋级。
  - 知识评测后续应加入 abstention/三态统计，避免用“多答多错”换覆盖率；机器遗忘（SSD 类方法）风险较高，暂不落地，只登记研究项。
- 落地项：
  - `amika_ng/selfmodel/growth.py` 新增 `continual_metrics(matrix, baseline=None)`：从至少 2×2 的“训练阶段 × 任务”方阵计算 `bwt`、`forgetting`，有 baseline 时计算 `fwt`；拒绝非方阵与 NaN/Inf。
  - 成长账本记录接受并持久化 `bwt`/`fwt`/`forgetting`；`growth_record_from_meta` 支持从 meta 的 `evaluation_matrix`/`task_matrix`（及可选 `baseline`/`task_baseline`）自动回填；不改变分级门禁，也不把迁移指标伪装成能力分。
  - `tests/test_selfmodel_growth.py` 新增矩阵计算、异常输入、账本落盘与 meta 自动回填 2 项测试。
- 验证与边界：相关测试 `tests/test_selfmodel_growth.py` + `tests/test_p1_runtime_bridge_growth.py` + `tests/test_architecture_qinglong.py` 共 **20 passed**；`scripts/audit_architecture.py` OK（219 模块 = 72 主核 + 147 工具箱，覆盖率 100%，外部 ML 违规 0、跨层违规 0）。当前只提供指标计算与账本字段，尚未把 `eval_harness.py --growth` 的曲线自动转成阶段×任务矩阵，也没有真实任务矩阵评测结果，不能宣称模型已获得正迁移。
- 待办（未执行）：
  - 把 `experiments/eval_harness.py --growth` 的输出扩展为阶段×任务矩阵并自动写入成长账本。
  - 在知识评测中加入 SimpleQA 式 correct/incorrect/not_attempted 三态和 `abstention_rate`，与现有固定评测集对齐。
  - 评估机器遗忘/参数抑制方法是否适用于后续数据移除需求（高审查、暂不实现）。

### 2026-12-23（缺口补齐轮次）

- 状态：把上一轮登记的“下一步缺口”一次性落到代码、测试和实跑验证；未复制任何第三方源码，SSD 只作为 research-only 工具，不接入自动训练或线上推理。
- 落地项：
  - **成长曲线自动入账**：`experiments/eval_harness.py --growth` 增加 `retention_top1`，用 `growth.curve_to_task_matrix()` 把 checkpoint 曲线转成 2×2「训练阶段×任务（eval/retention）」矩阵，再经 `growth_record_from_curve()` 自动写入 `experiments/eval_runs/growth_ledger/growth_ledger.json`；账本记录持久化 `evaluation_matrix/task_names/stage_steps` 与 `bwt/fwt/forgetting`。已用 `--growth --seeds 1 --steps 40` 实跑三臂并生成 3 条矩阵记录（仅验证链路，小步数不宣称正迁移）。
  - **知识事实性三态评测**：新增 `amika_ng/selfmodel/knowledge_eval.py`，区分 `correct / incorrect / not_attempted`，统计 `abstention_rate`、`answered_rate`、`precision_when_answered`；能力调度器注册 `eval.knowledge_factuality`。
  - **SSD 机器遗忘研究工具**：新增 `amika_ng/selfmodel/unlearning.py`（`estimate_fisher` / `selective_synaptic_dampening` / `unlearning_score`），只对高重要性且未保护权重做有界抑制，输出审计统计；默认不启用。
  - **P1 云训练 kit**：`tools/p1/train.py` 新增 `--curriculum-stages`、`--replay-ratio`、`--snapshot-steps`，生成 `snap_<step>.pt`、`snap_<step>.meta.json` 与 `snapshots.json`；已用小语料 4 步实跑验证。
  - **6 情绪档位**：`pet_emotion.py` 扩为 calm/happy/curious/sleepy/alert/sad 六档，映射表情、Live2D 白名单动作与 pitch/rate/breath 韵律。
  - **P1 tokenizer 词表统一**：`P1RuntimeLM.attach_tokenizer_vocab()` + `P1Backend.status()` 显式输出 `model_vocab_size=32000`、`tokenizer_vocab=4512`、`effective_vocab_size=4512`、`vocab_unified=true`；token id 越界即拒绝。
  - **多模态联合训练扩容**：新增 `experiments/train_multimodal_joint.py`（smoke/scale_small/scale_medium），支持可复现合成多模态数据、训练/评测/检查点保存加载；`scale_medium` 实跑 467,328 参数、120 步、loss 4.9032→0.0331、token accuracy 1.0（仍为合成数据，不冒充真实大规模预训练）。
- 验证：相关 8 个测试文件 **50 passed**；`scripts/audit_architecture.py` OK（221 模块 = 74 主核 + 147 工具箱，覆盖率 100%，外部 ML 违规 0、跨层违规 0）。
- 仍待执行（诚实边界）：真实云 GPU 上的 P1 长程 curriculum/replay 续训、真实多模态语料的大规模端到端预训练；SSD 只有在独立遗忘集/保留集评测通过后才考虑接入。
