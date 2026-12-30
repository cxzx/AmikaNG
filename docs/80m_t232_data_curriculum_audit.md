# T232 青龙 80M｜数据课程、回放与泄露审计报告

> **后续口径修正（2026-12-30）**：本文记录的是旧 4,350 对 / 487,448 tokens 审计；该批次存在 `end_id` 错配（写为 2，正确为 0）。当前重建数据与审计见 `data_audit_v3.json`：18,100 对 / 9,200,365 tokens、`end_id=0`、精确泄露 0、近重复 1.69%，`build_80m_dataset.py` 已改为从 tokenizer 读取正确结束符。

数据源：`data/supermodel_10m/kaggle_dataset/data.npz`（token 级实测）。审计脚本：`scripts/audit_80m_data.py`，结果：`data/supermodel_80m/data_audit.json`。

## 实测统计
- 总对数 4,350；train 4,133；val 217；总 token 487,448；平均长度 112.06（train 112.13，val 110.67）；最大长度 320；vocab=860。
- token 序列精确去重：train 内重复 0，val 内重复 0，train∩val 精确重合 0（val 泄露率 0.0%）。
- 局限：当前审计只做 token 序列精确去重，10 条通用探针未在 `data.npz` 中单独标注，不能据此声称探针零污染；训练脚本必须加载冻结探针清单，并按来源文本再查一次子串/近重复。

## 80M 课程配置
已写入 `data/supermodel_80m/curriculum_80m.json`：
- 阶段 A（foundation，600 步，max_seq=512）：chat_short 24、math_direct 24、chat_long 6、math_long 6、paper 4；replay_ratio=0.5；seed=20261230。
- 阶段 B（hard_long，600 步，max_seq=1024）：chat_short 8、math_direct 8、chat_long 24、math_long 16、paper 12；replay_ratio=0.5；seed=20261230。
- 旧任务保持率目标 ≥0.8，replay 只从旧训练集固定抽样 50%，禁止读取验证集与探针答案。

## 复现实验命令
1. `python scripts/audit_80m_data.py --json`
2. `python scripts/build_80m_candidate.py`（生成候选初始化，不覆盖线上）
3. 训练脚本读取 `data/supermodel_80m/curriculum_80m.json`，先跑 20 步冒烟，再进入正式训练。

未执行项：80M 训练尚未启动；当前数据 max_seq=320，进入阶段 B 前必须重新打包到 1024，不能把 320 配置写成 1024 已就绪。
