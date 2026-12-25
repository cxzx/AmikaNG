"""
moe_batch1_profile.py — batch1 profiling 脚手架（重建版）

状态：SKELETON / 待核实
- 原 T260-T262 产物疑似丢失（只读快照中本文件为空文件）。
- 论文《With Secret Steps, Thou Walkest》(arXiv 2612.39364) 可达性未核实，
  复现目标数值均标 TODO(待核实)，禁止据此下结论。

用法：
    python experiments/moe_batch1_profile.py --data <path> --out <report.json>
"""

import argparse
import json
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable


@dataclass
class ProfileResult:
    name: str
    elapsed_sec: float = 0.0
    peak_mem_mb: float = 0.0
    metrics: dict = field(default_factory=dict)


def profile_step(name: str, fn: Callable[[], dict]) -> ProfileResult:
    """运行单个 batch 步骤并计时。fn 返回指标 dict。"""
    t0 = time.perf_counter()
    try:
        metrics = fn()
        err = None
    except Exception as e:  # 失败不掩盖，如实记录
        metrics, err = {}, repr(e)
    return ProfileResult(
        name=name,
        elapsed_sec=round(time.perf_counter() - t0, 4),
        metrics=metrics | ({"error": err} if err else {}),
    )


def get_peak_mem_mb() -> float:
    # TODO(待核实): 原版可能用 torch.cuda.max_memory_allocated / psutil，待恢复
    try:
        import psutil  # type: ignore
        return psutil.Process().memory_info().rss / 1024 / 1024
    except Exception:
        return 0.0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", required=False, help="batch1 数据路径 TODO(待核实)")
    p.add_argument("--out", default="experiments/batch1_profile.json")
    args = p.parse_args()

    results: list[ProfileResult] = [
        profile_step("load_batch", lambda: (_ for _ in ()).throw(NotImplementedError("TODO(待核实): 装载逻辑丢失"))),
        profile_step("forward_pass", lambda: (_ for _ in ()).throw(NotImplementedError("TODO(待核实): MoE 前向"))),
    ]

    report = {
        "results": [asdict(r) for r in results],
        "peak_mem_mb": round(get_peak_mem_mb(), 2),
        "provenance": {
            "rebuild_reason": "原文件在只读快照中为空，产物疑似丢失",
            "paper_verified": False,
            "todo": "从 T260-T262 记忆/产物恢复真实逻辑后替换 NotImplementedError",
        },
    }
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[written] {args.out}")
    return 0 if all(r.metrics.get("error") is not None or r.metrics for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
