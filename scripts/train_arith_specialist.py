"""算术专项训练：用竖式过程语料训一个小模型，测「真会算」而不是背答案。

用法：
    python scripts/train_arith_specialist.py --steps 700 --batch 8
    python scripts/train_arith_specialist.py --eval-only

指标：留出题的「最终数字完全一致」准确率（贪心解码，不看格式）。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from amika_ng.selfmodel import corpus as corpus_mod  # noqa: E402
from amika_ng.selfmodel.arith_corpus import all_pairs, answer_of  # noqa: E402
from amika_ng.selfmodel.model import AdamW, SelfLM  # noqa: E402
from amika_ng.selfmodel.tokenizer import SelfTokenizer  # noqa: E402
from amika_ng.selfmodel.train import END_ID, IGNORE_INDEX, _clip_grads, _make_batch, evaluate  # noqa: E402


def _lr_at(step: int, total: int, base: float, warmup: int = 40, floor: float = 0.1) -> float:
    if step < warmup:
        return base * (step + 1) / warmup
    t = (step - warmup) / max(1, total - warmup)
    return base * (floor + (1 - floor) * 0.5 * (1 + np.cos(np.pi * min(1.0, t))))


def ask(model: SelfLM, tok: SelfTokenizer, q: str, max_new: int = 40) -> str:
    prompt = corpus_mod.format_prompt_ids(tok, q)
    r = model.generate(prompt, max_new_tokens=max_new, temperature=0.0, top_k=1,
                       top_p=1.0, repetition_penalty=1.0, stop_ids=[END_ID])
    return tok.decode(r.get("new_ids") or [], skip_special=True)


def exact_match(model: SelfLM, tok: SelfTokenizer, pairs: list[tuple[str, str]], limit: int = 40) -> tuple[int, int, list[tuple[str, str, str]]]:
    hit, samples = 0, []
    subset = pairs[:limit]
    for q, a in subset:
        got = ask(model, tok, q)
        ok = answer_of(got) == answer_of(a) if "=" in got else False
        hit += int(ok)
        if len(samples) < 6 and not ok:
            samples.append((q, a, got))
    return hit, len(subset), samples


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=700)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--lr", type=float, default=0.006)
    ap.add_argument("--d-model", type=int, default=160)
    ap.add_argument("--layers", type=int, default=2)
    ap.add_argument("--heads", type=int, default=4)
    ap.add_argument("--d-ff", type=int, default=384)
    ap.add_argument("--max-seq", type=int, default=128)
    ap.add_argument("--add-n", type=int, default=3000)
    ap.add_argument("--triple-n", type=int, default=0)
    ap.add_argument("--hard-n", type=int, default=0)
    ap.add_argument("--zero-n", type=int, default=0)
    ap.add_argument("--out", default="data/arith")
    ap.add_argument("--eval-only", action="store_true")
    ap.add_argument("--seed", type=int, default=20261227)
    args = ap.parse_args()

    out = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    pairs = all_pairs(add_n=args.add_n, seed=args.seed, triple_n=args.triple_n,
                      hard_n=args.hard_n, zero_n=args.zero_n)
    rng = np.random.default_rng(args.seed)
    order = rng.permutation(len(pairs))
    pairs = [pairs[i] for i in order]
    n_val = max(200, len(pairs) // 20)
    val_pairs, train_pairs = pairs[:n_val], pairs[n_val:]
    print(f"[arith] 语料 {len(pairs)} 条（训练 {len(train_pairs)} / 留出 {len(val_pairs)}）", flush=True)

    if args.eval_only:
        model, tok = SelfLM.load(out / "model.npz"), SelfTokenizer.load(out / "tokenizer.json")
    else:
        text = "\n".join(corpus_mod.dialogues_as_text(train_pairs))
        tok = SelfTokenizer().train(text, vocab_size=260 + 200, min_pair_count=2)
        model = SelfLM({"vocab_size": tok.vocab_size, "d_model": args.d_model, "n_layers": args.layers,
                        "n_heads": args.heads, "d_ff": args.d_ff, "max_seq": args.max_seq}, seed=args.seed)
        print(f"[arith] 参数 {model.n_params} 词表 {tok.vocab_size} 配置 {model.cfg}", flush=True)
        opt = AdamW(model.params, lr=args.lr)
        t0 = time.time()
        brng = np.random.default_rng(args.seed + 1)
        for step in range(1, args.steps + 1):
            idx = brng.integers(0, len(train_pairs), size=args.batch)
            ids, tg = _make_batch(tok, train_pairs, idx, args.max_seq)
            loss, grads = model.loss_and_grads(ids, tg)
            _clip_grads(grads, 1.0)
            opt.step(model.params, grads, lr=_lr_at(step, args.steps, args.lr))
            if step % 25 == 0 or step == args.steps:
                print(f"[arith] step {step}/{args.steps} loss={loss:.4f} lr={_lr_at(step, args.steps, args.lr):.5f} ({time.time()-t0:.1f}s)", flush=True)
            if step % 100 == 0:
                vl = evaluate(model, tok, val_pairs[:400], args.max_seq)
                hit, tot, _ = exact_match(model, tok, val_pairs[:20])
                print(f"[arith]   val_loss={vl:.4f} 抽样准确率={hit}/{tot}", flush=True)

    vl = evaluate(model, tok, val_pairs[:400], args.max_seq)
    hit, tot, samples = exact_match(model, tok, val_pairs[:60])
    print(f"[arith] 最终 val_loss={vl:.4f} 留出准确率={hit}/{tot} = {hit/tot:.0%}", flush=True)
    for q, a, got in samples:
        print(f"[arith]   错例 {q} 期望={answer_of(a)} 得到={got!r}", flush=True)

    model.meta = {**model.meta, "pairs": len(pairs), "val_loss": vl, "exact_match": f"{hit}/{tot}",
                  "corpus": "arith_scratchpad_v1", "trained_at": time.time()}
    model.save(out / "model.npz")
    tok.save(out / "tokenizer.json")
    (out / "meta.json").write_text(json.dumps({"params": model.n_params, "vocab": tok.vocab_size,
                                               "val_loss": vl, "exact_match": f"{hit}/{tot}",
                                               "config": model.cfg}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if hit > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())