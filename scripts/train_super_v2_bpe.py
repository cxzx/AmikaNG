"""按《从零开始写大模型》第 7 章（词表粒度）与第 11 章（超参数）做一次受控重训。

对照关系（只改两处，其他全部与现役 amika-super-1 相同）：
  1. 词表：字符级 860 → 子词级约 2.4k（语料能支撑的上限，见 §13）
  2. 语料：对话 3,477 条 + 项目中文正文（data/corpus_bulk/passages.jsonl）续写对

现役权重不动：新权重写到 data/supermodel_v2。

用法：
  python scripts/train_super_v2_bpe.py --steps 600 --merges 2200
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.train import train_from_config  # noqa: E402

SENT_END = "。！？!?\n"


def passages_to_pairs(path: Path, max_pairs: int) -> list[tuple[str, str]]:
    """把正文段落切成（前半句，后半句）的续写对：这就是最朴素的下一段预测任务。"""
    pairs: list[tuple[str, str]] = []
    if not path.is_file():
        return pairs
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        text = str(json.loads(line).get("text") or "").strip()
        if len(text) < 60:
            continue
        cut = text.rfind(SENT_END[0], 0, int(len(text) * 0.5))
        if cut < 20:
            cut = len(text) // 2
        q, a = text[: cut + 1].strip(), text[cut + 1:].strip()
        if len(q) < 10 or len(a) < 10:
            continue
        pairs.append((q, a))
        if len(pairs) >= max_pairs:
            break
    return pairs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--merges", type=int, default=2200)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--lr", type=float, default=0.004)
    ap.add_argument("--max-pairs", type=int, default=3000)
    ap.add_argument("--store", default="data/supermodel_v2")
    ap.add_argument("--bulk", default="data/corpus_bulk/passages.jsonl")
    ap.add_argument("--config", default="config.json")
    a = ap.parse_args()

    cfg_path = ROOT / a.config
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    sc = cfg.setdefault("selfmodel", {})
    sc["store_dir"] = a.store
    tr = sc.setdefault("train", {})
    tr["merges"] = a.merges
    tr["steps"] = a.steps
    tr["batch"] = a.batch
    tr["lr"] = a.lr
    if sc.get("supermode"):
        sc["supermode"] = {k: v for k, v in sc["supermode"].items() if k != "fallback_chain"}

    extra = passages_to_pairs(ROOT / a.bulk, a.max_pairs)
    print(f"[v2] 正文续写对 {len(extra)} 条；目标词表 {260 + a.merges}；步数 {a.steps}；写入 {a.store}", flush=True)

    t0 = time.time()
    meta = train_from_config(cfg, steps=a.steps, lr=a.lr, batch=a.batch,
                             store_dir=ROOT / a.store, fresh=True, extra_pairs=extra, verbose=True)
    dt = time.time() - t0
    keep = {k: meta.get(k) for k in ("params", "vocab_size", "steps", "train_loss", "val_loss",
                                     "pairs", "train_pairs", "val_pairs", "model_path")}
    print(json.dumps({"elapsed_s": round(dt, 1), **keep}, ensure_ascii=False, indent=2), flush=True)
    (ROOT / a.store / "train_v2_summary.json").write_text(
        json.dumps({"elapsed_s": round(dt, 1), "extra_pairs": len(extra), **keep}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())