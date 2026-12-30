# 青龙 80M 生长状态（2026-12-30）

> 口径：只登记可验证结果；未过门禁的权重不能宣称“80M 已完成”或替换线上。

## 已完成的真实产物

- 80M 候选架构：`vocab_size=860, d_model=768, n_layers=12, n_heads=12, n_kv_heads=6, d_ff=2048, max_seq=1024`，参数量 **78,536,448**（`scripts/80m_gate.py` 校验通过）。
- Kaggle 内核 `terryzhangku/amika-80m-growth-run` 已完成 **1200 步**训练；权重已下载到 `data/supermodel_80m/kaggle_run1200/best_model.npz`（293,034,185 bytes，zip 完整性校验通过，111 个数组，param count 78,536,449 含步数元数据）。
- 1200 步指标（`data/supermodel_80m/kaggle_run1200/meta.json`）：
  - `val_loss = 3.0383`，`token_acc = 0.3359`
  - 旧探针：clean 14/14、pass 13/14（`讲个笑话` 失败）
- 训练数据仍是旧版：18,100 pairs / 9,200,365 tokens ≈ **0.117 tokens/param**。

## 文本门禁结论（`python scripts/80m_gate.py --stage 80m --model data/supermodel_80m/kaggle_run1200/best_model.npz`）

**FAIL**，3 项不通过：

- `val_loss_gate`：3.0383 > 0.86
- `token_acc_gate`：0.3359 < 0.75
- `data_size_vs_params`：0.117 < 1.0

其余通过：参数量/架构/shape/有限性/非零率、trained steps≥1200、数据泄露审计、旧任务保持、继续学习顺序不敏感、生成探针。

**结论：1200 步 80M 是真实训练过的权重，但质量远未达标，不能上线。**

## 推理能力（代码已就绪，评测待 GPU 跑 1200 步模型）

- `experiments/eval_80m_reasoning.py`：6 类 23 条探针（math 7、word_problem 3、code 3、tool 4、logic 3、chat 3），门禁阈值 math≥0.70、word_problem≥0.50、code≥0.50、tool≥0.60、logic≥0.50、chat≥0.60、clean≥0.85。
- `scripts/build_80m_dataset.py` 新增 `synthetic_reasoning_pairs()`（算术 scratchpad、应用题、Python 模板、逻辑/序列），source=4；**尚未重建 data.npz**。
- 已提交 Kaggle 内核 `terryzhangku/amika-80m-reason-mm`，挂载前一个内核输出（`kernel_sources`）执行 1200 步模型推理评测 + 80M 多模态适配器训练；当前状态以内核实际状态为准。

## 多模态（11 模态：文本 + 10 类媒体）

- `experiments/mm_80m.py` 新增：`Multimodal80MAdapter`（image/audio/video/event/depth/thermal/imu/tactile/env/physio 10 类媒体 + text）、`TorchMMModel` 前缀拼接、answer-only loss、greedy 生成。
- 13 个合成任务（image_color、image_screen、audio_pitch、video_motion、event、omni_av、omni_screen_event、depth_state、thermal_state、imu_state、tactile_state、env_state、physio_state）。
- 门禁：13 任务 teacher-forcing ≥0.90 且 greedy ≥0.80，否则不 passed。
- 已用 d=32/L=1 微型模型 CPU 冒烟通过（`tests/test_mm_80m.py` 2 passed）；**真实 80M adapter 权重尚未训练完成**，因此 80M 目前还不能称为多模态模型。

## 线上状态

- 线上仍是 10M v3（`data/supermodel/model.npz`，10,067,328 参数，val_loss 0.8595，token_acc 0.8242）。
- 80M 未接入网关、未替换线上。

## 下一步（必须真实完成，不得跳门禁）

1. 在 GPU 上对 1200 步 80M 跑 `eval_80m_reasoning.py`，拿到真实推理报告。
2. 重建含 source=4 推理数据的 80M 课程数据（目标 tokens/param ≥1.0，需约 ≥78.5M tokens 或相应正则化/架构方案），重新训练并过文本门禁 + 推理门禁。
3. GPU 训练 80M 多模态适配器（先冻结骨干训 adapter，必要时解冻最后一层），导出 `adapter.npz` 与 `mm_gate.json`，13 任务全部过门禁。
4. 文本+推理+多模态都通过后，才评估替换线上 10M。
