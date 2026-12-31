# -*- coding: utf-8 -*-
"""训练/推理显存台账（DUTY-20270101-changeng-r2 最小改进）。

用法：
    记账：python experiments/vram_ledger.py add --run qinglong-sft-01 --params_b 7 \\
            --peak_gib 61.3 --note "bs=8 seq=2048 ckpt=on"
    查看：python experiments/vram_ledger.py list
    验算：python experiments/vram_ledger.py est --params_b 7

峰值取 torch.cuda.max_memory_allocated()/2**30，训练脚本里加一行：
    print(f"PEAK_GIB={torch.cuda.max_memory_allocated()/2**30:.1f}")
再把输出贴进 add。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

LEDGER = Path(__file__).resolve().parent.parent / "team" / "vram_ledger.csv"
FIELDS = ["ts", "run", "params_b", "peak_gib", "est_gib", "ratio", "note"]

# 全参微调混合精度估算：约 16 * P(十亿) GiB + 激活（未计激活，注明为下限）。
# 出处：方法论文档 S07/S08 通识口径，推断值，实测以 peak_gib 为准。
def est_full_ft_gib(params_b: float) -> float:
    return round(16.0 * params_b, 1)


def load_rows():
    if not LEDGER.exists():
        return []
    with LEDGER.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main(argv=None):
    ap = argparse.ArgumentParser(description="vram ledger")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add")
    p_add.add_argument("--run", required=True)
    p_add.add_argument("--params_b", type=float, required=True)
    p_add.add_argument("--peak_gib", type=float, required=True)
    p_add.add_argument("--note", default="")

    p_list = sub.add_parser("list")

    p_est = sub.add_parser("est")
    p_est.add_argument("--params_b", type=float, required=True)

    args = ap.parse_args(argv)

    if args.cmd == "est":
        est = est_full_ft_gib(args.params_b)
        print(json.dumps({
            "params_b": args.params_b,
            "est_full_ft_gib_lower_bound": est,
            "caveat": "不含激活项，为下限；推断口径，峰值以实测 peak_gib 为准",
        }, ensure_ascii=False))
        return 0

    if args.cmd == "add":
        est = est_full_ft_gib(args.params_b)
        ratio = round(args.peak_gib / est, 3) if est else ""
        rows = load_rows()
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        new_file = not LEDGER.exists()
        with LEDGER.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if new_file:
                w.writeheader()
            w.writerow({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "run": args.run,
                "params_b": args.params_b,
                "peak_gib": args.peak_gib,
                "est_gib": est,
                "ratio": ratio,
                "note": args.note,
            })
        print(f"ok: appended to {LEDGER} (ratio peak/est={ratio})")
        return 0

    if args.cmd == "list":
        rows = load_rows()
        if not rows:
            print("(empty ledger)")
        for r in rows:
            print(" | ".join(f"{k}={r[k]}" for k in FIELDS if r.get(k)))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
