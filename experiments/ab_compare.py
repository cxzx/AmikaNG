"""A/B/C 对照：同语料/同步数/同种子，SelfLM vs LatentMoELM(稠密) vs LatentMoELM(稀疏+局部全局)。
在云主机跑（不占本机）：python3 experiments/ab_compare.py；结果写 experiments/ab_results.json。
参数量对齐臂 D 见 ab_d.py。2026-12-22 实测结果已随仓库登记。"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel import train as T  # noqa: E402

BASE_MODEL = dict(d_model=128, n_layers=4, n_heads=4, d_ff=512, max_seq=96)
LM_EXTRA = dict(kv_latent_dim=32, rope_key_dim=16, n_routed_experts=8, n_shared_experts=1,
                top_k_experts=2, expert_seg=4, mtp_depth=1, mtp_lambda=0.1,
                index_topk=0, local_window=0, qk_norm=True)
ARMS = {
    "A_selflm": dict(arch="selflm", model=dict(BASE_MODEL)),
    "B_latent_dense": dict(arch="latent_moe", model={**BASE_MODEL, **LM_EXTRA}),
    "C_latent_sparse_local": dict(arch="latent_moe", model={
        **BASE_MODEL, **LM_EXTRA, "index_topk": 32, "index_kl_lambda": 0.05,
        "local_window": 64, "local_every": 5}),
}
TRAIN = dict(steps=250, batch=4, lr=0.003, seed=20261222, merges=420, use_extended_corpus=True)

out = {}
for name, spec in ARMS.items():
    store = ROOT / "experiments" / "runs" / name
    cfg = {"selfmodel": {"arch": spec["arch"], "model": spec["model"], "train": dict(TRAIN)}}
    t0 = time.time()
    s = T.train_from_config(cfg, store_dir=str(store), fresh=True, verbose=False)
    model, tok = T.load_model(store_dir=str(store))
    ids = tok.encode("你好，请介绍一下你自己")
    t1 = time.time()
    r = model.generate(ids, max_new_tokens=32, temperature=0.0)
    dt = time.time() - t1
    kv = getattr(model, "kv_cache_elems_per_token", lambda: 2 * model.cfg["d_model"])()
    out[name] = {
        "params": s["params"], "val_loss": s["val_loss"], "train_loss": s["train_loss"],
        "train_elapsed_s": s["elapsed_s"], "wall_s": round(time.time() - t0, 1),
        "gen_tokens_per_s": round(len(r["new_ids"]) / max(dt, 1e-9), 2),
        "kv_elems_per_token_per_layer": kv,
    }
    print(name, json.dumps(out[name], ensure_ascii=False), flush=True)

(ROOT / "experiments" / "ab_results.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print("DONE", flush=True)