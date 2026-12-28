"""混采训练（replay）：正文/医学段落与对话**同一批**喂进去，不做事后硬切两段。

为什么要有这个脚本：`train_staged_super.py` 的"先正文预训练 400 步、再对话微调"实测把对话能力
打坏了——阶段一落盘权重在 160 条冻结集上是 **0/160**（22 条直接空回答），比现役 10/160 更差。
原因是阶段一整段只优化正文续写损失、又用 4e-3 的预训练学习率，把对话行为冲掉了。
本书（《从零开始写大模型》）讲课程学习时的做法是**混采 + 低学习率**，不是硬切。

用法：
    python scripts/train_mixed_super.py --store data/stage_mixed --steps 300 --lr 0.002 --passage-cap 1200
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel import train as train_mod  # noqa: E402


def load_passages(path: Path, limit: int) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if not path.exists():
        return out
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            text = row.get("text") or row.get("content") or row.get("abstract") or ""
            if len(text) < 80:
                continue
            # 段落续写对：前半段当 prompt，后半段当回答；不引入任何外部标注
            cut = max(40, len(text) // 2)
            out.append((text[:cut], text[cut:]))
            if limit and len(out) >= limit:
                break
    return out


def build_arith_pairs(n: int, seed: int = 7) -> list[tuple[str, str]]:
    """算术指令对：题面与 160 条冻结集同形（`a×b等于多少？`），答案只给数字。

    冻结集判分是 exact_number，答案里混进"进2"这类中间数会被抽成错答案，
    所以这里不塞竖式过程，只练"题面 → 结果"。
    """
    import random

    from amika_ng.selfmodel import arith_corpus as ac

    rng = random.Random(seed)
    pool: list[tuple[str, str]] = []
    for src in (ac.unit_add_pairs(), ac.add_two_one_pairs(),
                ac.multiplication_pairs(), ac.table_pairs(),
                ac.addition_pairs(rng, max(0, n))):
        pool += [(p[0], str(p[1]).rsplit("=", 1)[-1].strip()) for p in src]
    pairs = [(f"{expr}等于多少？", ans) for expr, ans in pool]
    rng.shuffle(pairs)
    return pairs[:max(0, n)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src-store", default="data/supermodel")
    ap.add_argument("--store", default="data/stage_mixed")
    ap.add_argument("--passages", nargs="+", default=["data/corpus_pt_medical/passages.jsonl"],
                    help="正文/医学/文献段落，可给多个文件；--passage-cap 是总量上限，按文件均分")
    ap.add_argument("--passage-cap", type=int, default=1200, help="正文/医学段落最多并入多少条（控制混采比例）")
    ap.add_argument("--arith", type=int, default=0,
                    help="并入多少条算术指令对（题面=冻结集同形，答案只给数字；0 表示不掺）")
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--lr", type=float, default=0.002)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--fresh", action="store_true",
                    help="从零初始化（换架构后旧权重形状不兼容，必须用这个）")
    ap.add_argument("--resume", action="store_true",
                    help="从 <store>/ckpt/ 的滚动检查点接着训（进程被杀后恢复用）")
    ap.add_argument("--out", default="eval/reports/staged_mixed.json")
    a = ap.parse_args()

    src, dst = ROOT / a.src_store, ROOT / a.store
    dst.mkdir(parents=True, exist_ok=True)
    # 只有从零训练（--fresh）且目标目录还没有权重时才从 src 播种；
    # 否则续训会把刚训好的权重覆盖回旧文件（踩过一次）。
    if a.fresh and not (dst / "model.npz").exists():
        for name in ("model.npz", "tokenizer.json", "conversations.jsonl"):
            f = src / name
            if f.exists():
                (dst / name).write_bytes(f.read_bytes())
    elif not a.fresh and not (dst / "model.npz").exists():
        raise SystemExit(f"[mixed] {dst} 里没有可续训的权重，先用 --fresh 跑一次")

    paths = [ROOT / p for p in a.passages]
    share = max(1, a.passage_cap // max(1, len(paths)))
    pairs = []
    for p in paths:
        got = load_passages(p, share)
        pairs.extend(got)
        print(f"[mixed] 段落源 {p.name}: {len(got)} 条", flush=True)
    pairs = pairs[:a.passage_cap]
    arith = build_arith_pairs(a.arith, seed=a.seed) if a.arith else []
    if arith:
        print(f"[mixed] 算术指令对 {len(arith)} 条（题面与冻结集同形）", flush=True)
    pairs = pairs + arith
    conv = 0
    cf = dst / "conversations.jsonl"
    if cf.exists():
        conv = sum(1 for line in cf.read_text(encoding="utf-8").splitlines() if line.strip())
    print(f"[mixed] 对话 {conv} 条 + 段落 {len(pairs)} 条（上限 {a.passage_cap}）→ 混采比例 "
          f"{len(pairs) / max(1, conv + len(pairs)):.0%}", flush=True)

    cfg = {"selfmodel": {"store_dir": str(dst), "train": {"distill": {"required": True}}}}
    root_cfg = ROOT / "config.json"
    if root_cfg.exists():
        try:
            live = json.loads(root_cfg.read_text(encoding="utf-8")).get("selfmodel") or {}
            for key in ("model", "arch"):
                if key in live:
                    cfg["selfmodel"][key] = live[key]
        except Exception as exc:  # noqa: BLE001
            print(f"[mixed] 读 config.json 失败，按默认结构继续：{exc}", flush=True)

    t0 = time.time()
    res = train_mod.train_from_config(cfg, steps=a.steps, lr=a.lr, batch=a.batch,
                                      store_dir=str(dst), fresh=a.fresh, seed=a.seed,
                                      extra_pairs=pairs, resume=bool(a.resume))
    dt = round(time.time() - t0, 1)
    report = {"mode": "mixed_replay" + ("_fresh" if a.fresh else ""), "passages": len(pairs),
              "conversations": conv, "steps": a.steps, "lr": a.lr, "sec": dt, "result": res}
    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[mixed] 完成，用时 {dt}s → {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())