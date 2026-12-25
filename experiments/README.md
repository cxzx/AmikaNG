# experiments/ 说明

- `experiments/configs/train.yaml`：T233 训练配置（原 `configs/train.yaml`，因仓库白名单只允许 `amika_ng/experiments/scripts/tests/docs/team/os`，迁到此目录）。引用时请用本路径。
- `experiments/diagnose_corpus.py`：T228 语料诊断器（UTF-8 严格解码、BOM、坏行、缺 key、替换字符定位）。
- 训练输出目录：`experiments/runs/<run_name>/`，含 `best.npz`、`best.meta.json`、`metrics.jsonl`。
- 早停验收：`monitor=gate, mode=min, patience=3, min_delta=0.005`；5000 步后连续 3 次 eval 不改善即停。
- 语料扩充后的实际行数与 gate 重叠率须在训练日志中回填，未实测前不得对外报数。
