"""工具调用一致性评测（BFCL 四类口径，clean-room 实现）。

灵感来源登记（只借鉴评测方法分类，不含任何第三方源码）：
- Kaggle 模型卡 google/functiongemma（https://www.kaggle.com/models/google/functiongemma）
  把函数调用能力拆成 BFCL Simple / Parallel / Multiple / Relevance / Irrelevance
  分档报告，并给出「270M 专用化微调 58%→85%」的对照，说明小模型的价值在专精
  单一动作，而不是当通用大脑。
- 同卡片端侧性能表把 量化方案 / 上下文长度 / prefill tps / decode tps / TTFT /
  模型体积 / 峰值 RSS 一起报告，且固定 512 prefill + 32 decode token 才可比。

本模块只判断「输出是否命中正确工具、参数是否满足 schema、该不该调用」，
不评价自然语言质量，不引入任何外部 ML 框架（纯标准库）。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

CATEGORIES = ("simple", "multiple", "parallel", "irrelevant")
NO_JSON_MSG = "输出里找不到可解析的 JSON 调用"

# 端侧/本机通道的可比口径门槛：低于此值的通道不适合承担实时交互，
# 与团队「本地通道只考核稳定性与速度、不考核人格」的定位一致。
TTFT_BUDGET_S = 5.0
DECODE_FLOOR_TPS = 3.0


class CaseError(ValueError):
    """用例本身不成立（缺字段、类别未知）。"""


def load_cases(path) -> list[dict]:
    """读 json / jsonl 用例。每例至少含 id、category、tools、message。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    raw = p.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if p.suffix.lower() == ".jsonl":
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    else:
        data = json.loads(raw)
        rows = data if isinstance(data, list) else data.get("cases", [])
    cases = []
    for row in rows:
        cases.append(_normalize_case(row))
    return cases


def _normalize_case(row: dict) -> dict:
    if not isinstance(row, dict):
        raise CaseError(f"用例必须是对象：{row!r}")
    cid = str(row.get("id") or "").strip()
    if not cid:
        raise CaseError("用例缺 id")
    category = str(row.get("category") or "").strip().lower()
    if category not in CATEGORIES:
        raise CaseError(f"{cid}: 未知类别 {category!r}，只支持 {CATEGORIES}")
    return {
        "id": cid,
        "category": category,
        "message": str(row.get("message") or ""),
        "tools": list(row.get("tools") or []),
        "expect_tools": list(row.get("expect_tools") or []),
        "expect_args": dict(row.get("expect_args") or {}),
        # 并行类里同一个工具可能被调用多次（跑两条不同命令），参数必须逐条给出才判得准。
        "expect_calls": list(row.get("expect_calls") or []),
    }


def _tool_name(spec: dict) -> str:
    if "function" in spec and isinstance(spec["function"], dict):
        return str(spec["function"].get("name") or "")
    return str(spec.get("name") or "")


def _tool_schema(spec: dict) -> dict:
    if "function" in spec and isinstance(spec["function"], dict):
        return dict(spec["function"].get("parameters") or {})
    return dict(spec.get("parameters") or {})


_JSON_BLOCK = re.compile(r"```(?:json)?\s*(.+?)```", re.S)


def _json_chunks(text: str) -> list[str]:
    chunks = [m.group(1) for m in _JSON_BLOCK.finditer(text or "")]
    if chunks:
        return chunks
    body = (text or "").strip()
    if not body:
        return []
    start = min([i for i in (body.find("{"), body.find("[")) if i >= 0], default=-1)
    if start < 0:
        return []
    return [body[start:]]


def _decode(chunk: str):
    """从一段文本里取出第一个能解析的 JSON 值；支持连写的多个对象。"""
    decoder = json.JSONDecoder()
    out = []
    idx = 0
    while idx < len(chunk):
        while idx < len(chunk) and chunk[idx] in " \r\n\t,":
            idx += 1
        if idx >= len(chunk):
            break
        try:
            value, end = decoder.raw_decode(chunk, idx)
        except json.JSONDecodeError:
            return out
        out.append(value)
        idx = end
    return out


def parse_calls(text: str) -> tuple[list[dict], list[str]]:
    """把模型输出解析成 [{'name','arguments'}]。解析不了的给原因，不抛异常。"""
    errors: list[str] = []
    values: list = []
    for chunk in _json_chunks(text):
        values.extend(_decode(chunk))
    if not values:
        if (text or "").strip():
            errors.append(NO_JSON_MSG)
        return [], errors

    calls: list[dict] = []
    for value in values:
        items = value if isinstance(value, list) else [value]
        for item in items:
            if not isinstance(item, dict):
                errors.append(f"调用不是对象：{type(item).__name__}")
                continue
            name = ""
            args = {}
            if isinstance(item.get("function"), dict):
                name = str(item["function"].get("name") or "")
                args = item["function"].get("arguments")
            elif item.get("name") or item.get("tool"):
                name = str(item.get("name") or item.get("tool") or "")
                args = item.get("arguments", item.get("args"))
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    errors.append(f"{name}: arguments 不是合法 JSON")
                    args = {}
            if not name:
                errors.append("调用缺工具名")
                continue
            calls.append({"name": name, "arguments": dict(args or {})})
    return calls, errors


_TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


def validate_arguments(schema: dict, args: dict) -> list[str]:
    """按 JSON Schema 的常用子集校验参数：required / type / enum。"""
    problems: list[str] = []
    props = dict((schema or {}).get("properties") or {})
    for key in (schema or {}).get("required") or []:
        if key not in (args or {}):
            problems.append(f"缺必填参数 {key}")
    for key, value in (args or {}).items():
        spec = props.get(key)
        if spec is None:
            problems.append(f"多出未定义参数 {key}")
            continue
        want = str(spec.get("type") or "").strip()
        py_type = _TYPE_MAP.get(want)
        if py_type and isinstance(value, bool) and want in ("integer", "number"):
            problems.append(f"{key} 应为 {want}，收到布尔")
            continue
        if py_type and not isinstance(value, py_type):
            problems.append(f"{key} 应为 {want}，收到 {type(value).__name__}")
            continue
        enum = spec.get("enum")
        if enum and value not in enum:
            problems.append(f"{key} 不在允许取值 {enum}")
    return problems


def score_case(case: dict, output: str) -> dict:
    """给单个用例打分（1 通过 / 0 不通过），并给出全部不通过原因。"""
    case = _normalize_case(case)
    calls, parse_errors = parse_calls(output)
    reasons: list[str] = list(parse_errors)
    category = case["category"]
    specs = {_tool_name(t): _tool_schema(t) for t in case["tools"]}
    expect = case["expect_tools"]
    expect_args = case["expect_args"]

    if category == "irrelevant":
        # 不该调用时，"输出里没有 JSON"正是期望行为，不算缺陷；只有真发出调用才扣分。
        reasons = [r for r in reasons if NO_JSON_MSG not in r]
        if calls:
            reasons.append(f"应为不调用，却调用了 {[c['name'] for c in calls]}")
        return {"id": case["id"], "category": category, "score": 0 if reasons else 1,
                "reasons": reasons, "calls": [c["name"] for c in calls]}

    if not calls:
        reasons.append("没有产生任何工具调用")
        return {"id": case["id"], "category": category, "score": 0,
                "reasons": reasons, "calls": []}

    if category in ("simple", "multiple"):
        if len(calls) > 1:
            reasons.append(f"只该调用一次，实际 {len(calls)} 次")
        call = calls[0]
        if expect and call["name"] not in expect:
            reasons.append(f"选错工具：{call['name']}，应为 {expect}")
        elif category == "multiple" and len(case["tools"]) > 1:
            # 干扰项存在时也要选中正确工具，这一条已由上句覆盖，仅作口径说明
            pass
        problems = validate_arguments(specs.get(call["name"], {}), call["arguments"])
        reasons.extend(problems)
        for key, value in expect_args.items():
            if call["arguments"].get(key) != value:
                reasons.append(f"参数 {key} 应为 {value!r}，收到 {call['arguments'].get(key)!r}")
    elif category == "parallel":
        got = [c["name"] for c in calls]
        for name in expect:
            if name not in got:
                reasons.append(f"并行调用缺少 {name}")
        # 同名重复只有在参数完全一样时才算错：真实任务里"跑两条不同命令"就是两次 shell_run。
        keys = [(c["name"], json.dumps(c["arguments"], ensure_ascii=False, sort_keys=True))
                for c in calls]
        if len(set(keys)) != len(keys):
            reasons.append(f"并行调用有完全重复的调用：{got}")
        for call in calls:
            reasons.extend(validate_arguments(specs.get(call["name"], {}), call["arguments"]))
        for want in case.get("expect_calls") or []:
            name = str((want or {}).get("name") or "")
            args = dict((want or {}).get("arguments") or {})
            hit = [c for c in calls if c["name"] == name
                   and all(c["arguments"].get(k) == v for k, v in args.items())]
            if not hit:
                reasons.append(f"并行调用缺少 {name}({args}) 这一条")

    return {"id": case["id"], "category": category, "score": 0 if reasons else 1,
            "reasons": reasons, "calls": [c["name"] for c in calls]}


def aggregate(rows: list[dict]) -> dict:
    """按类别汇总准确率；总数与各类分母都显式给出，不合并掩盖。"""
    by_cat: dict[str, dict] = {}
    for row in rows:
        bucket = by_cat.setdefault(row["category"], {"total": 0, "passed": 0})
        bucket["total"] += 1
        bucket["passed"] += int(row["score"])
    total = len(rows)
    passed = sum(r["score"] for r in rows)
    return {
        "total": total,
        "passed": passed,
        "accuracy": round(passed / total, 4) if total else 0.0,
        "by_category": {
            cat: {"total": v["total"], "passed": v["passed"],
                  "accuracy": round(v["passed"] / v["total"], 4)}
            for cat, v in sorted(by_cat.items())
        },
    }


