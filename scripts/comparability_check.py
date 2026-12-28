# -*- coding: utf-8 -*-
"""T314 学术实验可比性审查：比对两份实验结果文件的口径字段。

用法:
  python scripts/comparability_check.py <结果A.json> <结果B.json>

结果文件必须包含字段: seed, n, vocab, steps, metric_name, metric_value, n_runs
缺失任一字段或取值不一致 => 退出码 1（判不可比）。
"""
import json
import sys
from pathlib import Path

REQUIRED = ["seed", "n", "vocab", "steps", "metric_name", "metric_value", "n_runs"]
# 数值型字段：不一致判不可比
NUMERIC = ["seed", "n", "vocab", "steps", "n_runs"]
# 字符型字段：不一致判不可比
TEXT = ["metric_name"]


def load(path):
    p = Path(path)
    if not p.exists():
        print(f"[不可比] 文件不存在: {p}")
        sys.exit(2)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        print(f"[不可比] JSON 解析失败 {p}: {e}")
        sys.exit(2)
    missing = [k for k in REQUIRED if k not in data]
    if missing:
        print(f"[不可比] {p} 缺字段: {missing}")
        sys.exit(1)
    return data


def compare(a_path, b_path):
    a, b = load(a_path), load(b_path)
    problems = []
    for k in NUMERIC:
        if a[k] != b[k]:
            problems.append(f"{k}: {a[k]} != {b[k]}")
    for k in TEXT:
        if a[k] != b[k]:
            problems.append(f"{k}: {a[k]!r} != {b[k]!r}")
    verdict = "可比" if not problems else "不可比"
    report = {
        "verdict": verdict,
        "a": str(a_path),
        "b": str(b_path),
        "problems": problems,
        "metric_a": a["metric_value"],
        "metric_b": b["metric_value"],
    }
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if verdict == "可比" else 1


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(2)
    sys.exit(compare(sys.argv[1], sys.argv[2]))
