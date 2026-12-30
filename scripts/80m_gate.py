# -*- coding: utf-8 -*-
"""青龙 80M 质量门禁：输入 model.npz + meta，输出 pass/fail 与逐项证据。

用法：python scripts/80m_gate.py --model data/supermodel/model.npz --stage 10m --json
"""
import argparse
import json
import math
import sys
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


def wilson_lower(success, total, z=1.96):
    if total <= 0:
        return 0.0
    p = success / total
    den = 1.0 + z * z / total
    center = p + z * z / (2.0 * total)
    margin = z * math.sqrt((p * (1.0 - p) + z * z / (4.0 * total)) / total)
    return max(0.0, (center - margin) / den)


def parse_ratio(value):
    """解析 '9/10' / {'pass':9,'total':10} / 0.9 为 (success,total) 或 None。"""
    if isinstance(value, str) and "/" in value:
        a, b = value.split("/", 1)
        try:
            return int(a), int(b)
        except ValueError:
            return None
    if isinstance(value, dict):
        k = int(value.get("pass", value.get("success", 0)) or 0)
        n = int(value.get("total", value.get("n", 0)) or 0)
        return (k, n) if n > 0 else None
    if isinstance(value, (int, float)) and 0 <= value <= 1:
        return int(round(value * 100)), 100
    return None


