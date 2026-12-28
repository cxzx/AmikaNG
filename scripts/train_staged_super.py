"""两阶段训练（先正文预训练，再对话微调）对照实验：验证"先预训练再微调"在本机是否更划算。

方法来源：
- 《从零开始写大模型》：预训练 → 微调是标准流程，语料规模与词表/参数要匹配；
- 《多模态大模型：从理论到实践》第 4 章：预训练任务设计决定了模型学到什么（这里用"正文续写"当预训练任务）。

**不使用任何书中代码**：本脚本只是把仓库既有的 `train_from_config` 按两个阶段调用两次，
分词器、参数量、评测集全部沿用现役（词表 860、1,161,792 参数、160 条冻结评测），
唯一变量是训练流程，因此结果可以直接与现役基线 10/160 比。

流程：
1. 复制现役权重/分词器/对话语料到新目录（不动现役）；
2. 阶段一：在项目正文（data/corpus_bulk/passages.jsonl，前半句→后半句续写对）上继续预训练；
3. 阶段二：去掉正文，只用对话 + 蒸馏语料做微调（同一分词器、同一模型）；
4. 打印两个阶段各自的验证损失与耗时，供 `eval_super.py` 跑冻结集。

用法：
    python scripts/train_staged_super.py --store data/stage_sft --steps-pt 400 --steps-sft 400
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel import train as train_mod  # noqa: E402


def load_passage_pairs(path: Path, *, min_chars: int = 60, max_pairs: int = 0) -> list[tuple[str, str]]:
    """把正文段落切成"前半句 → 后半句"续写对（与 v2 实验同口径，便于对照）。"""
    pairs: list[tuple[str, str]] = []
    if not path.is_file():
        return pairs
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        text = str(row.get("text") or row.get("content") or row.get("abstract") or "").strip()
        if len(text) < min_chars:
            continue
        cut = len(text) // 2
        head, tail = text[:cut].strip(), text[cut:].strip()
        if len(head) >= 12 and len(tail) >= 12:
            pairs.append((head, tail))
    if max_pairs:
        pairs = pairs[:max_pairs]
    return pairs


def prepare_store(src: Path, dst: Path) -> dict:
    """把现役权重/分词器/对话语料复制到实验目录（现役目录只读，不覆盖）。"""
    dst.mkdir(parents=True, exist_ok=True)
    copied = {}
    for name in ("model.npz", "tokenizer_bpe8192.json", "conversations.jsonl", "meta.json"):
        s = src / name
        if not s.is_file():
            continue
        t = dst / name
        shutil.copy2(s, t)
        copied[name] = t.stat().st_size
    return copied


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src-store", default="data/supermodel")
    ap.add_argument("--store", default="data/stage_sft")
    ap.add_argument("--passages", default="data/corpus_bulk/passages.jsonl")
    ap.add_argument("--steps-pt", type=int, default=400)
    ap.add_argument("--steps-sft", type=int, default=400)
    ap.add_argument("--lr-pt", type=float, default=0.004)
    ap.add_argument("--lr-sft", type=float, default=0.004)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--max-passage-pairs", type=int, default=0)
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--out", default="eval/reports/staged_train.json")
    a = ap.parse_args()

    src = ROOT / a.src_store
    dst = ROOT / a.store
    copied = prepare_store(src, dst)
    print(f"[staged] 复制现役资产 {copied}", flush=True)

    pairs = load_passage_pairs(ROOT / a.passages, max_pairs=a.max_passage_pairs)
    print(f"[staged] 正文续写对 {len(pairs)} 条，来源 {a.passages}", flush=True)

    cfg = {"selfmodel": {"store_dir": str(dst), "train": {"distill": {"required": True}}}}
    # 结构必须与现役完全一致，否则会退回默认小结构（d_model 64 / 129,088 参数），
    # 那次跑出来的"预训练提升"就可能是结构变了而不是流程变了。这里直接读现役 config.json。
    root_cfg = ROOT / "config.json"
    if root_cfg.is_file():
        try:
            live = json.loads(root_cfg.read_text(encoding="utf-8")).get("selfmodel") or {}
            for key in ("model", "arch"):
                if key in live:
                    cfg["selfmodel"][key] = live[key]
            print(f"[staged] 沿用现役结构 {cfg['selfmodel'].get('model')}", flush=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[staged] 读 config.json 失败，按默认结构继续：{exc}", flush=True)

    t0 = time.time()
    print("[staged] === 阶段一：正文预训练 ===", flush=True)
    pt = train_mod.train_from_config(cfg, steps=a.steps_pt, lr=a.lr_pt, batch=a.batch,
                                    store_dir=str(dst), fresh=False, seed=a.seed,
                                    extra_pairs=pairs)
    pt_s = round(time.time() - t0, 1)

    t1 = time.time()
    print("[staged] === 阶段二：对话微调（不含正文） ===", flush=True)
    sft = train_mod.train_from_config(cfg, steps=a.steps_sft, lr=a.lr_sft, batch=a.batch,
                                     store_dir=str(dst), fresh=False, seed=a.seed + 1)
    sft_s = round(time.time() - t1, 1)

    report = {
        "store": str(dst),
        "passage_pairs": len(pairs),
        "stage1": {"steps": a.steps_pt, "lr": a.lr_pt, "seconds": pt_s,
                   "train_loss": pt.get("train_loss"), "val_loss": pt.get("val_loss"),
                   "params": pt.get("params"), "vocab": pt.get("vocab_size")},
        "stage2": {"steps": a.steps_sft, "lr": a.lr_sft, "seconds": sft_s,
                   "train_loss": sft.get("train_loss"), "val_loss": sft.get("val_loss"),
                   "params": sft.get("params"), "vocab": sft.get("vocab_size")},
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[staged] 报告 {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())