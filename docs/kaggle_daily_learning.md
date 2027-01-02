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

### 2026-12-24（Kaggle 公开内容学习：Agent 记忆 / 持续学习基线 / 裁判聚合）

- 状态：完成本轮 Kaggle 公开内容浏览（Datasets / Notebooks / Models 检索 + 3 份公开 notebook 的说明与思路阅读），落地一个纯标准库评测工具；未复制任何第三方源码，未使用任何第三方数据/权重，来源只登记思想与链接。
- 学习主题与来源：
  1. **Agent 记忆：Session 与 Memory 分离**（Kaggle 5 Days of AI · Day 3b Agent Memory）
     来源：https://www.kaggle.com/code/kaggle5daysofai/day-3b-agent-memory
     核心：Session 是单轮对话的短期状态，Memory 是跨会话的长期知识库；两者必须显式分层，Memory 不会自动生效——要先 ingest（把 session 交给记忆服务），再给 agent 检索工具；生产型记忆服务在 ingest 时做 consolidation，提炼事实而不是把 50 条原始消息全存进去；检索有两种模式：reactive（agent 自己判断何时查，省 token 但可能忘查）与 proactive（每轮预载，召回有保证但更贵）；LLM 调用要配指数退避重试。
  2. **持续学习的最小可信基线**（Causal Learning and Continual Learning: A Tutorial）
     来源：https://www.kaggle.com/code/tahmidmir/casual-learning-continual-learning-a-tutorial
     核心：顺序训练 Task A → Task B 后必须回到 A 上重测（灾难性遗忘基线）；只报新任务分数等于自欺；教程还特意注入合成混淆特征做因果/不变性检查，用来判断提升来自真实信号还是捷径。
  3. **LLM-as-Judge 的工程约束**（AIMO 3: LLM as Judge）
     来源：https://www.kaggle.com/code/nahidhossainredom/aimo-3-llm-as-judge
     核心：开放式推理用 rubric 三维打分（相关性 / 逻辑严谨 / 连贯推进），不是只比最终答案；**代码明确不交给 LLM 打分**，改用确定性错误惩罚（语法/导入轻罚、运行时逻辑错误重罚）；先按阈值过滤低分链（整组都不达标时保留最好一条），再按票数做加权；多次尝试快速得到同一答案时直接跳过裁判，省一次昂贵评分。
- 对 AmikaNG 的启发：
  - 评测侧最该补的不是「再写一个打分 prompt」，而是裁判结果的**校验与聚合**：分数缺失/越界/NaN 必须拒绝，不能拿默认分掩盖裁判失败；票数只能小幅加成，不能让数量压过质量；代码能力继续走 `coding_eval` 的沙箱单测，绝不让模型给自己或别人的代码打主观分。
  - 成长账本已有 `bwt/forgetting` 与阶段×任务矩阵，方向与教程的「回测旧任务」一致；但还缺「混淆特征翻转」这类捷径探针，属于后续项（需要真实数据构造，暂不伪造）。
  - 记忆侧现有 `ChatMemory` 的 `recall_block` 是固定预算的 proactive 注入，缺 reactive 开关；这是成本与召回的取舍，登记为路线项，不在本轮改动线上行为。
- 落地项：
  - 新增 `amika_ng/selfmodel/judge_eval.py`（纯标准库、无第三方 ML 依赖）：`parse_judge_scores()` 严格校验三维 rubric（缺维度/非数值/NaN 拒绝，越界夹到 1–10）、`code_penalty()` 按错误类型做确定性扣分（runtime 3.0 / syntax·import 0.5，上限 10）、`score_trace()` 加权求最终分、`should_skip_judge()` 在「有效票数达标且答案完全一致」时跳过裁判、`aggregate_traces()` 按规范化答案分组 → 过滤低分链（整组不达标保留最好一条）→ 组均分 × (1 + 0.05·log2(票数+1)) 排名，未评分 trace 只计数不计分。
  - 新增 `tests/test_selfmodel_judge_eval.py`（9 项）：JSON/dict 解析与夹值、缺维度/NaN/空输入拒绝、代码扣分权重与上限、一致答案跳过裁判、分组去重、低分过滤、整组低分保底、未评分不猜分。
- 验证：`tests/test_selfmodel_judge_eval.py` + `tests/test_selfmodel_knowledge_unlearning.py` + `tests/test_selfmodel_growth.py` + `tests/test_architecture_qinglong.py` 共 **31 passed**；`scripts/audit_architecture.py` OK（231 模块 = 80 主核 + 151 工具箱，覆盖率 100%，外部 ML 违规 0、跨层违规 0）。
- 待办（未执行，诚实边界）：
  - 把 `judge_eval` 接到 `experiments/eval_harness.py` 作为**可选**判定器（需要真实多尝试输出，当前没有真实裁判跑分，不能宣称质量提升）。
  - 用只读文件访问能力做「纸面 done 抽检」，把 `coding_eval` 的 pass@1 与真实沙箱结果对齐。
  - 记忆侧增加 `recall_mode: proactive|reactive` 开关，并用评测对比 token 成本与召回；改前先补基线数据。
  - 捷径探针（混淆特征翻转）需要先有可控合成任务集，再谈「提升来自真实能力」。

### 2026-12-25（Kaggle 公开内容学习：泄漏判定 / 双过程记忆 / 切分方式）

- 状态：完成本轮 Kaggle 公开内容浏览（Datasets 检索 + Notebooks 检索 + 3 份公开竞赛说明/讨论阅读）。Kaggle CLI 的 kernels 检索中途出现过多次 ConnectionReset，属平台侧瞬时断连，已换关键词重试拿到结果，未反复无效重试；未复制任何第三方源码、数据或权重，只登记思想与链接。
- 学习主题与来源：
  1. **泄漏的判定法则：删掉"未来"之后数据，特征值变不变**（Memecoins: Pump or Dump · 官方 quickstart）
     来源：https://www.kaggle.com/competitions/memecoins-pump-or-dump/overview/quickstart
     核心：主办方给的判据是「某行特征值，若把该行之后才发生的数据删掉而发生变化，说明它在看未来」；并明确要求不要用打乱的 KFold，要按时间/来源切分且留间隔。更关键的一条工程事实：在同类竞赛里主办方让头部队伍剥掉泄漏特征重算，**排行榜几乎没动**——泄漏往往不带来真实增益，只是把已有工作悄悄作废。
  2. **双过程记忆：快适应层 + 稳定层 + 优先回放 + EWC 巩固**（讨论帖《Adaptive Learning Architecture of Dual-Process Hebbian-MoE》）
     来源：https://www.kaggle.com/paladim/discussion
     核心：把「LoRA 快适应」与「稳定权重」显式分层；回放缓冲按多信号算优先级（TD error / loss / novelty / age）而不是均匀采样；巩固阶段用 EWC + 知识蒸馏，并带"遗忘检测回滚"；专家按新颖性扩张。作者给的两条工程建议很实用：先用小规模（1B 参数 2 experts）验证机制，其次**先调 EWC 强度**——遗忘严重就加大，适应太慢就减小。
  3. **重复 KFold / 样本打乱在时间结构上会给出虚高 CV**（Sticker Sales 讨论 557127）
     来源：https://www.kaggle.com/competitions/playground-series-s5e1/discussion/557127
     核心：同一模型用重复 KFold 拿到异常好的分数时，第一反应应该是切分泄漏，而不是模型变强了。
