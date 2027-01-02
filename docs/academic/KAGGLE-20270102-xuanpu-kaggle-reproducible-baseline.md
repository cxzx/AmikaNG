# Kaggle 今日可复现基线口径

## 结论

玄圃于 2027-01-02 建立 `voicegender-named-audio-llm-zero-shot-v1` 的可复现基线口径。
本轮只落盘切分生成器、证据要求和复现命令，不宣称任何实测分数。

| 项目 | 今日口径 | 状态 |
|---|---|---|
| 基线名 | `voicegender-named-audio-llm-zero-shot-v1` | 已定义 |
| 固定 seed | `340` | 已定义 |
| 分层切分 | 70% 训练、15% 验证、15% 冻结测试 | 待原始数据实跑 |
| 冻结集 | 最终评测最多读取一次；不参与训练、提示词选择或阈值调整 | 待封存索引 |
| 主指标 | accuracy | 已定口径，待立准复核 |
| 次指标 | macro-F1、balanced accuracy | 待核实 |
| 不确定性 | 95% bootstrap CI，B=1000 | 待立准复核 |
| 提示词版本 | `voicegender-zero-shot-v1` | 已定义 |
| 最小对照 | 仅变更模型或提示词；切分 manifest 不变 | 待核实验 |

## 证据

- 实现：`scripts/kaggle_voicegender_baseline.py`
- 回归测试：`tests/test_kaggle_voicegender_baseline.py`
- 原始数据 SHA-256、行数、列结构：待核实
- 冻结集索引：待封存
- 实跑日志：待生成
- 实测分数：不得落盘

## 最小复现命令

```text
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe scripts/kaggle_voicegender_baseline.py <VOICEGENDER.csv> --id-column audio_id --label-column label --output team/reports/kaggle_voicegender_baseline
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m unittest tests.test_kaggle_voicegender_baseline -v
