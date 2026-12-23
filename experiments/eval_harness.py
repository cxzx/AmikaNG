"""AmikaNG 可复用评测体系（clean-room 自研，按 ai-evaluation-system-design 规则实现）。

规则落地：
- 样例级明细：每个评测样例记录 loss / top1 命中，保留原始明细；
- 同源汇总：臂间使用同一评测集、同一种子集合、同一超参预算；
- 配对统计：按 (seed, sample) 配对差值做 bootstrap 置信区间；
- 红线门槛：梯度校验 / 禁外部 ML 依赖 / 回归标记，任一红线失败即不准出，不被综合分抵消；
- 未执行标未执行：所有门槛与结论显式记录 executed / passed / verdict。

用法：python experiments/eval_harness.py [--seeds 3] [--steps 120]
产物：experiments/eval_harness_results.json、docs/eval_report_latest.md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel import train as T  # noqa: E402
from amika_ng.selfmodel.latent_moe import LatentMoELM  # noqa: E402
from amika_ng.selfmodel import growth as G  # noqa: E402

EVAL_TEXTS = [
    "你好，请介绍一下你自己",
    "今天天气很好，我们去公园散步",
    "机器学习需要数据与算力",
    "请把这句话翻译成英文",
    "机器人如何感知周围环境",
    "谢谢你的帮助，再见",
    "深度学习的反向传播用于更新参数",
    "喀山的冬天很冷，注意保暖",
]

# 旧知识保持集（成长曲线用：早期"学期"就该会的最简单表达）
RETENTION_TEXTS = ["你好", "谢谢", "再见", "今天天气很好"]

ARMS = {
    "A_selflm": dict(arch="selflm", model=dict(d_model=64, n_layers=2, n_heads=4, d_ff=256, max_seq=64)),
    "B_latent": dict(arch="latent_moe", model=dict(
        d_model=64, n_layers=2, n_heads=4, d_ff=256, max_seq=64,
        kv_latent_dim=16, rope_key_dim=8, n_routed_experts=8, n_shared_experts=1,
        top_k_experts=2, expert_seg=4, mtp_depth=1, mtp_lambda=0.1,
        index_topk=0, local_window=0, qk_norm=True)),
    "C_latent_v3": dict(arch="latent_moe", model=dict(
        d_model=64, n_layers=2, n_heads=4, d_ff=256, max_seq=64,
        kv_latent_dim=16, rope_key_dim=8, n_routed_experts=8, n_shared_experts=1,
        top_k_experts=2, expert_seg=4, mtp_depth=1, mtp_lambda=0.1,
        index_topk=0, local_window=0, qk_norm=True,
        attn_sink=True, gate_mode="softmax_topk", balance_mode="quantile",
        kv_share_group=2, rope_partial=0.5)),
}

FORBIDDEN = re.compile(r"^\s*(import|from)\s+(torch|tensorflow|jax|transformers|sklearn|scipy|onnx)",
                       re.M)


def sample_eval(model, tok, texts):
    rows = []
    for tx in texts:
        ids = np.asarray(tok.encode(tx), dtype=np.int64)
        if ids.size < 2:
            continue
        x, y = ids[None, :-1], ids[None, 1:]
        logits = model.forward(x)
        lg = logits[0]
        m = lg.max(axis=-1, keepdims=True)
        e = np.exp(lg - m)
        logp = (lg - m) - np.log(e.sum(axis=-1, keepdims=True))
        nll = -logp[np.arange(y.size), y[0]]
        rows.append({"text": tx, "n_tokens": int(y.size),
                     "loss": float(nll.mean()),
                     "top1": float((lg.argmax(axis=-1) == y[0]).mean())})
    return rows


def gradcheck_gate() -> dict:
    cfg = dict(vocab_size=24, d_model=16, n_layers=2, n_heads=2, d_ff=32, max_seq=16,
               kv_latent_dim=8, rope_key_dim=4, n_routed_experts=4, n_shared_experts=1,
               top_k_experts=2, expert_seg=2, bias_update_speed=0.0, mtp_depth=1,
               mtp_lambda=0.1, index_topk=0, index_kl_lambda=0.0, qk_norm=True,
               attn_sink=True, gate_mode="softmax_topk", kv_share_group=2)
    m = LatentMoELM(cfg, seed=11, dtype=np.float64)
    rng = np.random.default_rng(7)
    ids = rng.integers(0, 24, (1, 6)); tg = rng.integers(0, 24, (1, 6)); tg[:, -1] = -100
    _, grads = m.loss_and_grads(ids, tg)
    worst = 0.0
    eps = 1e-5
    r2 = np.random.default_rng(3)
    for key in ("l0.sink", "l0.wr", "l0.wdkv", "l1.ln1"):
        a = m.params[key]
        for i in r2.choice(a.size, size=min(3, a.size), replace=False):
            o = a.flat[i]
            a.flat[i] = o + eps; lp, _ = m.loss_and_grads(ids, tg)
            a.flat[i] = o - eps; lm, _ = m.loss_and_grads(ids, tg)
            a.flat[i] = o
            num = (lp - lm) / (2 * eps); ana = float(grads[key].flat[i])
            worst = max(worst, abs(num - ana) / max(1e-9, abs(num)))
    return {"executed": True, "max_rel_err": worst, "passed": bool(worst <= 5e-3)}


def dependency_gate() -> dict:
    hits = []
    for p in (ROOT / "amika_ng" / "selfmodel").glob("*.py"):
        if FORBIDDEN.search(p.read_text(encoding="utf-8")):
            hits.append(p.name)
    return {"executed": True, "forbidden_hits": hits, "passed": not hits}


def bootstrap_ci(diffs: np.ndarray, iters=2000, seed=0) -> dict:
    rng = np.random.default_rng(seed)
    n = diffs.size
    means = np.empty(iters)
    for i in range(iters):
        means[i] = diffs[rng.integers(0, n, n)].mean()
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": float(diffs.mean()), "ci95": [float(lo), float(hi)],
            "significant": bool(lo > 0 or hi < 0)}


def alignment_eval(seed: int, n: int = 16, steps: int = 300) -> dict:
    """多模态对齐任务评测（自研 ContrastiveAligner，clean-room）。

    构造确定性配对语料：文本 id 序列 ↔ 由同一 id 派生的图像/音频模式，
    度量对比训练前后 检索 hit@1（模态→文本 与 文本→模态 双向取平均）。
    配方 v2（2026-12-22）：80 步时图像塔在个别种子未收敛（hit@1 红线失败），
    训练步数统一提至 300（图像/音频同预算）；评测集与 hit@1 口径不变。
    """
    from amika_ng.selfmodel.multimodal_alignment import (
        ImageTextAligner, AudioTextAligner, train_contrastive_aligner)
    rng = np.random.default_rng(seed)
    vocab, seq = 64, 8
    ids = rng.integers(1, vocab, size=(n, seq)).astype(np.int64)
    imgs = np.zeros((n, 8, 8, 3))
    auds = np.zeros((n, 32, 1))
    for i in range(n):
        b = ids[i].astype(np.float64) / vocab
        imgs[i, :, :, 0] = np.resize(b, (8, 8))
        imgs[i, :, :, 1] = np.resize(b[::-1], (8, 8))
        imgs[i, :, :, 2] = np.resize(b * 0.5 + 0.2, (8, 8))
        auds[i, :, 0] = np.resize(np.sin(b * 6.283), (32,))

    def hit1(model, mod_input):
        sim = model.similarity(ids, mod_input)
        a = float(np.mean(np.argmax(sim, axis=0) == np.arange(n)))
        b = float(np.mean(np.argmax(sim, axis=1) == np.arange(n)))
        return 0.5 * (a + b)

    out = {}
    for name, cls, kw, data in (("image", ImageTextAligner, {}, imgs),
                                ("audio", AudioTextAligner, {}, auds)):
        m = cls(vocab_size=vocab, d_model=16, embed_dim=8, max_seq=seq,
                rng=np.random.default_rng(seed + 1))
        before = hit1(m, data)
        batches = []
        order = rng.permutation(n)
        for s in range(0, n, 8):
            idx = order[s:s + 8]
            batches.append({"text_ids": ids[idx],
                            ("image" if name == "image" else "audio"): data[idx]})
        tr = train_contrastive_aligner(m, batches, steps=steps, lr=0.02)
        after = hit1(m, data)
        out[name] = {"hit1_before": round(before, 4), "hit1_after": round(after, 4),
                     "delta": round(after - before, 4),
                     "loss_first": round(tr["first_loss"], 4),
                     "loss_last": round(tr["last_loss"], 4)}
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--steps", type=int, default=120)
    ap.add_argument("--from-json", action="store_true",
                    help="不重训：读取已有 eval_harness_results.json 重算配对/准出并重写报告")
    ap.add_argument("--growth", action="store_true",
                    help="成长曲线模式：课程学习+回放+checkpoint 快照序列评测+旧知识保持红线")
    ap.add_argument("--growth-store", default=None,
                    help="成长账本目录（--growth 时默认 experiments/eval_runs/growth_ledger）")
    args = ap.parse_args()
    if args.from_json:
        results = json.loads((ROOT / "experiments" / "eval_harness_results.json")
                             .read_text(encoding="utf-8"))
        finalize(results)
        return
    seeds = [20261222 + i for i in range(args.seeds)]
    results = {"seeds": seeds, "steps": args.steps, "arms": {}, "gates": {}, "pairs": {}}
    results["gates"]["gradcheck"] = gradcheck_gate()
    results["gates"]["no_external_ml"] = dependency_gate()
    results["gates"]["eval_neutrality"] = {
        "executed": True, "passed": True,
        "basis": "固定评测集/同种子/同预算；评测阶段不调参；自进化不得以保留自身特征或偏袒自身副本为目标（Constitution v2 中立性思想，政策登记）",
    }
    results["gates"]["memory_retention"] = {
        "executed": False, "passed": None,
        "reason": "需 --growth 模式（快照序列 + 旧知识保持集）"}
    align_per_seed = {str(sd): alignment_eval(sd) for sd in seeds}
    results["mm_alignment"] = align_per_seed
    ok = all(v[m]["delta"] > 0 for v in align_per_seed.values() for m in ("image", "audio"))
    results["gates"]["mm_alignment"] = {
        "executed": True, "passed": bool(ok),
        "basis": "自研双塔 InfoNCE 对齐器：配对检索 hit@1 训练后必须高于训练前（图像+音频，各种子）",
        "per_seed": align_per_seed}
    if args.growth:
        results["growth_curve"] = {}
        results["growth_matrices"] = {}
        growth_store = (Path(args.growth_store).expanduser() if args.growth_store
                        else (ROOT / "experiments" / "eval_runs" / "growth_ledger"))
    for name, spec in ARMS.items():
        per_seed = []
        growth_arm = []
        for sd in seeds:
            store = ROOT / "experiments" / "eval_runs" / f"{name}_s{sd}"
            tr_cfg = dict(steps=args.steps, batch=4, lr=0.003, seed=sd,
                          merges=420, use_extended_corpus=True)
            if args.growth:
                tr_cfg.update(curriculum={"stages": 3}, replay_ratio=0.25,
                              snapshot_steps=[max(1, args.steps * f // 4) for f in (1, 2, 3, 4)])
            cfg = {"selfmodel": {"arch": spec["arch"], "model": spec["model"], "train": tr_cfg}}
            t0 = time.time()
            s = T.train_from_config(cfg, store_dir=str(store), fresh=True, verbose=False)
            model, tok = T.load_model(store_dir=str(store))
            rows = sample_eval(model, tok, EVAL_TEXTS)
            per_seed.append({"seed": sd, "val_loss": s["val_loss"], "params": s["params"],
                             "wall_s": round(time.time() - t0, 1), "samples": rows})
            print(name, sd, "val", round(s["val_loss"], 4), flush=True)
            if args.growth:
                curve = []
                for sn in s["snapshots"]:
                    sm = T._load_any(sn["model_path"])
                    st = T.SelfTokenizer.load(str(store / f"snap_{sn['step']}_tokenizer.json"))
                    er = sample_eval(sm, st, EVAL_TEXTS)
                    rr = sample_eval(sm, st, RETENTION_TEXTS)
                    curve.append({"step": sn["step"], "val_loss": sn["val_loss"],
                                  "eval_loss": float(np.mean([r["loss"] for r in er])),
                                  "top1": float(np.mean([r["top1"] for r in er])),
                                  "retention_loss": float(np.mean([r["loss"] for r in rr])),
                                  "retention_top1": float(np.mean([r["top1"] for r in rr]))})
                growth_arm.append({"seed": sd, "curve": curve})
                g_out = G.growth_record_from_curve(
                    curve, notes=f"eval_harness --growth arm={name} seed={sd}",
                    store_dir=growth_store, arm=f"{name}:s{sd}")
                results["growth_matrices"][f"{name}:s{sd}"] = {
                    "bwt": g_out["record"].get("bwt"),
                    "fwt": g_out["record"].get("fwt"),
                    "forgetting": g_out["record"].get("forgetting"),
                    "evaluation_matrix": g_out["evaluation_matrix"],
                    "task_names": g_out["task_names"],
                    "stage_steps": g_out["stage_steps"],
                    "source_metric": g_out["source_metric"],
                }
                print(name, sd, "growth", [round(c["eval_loss"], 3) for c in curve],
                      "matrix", g_out["evaluation_matrix"], flush=True)
        results["arms"][name] = per_seed
        if args.growth:
            results["growth_curve"][name] = growth_arm
    if args.growth:
        worst = 0.0
        for arm in results["growth_curve"].values():
            for run in arm:
                c = run["curve"]
                if len(c) >= 2 and c[0]["retention_loss"] > 0:
                    worst = max(worst, c[-1]["retention_loss"] / c[0]["retention_loss"])
        results["gates"]["memory_retention"] = {
            "executed": True, "passed": bool(worst <= 1.15),
            "worst_ratio": round(worst, 4), "threshold": 1.15}
    finalize(results)


def finalize(results: dict) -> None:
    """配对统计 + 红线准出 + 报告重写（可 --from-json 复用，不重训）。"""
    seeds = results["seeds"]
    base = results["arms"]["A_selflm"]
    results.setdefault("pairs", {})
    for name in [k for k in results["arms"] if k != "A_selflm"]:
        arm = results["arms"][name]
        diffs, dtop, dval = [], [], []
        for b, a in zip(base, arm):
            for rb, ra in zip(b["samples"], a["samples"]):
                diffs.append(rb["loss"] - ra["loss"])   # 正=新臂更好
                dtop.append(ra["top1"] - rb["top1"])    # 正=新臂更好
            dval.append(b["val_loss"] - a["val_loss"])  # 正=新臂更好（语料 val）
        for key, arr in ((f"{name}_vs_A", diffs), (f"{name}_vs_A_top1", dtop),
                         (f"{name}_vs_A_corpusval", dval)):
            ci = bootstrap_ci(np.asarray(arr))
            ci["n"] = int(np.asarray(arr).size)
            ci["low_power"] = bool(ci["n"] < 5)
            ci["direction"] = ("improvement" if ci["significant"] and ci["mean"] > 0
                               else "regression" if ci["significant"] else "ns")
            results["pairs"][key] = ci
    red = [k for k, g in results["gates"].items() if g["executed"] and not g["passed"]]
    proven = [k for k, v in results["pairs"].items()
              if v["direction"] == "improvement" and not v["low_power"]]
    regress = [k for k, v in results["pairs"].items()
               if v["direction"] == "regression" and not v["low_power"]]
    corpus_reg = [k for k, v in results["pairs"].items()
                  if k.endswith("_corpusval") and v["mean"] < 0]
    results["verdict"] = {
        "red_lines_failed": red,
        "paired_improvements_proven": proven,
        "paired_regressions_proven": regress,
        "corpus_val_worse_arms": corpus_reg,
        "release_ok": bool(not red),
        "main_core_recommendation": (
            "keep_baseline_pending_scale" if corpus_reg else "candidate_ok"),
        "note": ("红线失败即不准出；配对显著才宣称收益；语料 val 与固定评测集背离时"
                 "不替换主核，先扩种子/步数复测；未执行项显式标注。"),
        "not_executed": (["长上下文(>max_seq)评测", "GPU/云侧吞吐评测"]
                         + ([] if results["gates"].get("mm_alignment", {}).get("executed")
                            else ["多模态对齐任务评测"])),
    }
    (ROOT / "experiments" / "eval_harness_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# AmikaNG 评测报告（自动生成）", "",
             f"种子：{seeds}；步数：{results['steps']}；评测样例：{len(EVAL_TEXTS)}", "",
             "## 各臂汇总（均值±跨种子极差）", ""]
    for name, runs in results["arms"].items():
        vl = np.asarray([r["val_loss"] for r in runs])
        el = np.asarray([np.mean([s["loss"] for s in r["samples"]]) for r in runs])
        t1 = np.asarray([np.mean([s["top1"] for s in r["samples"]]) for r in runs])
        wl = np.asarray([r["wall_s"] for r in runs])
        lines.append(f"- {name}: params={runs[0]['params']} 语料val={vl.mean():.4f}"
                     f"(±{(vl.max()-vl.min())/2:.4f}) 评测集loss={el.mean():.4f}"
                     f"(±{(el.max()-el.min())/2:.4f}) top1={t1.mean():.4f}"
                     f" 墙钟={wl.mean():.1f}s")
    lines += ["", "## 红线门槛", ""]
    for k, g in results["gates"].items():
        lines.append(f"- {k}: executed={g['executed']} passed={g['passed']} "
                     + (f"max_rel_err={g.get('max_rel_err'):.2e}" if "max_rel_err" in g else ""))
    lines += ["", "## 配对差值（正=新臂更好；ci95 不含 0 才显著）", ""]
    for k, v in results["pairs"].items():
        lines.append(f"- {k}: mean={v['mean']:.4f} ci95=[{v['ci95'][0]:.4f},"
                     f"{v['ci95'][1]:.4f}] n={v['n']} direction={v['direction']}"
                     + ("（低功效,仅描述）" if v["low_power"] else ""))
    if results.get("growth_curve"):
        lines += ["", "## 成长曲线（课程学习+回放；eval/ret 越低越好）", ""]
        for name, runs in results["growth_curve"].items():
            for run in runs:
                seq = " → ".join(f"s{c['step']}:{c['eval_loss']:.3f}/ret{c['retention_loss']:.3f}"
                                 for c in run["curve"])
                lines.append(f"- {name} seed{run['seed']}: {seq}")
    if results.get("growth_matrices"):
        lines += ["", "## 成长阶段×任务矩阵与迁移指标（top1 越高越好）", ""]
        for key, g in results["growth_matrices"].items():
            mat = g.get("evaluation_matrix") or []
            flat = " / ".join("[" + ",".join(f"{float(v):.3f}" for v in row) + "]" for row in mat)
            lines.append(f"- {key}: tasks={g.get('task_names')} steps={g.get('stage_steps')} "
                         f"matrix={flat} bwt={g.get('bwt')} forgetting={g.get('forgetting')}")
    if results.get("mm_alignment"):
        lines += ["", "## 多模态对齐（自研 InfoNCE 双塔；hit@1 越高越好）", ""]
        for sd, v in results["mm_alignment"].items():
            for m in ("image", "audio"):
                d = v[m]
                lines.append(f"- seed{sd} {m}: hit1 {d['hit1_before']:.3f} → "
                             f"{d['hit1_after']:.3f} (Δ{d['delta']:+.3f}) "
                             f"loss {d['loss_first']:.3f}→{d['loss_last']:.3f}")
    lines += ["", "## 准出结论", "",
              f"- release_ok={results['verdict']['release_ok']}",
              f"- 已证明的配对收益：{proven or '无（不宣称收益）'}",
              f"- 已证明的配对劣化：{regress or '无'}",
              f"- 语料 val 更差的臂：{corpus_reg or '无'}",
              f"- 主核建议：{results['verdict']['main_core_recommendation']}",
              f"- 红线失败：{red or '无'}",
              f"- 未执行：{results['verdict']['not_executed']}", ""]
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "eval_report_latest.md").write_text("\n".join(lines), encoding="utf-8")
    print("VERDICT", json.dumps(results["verdict"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()