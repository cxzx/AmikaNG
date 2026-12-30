# -*- coding: utf-8 -*-
"""校验龙女表情脚本（docs/digital_human_expression_protocol.md v0.1 规则）。
用法: python scripts/validate_expression_script.py <script.json>
退出码 0=通过, 1=校验失败, 2=用法错误。
"""
import json
import sys

TYPES = {"expression", "viseme", "motion", "gaze", "hold", "blink"}
EXPR = {"neutral", "smile", "smile_soft", "laugh", "thoughtful",
        "surprise", "concern", "blink"}
VISEME = {"A", "E", "I", "O", "U", "M", "F", "L", "S", "rest"}
MOTION = {"nod", "shake_head", "tilt_head", "wave", "lean_forward",
          "shrug", "idle_sway", "point_up"}
GAZE = {"camera", "down", "away_left", "away_right", "follow"}
NAME_BY_TYPE = {"expression": EXPR, "viseme": VISEME,
                "motion": MOTION, "gaze": GAZE}


def validate(script):
    errors = []
    for key in ("version", "script_id", "duration_ms", "events"):
        if key not in script:
            errors.append(f"缺少顶层字段 {key}")
    if errors:
        return errors
    events = script["events"]
    last_end = 0
    for i, ev in enumerate(events):
        tag = f"events[{i}]"
        if ev.get("type") not in TYPES:
            errors.append(f"{tag}: 非法 type {ev.get('type')!r}")
            continue
        if "t_ms" not in ev:
            errors.append(f"{tag}: 缺 t_ms")
            continue
        t = ev["t_ms"]
        dur = ev.get("dur_ms", 0)
        if ev["type"] != "hold" and "dur_ms" not in ev:
            errors.append(f"{tag}: type={ev['type']} 缺 dur_ms")
        if ev["type"] in NAME_BY_TYPE:
            name = ev.get("name")
            if name not in NAME_BY_TYPE[ev["type"]]:
                errors.append(f"{tag}: 非法 name {name!r}")
        if "intensity" in ev and not (0.0 <= ev["intensity"] <= 1.0):
            errors.append(f"{tag}: intensity 越界 {ev['intensity']}")
        last_end = max(last_end, t + dur)
    # 规则 4: 末尾收敛
    if abs(last_end - script["duration_ms"]) > 50:
        errors.append(
            f"duration_ms={script['duration_ms']} 与最后事件结束 {last_end} 偏差 >50ms")
    tail = [e for e in events if e.get("type") == "expression"]
    if tail and tail[-1].get("name") != "neutral":
        errors.append("脚本末尾未收敛到 neutral (§4 规则3)")
    return errors


def main():
    if len(sys.argv) != 2:
        print("用法: python scripts/validate_expression_script.py <script.json>")
        return 2
    with open(sys.argv[1], encoding="utf-8") as f:
        script = json.load(f)
    errors = validate(script)
    if errors:
        for e in errors:
            print("FAIL:", e)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
