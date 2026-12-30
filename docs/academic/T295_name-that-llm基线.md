# T295｜Kaggle "Name That LLM" 今日学习基线

建立日期：2026-12-30　建立人：砚舟　状态：初版（多项待核实）

## 1. 比赛口径
- 比赛名称：Name That LLM（Kaggle）。**未验证**：主办方、赛程截止、数据集规模、评测指标官方口径本轮未联网核对。
- 待核实清单：
  - [ ] 数据集 train/test 规模与字段（fetch 官方 Data 页）
  - [ ] 评测指标（accuracy / log loss / 其他，以官方 Evaluation 页为准）
  - [ ] 提交格式与每日提交次数上限
  - [ ] 外部数据/预训练模型使用规则（LLM 基线任务通常限制模型来源，必须核实）

## 2. 数据冻结与泄露检查方案
- 冻结：首次下载后记录 SHA256 与行数，写入 `docs/datasets/name-that-llm.manifest.json`
  （格式参照现有 `docs/datasets/*.manifest.json`，**未验证**其字段约定，落盘前先读一份样例）。
- 冻结命令（下一轮执行）：
  ```powershell
  Get-ChildItem <下载目录> | Get-FileHash -Algorithm SHA256
  (Get-Content <train.csv> | Measure-Object -Line).Lines
