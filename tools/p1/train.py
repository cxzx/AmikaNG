# -*- coding: utf-8 -*-
"""P1 训练器（预算约束版）：AdamW + warmup/cosine + 梯度累积 + fp16(仅CUDA) + 检查点断点续训 + 评测门。

用法（Kaggle/Colab/竞价实例均可）：
  python train.py --corpus corpus.jsonl --steps 20000 --batch 8 --accum 8 \
      --ckpt-dir ckpt --eval-gate eval_gate.jsonl [--resume ckpt/last.pt]
语料 jsonl 每行 {"prompt":..., "response":...}；tokenizer 缺失时自动训 BPE(32k) 存 ckpt 目录。
评测门：val loss + 固定 gate 集 loss；gate 不回退才保存 best.pt（防回退门禁）。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import random
from pathlib import Path

import torch
from torch.utils.data import Dataset, DataLoader

from model import P1Model, DEFAULT_CONFIG


class PairDS(Dataset):
    def __init__(self, rows, tok, max_seq):
        self.items = []
        for r in rows:
            ids = tok.encode(r["prompt"] + "\n" + r["response"]).ids[:max_seq - 1]
            ids = [tok.token_to_id("<s>")] + ids + [tok.token_to_id("</s>")]
            if len(ids) >= 4:
                self.items.append(ids)

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        return self.items[i]


def collate(batch, pad_id):
    n = max(len(x) for x in batch)
    ids = torch.full((len(batch), n), pad_id, dtype=torch.long)
    for i, x in enumerate(batch):
        ids[i, :len(x)] = torch.tensor(x, dtype=torch.long)
    return ids


def load_rows(p):
    return [json.loads(l) for l in Path(p).read_text(encoding="utf-8").splitlines() if l.strip()]


def get_tok(path, corpus_rows, vocab):
    try:
        from tokenizers import Tokenizer, models, trainers, pre_tokenizers, decoders
    except ImportError as e:
        raise RuntimeError(
            "tokenizers 训练 API 缺失（1.0 已移除 trainers）：pip install 'tokenizers>=0.19,<1.0'") from e
    if path and Path(path).is_file():
        return Tokenizer.from_file(path)
    tok = Tokenizer(models.BPE(unk_token="<unk>"))
    tok.pre_tokenizer = pre_tokenizers.ByteLevel(add_prefix_space=False)
    tok.decoders = decoders.ByteLevel()
    trainer = trainers.BpeTrainer(vocab_size=vocab, min_frequency=2,
                                  special_tokens=["<s>", "</s>", "<pad>", "<unk>"])
    tok.train_from_iterator((r["prompt"] + "\n" + r["response"] for r in corpus_rows), trainer)
    return tok


def lr_at(step, warmup, total, base):
    if step < warmup:
        return base * (step + 1) / warmup
    p = (step - warmup) / max(1, total - warmup)
    return base * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1.0, p))))


@torch.no_grad()
def eval_loss(model, dl, device, limit=64):
    model.eval()
    tot, n = 0.0, 0
    for i, ids in enumerate(dl):
        if i >= limit:
            break
        ids = ids.to(device)
        _, loss = model(ids, ids)
        tot += float(loss) * ids.size(0)
        n += ids.size(0)
    model.train()
    return tot / max(1, n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True)
    ap.add_argument("--val", default=None)
    ap.add_argument("--tokenizer", default=None)
    ap.add_argument("--config", default=None)
    ap.add_argument("--steps", type=int, default=20000)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--accum", type=int, default=8)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--warmup", type=int, default=200)
    ap.add_argument("--ckpt-dir", default="ckpt")
    ap.add_argument("--resume", default=None)
    ap.add_argument("--eval-gate", default=None)
    ap.add_argument("--save-every", type=int, default=500)
    ap.add_argument("--device", default="auto")
    a = ap.parse_args()

    torch.manual_seed(42)
    random.seed(42)
    device = a.device if a.device != "auto" else ("cuda" if torch.cuda.is_available() else "cpu")
    ck = Path(a.ckpt_dir)
    ck.mkdir(parents=True, exist_ok=True)
    rows = load_rows(a.corpus)
    val_rows = load_rows(a.val) if a.val else rows[: max(8, len(rows) // 10)]
    cfg = dict(DEFAULT_CONFIG)
    if a.config:
        cfg.update(json.loads(Path(a.config).read_text(encoding="utf-8")))
    tok = get_tok(a.tokenizer, rows, cfg["vocab"])
    tok_path = ck / "tokenizer.json"
    if not (a.tokenizer and Path(a.tokenizer).is_file()):
        tok.save(str(tok_path))
    pad = tok.token_to_id("<pad>")
    ds = PairDS(rows, tok, cfg["max_seq"])
    dl = DataLoader(ds, batch_size=a.batch, shuffle=True, collate_fn=lambda b: collate(b, pad),
                    drop_last=True)
    vds = PairDS(val_rows, tok, cfg["max_seq"])
    vdl = DataLoader(vds, batch_size=a.batch, shuffle=False, collate_fn=lambda b: collate(b, pad))
    gdl = None
    if a.eval_gate and Path(a.eval_gate).is_file():
        gds = PairDS(load_rows(a.eval_gate), tok, cfg["max_seq"])
        gdl = DataLoader(gds, batch_size=a.batch, shuffle=False, collate_fn=lambda b: collate(b, pad))

    model = P1Model(cfg).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, betas=(0.9, 0.95), weight_decay=0.1)
    scaler = torch.amp.GradScaler("cuda", enabled=(device == "cuda"))
    start = 0
    best_gate = float("inf")
    if a.resume and Path(a.resume).is_file():
        st = torch.load(a.resume, map_location=device)
        model.load_state_dict(st["model"])
        opt.load_state_dict(st["opt"])
        if st.get("scaler"):
            scaler.load_state_dict(st["scaler"])
        start = st["step"]
        best_gate = st.get("best_gate", float("inf"))
        print(f"[resume] step={start} best_gate={best_gate:.4f}")
        # 续训起点即当前 best 时，若新目录还没有 best.pt，先落一份基线，保证导出链路可用。
        if not (ck / "best.pt").is_file():
            torch.save({"model": model.state_dict(), "opt": opt.state_dict(),
                        "scaler": scaler.state_dict(), "step": start, "config": cfg,
                        "val_loss": st.get("val_loss"), "gate_loss": st.get("gate_loss"),
                        "best_gate": best_gate}, ck / "best.pt")

    model.train()
    it = iter(dl)
    for step in range(start, a.steps):
        for g in opt.param_groups:
            g["lr"] = lr_at(step, a.warmup, a.steps, a.lr)
        opt.zero_grad(set_to_none=True)
        for _ in range(a.accum):
            try:
                ids = next(it)
            except StopIteration:
                it = iter(dl)
                ids = next(it)
            ids = ids.to(device)
            with torch.amp.autocast(device_type=device, enabled=(device == "cuda")):
                _, loss = model(ids, ids)
                loss = loss / a.accum
            scaler.scale(loss).backward()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        scaler.step(opt)
        scaler.update()
        if (step + 1) % 50 == 0:
            print(f"[step {step+1}] loss={float(loss)*a.accum:.4f} lr={opt.param_groups[0]['lr']:.2e}")
        if (step + 1) % a.save_every == 0 or step + 1 == a.steps:
            vl = eval_loss(model, vdl, device)
            gl = eval_loss(model, gdl, device) if gdl is not None else vl
            state = {"model": model.state_dict(), "opt": opt.state_dict(),
                     "scaler": scaler.state_dict(), "step": step + 1,
                     "config": cfg, "val_loss": vl, "gate_loss": gl, "best_gate": best_gate}
            torch.save(state, ck / "last.pt")
            if gl <= best_gate:
                best_gate = gl
                state["best_gate"] = best_gate
                torch.save(state, ck / "best.pt")
                print(f"[save best] step={step+1} val={vl:.4f} gate={gl:.4f}")
            else:
                print(f"[gate] step={step+1} gate={gl:.4f} > best={best_gate:.4f}（不回退保存 best）")
    print(json.dumps({"done": True, "steps": a.steps, "best_gate": best_gate,
                      "device": device}, ensure_ascii=False))


if __name__ == "__main__":
    main()