- 对 AmikaNG 的启发（与今天团队会议直接对上）：
  - 我们昨天 5 万步训练 gate_loss 在 5000 步最优 1.1309 之后持续恶化，团队（砚舟）提出的质疑是「1.1309 可能是 train/val 同源泄漏喂出的虚低」。这条竞赛判据正好给了可执行做法：**量验证集 n-gram 有多少在训练集里出现过**，以此作为「能不能拿这个数字当基准」的闸门，而不是靠感觉吵架。
  - 过拟合的自变量是 **epoch 数**，不是步数。同样 5 万步：语料 7 万 token ≈ 2700 epoch，语料 500 万 token 只有几个 epoch。因此验收应当写「去重后 token 数 + epoch 上限」，而不是「跑多少步」。
  - 回放机制（T222 保持率 0.281→0.0）对照讨论帖：固定 `replay_ratio=0.25` 均匀抽，很可能根本没覆盖到旧任务分布；正解方向是按任务配额 + 优先级（loss/novelty）采样，而不是加大比例。这条登记为路线项，本轮不动训练代码（无真实数据不伪造结论）。
- 落地项（本轮真实实现）：
  - 新增 `amika_ng/selfmodel/leak_audit.py`（纯标准库、无第三方 ML 依赖）：`normalize_text()` 统一大小写/引号/标点/空白；`char_ngrams()` 字符级 n-gram（中英文通用，不依赖分词器）；`overlap_report()` 给出训练/验证重叠率、判定（pass / fail / insufficient）与命中最高样本；`estimate_epochs()` 用「已处理 token ÷ 语料 token」算 epoch，语料为空返回 0 而不是 inf；附带 CLI（`--train/--val/--n/--threshold/--json`），可直接被团队流水线调用。
  - 判定口径刻意做严：验证集为空或过短一律判 `insufficient`，**不允许拿"没有验证集"冒充"没有泄漏"**；重叠率等于阈值也判 fail（严格小于才算过）。
  - 新增 `tests/test_selfmodel_leak_audit.py`（11 项）：n-gram 切分、过短文本、引号/大小写归一、全同=100%、无关=0、阈值边界、空验证集判 insufficient、最差样本排序、epoch 手算与零/负数保护、CLI JSON 端到端。
- 验证：`tests/test_selfmodel_leak_audit.py` + `test_selfmodel_judge_eval.py` + `test_selfmodel_growth.py` + `test_architecture_qinglong.py` 共 **37 passed**；`scripts/audit_architecture.py` OK（234 模块 = 81 主核 + 153 工具箱，覆盖率 100%，外部 ML 框架违规 0、跨层违规 0、旧 llama/GGUF 残留 0）。
- 待办（未执行，诚实边界）：
  - 用 `leak_audit` 对**真实 738 行语料**跑一次审计并出报告（需要真实语料与切分方式，属 T225，由砚舟执行）。在审计结果出来前，1.1309 不得当基准、不得对外宣称能力。
  - 把 `leak_audit` 接进训练前置闸门（训练脚本启动前自动跑，fail 则拒绝启动），需要改 `experiments/` 训练入口，留待与 T227 运行时打通一起做。
  - 回放侧改成「按任务配额 + 优先级采样」（对齐讨论帖的 priority buffer 思路），需先有任务分组标注，T222 仍未闭环。
  - 本轮未做任何模型训练，不宣称任何能力提升。

### 2026-12-26（Kaggle 公开内容学习：智能体轨迹评测 / 结构化评分 / 推理延迟主导项）

- 状态：完成本轮 Kaggle 公开内容浏览（kernels 检索 4 组关键词 + 3 份公开 notebook 的说明性文字阅读）。Kaggle CLI 2.2.6 登录态有效（账号 terryzhangku，凭据仅本机存在，未写入日志/仓库/回复）。未复制任何第三方源码、数据或权重，只登记思想与链接（clean-room）。
- 学习主题与来源：
  1. **智能体评测：观测是事后，评测是事前；必须评「工具轨迹」而不只是最终文本**
     来源：https://www.kaggle.com/code/kaggle5daysofai/day-4b-agent-evaluation
     核心：可观测性（observability）在问题暴露后才给数据，属被动；评测（evaluation）是主动拦截，靠持续跑评测集提前发现质量退化。智能体与传统软件的根本差异是**非确定性**——用户指令含糊、prompt 小改就换行为、工具调用路径不稳定，所以只比最终回复会漏掉「答案对了但走错路径」的情况。指标分两类：**工具轨迹**（调了哪些工具、参数、顺序）与**最终回复**。做法是把评测集（evalset）与通过阈值（config）拆成两个文件，每次改动重跑同一套 case 做回归检测。
  2. **评分结果必须结构化可解析，解析失败不能被默认分掩盖**
     来源：https://www.kaggle.com/code/markishere/day-1-evaluation-and-structured-output
     核心：开放式输出难量化，所以用 LLM 当评分器时要用 schema 约束输出（否则解析失败被静默填默认分，等于假分）；评估要在**小测试集上快速迭代**，并用来比较不同模型的价格/性能权衡。教程还点明 pointwise（单条绝对打分）与聚合多次运行的做法。
  3. **推理延迟的主导项是「输入长度 + 输出 token 数」，不是模型大小**
     来源：https://www.kaggle.com/code/cdeotte/infer-34b-with-vllm
     核心：34B 模型能在限时内跑完 2.5 万条，靠的是三条工程手段叠加：vLLM 提速、AWQ 4bit 量化避免显存 OOM、把输入截到 1024 token 且只让模型输出 1 个 token。对「跑不动就换模型」的直觉是个反例：**先砍长度再谈换模型**。
- 对 AmikaNG 的启发：
  - 我们昨天落地了 `judge_eval.py`（裁判分数校验与聚合），但它只管「评分结果怎么算」，不管「智能体有没有按正确的工具路径做事」。团队现在 30 人派单、多工具调用，恰好缺「轨迹」这一层：一个任务 final 说「已完成」，实际可能没调 `commit`、没跑测试。
  - `leak_audit` 的判定口径（insufficient 不许冒充 pass）应当沿用到评测：**没有用例、没有轨迹，都不能算通过**。
  - 回归检测要和团队「驳回—重提」流程对上：同一批 case 在改动前后各跑一次，分数掉超过容差就判回归，而不是靠评审肉眼看 diff。
  - vLLM 那条属推理侧，登记为路线项：`quant_ab` 上 Kaggle GPU 时应同时记录「输入长度/输出 token 数」对延迟的贡献，否则量化收益会被长度噪声盖住。
- 落地项（本轮真实实现）：
  - 新增 `amika_ng/selfmodel/trace_eval.py`（纯标准库、无第三方 ML 依赖）：
    - `normalize_call()` 把一次工具调用压成（工具名, 键序无关的规范化参数），支持 `{name,args}` 与 `[name,args]` 两种写法；
    - `compare_trajectory()` 支持 `exact` / `in_order` / `any_order` 三种比对：`in_order` 允许中间夹额外调用但惩罚缺项与乱序，`exact` 要求序列完全一致，`any_order` 只看多重集合；**期望为空时，只有实际也没调工具才给满分**，不允许「没写期望」自动通过；
    - `check_response()` 做必含/禁含/长度三项确定性检查，空回复一律不通过；
    - `score_case()` 按 0.6/0.4 加权轨迹与回复；用例既没写期望工具、也没写回复约束时返回 `status=unspecified`、`score=None`，不猜分；
    - `aggregate()` 给均值、通过率、未达阈值清单；**没有可计分用例时返回 `insufficient`**；
    - `regression_check()` 只比两次都存在的用例，按容差判定 `regressed`，新/缺用例单列；没有共同用例返回 `insufficient`；
    - 附带 CLI（`--evalset/--traces/--baseline/--threshold/--tol/--json`），可被流水线直接调用。
  - 新增 `tests/test_selfmodel_trace_eval.py`（17 项）：参数键序归一、in_order 允许额外调用仍满分、乱序扣分、exact 拒绝多余调用、any_order 忽略顺序、未知模式报错、空期望不白送分、空回复/禁含/长度边界、未声明用例不计分、0.6/0.4 加权精确值、insufficient 保护、回归检出与容差、缺轨迹单列、CLI 端到端。
