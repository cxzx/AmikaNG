# Brainintelli 方法借鉴与 AmikaNG 落地说明

日期：2026-12-31

## 1. 来源与借鉴边界

参考页面：

- Research 总览：https://www.brainintelli.com/research.html
- BioSignal-Guided LLM Reinforcement Learning：
  https://github.com/brainintelli/BioSignal-Guided-LLM-Reinforcement-Learning
  （DOI: 10.64898/2026.11.26.769443）
- Give the Evaluator a Body: Goal Construction from an Inner Critic Perspective：
  https://github.com/brainintelli/goal-construction-inner-critic-perspective
  （DOI: 10.5281/zenodo.24565017）
- MAIS Three Translations：
  https://github.com/brainintelli/MAIS-Three-Translations
  （DOI: 10.1101/2025.03.15.641656）

只借鉴公开的方法论与接口设计思想，**不复制任何第三方源码、数据、模型权重、动画或图片素材**：

- 代码按 AmikaNG 自研结构与注释重写（clean-room，纯标准库）；
- MAIS 的影片/字幕/画面为 CC-BY-NC-ND 4.0，不复用或改编，只学习“确定性时间轴 + 证据标签 + 出处表”的展示方法；
- 不把对方的单次实验结果、玩具模拟或示意动画当成已证实能力；
- 不宣称意识、主观情绪、生物机制或真实硬件验证；
- 当前只落地离线/模拟器可审计原型，不接入线上自主决策链，也不授予线上自主权。

## 2. 已落地模块

### 2.1 `amika_ng/selfmodel/biosignal_readout.py`

生物信号窗口读数编码器：

- 输入：按通道组织的脉冲时刻序列（秒），窗口约定 `[0, duration_s)`；
- 4 个原始读数：
  1. `log_spike_count`：选定通道的 `log1p(脉冲数)`；
  2. `active_channel_ratio`：有放电通道数 / 总通道数；
  3. `temporal_concentration`：最大时间桶脉冲数 / 总脉冲数；
  4. `cross_channel_entropy`：跨通道分布熵，按 `log(通道数)` 归一化到 `0..1`。
- 校准：`RobustCalibrator` 用每个特征的中位数与中位绝对偏差（MAD）归一化，再裁剪到 `[-clip, +clip]`；MAD 为 0 时使用可配置的 `fallback_scale`；
- 边界标记：默认 `source_kind="simulated"`，输出始终包含 `hardware_verified=False`；
- 支持 `fit_calibration` / `calibrate_from_windows` 与 `to_dict` / `from_dict` 序列化。

说明：当前主仓库未发现现成的 `cortical_cl_adapter` 实现文件，因此本模块先作为独立、可测试的读数接口落地，后续有模拟器/CL1 适配层时可直接接 `SpikeEvent/TickFrame` 数据，仍保持模拟器默认与 `hardware_verified=False`。

### 2.2 `amika_ng/selfmodel/paired_evaluation.py`

配对种子、多核算口径与对照组的评估汇总：

- 输入行：
  `{"seed": 0, "arm": "intact", "metric": "score", "accounting_unit": "decisions", "value": 3.0, "budget": 6}`
- `paired_contrast`：
  - 只在同一 `seed` 同时具备 `treatment` 与 `control` 时构成一对，差异为 `treatment - control`；
  - 报告 `mean_diff`、`median_diff`、`wins/ties/losses`、`sign_test_p`；
  - 用确定性 bootstrap 计算均值置信区间（默认 95%，1000 次，固定 seed 可复现）；
  - 结论只允许：`supported`（区间下界 > 0）、`negative`（区间上界 < 0）、`inconclusive`（区间跨 0）、`insufficient_data`（有效配对数不足）；
  - 预算检查：`budget_matched` 为 `True/False/None`，不一致的配对数记入 `budget_mismatches`，不会被静默忽略。
- `validate_paired_design`：检查 treatment / 各 control 是否齐全、是否存在未配对种子与重复种子行；
- `multi_accounting_report`：按 `accounting_units`（如 `decisions`、`time`）、`metrics`、`controls`（如 `all_zero`、`shuffled`）批量出报告，并汇总设计缺口与预算不一致问题。

### 2.3 `amika_ng/selfmodel/inner_critic_audit.py`

内评者 / 评估器版本快照与动作排序审计：

- `CriterionSpec`：准则名、权重（>0）、方向（`maximize`/`minimize`）、尺度（>0）；
- `EvaluatorSnapshot`：保存 `version`、`created_at`、`rationale`、`criteria`、`parent_version`，并提供 `digest()` 内容摘要；
- `evaluate` / `rank_actions` / `rank_with_scores`：在同一候选动作集合上计算加权得分与确定性排序（同分按动作 id 排序）；
- `audit_evaluator_change`：
  - 比较修订前后快照的准则增删改；
  - 计算首位动作是否变化、排序位移、Kendall tau、重排对数；
  - 检查版本继承关系（`parent_version` 缺失或不一致会给出 warning）与同版本内容不一致（记为 issue，状态 `invalid`）；
  - 检查预算映射是否对齐；
  - 输出固定带 `authority={"advisory_only": True, "online_autonomy_granted": False, ...}`；
  - 状态：`invalid` / `top_action_changed` / `ranking_changed` / `criteria_changed_ranking_stable` / `unchanged`。
- `append_audit_to_ledger`：向成长账本 JSONL 追加记录，若记录未明确 `advisory_only=True` 或 `online_autonomy_granted=False` 则拒绝写入；
- `read_audit_ledger`：读取 JSONL 审计记录。

## 3. 验证

新增测试：

- `tests/test_selfmodel_biosignal_readout.py`
- `tests/test_selfmodel_paired_evaluation.py`
- `tests/test_selfmodel_inner_critic_audit.py`

运行结果：

```text
python -m pytest tests/test_selfmodel_biosignal_readout.py \
  tests/test_selfmodel_paired_evaluation.py \
  tests/test_selfmodel_inner_critic_audit.py -q
32 passed
```

同时通过 `python scripts/audit_architecture.py` 架构边界审计（新增模块为纯标准库，无外部 ML 框架导入、无跨层导入）。

## 4. 后续待接入项（未在本轮宣称完成）

1. 等有真实 80M 配对评估报告时，把 `paired_evaluation` 的报告字段接入门禁审计脚本，而不是在文档里口头引用；
2. 等有 CL1 模拟器或硬件适配层时，再把 `biosignal_readout` 接到事件流上，并继续保留 `hardware_verified=False`，除非有真实硬件验证记录；
3. `inner_critic_audit` 目前只写成长账本 JSONL 原型，未修改 `growth_80m.py` 或任何线上服务路径；
4. 不跟进多脑区类器官培养、湿实验电生理或药物筛选，这些需要生物实验室、伦理审批与合规框架，和当前青龙软件/LIF 脉冲路线不匹配。
