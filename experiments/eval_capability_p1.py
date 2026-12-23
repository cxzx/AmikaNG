# -*- coding: utf-8 -*-
"""P1 能力 165 项评测：加载 checkpoint，无工具箱直接检查能力知识（名称/描述/分类）与可选工具 JSON。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "p1"))
sys.path.insert(0, str(ROOT))

import torch
from tokenizers import Tokenizer
from model import P1Model, DEFAULT_CONFIG
from amika_ng.selfmodel.capability_eval import (
    build_eval_tasks, evaluate_tool_selection,
    build_knowledge_tasks, evaluate_capability_knowledge, capability_specs,
)


def load_model(ckpt_path: Path | None, cfg: dict):
    model = P1Model(cfg)
    step = 0
    if ckpt_path is not None and ckpt_path.is_file():
        st = torch.load(ckpt_path, map_location="cpu")
        model.load_state_dict(st["model"])
        step = int(st.get("step", 0))
    model.eval()
    return model, step


@torch.no_grad()
def generate_predictions(model, tok, tasks, max_new: int = 96):
    preds = {}
    eos = tok.token_to_id("</s>")
    for task in tasks:
        ids = [tok.token_to_id("<s>")] + tok.encode(task["prompt"] + "\n").ids
        ids = ids[: model.config["max_seq"] - 1]
        x = torch.tensor([ids], dtype=torch.long)
        out = model.generate(x, max_new=int(task.get("max_new") or max_new), temperature=0.0)[0].tolist()
        gen = out[len(ids):]
        if eos in gen:
            gen = gen[:gen.index(eos)]
        preds[task["id"]] = tok.decode(gen, skip_special_tokens=True)
    return preds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", default="")
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--config", default=str(ROOT / "tools/p1/p1.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-new", type=int, default=128)
    ap.add_argument("--mode", choices=["knowledge", "tool", "both"], default="knowledge")
    ap.add_argument("--skip-base", action="store_true")
    ap.add_argument("--gate-threshold", type=float, default=-1.0,
                    help=">0 时按能力级门禁统计：只有全部能力达阈值才算通过")
    a = ap.parse_args()

    cfg = dict(DEFAULT_CONFIG)
    if a.config and Path(a.config).is_file():
        cfg.update(json.loads(Path(a.config).read_text(encoding="utf-8")))
    tok = Tokenizer.from_file(a.tokenizer)
    tasks = {}
    if a.mode in ("knowledge", "both"):
        tasks["knowledge"] = build_knowledge_tasks()
    if a.mode in ("tool", "both"):
        tasks["tool"] = build_eval_tasks()
    model, step = load_model(Path(a.ckpt) if a.ckpt else None, cfg)

    def run_all(m):
        out = {}
        for name, ts in tasks.items():
            preds = generate_predictions(m, tok, ts, a.max_new)
            if name == "knowledge":
                out[name] = evaluate_capability_knowledge(preds, ts)
            else:
                out[name] = evaluate_tool_selection(preds, ts)
        return out

    trained = run_all(model)
    doc = {
        "ok": True,
        "mode": a.mode,
        "checkpoint": str(a.ckpt),
        "step": step,
        "model_config": cfg,
    }
    for name, res in trained.items():
        doc[name] = res
        if name == "knowledge":
            doc["trained"] = res  # 兼容旧报告字段
            if a.gate_threshold > 0:
                from amika_ng.selfmodel.capability_gate import gate_report
                gate = gate_report(res, threshold=a.gate_threshold,
                                   expected_capabilities=[c["name"] for c in capability_specs()])
                gate.pop("scores", None)  # 逐项明细太长，只保留失败项
                doc["capability_gate"] = gate
    if not a.skip_base:
        torch.manual_seed(1234)
        base_model, _ = load_model(None, cfg)
        base = run_all(base_model)
        for name, res in base.items():
            doc[f"untrained_baseline_{name}"] = res
        if "knowledge" in trained:
            doc["delta_accuracy"] = round(
                trained["knowledge"]["accuracy"]
                - base["knowledge"]["accuracy"], 4)
        elif "tool" in trained:
            doc["delta_accuracy"] = round(
                trained["tool"]["accuracy"] - base["tool"]["accuracy"], 4)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {"ok": True, "mode": a.mode, "step": step, "out": str(out)}
    for name in ("knowledge", "tool"):
        if name in trained:
            r = trained[name]
            summary[f"{name}_accuracy"] = r["accuracy"]
            summary[f"{name}_passed"] = r["passed"]
            summary[f"{name}_n"] = r["n"]
            if not a.skip_base:
                summary[f"{name}_baseline"] = doc.get(f"untrained_baseline_{name}", {}).get("accuracy")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