- 验证：`test_selfmodel_trace_eval.py` + `test_selfmodel_judge_eval.py` + `test_selfmodel_leak_audit.py` + `test_selfmodel_growth.py` + `test_architecture_qinglong.py` 共 **54 passed**；`scripts/audit_architecture.py` OK（243 模块 = 88 主核 + 155 工具箱，覆盖率 100%，外部 ML 框架违规 0、跨层违规 0、旧 llama/GGUF 残留 0）。
- 待办（未执行，诚实边界）：
  - 需要在**真实运行轨迹**上跑一次才能说有效：目前只有工具与测试，没有任何 real trace，不能宣称「评测体系已生效」。
  - 把 `trace_eval` 接到团队派单流水线（每个任务收工前自动跑一次场景 case），需要先在 `team/` 侧定义 case 集与 trace 落盘格式。
  - 用户模拟（generative user）属长期项，本轮不涉及。
  - `quant_ab` 记录「输入长度 / 输出 token 数」维度，需先有 Kaggle GPU 配额可用（研微 T386 在推）。

## 2026-12-27 学习记录（Kaggle 公开内容，clean-room 只登记思想与链接）

凭据说明：沿用本机已配置的 Kaggle CLI 登录态（账号 terryzhangku），未把密码 / token / cookie / kaggle.json 任何内容写入日志、仓库或本文件。

### 今日渠道

- `kaggle datasets list / kernels list / models get / search -t model`
- 论坛 `forums topics list` 返回 403（无该资源访问权），未强行绕过；改用模型卡、数据集元数据与搜索索引获取公开文本。

### 三条关键思想

**1. 小模型的价值在"专精单一动作"，不在当通用大脑。**
Kaggle 模型卡 `google/functiongemma`（https://www.kaggle.com/models/google/functiongemma ）写明：270M 模型与 Gemma 3 同架构，专门为函数调用训练，且"不打算直接当对话模型"，必须针对具体任务再微调。给出的对照是 Mobile Actions 任务上基础模型 58% → 微调后 85%。
对我们的意义：本地 3B 通道应当按"工具调用 / 路由 / 短任务"考核，不按人格或通用对话考核——这与团队既定口径一致，今天拿到的是外部同类证据，不是我们自说自话。

**2. 函数调用要按四类分档评测，不能只看"像不像"。**
同一张卡片按 BFCL 报 Simple / Parallel / Multiple / Relevance / Irrelevance 五列，其中 Parallel Multiple 只有 29.5、Live 系列 20.8，而 Simple 有 61.6——**"一次调一个"和"一次调多个、还要在多工具里选对"是两种能力，会被平均分掩盖**。
对我们的意义：团队派单与本地通道此前只有"能不能答"的粗判，缺"选错工具 / 漏调并行 / 该不调却调"的量化口径。

**3. 端侧性能必须成套报告，且测试条件固定。**
卡片把 量化方案 / 上下文长度 / prefill tps / decode tps / TTFT / 模型体积 / 峰值 RSS 放在一张表里，且固定 512 prefill + 32 decode token（例：dynamic_int8、1024 上下文、1718 prefill tps、125.9 decode tps、TTFT 0.3s、288MB 权重、551MB 峰值）。
对我们的意义：我们过去记"能用/卡"这种主观结论，无法比较两条通道，也无法证明降档有效。

### 落地（已实现并通过测试）

新增 `eval/tool_call_conformance.py`（纯标准库，无外部 ML 框架）：

- `score_case()` 按四类打分：simple / multiple（含干扰工具与 enum 守卫）/ parallel（要求覆盖齐全且无重复）/ irrelevant（该不调就不能调，闲聊回"不需要工具"算通过）。
- `validate_arguments()` 校验 required / type / enum / 未定义参数，布尔冒充数字单独拦。
- `aggregate()` 保留每个类别的分母，**不允许用总平均掩盖 parallel 塌方**。
- `perf_record()` 按上面第 3 条的口径记录一次通道体检，派生 `rss_over_model`，并对 TTFT>5s、decode<3 tok/s、内存超权重 3 倍给提示（只提示，不替团队决定升降档）。
- CLI：`python eval/tool_call_conformance.py --cases eval/fixtures/tool_call_cases.json --self-test`

用例 `eval/fixtures/tool_call_cases.json` 8 条（四类各 2 条，含"缺必填参数""选错工具""并行漏一个""该不调却调"这些真实故障形态）。

### 验证结果

- `pytest tests/test_tool_call_conformance.py -q` → **12 passed**
- `pytest tests/test_architecture_qinglong.py tests/test_tool_call_conformance.py -q` → **16 passed**
- `python eval/tool_call_conformance.py --cases ... --self-test` → 8/8，四类各 2/2，准确率 1.0
- `python scripts/audit_architecture.py` → OK：246 模块 = 87 主核 + 159 工具箱，覆盖率 100%，外部 ML 违规 0、跨层违规 0、旧 llama/GGUF 残留 0

### 诚实边界与下一步缺口

- 目前 `--self-test` 跑的是**内置桩**，证明"评分器本身可用"，**不能证明任何真实模型达标**；接真实通道必须调用 `evaluate(cases, runner)` 并附原始输出与退出码。
- 8 条用例只够做冒烟，不够做验收；要按四类各 40 题扩到 160 条（与 P0 冲刺里 `eval_set_v1` 的规模要求一致），目前 `eval/suite/eval_set_v1.jsonl` 仍不存在。
- `perf_record()` 只提供记录口径，还没有自动采集（prefill/decode/TTFT 需要从网关侧打点取），归到 T328 语音链路体检一类任务里一起做。
- 持续学习侧今天只拿到"rehearsal / EWC 类教程很多"这种索引级信号（例：https://www.kaggle.com/code/tahmidmir/casual-learning-continual-learning-a-tutorial ），**没有可核验的实验结论**，因此只登记为待办：成长账本要显式记录回放比例与遗忘度量（backward transfer），不做虚假宣称。
- 未复制任何第三方源码；上述均为模型卡/元数据/索引层面的公开描述与自行实现。

## 2026-12-30 学习记录（Kaggle 公开内容，clean-room 只登记思想与链接）

凭据说明：沿用本机已配置的 Kaggle CLI 登录态（账号 terryzhangku），未把密码 / token / cookie / kaggle.json 任何内容写入日志、仓库或本文件。当天 `kaggle models list`、`kaggle datasets list` 与公开页面抓取可用；`kaggle kernels list` 与个别查询出现间歇性 SSL EOF，未反复无效重试，改用公开页面与检索索引补齐。

### 三条关键思想

