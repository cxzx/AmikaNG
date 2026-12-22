"""参数量对齐对照臂 D：SelfLM 放大到 ~2.22M 参数，与 B(2.37M) 同语料/同步数/同种子比较，
用于区分「架构收益」与「单纯参数量收益」。python3 experiments/ab_d.py"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel import train as T  # noqa: E402

TRAIN = dict(steps=250, batch=4, lr=0.003, seed=20261222, merges=420, use_extended_corpus=True)
cfg = {"selfmodel": {"arch": "selflm",
                     "model": dict(d_model=208, n_layers=4, n_heads=4, d_ff=832, max_seq=96),
                     "train": dict(TRAIN)}}
store = ROOT / "experiments" / "runs" / "D_selflm_param_matched"
s = T.train_from_config(cfg, store_dir=str(store), fresh=True, verbose=False)
m, tok = T.load_model(store_dir=str(store))
t1 = time.time()
r = m.generate(tok.encode("你好，请介绍一下你自己"), max_new_tokens=32, temperature=0.0)
dt = time.time() - t1
res = {"params": s["params"], "val_loss": s["val_loss"], "train_loss": s["train_loss"],
       "train_elapsed_s": s["elapsed_s"],
       "gen_tokens_per_s": round(len(r["new_ids"]) / max(dt, 1e-9), 2),
       "kv_elems_per_token_per_layer": 2 * m.cfg["d_model"]}
p = ROOT / "experiments" / "ab_results.json"
d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
d["D_selflm_param_matched"] = res
p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
print("D", json.dumps(res), flush=True)