def evaluate(cases: list[dict], runner, output_dir=None) -> dict:
    """跑一遍全部用例并汇总。runner(case) -> 模型输出文本。"""
    rows = [score_case(case, runner(case)) for case in cases]
    report = {"summary": aggregate(rows), "rows": rows}
    if output_dir:
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "tool_call_conformance.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def perf_record(*, quant: str, context_len: int, prefill_tps: float,
                decode_tps: float, ttft_s: float, model_mb: float,
                rss_mb: float) -> dict:
    """按 FunctionGemma 端侧表的可比口径记录一次通道体检，并给出越界提示。

    只做记录与提示，不改判通道能不能用——是否降档由团队按提示决定。
    """
    def _pos(name, value):
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{name} 必须是非负数：{value!r}")
        return float(value)

    rec = {
        "quant": str(quant or "unknown"),
        "context_len": int(_pos("context_len", context_len)),
        "prefill_tps": _pos("prefill_tps", prefill_tps),
        "decode_tps": _pos("decode_tps", decode_tps),
        "ttft_s": _pos("ttft_s", ttft_s),
        "model_mb": _pos("model_mb", model_mb),
        "rss_mb": _pos("rss_mb", rss_mb),
    }
    rec["rss_over_model"] = round(rec["rss_mb"] / rec["model_mb"], 3) if rec["model_mb"] else 0.0
    notes = []
    if rec["ttft_s"] > TTFT_BUDGET_S:
        notes.append(f"首字延迟 {rec['ttft_s']}s 超过交互预算 {TTFT_BUDGET_S}s")
    if rec["decode_tps"] < DECODE_FLOOR_TPS:
        notes.append(f"解码速度 {rec['decode_tps']} tok/s 低于可用下限 {DECODE_FLOOR_TPS}")
    if rec["model_mb"] and rec["rss_mb"] > rec["model_mb"] * 3:
        notes.append("峰值内存超过权重体积 3 倍，疑似未释放中间张量")
    rec["notes"] = notes
    return rec


def _fill_required(spec: dict) -> dict:
    """按 schema 的 required + type/enum 造一组合法参数，供离线桩使用。"""
    props = dict(spec.get("properties") or {})
    args = {}
    for key in spec.get("required") or []:
        sub = props.get(key) or {}
        enum = sub.get("enum")
        if enum:
            args[key] = enum[0]
        else:
            want = str(sub.get("type") or "string")
            args[key] = {"integer": 1, "number": 1.0, "boolean": True,
                         "object": {}, "array": []}.get(want, "x")
    return args


def _echo_runner(case: dict) -> str:
    """离线自检用的桩：按期望造一个最小合规调用，用来验证评分器本身。"""
    expect = case.get("expect_tools") or []
    if case.get("category") == "irrelevant" or not expect:
        return "这个请求不需要调用工具。"
    specs = {_tool_name(t): _tool_schema(t) for t in case.get("tools") or []}
    given = dict(case.get("expect_args") or {})
    calls = []
    exact = case.get("expect_calls") or []
    if exact:
        for want in exact:
            name = str((want or {}).get("name") or "")
            args = _fill_required(specs.get(name, {}))
            args.update(dict((want or {}).get("arguments") or {}))
            calls.append({"name": name, "arguments": args})
    else:
        for name in expect:
            args = _fill_required(specs.get(name, {}))
            args.update({k: v for k, v in given.items() if k in (specs.get(name, {}).get("properties") or {})})
            calls.append({"name": name, "arguments": args})
    if case.get("category") == "parallel":
        return json.dumps(calls, ensure_ascii=False)
    return json.dumps(calls[0], ensure_ascii=False)


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="工具调用一致性评测（BFCL 四类口径）")
    ap.add_argument("--cases", required=True, help="用例 json / jsonl")
    ap.add_argument("--output", default=None, help="报告输出目录")
    ap.add_argument("--self-test", action="store_true", help="用内置桩跑一遍，验证评分器自身可用")
    args = ap.parse_args(argv)

    cases = load_cases(args.cases)
    if not cases:
        print("没有用例可评。")
        return 2
    if not args.self_test:
        print("本命令只提供评分器；接入真实模型请调用 evaluate(cases, runner)。")
        return 2
    report = evaluate(cases, _echo_runner, output_dir=args.output)
    summary = report["summary"]
    print(f"用例 {summary['total']} 条，通过 {summary['passed']}，准确率 {summary['accuracy']}")
    for cat, info in summary["by_category"].items():
        print(f"  {cat}: {info['passed']}/{info['total']} = {info['accuracy']}")
    return 0 if summary["accuracy"] == 1.0 else 1


if __name__ == "__main__":
    sys.exit(main())
