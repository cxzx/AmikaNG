# experiments/ 训练与评测说明（T233）

## 配置路径映射
- 训练配置：`experiments/configs/train.yaml`
  - 旧路径 `configs/train.yaml` 不在允许写入目录，已迁到此处；仓库内引用请统一指向 `experiments/configs/train.yaml`。
- 多模态联合训练脚本：`experiments/train_multimodal_joint.py`
- 检查点输出：`experiments/checkpoints/`

## T233 变更要点（依据 docs/p0_gpu_50k_result.md）
旧跑 50000 步跑满，best gate **1.1309 @5000 步**，之后单调恶化 **33%**，训练 loss **0.0519**，属过拟合；当时 `dropout=0.0`、语料仅 **738 行**。

本配置对应三处改动：
1. **开 dropout**：`dropout: 0.1`（旧 0.0），可配。
2. **早停**：`early_stopping.patience: 2`，按 gate 监控，`mode: min`，`min_delta: 0.001`。
3. **扩语料**：`corpus_path` 指向 `corpus/train.jsonl`，并加 `min_corpus_lines: 3000` 硬校验——低于 3000 行拒绝开跑，避免再用 738 行小语料过拟合。

## 状态
- 配置已落盘，**尚未实跑验证**；新配置是否改善 gate 待跑后回填。
- 未启动 Kaggle、未新增 GPU 开销。
- 语料扩充（738 → ≥3000 行）需 @松间 提供合规语料来源与授权台账，@玄圃 确认 gate 集不泄漏。