1. **持续学习不能只报一个总分，必须换训练顺序复测并看每个任务的遗忘。**
   来源：https://www.kaggle.com/code/ntmduyn/nlp-finalproject/output
   该公开 notebook 的产物清单显示：小型 T5 模型用回放做持续学习时，分别跑了 order A / order B 两套任务顺序，输出包括每任务遗忘表（forgetting_per_task）、分顺序指标、表现矩阵热图与汇总表。单看一个顺序的 BWT/forgetting，会把顺序带来的波动误当成模型能力。
   对 AmikaNG 的启发：我们已有 `continual_metrics`（单个阶段×任务矩阵的 BWT/FWT/forgetting），但 80M 课程只登记了一套顺序；应显式比较多个任务顺序、报告跨顺序极差并标出最差顺序，样本不足时返回 `insufficient`，不把单顺序结果当成稳健达标。

2. **小代码模型的课程学习是数据组织与对照实验，不是只加训练步数。**
   来源：https://www.kaggle.com/datasets/kamelmohammedyamani/tinypy-for-curriculum-learning
   该数据集面向“小代码语言模型课程学习”，同一批生成代码按 `all / hybrid / incremental / sequential` 等课程形态组织，配套论文《Curriculum Learning for Small Code Language Models》。它提示课程要作为可比较的实验变量：数据顺序、混合比例和难度递进都要有明确版本与固定评测。
   对 AmikaNG 的启发：我们的 `curriculum_80m.json` 已有 A/B 阶段配额与 replay_ratio，但还缺“同一语料不同课程形态”的对照记录；后续应在自有代码语料上按 clean-room 方式做课程形态 A/B 对照，并把课程版本、顺序和评测结果写进成长账本，而不是只记录训练步数。

3. **小模型要为端侧/受限算力分别报告有效参数与总参数，并把会话状态规则写进协议。**
   来源：https://www.kaggle.com/models/google/gemma-4
   模型卡写明：端侧小模型用 Per-Layer Embeddings（每层独立的小型 token 查表）提升参数效率，E2B 标称“有效参数 2.3B / 含嵌入总计 5.1B”，E4B 为 4.5B / 8B；注意力采用局部滑动窗口与全局层混合且最后一层固定为全局；图像有 70/140/280/560/1120 的可变视觉 token 预算；多轮对话中历史只保留最终回复，不能把上一轮的思考内容再塞回历史；多模态输入建议图像在文本前、音频在文本后。
   对 AmikaNG 的启发：1) 80M/10M 报告和门禁应同时列“总参数 / 活跃或有效参数 / 实际权重文件字节数”，不能只报一个参数字；2) 团队多轮对话历史应过滤思维链/草稿内容；3) 视觉与语音接入后按任务难度调 token/帧预算；4) 混合注意力与固定全局末层可作为后续架构实验项登记，不直接宣称收益。

### 落地项（本轮真实实现）

- 修改 `amika_ng/selfmodel/growth.py`（纯标准库 + NumPy，未复制第三方源码）：
  - 新增 `continual_order_report(matrices, orders=None, baseline=None, sensitivity_tol=0.05)`：输入 `{顺序名: 阶段×任务方阵}`，逐顺序复用 `continual_metrics` 计算 BWT/FWT/forgetting，并给出每任务 `forgetting_by_task` / `bwt_by_task`；汇总均值、最差值、最差顺序与跨顺序极差；跨顺序极差超过阈值时判 `order_sensitive`，否则 `stable_within_tol`；只有一个顺序时返回 `status=insufficient`，不冒充已验证顺序稳健；同时校验方阵、有限值、任务集合一致。
  - `GrowthLedger.record` 与 `growth_record` 新增可选参数 `order_matrices`、`order_names`，把多顺序报告写入成长账本的 `continual_orders` 字段；不自动用它篡改单矩阵的 bwt/forgetting。
  - `growth_record_from_meta` 支持从训练/评测 meta 中读取 `order_matrices`（或 `evaluation_matrices_by_order`）与 `order_names`（或 `task_orders`）并落账。
- 修改 `tests/test_selfmodel_growth.py`：新增多顺序顺序敏感性、单顺序 insufficient、非法矩阵/任务集合校验、成长账本与 meta 落账测试。
- 验证结果：
  - `pytest tests/test_selfmodel_growth.py tests/test_selfmodel_trace_eval.py tests/test_selfmodel_judge_eval.py tests/test_80m_growth.py -q` → **43 passed**
  - `python scripts/audit_architecture.py` → OK：135 模块 = 112 主核 + 23 工具箱，覆盖率 100%，外部 ML 框架违规 0、跨层违规 0、旧 llama/GGUF 残留 0。

### 待办与诚实边界

- 本轮只是给成长账本补了“多顺序比较与顺序敏感性报告”的工具和测试，**没有在真实 80M 训练上跑多顺序评测**，不能宣称 80M 已具备顺序稳健的持续学习能力；80M 目前仍是候选权重，线上仍是 10M v3。
- 课程形态对照（all / hybrid / incremental / sequential）需先在自有代码语料上建立固定评测集与课程版本表，登记到后续训练任务；不直接下载第三方数据集源码或数据。
- 有效参数/总参数分列已记录为 80M 门禁与报告修订项，尚未改 `scripts/80m_gate.py`。
- 多轮会话历史过滤思维链内容属于团队运行时改动项，登记给交互层走查，不在本轮自研模型仓库中直接改运行服务。
- 混合滑动窗口/全局注意力、可变视觉 token 预算、PLE 类参数高效结构仅作后续架构候选登记，需单独做消融后再决定是否进入青龙模型主线。

## 2026-12-31 学习记录（Kaggle 公开内容，clean-room 只登记思想与链接）

凭据说明：沿用本机已配置的 Kaggle CLI 登录态（账号 terryzhangku），未把密码 / token / cookie / kaggle.json 任何内容写入日志、仓库或本文件。当天 `kaggle datasets/kernels/models list` 与公开 notebook 元数据读取可用；datasets 查询出现过一次 SSL EOF，未反复无效重试，改用 kernels / models 与公开 notebook 说明文字完成本轮学习。

### 三条关键思想

1. **Session 是 Events + State；State 必须按会话隔离并用前缀分区。**
   来源：https://www.kaggle.com/code/kaggle5daysofai/day-3a-agent-sessions
   核心：Session 保存单次连续会话的按时间事件（用户输入、模型回复、工具调用、工具输出），State 是会话内共享的 `{key, value}` 便签；State 默认按 session 隔离，不跨用户、不跨 Agent 自动共享；公开做法用 `user:`、`app:`、`temp:` 前缀区分可跨会话、应用级与临时状态，跨会话共享需要显式搬运指定键，而不是把整段历史复制过去。
   对 AmikaNG 的启发：团队多个 Agent 轮流接同一任务时，不能把整段对话历史当状态传来传去；应把用户偏好、应用级配置、临时草稿分区，临时键不落持久化、不随共享复制，避免会话间串味与隐私泄漏。

2. **上下文压缩要按阈值触发并保留最近重叠窗口，旧事件不能静默消失。**
   来源：https://www.kaggle.com/code/kaggle5daysofai/day-3a-agent-sessions
   核心：长会话把全部 events 带进模型会持续抬高延迟与成本；公开实现用 `compaction_interval`（每 N 轮触发）与 `overlap_size`（保留最近若干轮做重叠）控制压缩，旧事件被替换为一条摘要事件，摘要可以接入自定义 compactor，静态指令另用 context caching 降低重复开销。
   对 AmikaNG 的启发：我们已有长期记忆与对话记录，但缺“会话内旧事件压缩”这一层。压缩必须可审计：原始旧事件另存为 archived_events，活动上下文只放一条摘要事件；没有模型摘要器时可退回确定性摘录摘要并标注方法，摘要器报错要记录原因而不是假装总结成功。

