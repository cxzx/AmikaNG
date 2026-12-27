# -*- coding: utf-8 -*-
"""汇总无图 L4 批次（T202–T209）为一份交付文档。"""
import json
from datetime import datetime
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
b = json.load(open(TEAM / "board.json", encoding="utf-8"))
roster = json.load(open(TEAM / "roster.json", encoding="utf-8"))
NAME = {m["id"]: m["name"] for m in roster["members"]}
IDS = ["T202", "T203", "T204", "T205", "T206", "T207", "T208", "T209"]

L = []
A = L.append
A("# 无图 L4 自动驾驶：决策、任务与团队方案汇总")
A("")
A(f"生成时间：{datetime.now():%Y-%m-%d %H:%M}　|　对应 ADR-008　|　任务 AD-13 ~ AD-20")
A("")
A("## 一、结论先说")
A("")
A("**AutoDrive OS 现在不具备任何一层无图 L4 能力，这是要新建一条主干，不是加开关。**")
A("")
A("| 层 | 无图 L4 要求 | 现状 |")
A("|---|---|---|")
A("| 感知 | 相机/激光原始输入 → BEV + 3D 占据 | **无**。`l2/data.py` 的 BEV 是手工画出来的 |")
A("| 在线建图 | BEV 语义 → 矢量化车道/拓扑，跨帧融合 | **无** |")
A("| 定位 | SLAM + GNSS/IMU 融合，不靠地图匹配 | **无** |")
A("| 规划 | 在线 lane graph 上的行为决策 | **只有轨迹回归**，`route` 是外部给的 13 维向量 |")
A("| 安全 | ODD 监测 + MRM | **无**（只有 PC 侧动作闸门） |")
A("")
A("现有 `l2/` 模型（84K 参数、8×16×16 手工 BEV、ADE 1.365 m 且仅合成数据）只能当"
  "**接口占位与回归基线**，不能作为 L4 能力对外表述。")
A("")
A("## 二、已落的决策与任务")
A("")
A("- `AutoDriveOS/docs/ADR-008-mapless-l4.md`（147 行）：无图优先决策、五层架构、P0–P4 路线、ODD 边界、四域含义、风险。")
A("- `AutoDriveOS/TASKS.md` 新增 P0-新段：AD-13 ~ AD-20 共 8 条，每条带可测量的验收口径。")
A("- `AutoDriveOS/ARCHITECTURE.md` 增 AD-8 行，指向 ADR-008，避免文档落后于决策。")
A("- 提交：`9edf553`（ADR-008 + TASKS + ARCHITECTURE 口径同步）")
A("")
A("## 三、团队方案（8 条，逐条）")
A("")

for tid in IDS:
    t = next((x for x in b["tasks"] if x["id"] == tid), None)
    if not t:
        continue
    A(f"### {tid}　{t['title']}")
    A("")
    A(f"负责人：{NAME.get(t['owner'], t['owner'])}　状态：{t['status']}")
    A("")
    A(str(t.get("result") or "（无正文）").strip())
    A("")

A("## 四、执行顺序（按依赖，不按任务号）")
A("")
A("```")
A("AD-19（数据集与许可）──┐")
A("                      ├─→ AD-13（接口契约）─→ AD-14（感知）─→ AD-15（在线建图）─┐")
A("AD-20（对外口径）──────┘                    └─→ AD-16（定位）──────────────────┴─→ AD-17（规划）─→ AD-18（ODD/MRM）")
A("```")
A("")
A("**先做 AD-13 与 AD-19**：前者不定，AD-14~18 五个人并行必然打不通；后者不定，训练数据来源不合法。")
A("")
A("## 五、纪律（写进流程，不靠自觉）")
A("")
A("1. 每条感知/建图/定位任务必须同时给出「用了什么数据、什么硬件、什么时延」，缺一项按未完成处理。")
A("2. 禁止用合成数据的结果宣称感知或建图能力；所有精度指标必须标注数据来源。")
A("3. 任何情况下「不确定就停」优先于「猜着走」，这条要落在代码 default 分支里。")
A("4. 对外不得出现「已支持无图 L4」，只能写路线与已验证边界。")

out = TEAM / "DELIVERY-mapless-L4-2026-12-25.md"
out.write_text("\n".join(L), encoding="utf-8")
done = sum(1 for tid in IDS if next((x for x in b["tasks"] if x["id"] == tid), {}).get("status") == "done")
print(f"已生成 {out}（{len(chr(10).join(L))} 字），完成 {done}/8")