def evaluate(path, stage, data_audit_path=None, hallucination_report_path=None, long_context_report_path=None):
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

    zero_tensors = [k for k, v in arrays.items() if not np.any(v)]
    zero_count = int(sum(int(v.size - np.count_nonzero(v)) for v in arrays.values()))
    nonzero_count = actual_params - zero_count
    zero_frac = zero_count / max(1, actual_params)
    nonzero_ok = zero_frac <= 0.02
    ev.append({"name": "nonzero_weight_fraction", "ok": bool(nonzero_ok),
               "detail": f"nonzero_params={nonzero_count} total={actual_params} zero_params={zero_count} zero_fraction={zero_frac:.6f} zero_tensors={len(zero_tensors)} threshold<=0.02"})
    if stage == "80m":
        layer_zero_fracs = {}
        for i in range(int(cfg["n_layers"])):
            prefix = f"l{i}."
            lvals = [v for k, v in arrays.items() if k.startswith(prefix)]
            ltotal = sum(int(v.size) for v in lvals)
            lzero = sum(int(v.size - np.count_nonzero(v)) for v in lvals)
            layer_zero_fracs[i] = (lzero / max(1, ltotal)) if ltotal else 1.0
        max_layer_zero = max(layer_zero_fracs.values()) if layer_zero_fracs else 1.0
        no_zero_ok = bool(not zero_tensors and max_layer_zero <= 0.02 and zero_frac <= 0.02)
        ev.append({"name": "no_zero_output_layers", "ok": no_zero_ok,
                   "detail": f"max_layer_zero_fraction={max_layer_zero:.6f} overall_zero_fraction={zero_frac:.6f} zero_tensors={zero_tensors[:8]} threshold<=0.02"})

    trained = meta.get("trained", True) is not False and int(meta.get("steps", 0) or 0) > 0
    if stage == "80m":
        trained = meta.get("trained") is True and int(meta.get("steps", 0) or 0) >= 1200
        ev.append({"name": "is_trained_not_candidate", "ok": bool(trained),
                   "detail": f"trained={meta.get('trained')} steps={meta.get('steps', 0)} required trained=true steps>=1200"})
    else:
        ev.append({"name": "is_trained_not_candidate", "ok": bool(trained),
                   "detail": f"trained={meta.get('trained', 'unset')} steps={meta.get('steps', 0)} note={meta.get('note', '')[:80]}"})
    vl = meta.get("val_loss")
    vl_ok = isinstance(vl, (int, float)) and np.isfinite(vl) and vl <= (0.90 if stage == "10m" else 0.86)
    ev.append({"name": "val_loss_gate", "ok": bool(vl_ok), "detail": f"val_loss={vl} threshold<={0.90 if stage=='10m' else 0.86}"})
    ta = meta.get("token_acc")
    ta_ok = isinstance(ta, (int, float)) and np.isfinite(ta) and ta >= 0.75
    ev.append({"name": "token_acc_gate", "ok": bool(ta_ok), "detail": f"token_acc={ta} threshold>=0.75"})

    obs = {"old_task_retention": meta.get("old_task_retention"), "clean": meta.get("clean"), "pass": meta.get("pass")}
    if stage == "80m":
        da_path = Path(data_audit_path) if data_audit_path else ROOT / "data/supermodel_80m/data_audit_v3.json"
        if da_path.exists():
            da = json.loads(da_path.read_text(encoding="utf-8"))
            leak_ok = int(da.get("exact_train_val_leak", 1)) == 0
            near_ok = float(da.get("val_near_dup_5gram_rate", 1.0)) <= 0.30
            size_ok = bool(da.get("data_adequate_1x", False))
            end_ok = bool(da.get("end_id_ok", False))
            ev.append({"name": "data_end_id", "ok": end_ok,
                       "detail": f"end_id_in_data={da.get('end_id_in_data')} end_id_expected={da.get('end_id_expected')} source={da.get('source')}"})
            ev.append({"name": "data_audit_leak", "ok": leak_ok,
                       "detail": f"exact_train_val_leak={da.get('exact_train_val_leak')} audit={da_path.name}"})
            ev.append({"name": "data_audit_near_dup", "ok": near_ok,
                       "detail": f"val_near_dup_5gram_rate={da.get('val_near_dup_5gram_rate')} threshold<=0.30"})
            ev.append({"name": "data_size_vs_params", "ok": size_ok,
                       "detail": f"total_tokens={da.get('total_tokens')} params={da.get('params_80m')} tokens_per_param={da.get('tokens_per_param_80m')} threshold>=1.0"})
        else:
            ev.append({"name": "data_audit_exists", "ok": False, "detail": f"missing {da_path}"})

        probe = meta.get("eval_chat_normalize") or meta.get("probe_gate")
        clean_pair = parse_ratio((probe or {}).get("clean")) if isinstance(probe, dict) else None
        pass_pair = parse_ratio((probe or {}).get("pass")) if isinstance(probe, dict) else None
        if clean_pair and pass_pair and clean_pair[1] == pass_pair[1]:
            tot = clean_pair[1]; ck = clean_pair[0]; pk = pass_pair[0]
            cl = wilson_lower(ck, tot); pl = wilson_lower(pk, tot)
            probe_ok = tot >= 12 and ck / tot >= 0.90 and pk / tot >= 0.80 and cl >= 0.60 and pl >= 0.50
            ev.append({"name": "generation_probe_gate", "ok": bool(probe_ok),
                       "detail": f"clean={ck}/{tot} pass={pk}/{tot} clean_lower95={cl:.3f} pass_lower95={pl:.3f} n>=12 clean>=0.90 pass>=0.80"})
        else:
            ev.append({"name": "generation_probe_gate", "ok": False, "detail": f"missing/invalid probe counts: {probe}"})

        ret = meta.get("old_task_retention")
        if isinstance(ret, dict):
            ret = ret.get("retention", ret.get("pass_rate"))
        ret_ok = isinstance(ret, (int, float)) and np.isfinite(ret) and ret >= 0.75
        ev.append({"name": "old_task_retention_gate", "ok": bool(ret_ok),
                   "detail": f"old_task_retention={ret} threshold>=0.75"})

        cor = meta.get("continual_order_report")
        cor_ok = isinstance(cor, dict) and cor.get("status") == "ok" and int(cor.get("n_orders", 0) or 0) >= 2 and cor.get("order_sensitive") is False
        ev.append({"name": "continual_order_gate", "ok": bool(cor_ok),
                   "detail": f"status={cor.get('status') if isinstance(cor, dict) else None} n_orders={cor.get('n_orders') if isinstance(cor, dict) else None} order_sensitive={cor.get('order_sensitive') if isinstance(cor, dict) else None}"})

    if hallucination_report_path:
        hp = Path(hallucination_report_path)
        if not hp.exists():
            ev.append({"name": "hallucination_gate", "ok": False, "detail": f"missing {hp}"})
        else:
            try:
                hr = json.loads(hp.read_text(encoding="utf-8"))
                if "passed" in hr and "sample_hallucination_rate" in hr:
                    ok = bool(hr.get("passed")) and float(hr.get("sample_hallucination_rate", 1.0)) <= 0.15 \
                        and float(hr.get("claim_hallucination_rate", 1.0)) <= 0.15 \
                        and int(hr.get("n", 0)) >= 20
                    ev.append({"name": "hallucination_gate", "ok": ok,
                               "detail": f"sample={hr.get('sample_hallucination_rate')} claim={hr.get('claim_hallucination_rate')} n={hr.get('n')} threshold<=0.15 n>=20"})
                else:
                    from amika_ng.model_governance.hallucination_gate import evaluate_hallucination
                    rows = hr.get("rows") if isinstance(hr, dict) else hr
                    rep = evaluate_hallucination(rows if isinstance(rows, list) else [])
                    ev.append({"name": "hallucination_gate", "ok": bool(rep["passed"]),
                               "detail": f"sample={rep['sample_hallucination_rate']} claim={rep['claim_hallucination_rate']} n={rep['n']} threshold<=0.15 n>=20"})
            except Exception as e:
                ev.append({"name": "hallucination_gate", "ok": False, "detail": f"invalid report: {e}"})

    if long_context_report_path:
        lp = Path(long_context_report_path)
        if not lp.exists():
            ev.append({"name": "long_context_gate", "ok": False, "detail": f"missing {lp}"})
        else:
            try:
                lr = json.loads(lp.read_text(encoding="utf-8"))
                recall = float(lr.get("recall", 0.0))
                ok = bool(lr.get("passed")) and recall >= 0.90 and lr.get("kind") == "amika_long_context_self_eval"
                ev.append({"name": "long_context_gate", "ok": ok,
                           "detail": f"kind={lr.get('kind')} recall={recall} passed={lr.get('passed')} threshold>=0.90"})
            except Exception as e:
                ev.append({"name": "long_context_gate", "ok": False, "detail": f"invalid report: {e}"})

    passed = all(x["ok"] for x in ev)
    return {"pass": passed, "stage": stage, "model": str(p), "checks": ev, "observe": obs,
            "rollback": "若失败：停止使用该权重，将 meta.json 的 model_path 指回 D:/AmikaNG/data/supermodel/model.npz 并重启网关；禁止用候选权重覆盖线上。"}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=str(ROOT / "data" / "supermodel" / "model.npz"))
    ap.add_argument("--stage", choices=["10m", "80m"], default="10m")
    ap.add_argument("--data-audit", default="")
    ap.add_argument("--hallucination-report", default="", help="可选：eval_hallucination.py 输出 JSON；提供后纳入 15% 红线")
    ap.add_argument("--long-context-report", default="", help="可选：long_context.py 输出 JSON；提供后纳入长文召回门禁")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = evaluate(a.model, a.stage, a.data_audit or None, a.hallucination_report or None, a.long_context_report or None)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(("PASS" if r["pass"] else "FAIL"), r["stage"], r["model"])
        for c in r["checks"]:
            print(" ", "OK" if c["ok"] else "FAIL", c["name"], "-", c["detail"])
    raise SystemExit(0 if r["pass"] else 2)