3. **多模态对话微调只对助手回复计算损失，注意 BOS 重复与适配器导出边界。**
   来源：https://www.kaggle.com/code/danielhanchen/gemma-3n-4b-multimodal-finetuning-inference
   核心：公开 notebook 用统一的对话模板渲染多轮消息，再通过 completion-only masking 只在助手输出 token 上算 loss，忽略用户输入部分；模板处理器会自动加 BOS，因此需要避免在渲染文本里重复保留 BOS；LoRA 只保存适配器，部署前还要单独做合并或导出，不能把适配器文件当成完整模型；示例给出多模态采样建议 `temperature=1.0, top_p=0.95, top_k=64`，但属于特定模型卡建议，不是通用真理。
   对 AmikaNG 的启发：后续检查自有 `multimodal_training.py` 的对话/多模态损失掩码与 BOS 处理，必须用真实 token 序列验证“只算助手回复”而不是靠配置声明；LoRA 产出与可部署权重分开登记，避免把适配器或中间检查点冒充完整模型能力。

补充线索（情感语音）：Kaggle notebook `homohl/speech-emotion-recognition-in-tinyml`（https://www.kaggle.com/code/homohl/speech-emotion-recognition-in-tinyml ）用 valence–arousal 二维情感模型把 Angry/Sad 合并为 Unpleasant，配合 RAVDESS/TESS/SAVEE 多说话人数据、噪声/变速/变调增强，并报告分类别 F1 与混淆矩阵（公开结果整体 accuracy=0.73，Neutral 0.84 / Happy 0.66 / Surprise 0.64 / Unpleasant 0.76）。启发：我们的 6 情绪档位后续应补“粗粒度情感轴 + 分类别 F1/混淆矩阵”评测，不能只看整体准确率；真实自研语音情感模型本轮未训练，只登记方法与来源。

### 落地项（本轮真实实现）

新增 `amika_ng/selfmodel/session_context.py`（纯标准库，无第三方 ML 依赖，未复制任何第三方源码）：

- `compact_events(events, compaction_interval=6, overlap_size=2, max_summary_chars=800, summarizer=None)`：
  - 达到 `compaction_interval` 才触发；保留最近 `overlap_size` 条原始事件，把更早事件压成一条 `kind=compaction_summary` 摘要事件；
  - 返回 `archived_events` 保存被压缩旧事件的副本，原输入不被修改；摘要事件 meta 记录压缩条数、保留条数、角色计数、被压事件 id、摘要方法与截断标记；
  - 默认使用确定性摘录摘要（明确标注 `deterministic_extractive`，不冒充 LLM 语义总结）；自定义摘要器返回空或抛错时回退确定性摘要，并把异常写入 `stats.summarizer_error`；
  - 校验 interval/overlap/摘要长度/事件结构，避免把全部事件压掉或无限触发。
- `SessionState(session_id, values=None)`：
  - 只接受 `user:` / `app:` / `temp:` 前缀键，键值用 JSON 往返做深拷贝并拒绝 NaN/Inf 与非序列化对象；
  - `export_persistable()` / `to_persistable_json()` / `from_persistable()` 只持久化 `user:` 与 `app:`，`temp:` 不入快照；反序列化发现 `temp:` 直接拒绝；
  - `share_to(target, keys=None)` 是显式跨会话共享入口，只共享可持久化键，跳过并报告 `temp:` 键，缺失键单列；不提供隐式共享。
- 新增 `tests/test_selfmodel_session_context.py`（13 项）：阈值未触发、触发后重叠保留与归档、摘要角色/内容、自定义摘要器、摘要器异常/空返回回退、摘要截断、参数/事件校验、状态前缀与隔离、深拷贝保护、临时状态不持久化与快照往返、显式共享跳过 temp/报告缺失、NaN 与空 session 拒绝。

### 验证结果

- `pytest tests/test_selfmodel_session_context.py tests/test_selfmodel_trace_eval.py tests/test_selfmodel_growth.py tests/test_selfmodel_leak_audit.py tests/test_selfmodel_judge_eval.py tests/test_selfmodel_prompt_eval.py tests/test_selfmodel_knowledge_unlearning.py tests/test_architecture_qinglong.py -q` → **79 passed**
- `python scripts/audit_architecture.py` → OK：140 模块 = 117 主核 + 23 工具箱，覆盖率 100%，外部 ML 框架违规 0、跨层违规 0、旧 llama/GGUF 残留 0。
- 附带运行 `tests/test_selfmodel_memory_store.py` 时有 1 项既有失败：`test_core_exports_and_old_package_removed` 检测到 `amika_ng.memory` 命名空间仍存在；本轮未改该目录，未将其计入通过结果。

### 待办与诚实边界

- 本轮只提供会话上下文压缩与状态隔离工具及测试，**没有接入线上对话/团队调度默认路径**，不能宣称线上上下文成本已下降或会话串味已解决；接入前需在真实会话回放上对比摘要保真度、token 成本与工具调用轨迹。
- `SessionState` 目前是内存对象与 JSON 快照工具，未接 SQLite/服务端持久化；真实重启恢复与大并发会话隔离需后续接入现有存储层。
- completion-only masking 与 BOS 一致性尚待对 `multimodal_training.py` 做代码走查与真实 token 测试，本轮未修改该训练路径，也未宣称多模态微调指标提升。
- 情感语音仅登记 valence–arousal 粗粒度标签、增强策略与分类别 F1 报告口径；未训练自研语音情感模型，不能把 notebook 的公开 accuracy 0.73 当成本项目能力。

## 2026-12-31 晚间轮次（智星云 V100 续训 + 脉冲语言模型文献完善）

- 状态：使用本机已配置的 Kaggle CLI 登录态（账号 terryzhangku，未记录任何密码/token/cookie/kaggle.json 内容）检索了脉冲网络相关公开内容；同时检索了 2025–2026 年脉冲语言模型/训练稳定性文献，落地 1 个报告审计模块与 9 项测试；智星云学生时长卡 V100-32GB 实例已启动 80M 自研 LIF 续训（结果见文末更新）。
- Kaggle 公开内容浏览（只登记思想与来源链接，未复制第三方源码/数据/权重）：
  1. **Neuromorphic Computing Logs**（Kaggle Dataset）：模拟神经形态脉冲事件日志，字段含 neuron_id、timestamp、spike_event、synaptic_weight、input_stimulus、network_state；定位为可复现的脉冲活动诊断/异常检测练习数据，不是语言模型训练语料，本轮未下载、未混入青龙语料。
     来源：https://www.kaggle.com/datasets/ahsanneural/neuromorphic-computing-logs
  2. **MNIST spiking neural network**（Kaggle Notebook，公开 votes 188）：经典 MNIST 脉冲网络教学 notebook，价值在于展示“脉冲网络的小数据可复现实验”结构；仅为方法了解，未复制代码。
     来源：https://www.kaggle.com/code/dlarionov/mnist-spiking-neural-network
  3. Models 检索 `spiking` 返回多为关键词噪声（如 Wikipedia attention decay 等），Discussions 站内检索无返回；本轮不把无关模型/讨论强凑为学习材料。
