# T344 Kaggle 今日可复现基线口径诊断

## 结论

本轮只建立诊断方案，不宣称任何 Kaggle 实测分数。

团队口径已固定为：seed `340`、70% train / 15% validation / 15% frozen test、标签内分层且禁止单条记录进入多个子集、主指标 `accuracy`、配对 bootstrap 百分位 95% CI（`B=1000`）、提示词版本 `voicegender-zero-shot-v1`。冻结测试集封存审计前不得读取标签或文件内容，也不得用于切分、提示词优化、阈值调整、训练或最终评测。

上轮唯一可证实的阻断根因是提示词封存一致性失守：提示词文本已变更，但 `PROMPT_VERSION` 未同步更新；提交的 diff 被截断，配对 bootstrap 与冻结守卫无法完整核验；unittest 未实跑。连续失败已触发本轮降级裁决，因此本轮不改源码，只交付修复方案和验证步骤。

## 根因

| 优先级 | 根因 | 已证实事实 | 待核实项 |
|---|---|---|---|
| P0 | 提示词版本未随文本更新 | 审核记录驳回了“提示词文本已变更但 `PROMPT_VERSION` 未更新”的交付 | 当前工作区中的完整常量、文本和 SHA-256 未经本轮本地读取复核 |
| P1 | 配对 bootstrap 与冻结守卫不可核验 | 审核记录指出 diff 截断，无法核验两项实现 | 未看到完整源码补丁，不能区分实现缺陷与证据缺失 |
| P1 | unittest 未实跑 | 审核记录明确指出测试未实跑 | 未提供测试日志或本轮终端执行结果 |
| P2 | 数据口径与长期记忆存在回退风险 | 任务快照保留 70/15/15、配对 bootstrap 和提示词封存规则 | 原始数据 manifest 是否核验、冻结集是否封存，需实盘核验 |

提示词版本未同步更新是可证实的交付缺陷；bootstrap 或冻结守卫是否存在代码缺陷仍待核实。

## 证据清单

### 任务快照证据

- `prompt-94528-1798880009279.txt`
  - 固定口径：seed `340`、70/15/15、标签内分层、主指标 `accuracy`、配对 bootstrap 95% CI、`B=1000`、冻结集边界和提示词封存规则。
  - 上轮驳回原文：提示词文本已变更但 `PROMPT_VERSION` 未更新；diff 截断导致配对 bootstrap 与冻结守卫不可核验；测试未实跑。

### 口径规则证据

任务快照中的团队事实库明确要求：

- 冻结测试集封存审计完成前不得读取标签或文件内容，不得用于切分、提示词优化、阈值调整、训练或最终评测。
- 提示词文本或模板变化时必须同步更新版本和 SHA-256，不得复用旧版本号。
- 配对 bootstrap 不得分别重采样 truth 和 predictions。

### 候选源码证据

任务快照提到以下路径，但本轮没有获得可靠的本地读取结果，因此不作为已核验事实：

- `scripts/kaggle_voicegender_baseline.py`
- `tests/test_kaggle_voicegender_baseline.py`
- `docs/academic/KAGGLE-20270102-xuanpu-kaggle-reproducible-baseline.md`

本轮未声称这些文件中的变量、行号或测试已验证。

### 命令和日志证据

本轮未成功执行本地 shell 或读取仓库目录，因此没有真实可归档的本轮命令日志；诊断中不伪造通过结果。

## 最小修复方案

只允许修改本任务涉及的源码、测试和诊断文档，不得改动 `data/`、`runtime/`、`.git/` 或构建产物。

1. 冻结提示词文本，确保实现中四项一致：
   - `PROMPT_VERSION`
   - `PROMPT_TEMPLATE`
   - `PROMPT_TEMPLATE_SHA256`
   - 指向新提示词版本的基线版本记录
2. 提示词文本变化时同时执行：
   - 提升口径版本号，不复用旧版本号；
   - 重算完整提示词 SHA-256；
   - 在基线文档追加变更记录；
   - 不读取冻结测试集。
3. 完整提交代码 diff。配对 bootstrap patch 需证明同一索引同时重采样 truth/prediction；不得分别重采样。
4. 冻结守卫 patch 需证明：
   - 封存审计前不能执行 `--run-frozen-test`；
   - 冻结集标签或文件内容不能参与切分；
   - 冻结集不能用于提示词优化、阈值调整、训练或最终评测。
5. 修复完成后先运行单元测试，再提交完整 diff 与日志摘要；冻结集实跑仍需封存审计完成。

## 复现命令

以下命令用于修复者复现和验收；只有命令真实成功后才能标记通过。

```text
git grep -n "PROMPT_VERSION\|PROMPT_TEMPLATE\|PROMPT_TEMPLATE_SHA256" -- scripts tests docs
git diff -- scripts tests docs
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_kaggle_voicegender_baseline.py -q
