"""Agent 轨迹评测（clean-room 自研，纯标准库，无第三方 ML 依赖）。

只登记公开思想与来源链接，不复制第三方源码、数据或权重：

- Kaggle 5 Days of AI · Day 4b - Agent Evaluation
  https://www.kaggle.com/code/kaggle5daysofai/day-4b-agent-evaluation
  可复用思想：
  1. 可观测性（observability）是事后救火，评测（evaluation）是事前拦截；智能体是非确定性的，
     同一句话可能走不同工具路径，所以只比最终文本不够，必须评「工具轨迹」。
  2. 指标分两类：tool trajectory（调了哪些工具、参数对不对、顺序对不对）与 response（最终回复是否满足要求）。
  3. 评测集（evalset）与通过阈值（config）分离保存，每次改动重跑同一套 case 做回归检测，看分数有没有掉。
  4. 传统做法靠固定测试用例，真实对话是动态的，长期要引入用户模拟（本模块不涉及，登记为路线项）。

- Kaggle 5 Days of AI · Day 1 - Evaluation and structured output
  https://www.kaggle.com/code/markishere/day-1-evaluation-and-structured-output
  可复用思想：评估结果必须是结构化、可解析的（schema 约束），解析失败不能被默认分掩盖；
  要能在小测试集上快速迭代，并比较不同模型的价格/性能权衡（pointwise 评估 + 多次聚合）。

- Kaggle Infer 34B with vLLM
  https://www.kaggle.com/code/cdeotte/infer-34b-with-vllm
  可复用思想：延迟与显存的主导项是「输入长度 + 输出 token 数」，限长比换模型更立竿见影；
  4bit 量化用来避免显存 OOM。仅登记为路线项，本模块不涉及推理实现。

本模块不做模型调用、不编造分数：只对「已经跑出来的轨迹」做确定性比对、聚合与回归判定，
输入缺失时明确返回 insufficient，不允许拿「没有用例」冒充「全部通过」。
产品实体仅东方青龙（龙女）。
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from typing import Any, Iterable, Mapping, Optional, Sequence

TRAJECTORY_MODES: tuple[str, ...] = ("exact", "in_order", "any_order")
DEFAULT_MODE = "in_order"
DEFAULT_TRAJECTORY_WEIGHT = 0.6
DEFAULT_PASS_THRESHOLD = 0.8
DEFAULT_TOLERANCE = 0.02


def _canon_args(value: Any) -> str:
  """把工具参数规范化成可比较的字符串（键序无关）。"""
  try:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
  except TypeError:
    return json.dumps(str(value), ensure_ascii=False)


def normalize_call(call: Any) -> tuple[str, str]:
  """把一次工具调用压成 (工具名, 规范化参数)。支持 dict 与 [name, args] 两种写法。"""
  if isinstance(call, Mapping):
    name = call.get("name") or call.get("tool") or call.get("function") or ""
    args = call.get("args", call.get("arguments", {}))
    return str(name).strip(), _canon_args(args)
  if isinstance(call, (list, tuple)) and call:
    name = str(call[0]).strip()
    args = call[1] if len(call) > 1 else {}
    return name, _canon_args(args)
  return str(call).strip(), _canon_args({})


def compare_trajectory(
    expected: Sequence[Any],
    actual: Sequence[Any],
    mode: str = DEFAULT_MODE,
) -> dict:
  """比对期望工具序列与实际工具序列，返回 0..1 的确定性得分。"""
  if mode not in TRAJECTORY_MODES:
    raise ValueError(f"未知比对模式：{mode}，可选 {TRAJECTORY_MODES}")

  exp = [normalize_call(c) for c in expected]
  act = [normalize_call(c) for c in actual]

  if not exp:
    # 期望里没有工具调用：只有实际也没调工具才算过，不能因为「没写期望」自动给满分。
    ok = not act
    return {
        "mode": mode,
        "score": 1.0 if ok else 0.0,
        "expected_count": 0,
        "actual_count": len(act),
        "matched": 0,
        "missing": [],
        "extra": [f"{n}" for n, _ in act],
        "order_ok": ok,
        "note": "期望无工具调用" if ok else "期望无工具调用但实际调用了工具",
    }

  matched = 0
  order_ok = True
  matched_flags = [False] * len(exp)
  if mode == "any_order":
    pool = Counter(act)
    for i, call in enumerate(exp):
      if pool.get(call, 0) > 0:
        pool[call] -= 1
        matched_flags[i] = True
        matched += 1
    extra_calls = list(pool.elements())
  else:
    cursor = 0
    consumed = [False] * len(act)
    for i, call in enumerate(exp):
      hit = -1
      for idx in range(cursor, len(act)):
        if act[idx] == call:
          hit = idx
          break
      if hit >= 0:
        consumed[hit] = True
        matched_flags[i] = True
        matched += 1
        cursor = hit + 1
      else:
        order_ok = False
    extra_calls = [c for i, c in enumerate(act) if not consumed[i]]

  if mode == "exact":
    exact_ok = exp == act
    score = 1.0 if exact_ok else 0.0
    order_ok = exact_ok
  else:
    score = matched / len(exp)

  missing = [exp[i] for i, ok in enumerate(matched_flags) if not ok]
  return {
      "mode": mode,
      "score": round(max(0.0, min(1.0, score)), 6),
      "expected_count": len(exp),
      "actual_count": len(act),
      "matched": matched,
      "missing": [f"{n}({a})" for n, a in missing],
      "extra": [f"{n}({a})" for n, a in extra_calls],
      "order_ok": bool(order_ok) if mode != "exact" else (exp == act),
  }


def _squash(text: str) -> str:
  return " ".join(str(text).casefold().split())


def check_response(
    text: Optional[str],
    must_contain: Iterable[str] = (),
    must_not_contain: Iterable[str] = (),
    min_chars: int = 0,
    max_chars: Optional[int] = None,
) -> dict:
  """对最终回复做确定性检查：必含、禁含、长度。空回复一律不通过。"""
  reasons: list[str] = []
  body = "" if text is None else str(text)
  squashed = _squash(body)

  if not squashed:
    return {"ok": False, "score": 0.0, "reasons": ["回复为空"]}

  for token in must_contain:
    if _squash(token) not in squashed:
      reasons.append(f"缺少必须内容：{token}")
  for token in must_not_contain:
    if _squash(token) in squashed:
      reasons.append(f"出现禁止内容：{token}")
  if min_chars and len(body) < min_chars:
    reasons.append(f"长度不足：{len(body)} < {min_chars}")
  if max_chars is not None and len(body) > max_chars:
    reasons.append(f"长度超限：{len(body)} > {max_chars}")

  return {"ok": not reasons, "score": 1.0 if not reasons else 0.0, "reasons": reasons}


def score_case(
    case: Mapping[str, Any],
    trace: Mapping[str, Any],
    trajectory_weight: float = DEFAULT_TRAJECTORY_WEIGHT,
) -> dict:
  """给单条 case 打分。

  case 里既不写期望工具、也不写回复约束时返回 status=unspecified、score=None：
  这种情况不能当成通过，也不能瞎给分。
  """
  case_id = str(case.get("id", ""))
  expected_tools = case.get("expected_tools") or []
  has_reply_rules = any(
      case.get(key) for key in ("must_contain", "must_not_contain", "min_chars", "max_chars")
  )
  if not expected_tools and not has_reply_rules:
    return {
        "id": case_id,
        "status": "unspecified",
        "score": None,
        "note": "用例未声明期望工具或回复约束，不计分",
    }

  parts: list[tuple[str, float, dict]] = []
  if expected_tools:
    traj = compare_trajectory(
        expected_tools,
        trace.get("tool_calls") or [],
        mode=str(case.get("mode") or DEFAULT_MODE),
    )
    parts.append(("trajectory", traj["score"], traj))

  reply_detail: Optional[dict] = None
  if has_reply_rules:
    reply_detail = check_response(
        trace.get("response"),
        must_contain=case.get("must_contain") or (),
        must_not_contain=case.get("must_not_contain") or (),
        min_chars=int(case.get("min_chars") or 0),
        max_chars=case.get("max_chars"),
    )
    parts.append(("response", reply_detail["score"], reply_detail))

  if len(parts) == 2:
    weight = min(max(float(trajectory_weight), 0.0), 1.0)
    weights = {"trajectory": weight, "response": 1.0 - weight}
  else:
    weights = {parts[0][0]: 1.0}

  total = sum(weights[name] * score for name, score, _ in parts)
  return {
      "id": case_id,
      "status": "scored",
      "score": round(total, 6),
      "weights": weights,
      "trajectory": parts[0][2] if parts[0][0] == "trajectory" else None,
      "response": reply_detail,
  }


def aggregate(
    case_scores: Sequence[Mapping[str, Any]],
    threshold: float = DEFAULT_PASS_THRESHOLD,
) -> dict:
  """聚合多条 case：均值、通过率、未计分数量。无有效分数时返回 insufficient。"""
  scored = [c for c in case_scores if c.get("score") is not None]
  unspecified = [c for c in case_scores if c.get("score") is None]
  if not scored:
    return {
        "verdict": "insufficient",
        "mean": None,
        "pass_rate": None,
        "threshold": threshold,
        "scored": 0,
        "unspecified": len(unspecified),
        "failed_ids": [],
        "note": "没有可计分用例，不允许当作通过",
    }
  scores = [float(c["score"]) for c in scored]
  passed = [s for s in scores if s >= threshold]
  return {
      "verdict": "ok",
      "mean": round(statistics.fmean(scores), 6),
      "pass_rate": round(len(passed) / len(scores), 6),
      "threshold": threshold,
      "scored": len(scores),
      "unspecified": len(unspecified),
      "failed_ids": [str(c.get("id", "")) for c in scored if float(c["score"]) < threshold],
      "note": "",
  }


def regression_check(
    baseline: Mapping[str, float],
    current: Mapping[str, float],
    tolerance: float = DEFAULT_TOLERANCE,
    threshold: Optional[float] = None,
) -> dict:
  """比较两次评测结果，判定是否回归。只比两边都存在的用例，新/缺用例单列。"""
  common = [k for k in baseline if k in current]
  if not common:
    return {
        "verdict": "insufficient",
        "delta": None,
        "regressed": [],
        "improved": [],
        "new_cases": sorted(k for k in current if k not in baseline),
        "missing_cases": sorted(k for k in baseline if k not in current),
        "note": "两次评测没有共同用例，无法判定回归",
    }

  deltas = {k: round(float(current[k]) - float(baseline[k]), 6) for k in common}
  regressed = [k for k, d in deltas.items() if d < -abs(tolerance)]
  improved = [k for k, d in deltas.items() if d > abs(tolerance)]
  mean_delta = round(statistics.fmean(deltas.values()), 6)

  below = []
  if threshold is not None:
    below = sorted(k for k in common if float(current[k]) < threshold)

  verdict = "regressed" if regressed else "ok"
  return {
      "verdict": verdict,
      "delta": mean_delta,
      "regressed": sorted(regressed),
      "improved": sorted(improved),
      "below_threshold": below,
      "per_case": deltas,
      "new_cases": sorted(k for k in current if k not in baseline),
      "missing_cases": sorted(k for k in baseline if k not in current),
      "tolerance": tolerance,
      "note": "",
  }


def evaluate(
    cases: Sequence[Mapping[str, Any]],
    traces: Mapping[str, Mapping[str, Any]],
    threshold: float = DEFAULT_PASS_THRESHOLD,
    trajectory_weight: float = DEFAULT_TRAJECTORY_WEIGHT,
) -> list[dict]:
  """按 id 把 trace 对到 case 上逐条打分；trace 缺失记 missing，不猜分。"""
  results: list[dict] = []
  for case in cases:
    cid = str(case.get("id", ""))
    trace = traces.get(cid)
    if trace is None:
      results.append({"id": cid, "status": "missing_trace", "score": None,
                      "note": "没有对应的运行轨迹"})
      continue
    results.append(score_case(case, trace, trajectory_weight=trajectory_weight))
  return results


def _load_cases(path: str) -> list[dict]:
  data = json.loads(open(path, encoding="utf-8").read())
  if isinstance(data, Mapping):
    data = data.get("cases", [])
  return list(data)


def _load_traces(path: str) -> dict[str, dict]:
  data = json.loads(open(path, encoding="utf-8").read())
  if isinstance(data, Mapping):
    raw = data.get("traces", data)
    return {str(k): v for k, v in raw.items()}
  raise ValueError("traces 必须是 {id: trace} 结构")


def main(argv: Optional[Sequence[str]] = None) -> int:
  parser = argparse.ArgumentParser(description="Agent 轨迹评测（确定性，不调模型）")
  parser.add_argument("--evalset", required=True, help="评测集 json 路径")
  parser.add_argument("--traces", required=True, help="实际轨迹 json 路径")
  parser.add_argument("--baseline", default=None, help="上一次的 per-case 分数 json，用于回归对比")
  parser.add_argument("--threshold", type=float, default=DEFAULT_PASS_THRESHOLD)
  parser.add_argument("--tol", type=float, default=DEFAULT_TOLERANCE)
  parser.add_argument("--json", action="store_true")
  args = parser.parse_args(argv)

  cases = _load_cases(args.evalset)
  traces = _load_traces(args.traces)
  results = evaluate(cases, traces, threshold=args.threshold)
  summary = aggregate(results, threshold=args.threshold)

  regression = None
  if args.baseline:
    try:
      baseline = json.loads(open(args.baseline, encoding="utf-8").read())
    except (OSError, json.JSONDecodeError) as exc:
      print(f"基线读取失败：{exc}", file=sys.stderr)
      return 2
    current = {r["id"]: r["score"] for r in results if r["score"] is not None}
    regression = regression_check(baseline, current, tolerance=args.tol, threshold=args.threshold)

  payload = {"summary": summary, "cases": results, "regression": regression}
  if args.json:
    print(json.dumps(payload, ensure_ascii=False, indent=2))
  else:
    print(f"用例 {len(results)} 条｜可计分 {summary['scored']}｜未计分 {summary['unspecified']}")
    if summary["mean"] is None:
      print(f"结论：{summary['verdict']}｜{summary['note']}")
    else:
      print(f"均分 {summary['mean']:.4f}｜通过率 {summary['pass_rate']:.2%}｜阈值 {args.threshold}")
      if summary["failed_ids"]:
        print("未达阈值：" + ", ".join(summary["failed_ids"]))
    if regression:
      print(f"回归：{regression['verdict']}｜均分差 {regression['delta']}")
      if regression["regressed"]:
        print("退化用例：" + ", ".join(regression["regressed"]))
  return 0 if summary["verdict"] != "insufficient" else 1


if __name__ == "__main__":
  raise SystemExit(main())