- 相关文献与对 AmikaNG 的启发（clean-room，只吸收思想，不复制源码）：
  1. **Stabilizing Direct Training of Spiking Neural Networks: Membrane Potential Initialization and Threshold-robust Surrogate Gradient**（arXiv 2511.08708v1）：指出用代理梯度直接训练内部脉冲参数（尤其阈值 V_thr）对阈值尺度高度敏感；提出 TrSG，在训练前向把脉冲乘以阈值，使代理梯度对阈值尺度不变，并配合膜电位初始化 MP-Init 稳定训练。启发：我们 `experiments/spiking_transformer.py` 已有 `trsg` 开关，但本轮长训使用 `--trsg 0`；下一轮应对 TrSG/MP-Init 做短程消融，不能直接宣称收益。
     来源：https://arxiv.org/pdf/2511.08708v1
  2. **NeuronSpark: Selective Spiking State Space Models with Adaptive Computation for Language Modeling**（arXiv 2603.16148v2）：指出固定脉冲神经元对每个 token 用同一放电敏感度，会产生密集放电或静默放电两种极端，单靠全局阈值难解；用 token 内容相关的 decay/gain/threshold 选择性动力学 + 门控关联记忆，在 1.1B 参数/2.1B tokens 上从头预训练。启发：本轮实测 mean_firing_rate≈0.40，仍偏密集；下一阶段应加入逐层/逐 token 放电率正则与输入相关的阈值/衰减调制，而不是只调全局阈值。
     来源：https://arxiv.org/html/2603.16148v2
  3. **SymbolicLight V1: Spike-Gated Dual-Path Language Modeling at High Encoder Spike Sparsity**（arXiv 2605.21333）：用 LIF 二值门控配合连续残差流、双路径混合器和 ATan 代理梯度，在 194M 模型/3B token 上把与 GPT-2 201M 的 token 加权 PPL 差距压到 7.7%；说明“连续残差流 + 脉冲门控”比纯二值化更利于语言建模。启发：与我们现有 residual-centering/coact attention 路线一致；下一步可做“残差流保持 FP32、仅 LIF 分支脉冲化”的消融，不改变自研内核与 clean-room 边界。
     来源：https://arxiv.org/html/2605.21333
  4. **Adaptive Spiking Neurons for Vision and Language Modeling**（arXiv 2604.12365）：ASN/NASN 用可训练膜电位动力学与归一化稳定训练。启发：把 LayerNorm/归一化放进自适应脉冲神经元内部（而非只放在 Transformer block 外）是后续结构候选。
     来源：https://arxiv.org/pdf/2604.12365
  5. **sLoTh: Parameter Efficient Continual Learning for Sparse Event-based Transformers**（arXiv 2608.26720）：冻结骨干，仅更新低秩注意力适配器和共享神经元阈值调制，无需回放缓冲即可持续学习。启发：后续 80M 继续学习阶段可评估“共享阈值调制 + 低秩适配”作为低成本持续学习方案，但必须先做旧任务回放校验。
     来源：https://arxiv.org/pdf/2608.26720
- 本轮真实落地项：
  - 新增 `amika_ng/selfmodel/spiking_training_audit.py`（纯标准库、无第三方 ML 依赖）：审计 80M LIF 训练报告自洽性——`gate_pass` 必须与 `val_token_acc / mean_firing_rate / gate_acc_threshold` 一致；检查 NaN/越界放电率、报告 best_val_loss 与独立 `eval_compare` 最佳值差异、train_log 跳步/非有限 loss；即使 gate_pass=true，`online_replacement_allowed` 也恒为 False，必须再经独立全验证与发布评审。
  - 新增 `tests/test_selfmodel_spiking_training_audit.py`（9 项）：诚实未通过报告、伪造 gate_pass、零/饱和放电率、缺失与 NaN 字段、保守 false、通过但需复核、eval_compare 不一致与矛盾、train_log 跳步/坏行、非法输入。
  - 验证：`pytest tests/test_selfmodel_spiking_training_audit.py -q` → **9 passed**；`python scripts/audit_architecture.py` → **OK：141 模块 = 118 主核 + 23 工具箱，覆盖率 100%，外部 ML 框架违规 0，跨层违规 0，旧 llama/GGUF 残留 0**。
- 智星云 V100-32GB 续训（学生时长卡，预付费 ¥0.00，单次 2 小时）：
  - 新实例 `e85cc205c072413dafc80f6f60f1f701_u1_c0`（Tesla V100-SXM2-32GB、8 核/16G、200G 磁盘），2026-12-31 15:46:43（Europe/Moscow）启动，17:46:43 到期；代码包 v9 与 data.npz/tokenizer/best_lif_80m.npz 均经 CDN 分片回传并 sha256 校验一致。
  - 续训配置：从 `best_lif_80m.npz`（上一轮 step950）恢复；`--start-step 950 --steps 10450`（本轮 9500 步目标）、FP32（`--amp 0`）、batch 4、seq 256、lr 5e-6 cosine→5e-7、warmup 100、grad-clip 1.0、param-clip 1.0、freeze neuron params、residual-centering+nat-comp、纯 CE（本轮未上传 continuous teacher，故 `--kd-alpha 0`，训练口径为 CE-only 续训）、eval/save every 250；V100 实测约 0.30–0.38 s/step。
  - 训练最终结果（已完成，未达门禁）：2026-12-31 21:54:18 CST 训练结束，实际完成 9500/9500 步（step 950→10450），总耗时 3347.3s（约 55.8 分钟），skipped_steps=0、grad_skipped_steps=0，峰值显存约 3430MB；训练内 16×1 快速验证 best 出现在 step9500（val_loss=4.445945），最后 step10450 快速验证 val_loss=4.496667、acc=0.123457、mean_firing_rate=0.4225，`gate_pass=false`（门槛 acc=0.80），**不替换线上模型**。
  - 独立全验证集（224 pairs、9074 val tokens，batch 1、seq 256、FP32，脚本 `code/scripts/eval_spiking_full.py`）：
    - 基线 step950：val_loss=4.728417、val_token_acc=0.098633、val_top5_acc=0.216332、mean_firing_rate=0.4016（min 0.0758/max 0.6003）。
    - 本轮 best step9500：val_loss=4.420639、val_token_acc=0.121887、val_top5_acc=0.282896、mean_firing_rate=0.4229（min 0.0700/max 0.6850）；相对基线 val_loss −0.3078（约 −6.5%）、token acc +0.023254（相对 +23.6%）、top5 acc +0.066564；权重 sha256 `441d82916a400cf701364a377b5d692bd978794608e5f7c7b7aefecc1095a354`（291,710,487 bytes）。
    - 本轮 latest step10450：val_loss=4.425394、val_token_acc=0.119683、val_top5_acc=0.285872、mean_firing_rate=0.4225（min 0.0605/max 0.6729）；sha256 `b46d6ebfae13c5728db010f459c25bcb39b75036f5dd5662b6c2845668a963f9`（291,713,651 bytes）。
    - 结论：独立全验证确认 new best 明显优于基线（loss 下降、token/top-5 acc 上升），但 val_token_acc 仅 0.122，距离 0.80 门禁仍很远，`gate_pass=false`；mean_firing_rate 0.42 仍偏密集，符合文献提示的放电率失衡风险。
  - 审计：用本轮新增 `python -m amika_ng.selfmodel.spiking_training_audit` 对最终 `training_report.json` + `eval_compare_full.json` + `train_log.jsonl` 审计 → `ok=true, status=gate_blocked, gate_pass=false, gate_pass_consistent=true, issues=[], online_replacement_allowed=false`；仅 1 条 warning（报告内 16 样本快速验证 best_val_loss=4.445945 与独立全验证 best=4.420639 口径不同）。
  - 本地归档：权重已回传并写入 `C:\Users\Terry\OneDrive\AmikaNG\weights_80m_lif_v100_fp32_20261231\{best_lif_80m.npz,latest_lif_80m.npz}`；报告写入 `C:\Users\Terry\OneDrive\AmikaNG\reports_20261231\v100_fp32_long\{eval_compare_full.json,training_report.json,progress.json,train_log.jsonl,spiking_training_audit.json,eval_full_stdout.log,stdout.log}`，合并后已校验 sha256/大小一致。
