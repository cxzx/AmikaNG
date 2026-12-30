# 青龙 80M 落盘与门禁实测状态（2026-12-31）

> 只记录实测值；未通过门禁的权重不得替换线上，也不把外部工具/模板冒充为模型本体能力。

## 1. 已落盘的 80M 权重

- 路径：`data/supermodel_80m/kaggle_run1200/best_model.npz`（293,034,185 bytes，`data/` 在 .gitignore 中，本地运行数据不入 Git）。
- 来源：Kaggle 内核 `terryzhangku/amika-80m-growth-run` 的 1200 步真实训练产物，已下载到云主机仓库数据目录。
- 架构：`vocab_size=860, d_model=768, n_layers=12, n_heads=12, n_kv_heads=6, d_ff=2048, max_seq=1024`。
- 参数量：78,536,448；全部权重有限，零参数 0，最大层零占比 0。

## 2. 80M 门禁实测（`data/supermodel_80m/kaggle_run1200/gate_80m.json`）

**结论：FAIL（3 项未通过）**

| 检查项 | 结果 | 实测 |
|---|---|---|
| 参数量 / 架构 / shape / 有限性 / 非零率 / 无零输出层 | OK | 78,536,448；0 零参数 |
| is_trained_not_candidate | OK | trained=true, steps=1200 |
| generation_probe_gate | OK | clean=14/14, pass=13/14, Wilson 下界 clean=0.785 pass=0.685 |
| old_task_retention_gate | OK | 1.0 |
| continual_order_gate | OK | status=ok, n_orders=2, order_sensitive=false |
| val_loss_gate | **FAIL** | 3.038317 > 0.86 |
| token_acc_gate | **FAIL** | 0.335873 < 0.75 |
| data_size_vs_params | **FAIL** | 9,200,365 tokens / 78,536,448 params = 0.117148 < 1.0 |

数据审计（`data/supermodel_80m/data_audit_v3.json`）：18,100 pairs，exact_train_val_leak=0，val_near_dup_5gram_rate=0.0169（通过），但数据量仍不足。

## 3. 推理门禁实测（`data/supermodel_80m/kaggle_run1200/reasoning_gate.json`）

- `passed=false`，clean_rate=0.9565。
- 分类：math=0.7143（通过单类阈值但仍有错题）、word_problem=0.0、code=0.0、tool=1.0、logic=0.0、chat=1.0。
- 当前 80M 权重尚未形成可靠的应用题/代码/逻辑能力；下一步按 `docs/literature_80m_all_capabilities_20261231.md` 的课程与验证方案继续训练。

## 4. 多模态 80M

- 已修复 `experiments/mm_80m.py` 在 Kaggle 精简 clone 中导入 `amika_ng.selfmodel.tokenizer` 失败的问题：改为独立加载 `experiments/tokenizer.py`。
- 真实 80M backbone + 轻量 adapter 的本地 CPU 训练（600 步，冻结 backbone + 解冻最后 1 层）与 Kaggle GPU 内核 `terryzhangku/amika-80m-mm-v2` 同时推进；`adapter.npz` 与 `mm_gate.json` 仅在训练完成后按真实结果记录，未完成前不宣称多模态通过。
