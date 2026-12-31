# 科研实验台账（固定字段，逐条登记；一行一实验）
<!-- 使用：复制本表登记每次实验；失败实验必须登记，字段照填，result 写 FAIL 原因与坏样本路径 -->

| 字段 | 说明 |
|---|---|
| exp_id | 实验编号 EXP-YYYYMMDD-序号 |
| date | 开始/结束时间（ISO 8601） |
| owner | 负责人 id |
| repo | 拆分仓路径 + git HEAD（hash 前 12 位） |
| goal | 一句话目标 + 可证伪假设（H0） |
| data | 数据集路径 + 版本/manifest + 冻结评测集版本号 |
| hyperparams | 超参全量（lr/batch/steps/seed 等，逐项列） |
| compute | 设备（本地/Kaggle/Colab）、显存峰值、时长 |
| metrics | 独立指标 + 端到端指标，含样本数与偏差数字 |
| result | PASS/FAIL/PARTIAL；FAIL 必填失败样例文件路径 |
| conclusion | 结论 + 证据等级（A/B/C） |
| artifacts | 产物路径（ckpt/log/报告），可检索关键字 |
| repro_cmd | 一键复现命令原文 |
| notes | 接手人须知 |

## 检索方式
- 关键字 grep：`git grep -n "EXP-20270101" experiments/ledger/`
- 汇总索引：experiments/ledger/index.md（每实验一行：exp_id/date/repo/result/artifacts）
