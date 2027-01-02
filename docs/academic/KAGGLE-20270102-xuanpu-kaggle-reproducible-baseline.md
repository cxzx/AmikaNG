# Kaggle 今日可复现基线口径

玄圃于 2027-01-02 固化 `voicegender-named-audio-llm-zero-shot-v1` 的可复现基线口径。

## 结论

本轮只建立切分、冻结集、指标、提示词和复现流程，不宣称任何实测分数。

| 项目 | 当前口径 | 来源/状态 |
|---|---|---|
| 基线名 | `voicegender-named-audio-llm-zero-shot-v1` | 已定义 |
| 固定 seed | `340` | 团队事实库，已定义 |
| 数据切分 | 70% train / 15% validation / 15% frozen test | 团队事实库，待原始数据实跑 |
| 分层规则 | 在每个标签内分配；禁止同一记录进入多个子集 | 待 manifest 核验 |
| 主指标 | accuracy | 团队事实库，已定义 |
| 不确定性 | accuracy 的配对 bootstrap 百分位 95% CI，`B=1000` | 已定义；未实测 |
| 提示词版本 | `voicegender-zero-shot-v1` | 已定义 |
| 提示词 | `Determine whether the audio is female or male. Return only female or male.` | 待语义核验 |
| 冻结集 | 15%，封存审计完成前不得读取、训练或调提示词 | 已定流程 |
| 数据指纹 | 原始文件、行数、SHA-256、manifest SHA-256 | 待核实 |

## 统计口径

1. 对配对样本重采样：每次重采样从 `(truth_i, prediction_i)` 中抽取相同索引。
2. 每次重采样计算 accuracy：正确数 / 重采样样本数。
3. 对 1000 个重采样 accuracy 排序后，使用经验分位数的 2.5% 和 97.5% 点作为双侧 95% CI。
4. 冻结集只允许在封存审计完成后进行一次最终评测。
5. 冻结集不得用于切分、提示词优化、阈值调整或训练。

## 冻结集封存规则

- 使用唯一记录 ID，切分后生成 train、validation、frozen-test manifest。
- 冻结集生成独立 SHA-256；封存清单记录原始行数、冻结集行数、分层比例和 manifest SHA-256。
- 修改 seed、标签映射、切分比例、去重规则或提示词时，必须生成新的基线版本并重新封存。
- Python 或标准库版本变化时，必须重新生成并核验 manifest。

## 待核实清单

| 缺口 | 责任人 | 关闭证据 |
|---|---|---|
| 原始数据路径、行数、SHA-256 | 数据责任人 | 原始数据指纹命令输出 |
| 冻结集封存审计 | 问渠 | 行数、比例、SHA-256 审计清单 |
| manifest 实际比例 | 问渠 | manifest 命令日志及 manifest |
| 提示词语义核验 | 玄圃/研微 | 验证集日志 |
| 训练/验证实测分数 | 玄圃/研微 | 日志与配对 predictions |

## 最小对照命令

生成 manifest：

```powershell
python scripts/kaggle_voicegender_baseline.py manifest `
  --input <原始CSV或JSONL> `
  --id-column <唯一ID列> `
  --label-column <标签列> `
  --output-dir team/reports/kaggle-voicegender-20270102
