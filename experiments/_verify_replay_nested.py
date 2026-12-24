"""验证回放修复：curriculum 用嵌套写法（growth.curriculum_hint 的形状）能否生效。

修前：replay_ratio 只从 training.replay_ratio 读 → 嵌套写法被忽略 → replay_batches=0。
修后：兼容从 training.curriculum.replay_ratio 读，且 retention 集改用留出集。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel import train as T  # noqa: E402

BASE_MODEL = dict(d_model=64, n_layers=2, n_heads=4, d_ff=256, max_seq=64)
CUR = {"stages": 3, "replay_ratio": 0.25, "snapshot_steps": [10, 20, 30, 40]}
TRAIN = dict(steps=40, batch=4, lr=0.003, seed=20261222, merges=420,
             use_extended_corpus=True, curriculum=dict(CUR))

store = ROOT / "experiments" / "runs" / "_verify_replay_nested"
cfg = {"selfmodel": {"arch": "selflm", "model": dict(BASE_MODEL), "train": dict(TRAIN)}}
s = T.train_from_config(cfg, store_dir=str(store), fresh=True, verbose=True)

out = {
    "stages": s.get("curriculum", {}).get("stages"),
    "replay_ratio": s.get("curriculum", {}).get("replay_ratio"),
    "replay_batches": s.get("curriculum", {}).get("replay_batches"),
    "snapshot_steps": s.get("curriculum", {}).get("snapshot_steps"),
    "snapshots": len(s.get("snapshots") or []),
    "retention_pairs": s.get("retention_pairs"),
    "retention_source": s.get("retention_source"),
}
print(json.dumps(out, ensure_ascii=False, indent=2))

ok = (out["stages"] == 3 and abs((out["replay_ratio"] or 0) - 0.25) < 1e-9
      and (out["replay_batches"] or 0) > 0 and out["snapshots"] == 4
      and out["retention_source"] == "holdout_val")
print("VERDICT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)