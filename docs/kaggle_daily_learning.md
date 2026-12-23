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