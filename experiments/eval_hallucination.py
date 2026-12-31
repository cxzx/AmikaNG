# -*- coding: utf-8 -*-
"""青龙幻觉门禁 CLI：读取带证据的 JSONL，输出样本级/claim 级幻觉率与通过结论。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from amika_ng.model_governance.hallucination_gate import (  # noqa: E402
    MAX_HALLUCINATION_RATE, evaluate_hallucination,
)


def load_jsonl(path: str | Path) -> list[dict]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rows.append(json.loads(line))
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="JSONL 路径")
    ap.add_argument("--json-out", default="")
    ap.add_argument("--max-rate", type=float, default=MAX_HALLUCINATION_RATE)
    ap.add_argument("--min-samples", type=int, default=20)
    ap.add_argument("--require-upper95", action="store_true")
    args = ap.parse_args(argv)
    rows = load_jsonl(args.input)
    rep = evaluate_hallucination(rows, max_rate=args.max_rate,
                                 min_samples=args.min_samples,
                                 require_upper95=args.require_upper95)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(json.dumps(rep, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    brief = {k: v for k, v in rep.items() if k != "details"}
    print("HALLUCINATION_GATE", json.dumps(brief, ensure_ascii=False))
    return 0 if rep["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
