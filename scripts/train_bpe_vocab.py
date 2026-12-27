"""词表升级实验：用现有语料训练子词级 BPE，量压缩率（chars/token）与耗时。

用法：
  python scripts/train_bpe_vocab.py --vocab 1024 --subset 0        # 全量语料，小词表，先测速
  python scripts/train_bpe_vocab.py --vocab 8192 --out data/supermodel/tokenizer_bpe8192.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.tokenizer import SelfTokenizer  # noqa: E402


def load_texts(store: Path, limit_chars: int = 0, bulk: Path | None = None) -> list[str]:
    texts: list[str] = []
    if bulk and bulk.is_file():
        for line in bulk.read_text(encoding="utf-8").splitlines():
            if line.strip():
                texts.append(str(json.loads(line).get("text") or ""))
    conv = store / "conversations.jsonl"
    if conv.is_file():
        for line in conv.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            u, a = str(row.get("user") or ""), str(row.get("assistant") or "")
            if u:
                texts.append(u)
            if a:
                texts.append(a)
    total = 0
    if limit_chars:
        out = []
        for t in texts:
            if total >= limit_chars:
                break
            out.append(t)
            total += len(t)
        texts = out
    return texts


def compression(tok: SelfTokenizer, texts: list[str]) -> dict:
    chars = sum(len(t) for t in texts)
    toks = sum(len(tok.encode(t)) for t in texts)
    return {"chars": chars, "tokens": toks, "chars_per_token": round(chars / max(1, toks), 3)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="data/supermodel")
    ap.add_argument("--vocab", type=int, default=4096)
    ap.add_argument("--limit-chars", type=int, default=0)
    ap.add_argument("--bulk", default="", help="额外正文语料 passages.jsonl（scripts/build_bulk_corpus.py 产出）")
    ap.add_argument("--out", default="")
    ap.add_argument("--quiet-merges", action="store_true")
    a = ap.parse_args()

    store = ROOT / a.store
    texts = load_texts(store, a.limit_chars, (ROOT / a.bulk) if a.bulk else None)
    if not texts:
        print("[bpe] 语料为空", file=sys.stderr)
        return 2

    old = SelfTokenizer.from_file(store / "tokenizer.json")
    base = compression(old, texts)

    tok = SelfTokenizer()
    t0 = time.time()
    tok.train(texts, vocab_size=a.vocab, min_pair_count=2, verbose=not a.quiet_merges)
    dt = time.time() - t0
    new = compression(tok, texts)

    print(json.dumps({
        "corpus_texts": len(texts),
        "old_vocab": old.vocab_size, "old": base,
        "new_vocab": tok.vocab_size, "new": new,
        "gain_x": round(base["chars_per_token"] / max(1e-9, new["chars_per_token"]), 3),
        "seconds": round(dt, 1),
    }, ensure_ascii=False, indent=2))

    if a.out:
        out = ROOT / a.out
        out.parent.mkdir(parents=True, exist_ok=True)
        tok.save(out)
        (out.with_suffix(".stats.json")).write_text(json.dumps({
            "vocab": tok.vocab_size, "merges": len(tok.merges),
            "chars_per_token": new["chars_per_token"], "train_seconds": round(dt, 1),
            "corpus_texts": len(texts),
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[bpe] 已保存 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())