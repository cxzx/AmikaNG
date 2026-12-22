"""把多模态对齐评测（mm_alignment 红线）合并进已有 eval_harness_results.json 并重算准出。

用于 --growth 实跑进程启动早于对齐红线代码加入的情况：不重训主核，
仅补跑轻量对齐器评测（各种子），再调用 harness.finalize 重写报告。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

import eval_harness as H  # noqa: E402


def main() -> None:
    p = ROOT / "experiments" / "eval_harness_results.json"
    results = json.loads(p.read_text(encoding="utf-8"))
    per_seed = {str(sd): H.alignment_eval(sd) for sd in results["seeds"]}
    results["mm_alignment"] = per_seed
    ok = all(v[m]["delta"] > 0 for v in per_seed.values() for m in ("image", "audio"))
    results["gates"]["mm_alignment"] = {
        "executed": True, "passed": bool(ok),
        "basis": "自研双塔 InfoNCE 对齐器：配对检索 hit@1 训练后必须高于训练前（图像+音频，各种子）",
        "per_seed": per_seed}
    H.finalize(results)
    print(json.dumps(per_seed, ensure_ascii=False, indent=1))
    print("mm_alignment passed:", ok)


if __name__ == "__main__":
    main()