- 数据本地化与下载边界：
  - 本地 OneDrive 已存在 `C:\Users\Terry\OneDrive\AmikaNG\training_data_v4\data.npz`（120,599,575 bytes）与 `tokenizer.json`（7,261 bytes），即 v4 82,000,555 tokens 训练语料；本轮训练实例使用同一份 data.npz（sha256 55d80d754c137b922fff2a13ce50441a18b050dbeed7e3522e4a48b281506bd3）。
  - 智星云公开数据集 FTP `ftp://datasets.blockelite.cn` 在新 V100 实例内仍返回 `No route to host`，未列出/下载任何数据集；非公开数据尚未向客服申请，不宣称已获取。
- 待办（未执行，诚实边界）：
  - 9500 步续训已完成独立全验证与审计（见上），结论仍 `gate_pass=false`；best step9500 只作为下一轮权重候选，不写入线上。
  - 下一步从 best step9500 继续：优先做 TrSG/MP-Init（`--trsg 1`、膜电位初始化）与放电率正则/自适应阈值/逐层 firing-rate 约束的短程消融，并补回 continuous teacher KD 对照；必须独立全验证 + 泄露审计 + 显式发布评审后才允许替换线上。
  - 本轮仅 CE-only 续训，未上传 teacher；若全验证显示 CE-only 与上轮 KD 口径不可比，需在报告中明确区分，不混用指标。
  - 智星云公开数据集需改走控制台/客服渠道确认可下载入口；未下载前不把“免费训练数据”写成已落袋。


## 2027-01-01 学习记录（Kaggle 公开内容，clean-room 只登记思想与链接）

凭据说明：沿用本机已配置的 Kaggle CLI 登录态（账号 terryzhangku），未把密码 / token / cookie / kaggle.json 任何内容写入日志、仓库或本文件。当天 `kaggle search`、`kaggle datasets list` 与 notebooks 元数据/说明读取可用；为阅读公开 notebook 的 markdown 说明，临时拉到系统 `%TEMP%\kaggle_daily_20270101`，未复制任何第三方源码进仓库或本文件。

### 三条关键思想

1. **持续学习要区分类别重叠流，不能只用 disjoint 基准的单一总分。**
   来源：https://www.kaggle.com/code/danushkumarv/clover-class-overlap-in-continual-learning
   核心：公开 notebook「CLOVER: Class-Overlap in Continual Learning」指出，多数持续学习基准把每个类别只放进一个任务（disjoint），但真实数据流会重复出现旧类别；disjoint 基准会高估/低估遗忘，按 disjoint 调出的方法也可能利用现实中不存在的干净任务边界。它构造 disjoint、partial overlap、exact replay 三种数据流，画标准 accuracy matrix `R[k, t]`，除 ACC/BWT 外还专门比较「revisiting 类」与「fresh 类」的准确率签名，并分析 forward transfer 与类别生命周期。
   对 AmikaNG 的启发：`growth.py` 已有阶段×任务矩阵的 `continual_metrics` 和多顺序敏感性报告，但没有把「首次出现的 fresh 类别」与「此前已见过、再次出现的 revisited 类别」拆开统计；如果只看总分，会把重新暴露后的恢复或二次覆盖混在一起。先补一个纯统计口径的 overlap 报告工具，等有真实类别级评测矩阵后再回填成长账本。

2. **Session 是短期会话状态，Memory 是跨会话长期知识；Memory 需要摄入、检索与 consolidation。**
   来源：https://www.kaggle.com/code/kaggle5daysofai/day-3b-agent-memory
   核心：公开课程 notebook 把 Session 定义为单次对话的短期状态，把 Memory 定义为跨多次对话持久保存、可检索的长期知识；流程是 Initialize → Ingest（把 session 数据转入 memory）→ Retrieve（搜索相关记忆）。它区分「智能抽取/consolidation 把多条原始消息压成关键事实」与「直接存全部消息」，并提醒教学用 InMemoryMemoryService 只是关键词匹配、不持久化，不能当成生产级记忆库。
   对 AmikaNG 的启发：已有会话压缩（session_context）与长期 memory_store，但「会话结束后把哪些事实抽取为长期记忆、如何去重/合并/打分」还没有独立可测的 consolidation 模块；后续应补基于确定性规则的事实抽取与合并工具，并标明未接线上数据库，不把关键词检索冒充语义检索。

3. **Transformer 压缩是多种方法的组合，量化/蒸馏/剪枝都需要独立评测，不能只看权重误差。**
   来源：https://www.kaggle.com/code/rhtsingh/all-the-ways-you-can-compress-transformers
   核心：公开 notebook 将压缩方法分为数值精度降低（混合精度、int8/FP4 类量化及校准）、知识蒸馏、剪枝、动态推理加速、矩阵分解、算子融合与模块替换；其中量化需要校准，并应比较量化前后输出分布/任务指标，而不是只把模型变小。
   对 AmikaNG 的启发：`amika_ng/selfmodel/weight_quant.py` 已有自研块级 FP4 权重打包与 RMS/max abs 误差统计，但还缺「校准集上的输出分布散度（如 KL）」与端到端任务指标对照；后续应先做小规模校准脚本与测试，再决定是否进入推理路径，不能把权重误差小写成能力无损。

### 落地项（本轮真实实现）

- 新增 `amika_ng/selfmodel/continual_overlap.py`（纯标准库 + NumPy，clean-room 自研，未复制任何第三方源码）：
  - `classify_stream(task_classes)`：校验任务-类别清单，判定 `disjoint` / `partial_overlap` / `exact_replay`，统计唯一类别数、重复类别数、重复成员数、`revisit_ratio` 与任务类别数。
  - `overlap_report(class_scores, task_classes, *, class_order=None, tolerance=0.05)`：输入「阶段×类别」评测矩阵，按每个任务首次出现/此前出现划分 fresh 与 revisited 类别；给出按出现次数加权的 `fresh_acc_mean`、`revisit_acc_mean`、`revisit_gap`、`revisit_signature`（`revisit_better` / `fresh_better` / `neutral_within_tol` / `not_applicable`）以及逐阶段明细和最终阶段签名；没有 revisit 时返回 None，而不是伪造 0 分；校验非方阵场景的阶段数/类别列数、NaN/Inf、重复/空任务、非法 tolerance。
  - 该模块只输出统计口径，不自动写入成长账本，也不宣称任何模型已达到重叠流持续学习能力。
- 新增 `tests/test_selfmodel_continual_overlap.py`（15 项）：三种流分类、partial overlap 加权均值与逐阶段明细、exact replay 的 revisit 签名、disjoint 的 not_applicable、fresh_better 签名、tolerance 边界、默认类别顺序与输入不变性、非法输入参数化校验。

