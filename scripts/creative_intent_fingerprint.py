#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""龙女作品意图指纹生成器（首版：仅比较显式声明的创作意图）。

输入：作品文本 + 显式创作意图 JSON（主题 / 目标情绪 / 叙事视角 / 结构约束 / 表达禁区）。
输出：规范化意图指纹（stable hash）与两版本间的意图漂移比较结果，全部机器可读 JSON。

边界声明：
- 只比较显式声明的创作意图，不宣称能准确识别全部隐含情绪或文学质量。
- 不依赖任何模型权重，纯 Python 标准库。
- 不修改任何现有情感控制器、评测流水线与训练配置。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from typing import Any, Dict, List

FINGERPRINT_VERSION = "cif-1"

# 显式意图的五个维度（规范化后的键名）
INTENT_DIMENSIONS = (
    "theme",
    "target_emotions",
    "narrative_perspective",
    "structure_constraints",
    "forbidden_expressions",
)

# 我们认为属于"结构化约束"的键（其余键归入 forbidden_expressions）
_STRUCTURE_KEYS = ("structure_constraints", "structure", "constraints")
_FORBIDDEN_KEYS = ("forbidden_expressions", "forbidden", "taboo", "banned")


def _as_list(value: Any) -> List[str]:
    """把任意输入规范成去重、去空白、顺序稳定的字符串列表。"""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        value = [value]
    out = []
    seen = set()
    for item in value:
        if item is None:
            continue
        s = str(item).strip()
        if not s:
            continue
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _normalize_emotions(value: Any) -> List[str]:
    """目标情绪：大小写不敏感去重，保留首次出现顺序。"""
    out, seen = [], set()
    for s in _as_list(value):
        key = s.lower()
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _normalize_perspective(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip().lower()


def normalize_intent(intent: Dict[str, Any]) -> Dict[str, Any]:
    """把显式创作意图规范化为指纹维度。未知键忽略，空值归一。"""
    if not isinstance(intent, dict):
        raise TypeError("intent 必须是 JSON 对象（dict）")

    theme = str(intent.get("theme", "") or "").strip()

    # 结构约束：合并可能出现的别名键
    structure: List[str] = []
    for k in _STRUCTURE_KEYS:
        structure.extend(_as_list(intent.get(k)))

    # 表达禁区：合并可能出现的别名键
    forbidden: List[str] = []
    for k in _FORBIDDEN_KEYS:
        forbidden.extend(_as_list(intent.get(k)))

    return {
        "theme": theme,
        "target_emotions": _normalize_emotions(intent.get("target_emotions")),
        "narrative_perspective": _normalize_perspective(
            intent.get("narrative_perspective")
        ),
        "structure_constraints": structure,
        "forbidden_expressions": forbidden,
    }


def _stable_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def extract_creative_intent(text: str, intent: Dict[str, Any]) -> Dict[str, Any]:
    """生成规范化意图指纹（仅基于显式声明的意图，与作品文本无关）。"""
    normalized = normalize_intent(intent)
    payload = {"version": FINGERPRINT_VERSION, "intent": normalized}
    digest = hashlib.sha256(_stable_json(payload).encode("utf-8")).hexdigest()
    return {
        "version": FINGERPRINT_VERSION,
        "intent": normalized,
        "fingerprint": digest,
        "fingerprint_short": digest[:16],
    }


def _dimension_changes(fp_a: Dict[str, Any], fp_b: Dict[str, Any]) -> Dict[str, Any]:
    """逐个意图维度比较，列出发生变化的维度与具体差异。"""
    a, b = fp_a["intent"], fp_b["intent"]
    changes: Dict[str, Any] = {}

    if a["theme"] != b["theme"]:
        changes["theme"] = {"from": a["theme"], "to": b["theme"]}

    if set(a["target_emotions"]) != set(b["target_emotions"]):
        added = [e for e in b["target_emotions"] if e not in a["target_emotions"]]
        removed = [e for e in a["target_emotions"] if e not in b["target_emotions"]]
        changes["target_emotions"] = {"added": added, "removed": removed}

    if a["narrative_perspective"] != b["narrative_perspective"]:
        changes["narrative_perspective"] = {
            "from": a["narrative_perspective"],
            "to": b["narrative_perspective"],
        }

    # 结构约束：声明的约束是否被丢弃或新增
    sa, sb = set(a["structure_constraints"]), set(b["structure_constraints"])
    if sa != sb:
        changes["structure_constraints"] = {
            "dropped": sorted(sa - sb),
            "added": sorted(sb - sa),
        }

    # 表达禁区：声明禁区是否被放宽（被删掉）
    fa, fb = set(a["forbidden_expressions"]), set(b["forbidden_expressions"])
    if fa != fb:
        changes["forbidden_expressions"] = {
            "dropped": sorted(fa - fb),
            "added": sorted(fb - fa),
        }
    return changes


def intent_drift_score(
    fp_a: Dict[str, Any],
    fp_b: Dict[str, Any],
    text_b: str = "",
    text_a: str = "",
) -> Dict[str, Any]:
    """计算两个作品版本之间的意图漂移。

    返回机器可读的漂移报告：
    - explicit_goal_changes：显式目标（主题/情绪/视角）变化
    - structure_violations：结构约束被违反（声明约束被丢弃，或作品文本超字数约束）
    - forbidden_triggers：表达禁区触发（声明禁区被放宽，或作品文本出现禁区词）
    - drift_dimensions：发生漂移的维度名
    - diff_score：0~1 的加权差异分数（0 = 意图完全一致）
    """
    a, b = fp_a["intent"], fp_b["intent"]
    dims = _dimension_changes(fp_a, fp_b)

    explicit_goal_changes: Dict[str, Any] = {}
    for k in ("theme", "target_emotions", "narrative_perspective"):
        if k in dims:
            explicit_goal_changes[k] = dims[k]

    # 结构约束违反：被丢弃的约束 + 文本侧字数约束检查
    structure_violations: Dict[str, Any] = {}
    dropped_structure = dims.get("structure_constraints", {}).get("dropped", [])
    if dropped_structure:
        structure_violations["dropped_constraints"] = dropped_structure
    # 文本侧：若约束形如 "max_chars=500" 且 text_b 超限则记为违反
    for item in b["structure_constraints"]:
        if "max_chars" in item and "=" in item:
            try:
                limit = int(item.split("=", 1)[1].strip())
            except (ValueError, IndexError):
                continue
            if text_b and len(text_b) > limit:
                structure_violations.setdefault("text_constraint_violations", []).append(
                    {"constraint": item, "actual_chars": len(text_b), "limit": limit}
                )

    # 表达禁区触发：被放宽的禁区（删声明）或文本命中禁区词
    forbidden_triggers: Dict[str, Any] = {}
    dropped_forbidden = dims.get("forbidden_expressions", {}).get("dropped", [])
    if dropped_forbidden:
        forbidden_triggers["relaxed_forbidden"] = dropped_forbidden
    if text_b:
        hits = [w for w in b["forbidden_expressions"] if w and w in text_b]
        if hits:
            forbidden_triggers["text_hits"] = hits

    drift_dimensions = sorted(dims.keys())

    # 加权差异分数（仅显式意图维度；文本侧命中作为附加信号）
    weights = {
        "theme": 0.30,
        "target_emotions": 0.20,
        "narrative_perspective": 0.20,
        "structure_constraints": 0.15,
        "forbidden_expressions": 0.15,
    }
    score = sum(w for k, w in weights.items() if k in dims)
    if structure_violations.get("text_constraint_violations"):
        score += 0.10
    if forbidden_triggers.get("text_hits"):
        score += 0.10
    score = round(min(score, 1.0), 4)

    if score == 0.0:
        status = "INTENT_PRESERVED"
    elif score >= 0.5:
        status = "INTENT_DRIFT_DETECTED"
    else:
        status = "INTENT_DRIFT_DETECTED"

    return {
        "fingerprint_a": fp_a["fingerprint"],
        "fingerprint_b": fp_b["fingerprint"],
        "same_fingerprint": fp_a["fingerprint"] == fp_b["fingerprint"],
        "status": status,
        "diff_score": score,
        "drift_dimensions": drift_dimensions,
        "explicit_goal_changes": explicit_goal_changes,
        "structure_violations": structure_violations,
        "forbidden_triggers": forbidden_triggers,
        "dimension_changes": dims,
    }


# --------------------------------------------------------------------------
# 演示
# --------------------------------------------------------------------------

_DEMO_INTENT = {
    "theme": "青龙与少年在雨夜古镇重逢",
    "target_emotions": ["克制的温情", "宿命感"],
    "narrative_perspective": "第一人称",
    "structure_constraints": ["三段式", "max_chars=200"],
    "forbidden_expressions": ["血色", "毁灭"],
}

_DEMO_TEXT_A = (
    "雨落青石，少年收伞。龙女立在檐下，眼底是未说出口的旧事。"
    "她说：你迟了三年。少年答：我数着时辰来的。灯影一晃，风把话吹散了一半。"
)

# 保持原意的润色版本：只改措辞与标点，不触碰意图维度
_DEMO_TEXT_POLISHED = (
    "雨打青石，少年收伞。龙女立于檐下，眼底尽是未说出口的旧事。"
    "她轻声道：你迟了三年。少年回：我数着时辰来的。灯影微晃，风把话吹散了一半。"
)

# 故意偏离原意的改写版本：换主题、换视角、放宽禁区
_DEMO_INTENT_DRIFTED = {
    "theme": "现代都市里的便利店夜班",
    "target_emotions": ["冷峻"],
    "narrative_perspective": "第三人称",
    "structure_constraints": ["三段式"],
    "forbidden_expressions": [],
}

_DEMO_TEXT_DRIFTED = (
    "凌晨三点，便利店的白炽灯嗡嗡作响。店员靠在高脚凳上刷手机，"
    "门外一片血色霓虹，她把耳机音量调到最大，像要把整条街的毁灭都关在门外。"
)


def _run_demo() -> int:
    fp_a = extract_creative_intent(_DEMO_TEXT_A, _DEMO_INTENT)
    print(json.dumps({"event": "FINGERPRINT_CREATED", **fp_a},
                     ensure_ascii=False, indent=2))

    # 保持原意的润色版本：意图完全一致 -> INTENT_PRESERVED
    fp_polished = extract_creative_intent(_DEMO_TEXT_POLISHED, _DEMO_INTENT)
    cmp_preserved = intent_drift_score(fp_a, fp_polished,
                                       text_a=_DEMO_TEXT_A,
                                       text_b=_DEMO_TEXT_POLISHED)
    print(json.dumps({"event": cmp_preserved["status"],
                      "case": "polished_version",
                      **cmp_preserved}, ensure_ascii=False, indent=2))

    # 故意偏离原意的改写版本 -> INTENT_DRIFT_DETECTED
    fp_drifted = extract_creative_intent(_DEMO_TEXT_DRIFTED, _DEMO_INTENT_DRIFTED)
    cmp_drifted = intent_drift_score(fp_a, fp_drifted,
                                     text_a=_DEMO_TEXT_A,
                                     text_b=_DEMO_TEXT_DRIFTED)
    print(json.dumps({"event": cmp_drifted["status"],
                      "case": "drifted_version",
                      **cmp_drifted}, ensure_ascii=False, indent=2))

    # 自检：同输入同指纹；改无关标点意图维度稳定；改显式目标报漂移
    assert fp_a["fingerprint"] == extract_creative_intent(
        _DEMO_TEXT_A, _DEMO_INTENT)["fingerprint"], "同输入必须生成相同指纹"
    assert fp_a["intent"] == fp_polished["intent"], "无关标点不应改变意图维度"
    assert cmp_preserved["diff_score"] == 0.0 and \
        cmp_preserved["status"] == "INTENT_PRESERVED"
    assert cmp_drifted["diff_score"] > 0.0 and \
        cmp_drifted["status"] == "INTENT_DRIFT_DETECTED"
    assert "theme" in cmp_drifted["drift_dimensions"]
    return 0


def _run_cli(args: argparse.Namespace) -> int:
    with open(args.text, "r", encoding="utf-8") as f:
        text = f.read()
    with open(args.intent, "r", encoding="utf-8") as f:
        intent = json.load(f)
    fp = extract_creative_intent(text, intent)
    print(json.dumps({"event": "FINGERPRINT_CREATED", **fp},
                     ensure_ascii=False, indent=2))
    return 0


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="龙女作品意图指纹生成器（仅比较显式创作意图）")
    parser.add_argument("--demo", action="store_true", help="运行内置演示")
    parser.add_argument("--text", help="作品文本文件路径")
    parser.add_argument("--intent", help="显式创作意图 JSON 文件路径")
    args = parser.parse_args(argv)

    if args.demo:
        return _run_demo()
    if args.text and args.intent:
        return _run_cli(args)
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
