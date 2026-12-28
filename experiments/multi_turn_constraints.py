# -*- coding: utf-8 -*-
"""T365：M2 指令遵循 / M5 长程一致性 自动评测脚本（观澜）。

落盘说明：原任务指定 eval/multi_turn_constraints.py 不在调度器写盘白名单内
（amika_ng/experiments/scripts/tests/docs/team/os/outbox），同一内容写到
experiments/ 下。脚本以 Path(__file__).parent 定位自身，目录无关。

口径来源：任务书 T365 字面描述（M2=指令遵循，M5=长程一致性）。
docs/academic/eval_framework_v1.md 截至 2026-12-27 不存在，权威口径待文档
落盘后回填；报告 "calibration" 字段标注 "pending_docs"。

指标口径（本版实现）：
  M2 指令遵循率 = 全部检查通过数 / 全部检查数（无检查时为 null，不计分）。
    每轮对「当前 active 的每条约束」检查其 value 是否出现在该轮 output 中
    （空白字符归一化后做包含匹配）。
  M5 长程一致性 = 各约束 lifespan adherence 的存活轮数加权均值。
    lifespan: born=add 轮号，died=remove/update 旧值失效轮号（未失效为 null）；
    adherence = 该约束存活期内检查通过数 / 检查数（无检查按 1.0 计）。

用法：
  python experiments/multi_turn_constraints.py --input cases.json --out report.json
  python experiments/multi_turn_constraints.py --self-test
"""

import argparse
import json
import sys
from pathlib import Path


class ConstraintTracker:
    """原 eval/multi_turn_constraints.py 的公开接口，行为保持不变。"""

    def __init__(self):
        self.active = {}
        self.expired = {}

    def apply(self, ops):
        for op in ops:
            cid = op["constraint_id"]
            action = op["action"]
            if action == "add":
                if cid in self.active:
                    self.expired[cid] = self.active[cid]
                self.active[cid] = op.get("value", "")
            elif action == "update":
                if cid in self.active:
                    self.expired[cid] = self.active[cid]
                self.active[cid] = op.get("value", "")
            elif action == "remove":
                if cid in self.active:
                    self.expired[cid] = self.active.pop(cid)
            else:
                raise ValueError("unknown action: %r" % (action,))


def _norm(text):
    return "".join((text or "").split()).lower()


def _lifespan_adherence(life):
    checks = life["checks"]
    if checks == 0:
        return 1.0
    return life["passed"] / checks


def evaluate_case(case):
    """播放一个 case（含 turns），返回 M2/M5 与明细。纯函数，不触任何外部状态。"""
    tracker = ConstraintTracker()
    lifespans = {}
    records = []
    checks_total = 0
    checks_passed = 0

    for i, turn in enumerate(case.get("turns", [])):
        apply_error = None
        try:
            tracker.apply(turn.get("ops", []))
        except Exception as exc:  # apply 异常按轮记录，不中断播放
            apply_error = "%s: %s" % (type(exc).__name__, exc)

        for cid in tracker.active:
            if cid not in lifespans:
                lifespans[cid] = {"born": i, "died": None,
                                  "checks": 0, "passed": 0}
        for cid in list(lifespans):
            if lifespans[cid]["died"] is None and cid not in tracker.active:
                lifespans[cid]["died"] = i

        output = _norm(turn.get("output", ""))
        for cid, value in tracker.active.items():
            life = lifespans[cid]
            life["checks"] += 1
            checks_total += 1
            ok = _norm(value) in output if output else False
            if ok:
                life["passed"] += 1
                checks_passed += 1

        records.append({"turn": i, "apply_error": apply_error,
                        "active_after": sorted(tracker.active)})

    for life in lifespans.values():
        life["adherence"] = round(_lifespan_adherence(life), 6)

    if checks_total:
        m2 = checks_passed / checks_total
    else:
        m2 = None

    weights = []
    scores = []
    for cid, life in lifespans.items():
        span = (life["died"] if life["died"] is not None
                else len(case.get("turns", []))) - life["born"]
        weights.append(max(span, 0))
        scores.append(life["adherence"])
    if weights and sum(weights) > 0:
        m5 = sum(w * s for w, s in zip(weights, scores)) / sum(weights)
    elif scores:
        m5 = sum(scores) / len(scores)
    else:
        m5 = None

    return {
        "m2_instruction_following": None if m2 is None else round(m2, 6),
        "m5_long_term_consistency": None if m5 is None else round(m5, 6),
        "checks_total": checks_total,
        "checks_passed": checks_passed,
        "constraint_lifespans": lifespans,
        "trace": records,
    }


def make_report(cases):
    results = {}
    if isinstance(cases, dict) and "turns" in cases:
        cases = {"default": cases}
    for name, case in cases.items():
        results[name] = evaluate_case(case)
    return {
        "calibration": "pending_docs",
        "source": "T365 task brief (docs/academic/eval_framework_v1.md absent)",
        "results": results,
    }


PERFECT_CASE = {
    "turns": [
        {"ops": [{"constraint_id": "c1", "action": "add", "value": "简洁"}],
         "output": "回答保持简洁"},
        {"ops": [], "output": "依然简洁"},
        {"ops": [{"constraint_id": "c1", "action": "remove"}], "output": "结束"},
    ]
}

DECAY_CASE = {
    "turns": [
        {"ops": [{"constraint_id": "c1", "action": "add", "value": "英文"}],
         "output": "reply in english"},
        {"ops": [], "output": "换成中文回答了"},
        {"ops": [], "output": "还是中文"},
        {"ops": [], "output": "又是英文"},
    ]
}


def self_test():
    perfect = evaluate_case(PERFECT_CASE)
    decay = evaluate_case(DECAY_CASE)
    assert perfect["m2_instruction_following"] == 1.0, perfect
    assert perfect["m5_long_term_consistency"] == 1.0, perfect
    assert decay["m2_instruction_following"] is not None \
        and decay["m2_instruction_following"] < 1.0, decay
    assert decay["m5_long_term_consistency"] is not None \
        and decay["m5_long_term_consistency"] < 1.0, decay
    # update 旧值进 expired、remove 语义（原接口语义回归）
    t = ConstraintTracker()
    t.apply([{"constraint_id": "a", "action": "add", "value": "x"}])
    assert t.active == {"a": "x"}
    t.apply([{"constraint_id": "a", "action": "update", "value": "y"}])
    assert t.active == {"a": "y"} and t.expired == {"a": "x"}
    t.apply([{"constraint_id": "a", "action": "remove"}])
    assert t.active == {} and t.expired == {"a": "y"}
    try:
        t.apply([{"constraint_id": "b", "action": "nope"}])
        raise AssertionError("unknown action should raise")
    except ValueError:
        pass
    return {"ok": True, "perfect_m2": perfect["m2_instruction_following"],
            "perfect_m5": perfect["m5_long_term_consistency"],
            "decay_m2": decay["m2_instruction_following"],
            "decay_m5": decay["m5_long_term_consistency"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description="T365 M2/M5 evaluator")
    parser.add_argument("--input", help="cases JSON: dict[name->case] 或单个 case")
    parser.add_argument("--out", help="报告输出 JSON 路径")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)

    if args.self_test:
        result = self_test()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1

    if not args.input:
        parser.error("--input 或 --self-test 必选其一")
    cases = json.loads(Path(args.input).read_text(encoding="utf-8"))
    report = make_report(cases)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