### 验证结果

- `pytest tests/test_selfmodel_continual_overlap.py tests/test_selfmodel_growth.py tests/test_selfmodel_session_context.py -q` → **43 passed**
- `python scripts/audit_architecture.py` → **OK：147 模块 = 124 主核 + 23 工具箱，覆盖率 100%，外部 ML 框架违规 0，跨层违规 0，旧 llama/GGUF 模块残留 0**。

### 待办与诚实边界

- 本轮只新增 overlap 统计工具与测试，**没有在真实 80M 训练/类别级评测矩阵上运行**，也不能宣称模型已具备类别重叠持续学习能力；距离 `val_token_acc>=0.80` 门禁仍以真实训练结果为准。
- overlap 报告尚未接入 `GrowthLedger`、`scripts/80m_gate.py` 或能力调度器；接入前需要先定义稳定的类别级评测输出格式。
- Agent Memory 的 consolidation/去重/重要度打分与持久化检索仍未实现；`session_context` 的确定性摘要不等于语义记忆抽取，内存原型也不等于生产记忆库。
- 量化输出 KL 校准与任务指标对照尚未实现；`weight_quant.py` 当前只有权重级误差/压缩比，不把量化后的模型当作已验证无损。
- 上述均为公开内容的思想层面借鉴，未复制第三方源码、数据或权重；如后续临时拉取公开 notebook，只读说明并在 `%TEMP%` 清理，不进入仓库。

## 2027-01-02 学习记录（Kaggle 公开内容，clean-room 只登记思想与链接）

凭据说明：沿用本机已配置的 Kaggle CLI 登录态（账号 terryzhangku），未把密码 / token / cookie / kaggle.json 任何内容写入日志、仓库或本文件。`kaggle search` / `kaggle datasets list` / `kaggle kernels list` 正常；为阅读公开 notebook 的 markdown 说明，临时拉到系统 `%TEMP%\\kaggle_daily_20270102_observability`，只读说明，未复制任何第三方源码进仓库或本文件。

### 三条关键思想

1. **旧知识保持要同时对照“第一天锚点”和“上一轮”，不能只看紧邻一轮。**
   来源：https://www.kaggle.com/discussions/general/770770
   核心：公开讨论「Never Forget: a 135M model learns 10 lessons in its weights without losing old knowledge」记录了一个小模型连续学习 10 个 lesson 的实验：把初始模型复制并冻结为 day-one anchor，每个新 lesson 后同时对照该锚点和上一轮检查旧课；并提到自生成旧课练习、保留高置信项、适度向初始模型拉回，以及三种措辞优于六种。讨论也明确承认旧课分数仍弱于新课。
   对 AmikaNG 的启发：`growth.py` 的持续学习矩阵按阶段算分数，但缺少“相对初始锚点是否回退”的独立报告；只看上一轮会把“已经比第一天差”误判为稳定。先补一个纯统计的锚点对照工具，等真实评测明细接入后再写入成长账本。

2. **样本效率应看“首次达到隐藏阈值的 lesson 数”，并同时记录最佳分。**
   来源：https://www.kaggle.com/discussions/general/775594
   核心：公开讨论「Fast Learner: how many lessons a small brain needs to pass a hidden exam」以首次达到隐藏考试阈值的 lesson 数衡量学习效率，而不是只看最终分数；同时记录 best score，因为后期每涨一分成本更高，空白记忆槽也会拖慢学习。讨论还注明单卡 58 分钟限制下的实验局限。
   对 AmikaNG 的启发：80M LIF 续训报告已有 `best_val_loss` 与最终步结果，但没有“首次达到阈值的 lesson/步数”这一口径；补一个只看给定评测序列的确定性统计函数，未达标时返回 `passed=False`，不拿最后分数冒充通过。

3. **Agent 可观测性应区分单事件日志、跨步骤因果链与聚合指标，并保留全量输入/内部状态。**
   来源：https://www.kaggle.com/code/kaggle5daysofai/day-4a-agent-observability
   核心：公开课程 notebook 的 markdown 说明把 Agent 可观测性拆成 logs（单事件）、traces（跨步骤因果链）、metrics（聚合指标）三支柱，并强调记录完整的 prompt、工具列表与内部状态，而不是只留一个最终结果。
   对 AmikaNG 的启发：团队调度与会话链路已有事件日志，但还缺统一的 trace 视图与聚合指标口径；本轮只登记为后续 TODO，不宣称已接入线上可观测性。

### 落地项（本轮真实实现）

- 新增 `amika_ng/selfmodel/anchor_eval.py`（纯标准库 + NumPy，clean-room 自研，未复制任何第三方源码）：
  - `lessons_to_threshold(lessons, scores, threshold)`：校验一维数值序列、长度一致、`lessons` 非递减、阈值有限；返回 `passed`、首次达标下标/lesson、`best_score` / `best_lesson`、评测次数；未达标时 `first_pass_lesson=None`，不伪造通过。
  - `anchor_report(day_one_scores, previous_scores, current_scores, *, task_names=None, tolerance=0.05)`：同时对比 day-one 锚点、上一轮锚点与当前旧任务分数，返回三组均值、均值差、逐任务差值、相对两个锚点的回归任务列表、最差下降任务与 `verdict`（`day_one_regression` / `improved_vs_day_one` / `stable_within_tol`）；校验长度一致、有限值、任务名唯一、tolerance 非负。
  - 该模块只输出给定评测向量的统计口径，不读取/训练权重，不自动写入成长账本或替换线上权重。
- 新增 `tests/test_selfmodel_anchor_eval.py`（20 项）：首次达标与最佳分、立即达标/永不达标、重复 lesson 与阈值相等边界、非法输入（空、长度不符、递减、NaN/Inf）、锚点稳定/改善/相对第一天回退（即使相对上一轮改善）、均值与逐任务回退、默认任务名与零基线、参数化非法输入校验。

### 验证结果

- `python -m pytest tests/test_selfmodel_anchor_eval.py tests/test_selfmodel_growth.py tests/test_selfmodel_continual_overlap.py tests/test_architecture_qinglong.py -q` → **54 passed**
- `python scripts/audit_architecture.py` → **OK：159 模块 = 136 主核 + 23 工具箱，覆盖率 100%，外部 ML 框架违规 0，跨层违规 0，旧 llama/GGUF 模块残留 0**。

### 待办与诚实边界

- 本轮只新增锚点/达标效率统计工具与测试，**没有在真实 80M 训练评测序列上运行**，不能宣称模型遗忘已降低或已通过 `val_token_acc>=0.80` 门禁；门禁仍以真实训练与独立全验证为准。
- `anchor_report` 使用固定容差比较，不证明新任务已学会，也不代表可以替换线上权重；接入 `GrowthLedger` / `scripts/80m_gate.py` 前需先定义真实锚点权重与统一任务级评测输出格式。
- Agent 可观测性三支柱（logs/traces/metrics）与全量 prompt/工具列表/内部状态记录仅登记为 TODO，尚未接入团队编排器。
- 另外看到 Discussion #775412（GPT-2 列顺序/标签位置会影响分类结果）可作“输入顺序/特征顺序对照”评测启发，本轮未采用、未实现。
- 上述均为公开内容的思想层面借鉴，未复制第三方源码、数据或权重；临时拉取的公开 notebook 说明仅存 `%TEMP%`，不进入仓库。
