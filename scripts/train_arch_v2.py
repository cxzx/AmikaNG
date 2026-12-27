"""架构 v2 对照训练：同一批 token、同样步数，现役 SelfLM 与写死版 ArchLM 各训一次。

用法：
  python scripts/train_arch_v2.py --model arch   --steps 150 --store data/arch_v2_pilot
  python scripts/train_arch_v2.py --model legacy --steps 150 --store data/legacy_pilot

两种模式共用同一份数据切分（seed 固定），val 集完全相同，因此 val_loss 可直接比。
输出 eval/reports/arch_v2_vs_legacy.json（两个模式各写自己的半份，最后汇总）。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.model import AdamW, SelfLM  # noqa: E402
from amika_ng.selfmodel.arch_v2 import ArchLM, AdamW2, clip_grads, lr_at  # noqa: E402
from amika_ng.selfmodel.tokenizer import SelfTokenizer  # noqa: E402

REPORT = ROOT / "eval" / "reports" / "arch_v2_vs_legacy.json"


def build_tokens(tok_path: Path, corpora: list[Path], *, limit_chars: int) -> list[int]:
    tok = SelfTokenizer.from_file(str(tok_path))
    ids: list[int] = []
    for f in corpora:
        if not f.exists():
            continue
        used = 0
        with f.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                text = row.get("text") or row.get("content") or row.get("abstract") or ""
                if not text:
                    q, a = row.get("prompt"), row.get("response")
                    text = f"{q}\n{a}" if q and a else ""
                if not text:
                    continue
                ids.extend(tok.encode(text))
                used += len(text)
                if used >= limit_chars:
                    break
    return ids


def make_batches(ids: list[int], *, seq: int, batch: int, steps: int, seed: int):
    rng = np.random.default_rng(seed)
    arr = np.asarray(ids, dtype=np.int64)
    out = []
    for _ in range(steps):
        xs, ys = [], []
        for _ in range(batch):
            i = int(rng.integers(0, max(1, len(arr) - seq - 1)))
            xs.append(arr[i:i + seq])
            ys.append(arr[i + 1:i + seq + 1])
        out.append((np.stack(xs), np.stack(ys)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["arch", "legacy"], required=True)
    ap.add_argument("--steps", type=int, default=150)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--seq", type=int, default=64)
    ap.add_argument("--d-model", type=int, default=128)
    ap.add_argument("--layers", type=int, default=2)
    ap.add_argument("--heads", type=int, default=4)
    ap.add_argument("--d-ff", type=int, default=256)
    ap.add_argument("--lr", type=float, default=3e-3)
    ap.add_argument("--warmup", type=int, default=15)
    ap.add_argument("--limit-chars", type=int, default=900_000)
    ap.add_argument("--val-every", type=int, default=25)
    ap.add_argument("--store", default="")
    ap.add_argument("--seed", type=int, default=20261227)
    a = ap.parse_args()

    tok_path = ROOT / "data" / "supermodel" / "tokenizer.json"
    corpora = [
        ROOT / "data" / "corpus_pt_medical" / "passages.jsonl",
        ROOT / "data" / "supermodel" / "conversations.jsonl",
    ]
    ids = build_tokens(tok_path, corpora, limit_chars=a.limit_chars)
    if len(ids) < 50_000:
        print(f"[ablate] token 太少（{len(ids)}），中止")
        return 2
    cut = int(len(ids) * 0.95)
    train_ids, val_ids = ids[:cut], ids[cut:]
    vocab = max(max(train_ids), max(val_ids)) + 1

    cfg = {"d_model": a.d_model, "n_layers": a.layers, "n_heads": a.heads,
           "d_ff": a.d_ff, "max_seq": a.seq}
    if a.model == "arch":
        model = ArchLM({**cfg, "vocab": vocab}, seed=a.seed)
        opt = AdamW2(model.params, lr=a.lr)
    else:
        model = SelfLM({**cfg, "vocab_size": vocab}, seed=a.seed)
        opt = AdamW(model.params, lr=a.lr)

    train = make_batches(train_ids, seq=a.seq, batch=a.batch, steps=a.steps, seed=a.seed)
    val = make_batches(val_ids, seq=a.seq, batch=a.batch, steps=max(4, a.steps // 25), seed=a.seed + 7)
    print(f"[ablate] model={a.model} tokens={len(ids)} vocab={vocab} params={model.n_params} "
          f"steps={a.steps} seq={a.seq} batch={a.batch}")

    best, history = float("inf"), []
    t0 = time.time()
    for step, (x, y) in enumerate(train):
        lr = lr_at(step, a.steps, a.lr, warmup=a.warmup)
        if a.model == "arch":
            loss, grads = model.loss_and_grads(x, y, training=True)
        else:
            loss, grads = model.loss_and_grads(x, y)
        clip_grads(grads, 1.0)
        opt.step(model.params, grads, lr)
        if (step + 1) % a.val_every == 0 or step == 0:
            vl = []
            for vx, vy in val:
                if a.model == "arch":
                    v, _ = model.loss_and_grads(vx, vy, training=False)
                else:
                    v, _ = model.loss_and_grads(vx, vy)
                vl.append(v)
            vloss = float(np.mean(vl))
            best = min(best, vloss)
            dt = time.time() - t0
            history.append({"step": step + 1, "train_loss": round(float(loss), 4),
                            "val_loss": round(vloss, 4), "sec": round(dt, 1)})
            print(f"[ablate] step {step+1}/{a.steps} loss={loss:.4f} val={vloss:.4f} "
                  f"lr={lr:.5f} ({dt:.0f}s)")

    elapsed = time.time() - t0
    row = {"model": a.model, "params": model.n_params, "vocab": vocab,
           "steps": a.steps, "seq": a.seq, "batch": a.batch,
           "arch": model.summary().get("architecture", "GELU-MHA (现役)"),
           "best_val": round(best, 4), "sec": round(elapsed, 1),
           "sec_per_step": round(elapsed / a.steps, 3), "history": history}
    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "config": vars(a),
              "data": {"tokens": len(ids), "train_tokens": cut, "val_tokens": len(ids) - cut},
              "runs": {}}
    if REPORT.exists():
        try:
            report = json.loads(REPORT.read_text(encoding="utf-8"))
            report["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            report.setdefault("runs", {})
            report["config"] = vars(a)
            report["data"] = {"tokens": len(ids), "train_tokens": cut, "val_tokens": len(ids) - cut}
        except json.JSONDecodeError:
            pass
    report["runs"][f"{a.model}_{a.steps}"] = row
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[ablate] 写入 {REPORT}")

    if a.store:
        if a.model == "arch":
            meta = {"trained_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "best_val": round(best, 4),
                    "steps": a.steps, "tokens": len(ids)}
            model.save(ROOT / a.store, extra_meta=meta)
            import shutil
            shutil.copy(tok_path, ROOT / a.store / "tokenizer.json")
        else:
            model.save(ROOT / a.store, extra_meta={"best_val": round(best, 4), "steps": a.steps})
            import shutil
            shutil.copy(tok_path, ROOT / a.store / "tokenizer.json")
        print(f"[ablate] 权重已存 {a.store}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())