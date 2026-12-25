#!/usr/bin/env python3
"""任务: judge_eval 自检脚本（纯标准库）。

构造 3 条示例 trace：
  1. 答案 "42"，合法高分；
  2. 答案 "42"，合法低分（同一答案不同分，验证分组均分/排名）；
  3. 答案 "hello"，缺 scores（应计入 unjudged，不影响退出码）。

行为：
- 打印 aggregate_traces 的 JSON 结果与 unjudged 计数；
- 若出现「scores 存在但非法」（parse_judge_scores 抛 ValueError）→ 退出码 1；
- 若 unjudged 与「缺 scores 的 trace 数」不符 → 退出码 2（自检失败）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from amika_ng.selfmodel.judge_eval import aggregate_traces, parse_judge_scores  # noqa: E402


def main() -> int:
    traces = [
        {"answer": "42", "scores": {"relevance": 8, "logic": 9, "coherence": 7}},
        {"answer": "42", "scores": {"relevance": 5, "logic": 6, "coherence": 5}},
        {"answer": "hello"},
    ]

    # 先逐条校验：非法分数 → 非零退出。
    for idx, trace in enumerate(traces):
        raw = trace.get("scores")
        if raw is None:
            continue
        try:
            parse_judge_scores(raw)
        except ValueError as exc:
            print(f"[illegal] trace#{idx} scores 非法: {exc}", file=sys.stderr)
            return 1

    result = aggregate_traces(traces)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print(f"unjudged={result['unjudged_traces']}")

    # 自检：缺 scores 的 trace 必须全部计入 unjudged。
    missing = sum(1 for t in traces if t.get("scores") is None)
    if result["unjudged_traces"] != missing:
        print(
            f"[fail] unjudged_traces={result['unjudged_traces']} != 缺 scores 的 trace 数 {missing}",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
