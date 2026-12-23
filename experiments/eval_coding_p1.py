# -*- coding: utf-8 -*-
"""P1 编程微评测脚本：加载 P1 checkpoint，生成代码并跑固定单测。

用法：
  python experiments/eval_coding_p1.py --ckpt <last.pt> --tokenizer <tokenizer.json> \
      --config <config.json> --out <result.json> [--ledger-dir <dir>]
"""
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
from amika_ng.selfmodel.coding_eval import MICRO_TASKS, evaluate_predictions, record_coding_growth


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
def generate_predictions(model, tok, tasks, max_new: int = 160):
    preds = {}
    for task in tasks:
        prompt = task["prompt"]
        ids = [tok.token_to_id("<s>")] + tok.encode(prompt + "\n").ids
        ids = ids[: model.config["max_seq"] - 1]
        x = torch.tensor([ids], dtype=torch.long)
        out = model.generate(x, max_new=max_new, temperature=0.0)[0].tolist()
        gen = out[len(ids):]
        # 去掉 EOS 之后的内容
        eos = tok.token_to_id("</s>")
        if eos in gen:
            gen = gen[:gen.index(eos)]
        text = tok.decode(gen, skip_special_tokens=True)
        preds[task["id"]] = text
    return preds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", default="")
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--config", default=str(ROOT / "tools/p1/p1.json"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-new", type=int, default=160)
    ap.add_argument("--ledger-dir", default="")
    ap.add_argument("--skip-base", action="store_true")
    a = ap.parse_args()

    cfg = dict(DEFAULT_CONFIG)
    if a.config and Path(a.config).is_file():
        cfg.update(json.loads(Path(a.config).read_text(encoding="utf-8")))
    tok = Tokenizer.from_file(a.tokenizer)
    model, step = load_model(Path(a.ckpt) if a.ckpt else None, cfg)
    preds = generate_predictions(model, tok, MICRO_TASKS, a.max_new)
    trained = evaluate_predictions(MICRO_TASKS, preds)
    doc = {
        "ok": True,
        "checkpoint": str(a.ckpt),
        "step": step,
        "model_config": cfg,
        "trained": trained,
    }
    if not a.skip_base:
        torch.manual_seed(1234)
        base_model, _ = load_model(None, cfg)
        base_preds = generate_predictions(base_model, tok, MICRO_TASKS, a.max_new)
        doc["untrained_baseline"] = evaluate_predictions(MICRO_TASKS, base_preds)
        doc["delta_pass_rate"] = round(
            trained["pass_rate"] - doc["untrained_baseline"]["pass_rate"], 4)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    if a.ledger_dir:
        rec = record_coding_growth(
            trained, a.ledger_dir,
            notes=f"source=coding_eval; ckpt={a.ckpt}; step={step}; n={trained['n']}; passed={trained['passed']}")
        doc["growth_record"] = rec
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "ok": True, "step": step,
        "trained_pass_rate": trained["pass_rate"], "passed": trained["passed"], "n": trained["n"],
        "syntax_rate": trained["syntax_rate"], "execution_rate": trained["execution_rate"],
        "baseline_pass_rate": doc.get("untrained_baseline", {}).get("pass_rate"),
        "out": str(out),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
