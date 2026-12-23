# -*- coding: utf-8 -*-
"""构建能力感知分词器：把 165 个能力名与 25 个分类名各注册成 1 个 token。

动机：能力名带点号（如 ``persona.switch``），BPE 在小词表下会切成多个子词，
自回归解码时容易发生前缀截断（``persona.swit``）或跨名串写。把能力名注册为
独立 token 后，模型只需选择 1 个 token，拼写漂移从结构上被消除。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_tokenizer(corpus_paths, out_path: Path, base_vocab: int = 4096,
                    tokens: list[str] | None = None) -> dict:
    from tokenizers import Tokenizer, decoders, models, pre_tokenizers, trainers

    rows: list[str] = []
    for p in corpus_paths:
        p = Path(p)
        if not p.is_file():
            continue
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r.get("prompt"), str) and isinstance(r.get("response"), str):
                rows.append(r["prompt"] + "\n" + r["response"])
    if not rows:
        raise ValueError("语料为空，无法训练分词器")

    extra = [t for t in (tokens or []) if t and len(t) > 1]
    tok = Tokenizer(models.BPE(unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoder = decoders.ByteLevel()
    trainer = trainers.BpeTrainer(
        vocab_size=max(256, int(base_vocab)),
        min_frequency=1,
        special_tokens=["<s>", "</s>", "<pad>", "<unk>"],
        initial_alphabet=pre_tokenizers.ByteLevel.alphabet(),
    )
    tok.train_from_iterator(iter(rows), trainer)
    base_size = tok.get_vocab_size()
    # 非 special 的 added token：保证 1 token 输出，且 decode 时不会被跳过。
    added = tok.add_tokens(extra)
    tok_path = Path(out_path)
    tok_path.parent.mkdir(parents=True, exist_ok=True)
    tok.save(str(tok_path))

    # 检验：每个能力名必须恰好 1 个 token，且能无损解码。
    bad = []
    for t in extra:
        ids = tok.encode(t).ids
        text = tok.decode(ids, skip_special_tokens=True)
        if len(ids) != 1 or text != t:
            bad.append({"token": t, "ids": len(ids), "decoded": text})
    return {
        "ok": not bad,
        "tokenizer": str(tok_path),
        "base_vocab": base_size,
        "vocab_size": tok.get_vocab_size(),
        "added": added,
        "requested": len(extra),
        "single_token_ok": len(extra) - len(bad),
        "bad": bad[:10],
        "corpus_docs": len(rows),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="构建能力感知 BPE 分词器")
    ap.add_argument("--corpus", action="append", required=True, help="训练语料 jsonl，可重复")
    ap.add_argument("--tokens", default="", help="能力名/分类名列表 json")
    ap.add_argument("--out", required=True, help="输出 tokenizer.json")
    ap.add_argument("--base-vocab", type=int, default=4096)
    a = ap.parse_args()
    tokens = []
    if a.tokens and Path(a.tokens).is_file():
        tokens = json.loads(Path(a.tokens).read_text(encoding="utf-8"))
    res = build_tokenizer([Path(p) for p in a.corpus], Path(a.out),
                          base_vocab=a.base_vocab, tokens=tokens)
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 6


if __name__ == "__main__":
    raise SystemExit(main())