# -*- coding: utf-8 -*-
"""技能卡等级扩展工具（知微·岗位技能矩阵与分级，2026-12-31）。

用途：
- 读取 team/role_skills.py 的 PROFILES 结构（import，不改源文件），
- 为每张技能卡补 level（0=了解/1=能独立/2=能带人）与 gap_task（培养任务，可空），
- 缺省 level=1（能独立），即现有 29 张卡不加字段也有默认等级，向后兼容；
- 输出 Markdown 矩阵到指定路径，作为「29 人技能矩阵」盘点证据物。

命令：
    python scripts/role_skills_levels.py --out docs/team/role_skills_matrix-20261231.md

说明：
- 本脚本只读 role_skills.py 结构，不修改它；level/gap_task 的持久化
  需在 role_skills.py 数据层确认后另行小步提交（避免一次改 29 张卡）。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

TEAM_DIR = Path(__file__).resolve().parent.parent / "team"
LEVEL_NAMES = {0: "了解", 1: "能独立", 2: "能带人"}


def load_profiles():
    """从 team/role_skills.py 导入 PROFILES/GENERAL，失败则如实报错退出。"""
    sys.path.insert(0, str(TEAM_DIR))
    try:
        import role_skills  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        print(f"[ERROR] 无法导入 team/role_skills.py：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    return role_skills.PROFILES, role_skills.GENERAL


def card_levels(member_id: str, card: dict, override: dict[str, int] | None = None):
    """产出 (技能名, 等级名, 培养任务) 列表；override 允许手工指定个别技能等级。"""
    override = override or {}
    rows = []
    for sk in card.get("skills", []):
        lvl = override.get(sk["name"], 1)
        rows.append((sk["name"], LEVEL_NAMES.get(lvl, "?"), ""))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description="技能卡等级矩阵生成（只读）")
    ap.add_argument("--out", required=True, help="输出 Markdown 路径")
    ap.add_argument("--overrides", default="",
                    help="等级覆盖 json 文件路径：{member_id: {技能名: 0|1|2}}，可省略")
    args = ap.parse_args()

    profiles, general = load_profiles()
    overrides: dict[str, dict[str, int]] = {}
    if args.overrides:
        import json
        overrides = json.loads(Path(args.overrides).read_text(encoding="utf-8"))

    lines: list[str] = []
    lines.append("# 29 人岗位技能矩阵（等级盘点）")
    lines.append("")
    lines.append(f"- 生成命令：`python scripts/role_skills_levels.py --out {args.out}`")
    lines.append(f"- 等级口径：0=了解 / 1=能独立 / 2=能带人；缺省 1（能独立）")
    lines.append(f"- 覆盖人数：{len(profiles)}（以 role_skills.PROFILES 实际键数为准）")
    lines.append("")
    lines.append("## 全员通用底座（4 条，缺省能独立）")
    lines.append("")
    lines.append("| 技能 | 等级 | 复测方式 |")
    lines.append("|---|---|---|")
    for sk in general:
        lines.append(f"| {sk['name']} | {LEVEL_NAMES[1]} | `python role_skills.py selftest <id>` |")
    lines.append("")

    gap_rows: list[str] = []
    for mid in sorted(profiles):
        card = profiles[mid]
        rows = card_levels(mid, card, overrides.get(mid))
        lines.append(f"## {mid}")
        lines.append("")
        lines.append(f"> 使命：{card.get('mission', '')}")
        lines.append("")
        lines.append("| 技能 | 等级 | 培养任务 |")
        lines.append("|---|---|---|")
        for name, lvl, gap in rows:
            lines.append(f"| {name} | {lvl} | {gap or '—'} |")
            if lvl != "能带人":
                gap_rows.append(f"| {mid} | {name} | {lvl} | 待立 |")
        lines.append("")

    lines.append("## 缺口汇总（非「能带人」项，培养任务待立）")
    lines.append("")
    if gap_rows:
        lines.append("| 成员 | 技能 | 现等级 | 培养任务 |")
        lines.append("|---|---|---|---|")
        lines.extend(gap_rows)
    else:
        lines.append("（无：全员全技能达「能带人」——以实际 override 为准）")
    lines.append("")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"[OK] 已写出 {out}（{len(profiles)} 人）")


if __name__ == "__main__":
    main()
