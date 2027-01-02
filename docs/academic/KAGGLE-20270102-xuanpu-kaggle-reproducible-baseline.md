# Kaggle 今日可复现基线口径

## 结论

本轮只建立可复现基线，不宣称任何未实跑分数。今日基线使用固定 seed、分层切分、冻结测试集和显式提示词版本；指标均标为“待核实”，直到原始数据、manifest 与运行日志同时存在。

| 项目 | 今日口径 |
|---|---|
| 基线名 | `voicegender-named-audio-llm-zero-shot-v1` |
| 固定 seed | `340` |
| 分层切分 | 训练 70%、验证 15%、冻结测试 15%；按标签分层 |
| 冻结集 | 只在最终一次评测读取，不参与训练、提示词选择或阈值调整 |
| 主指标 | macro-F1 |
| 次指标 | balanced accuracy、accuracy |
| 提示词版本 | `audio-gender-v1` |
| 最小基线 | 命名音频零样本判别，不启用微调或蒸馏 |

## 固定提示词

```text
Classify the named audio clip as male or female.
Return exactly one label: male or female.
Do not include explanations.
