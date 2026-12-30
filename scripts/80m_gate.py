# -*- coding: utf-8 -*-
"""青龙 80M 质量门禁：输入 model.npz + meta，输出 pass/fail 与逐项证据。
用法：python scripts/80m_gate.py --model data/supermodel/model.npz --stage 10m --json
"""
import argparse, json, sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

EXPECTED = {
    "10m": {"params": 10_067_328, "d_model": 384, "n_layers": 6, "n_heads": 8, "n_kv_heads": 4, "d_ff": 1024, "max_seq": 320},
    "80m": {"params": 78_536_448, "d_model": 768, "n_layers": 12, "n_heads": 12, "n_kv_heads": 6, "d_ff": 2048, "max_seq": 1024},
}


def expected_shapes(c):
    V, d, L, H, KV, ff = c["vocab_size"], c["d_model"], c["n_layers"], c["n_heads"], c["n_kv_heads"], c["d_ff"]
    dh = d // H
    out = {"wte": (V, d), "ln_f": (d,)}
    for i in range(L):
        out[f"l{i}.ln1"] = (d,); out[f"l{i}.ln2"] = (d,)
        out[f"l{i}.wq"] = (d, H * dh); out[f"l{i}.wk"] = (d, KV * dh); out[f"l{i}.wv"] = (d, KV * dh)
        out[f"l{i}.wo"] = (H * dh, d)
        out[f"l{i}.w1"] = (d, ff); out[f"l{i}.wg"] = (d, ff); out[f"l{i}.w2"] = (ff, d)
    return out


def evaluate(path, stage):
    p = Path(path)
    ev = []
    if not p.exists():
        return {"pass": False, "stage": stage, "model": str(p), "checks": [{"name": "file_exists", "ok": False, "detail": "missing"}]}
    z = np.load(p, allow_pickle=False)
    meta = json.loads(str(z["__meta__"].item())) if "__meta__" in z.files else {}
    arrays = {k: z[k] for k in z.files if k != "__meta__"}
    c = EXPECTED[stage]
    cfg = {k: int(meta.get(k, -1)) for k in ("vocab_size", "d_model", "n_layers", "n_heads", "d_ff", "max_seq")}
    cfg["n_kv_heads"] = int(meta.get("n_kv_heads", max(1, cfg["n_heads"] // 2) if cfg["n_heads"] > 0 else -1))
    actual_params = int(sum(v.size for v in arrays.values()))
    ev.append({"name": "param_count", "ok": actual_params == c["params"], "detail": f"actual={actual_params} expected={c['params']}"})
    struct_ok = all(cfg[k] == c[k] for k in ("d_model", "n_layers", "n_heads", "n_kv_heads", "d_ff", "max_seq"))
    ev.append({"name": "architecture", "ok": struct_ok, "detail": json.dumps(cfg, sort_keys=True)})
    want = expected_shapes({**cfg, "vocab_size": int(meta.get("vocab_size", 860))})
    shape_issues = [k for k, s in want.items() if k not in arrays or tuple(arrays[k].shape) != s]
    extra = [k for k in arrays if k not in want]
    ev.append({"name": "state_dict_shapes", "ok": not shape_issues and not extra,
               "detail": f"missing_or_bad={shape_issues[:5]} extra={extra[:5]}"})
    finite = all(bool(np.isfinite(v).all()) for v in arrays.values())
    ev.append({"name": "weights_finite", "ok": finite, "detail": "all finite" if finite else "NaN/Inf detected"})
    trained = meta.get("trained", True) is not False and int(meta.get("steps", 0) or 0) > 0
    ev.append({"name": "is_trained_not_candidate", "ok": bool(trained),
               "detail": f"trained={meta.get('trained', 'unset')} steps={meta.get('steps', 0)} note={meta.get('note', '')[:80]}"})
    vl = meta.get("val_loss")
    vl_ok = isinstance(vl, (int, float)) and np.isfinite(vl) and vl <= (0.90 if stage == "10m" else 0.86)
    ev.append({"name": "val_loss_gate", "ok": bool(vl_ok), "detail": f"val_loss={vl} threshold<={0.90 if stage=='10m' else 0.86}"})
    ta = meta.get("token_acc")
    ta_ok = isinstance(ta, (int, float)) and np.isfinite(ta) and ta >= 0.75
    ev.append({"name": "token_acc_gate", "ok": bool(ta_ok), "detail": f"token_acc={ta} threshold>=0.75"})
    # 观察项：旧任务保持率、生成探针（有则检查，缺则记 observe 不单独否决）
    obs = {"old_task_retention": meta.get("old_task_retention"), "clean": meta.get("clean"), "pass": meta.get("pass")}
    passed = all(x["ok"] for x in ev)
    return {"pass": passed, "stage": stage, "model": str(p), "checks": ev, "observe": obs,
            "rollback": "若失败：停止使用该权重，将 meta.json 的 model_path 指回 D:/AmikaNG/data/supermodel/model.npz 并重启网关；禁止用候选权重覆盖线上。"}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "data" / "supermodel" / "model.npz"))
    ap.add_argument("--stage", choices=["10m", "80m"], default="10m")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = evaluate(a.model, a.stage)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(("PASS" if r["pass"] else "FAIL"), r["stage"], r["model"])
        for c in r["checks"]: print(" ", "OK" if c["ok"] else "FAIL", c["name"], "-", c["detail"])
    raise SystemExit(0 if r["pass"] else 2)
