# 青龙 80M 落盘与门禁实测状态（2026-12-31）

> 只记录实测值；未通过门禁的权重不得替换线上，也不把外部工具/模板冒充为模型本体能力。

## 1. 已落盘的 80M 权重

- 路径：`data/supermodel_80m/kaggle_run1200/best_model.npz`（293,034,185 bytes，`data/` 在 .gitignore 中，本地运行数据不入 Git）。
- 来源：Kaggle 内核 `terryzhangku/amika-80m-growth-run` 的 1200 步真实训练产物，已下载到云主机仓库数据目录。
- 架构：`vocab_size=860, d_model=768, n_layers=12, n_heads=12, n_kv_heads=6, d_ff=2048, max_seq=1024`，参数量 78,536,448。

## 2. 80M 文本门禁实测（`gate_80m.json`）：FAIL

| 检查项 | 结果 | 实测 |
|---|---|---|
| 参数量/架构/shape/有限性/非零率 | OK | 78,536,448；0 零参数 |
| is_trained_not_candidate | OK | trained=true, steps=1200 |
| generation_probe_gate | OK | clean=14/14, pass=13/14 |
| old_task_retention_gate | OK | 1.0 |
| continual_order_gate | OK | order_sensitive=false |
| val_loss_gate | **FAIL** | 3.038317 > 0.86 |
| token_acc_gate | **FAIL** | 0.335873 < 0.75 |
| data_size_vs_params | **FAIL** | 9,200,365 / 78,536,448 = 0.117148 < 1.0 |

数据审计：18,100 pairs，exact_train_val_leak=0，val_near_dup_5gram_rate=0.0169。

## 3. 推理门禁实测（`reasoning_gate.json`）：FAIL

clean_rate=0.9565；math=0.7143、word_problem=0.0、code=0.0、tool=1.0、logic=0.0、chat=1.0。当前 80M 权重尚未形成可靠应用题/代码/逻辑能力。

## 4. 多模态 80M 实测（`mm_cpu_run/mm_gate.json`）：FAIL

- 真实配置：backbone 78,536,448 + 轻量 adapter 564,480 = 79,100,928 参数；本地 CPU 600 步，batch 24，lr 0.001，解冻最后 1 层；训练用时 595.6s；导出 `mm_cpu_run/adapter.npz`。
- 门禁结果：`passed=false`，teacher-forcing 平均 0.6400（最低 0.25），greedy 平均 0.5066（最低 0.0），行业 teacher-forcing 最低 0.50、行业 greedy 最低 0.0。
- 已通过（acc=1.0）：image_color、audio_pitch、event、imu_state、tactile_state、env_state、physio_state、industry_industrial；其余任务（image_screen、depth_state、thermal_state、video_motion、omni_av、omni_screen_event、industry_agriculture/finance/medical/retail/construction）尚未达标。
- 修复：`（旧 80M Transformer 多模态脚本，已清理）` 独立加载 `experiments/tokenizer.py`；Kaggle 内核 v3 将多模态所需的自研 selfmodel 最小模块内嵌进 kernel 脚本，避免精简 clone 缺 `amika_ng/selfmodel` 包；v3（2000 步 GPU，解冻最后 1 层）处于 Kaggle 排队状态。训练未完成前不宣称多模态通过。

## 5. 结论与下一步

本轮已完成 80M 真实权重落盘、课程 v2 生成器与 2026 文献补充；但文本/推理/多模态门禁均未全部通过，不能替换线上 10M。下一步需扩大 80M 训练数据与 GPU 训练步数，按课程 v2 继续训练并重新跑三类门禁。
