# -*- coding: utf-8 -*-
"""派单：无图 L4 主线（ADR-008 / AD-13 ~ AD-20）。

用户 2026-12-25 明确要求：AutoDrive OS 需要支持无图 L4 自动驾驶。
已落 docs/ADR-008-mapless-l4.md 与 TASKS.md 的 P0-新段，这里把 8 条派给团队。

owner 一律用成员 id（写花名会 SystemExit）；mode=text（团队当前走方案制最稳）；
attach 挂上真实源码目录，让模型能看到现状而不是凭空设计。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
SRC = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\os-src\AutoDriveOS")
P = TEAM / "board.json"
shutil.copy(P, P.with_suffix(".json.bak-mapless-" + datetime.now().strftime("%Y%m%d-%H%M%S")))

b = json.load(open(P, encoding="utf-8"))

TASKS = [
    ("T202", "AD-13 无图五层接口契约（AD-14~18 的前置）", "changeng", 1,
     f"依据：{SRC / 'docs' / 'ADR-008-mapless-l4.md'}（无图 L4 架构决策）与 TASKS.md 的 AD-13。\n"
     "现状：仓库里没有 perceive/online_map/locate/plan/safety 任何一个包，l2/ 只吃手工合成 BEV。\n"
     "要做：定义五个包的接口契约——输入输出消息字段、时间戳语义（采集/发布/延迟）、健康度字段、"
     "坐标系约定（map/odom/base_link 及 tf 链）、消息走 adipc 总线的 topic 命名。\n"
     "交付：一份 docs/IFACE-mapless.md 的完整内容 + 一个 src/perceive/iface.py 的骨架（含数据类与默认值）。",
     str(SRC / "src" / "l2")),
    ("T203", "AD-14 感知最小闭环：相机 → BEV → 占据", "xuanpu", 1,
     f"依据：{SRC / 'docs' / 'ADR-008-mapless-l4.md'} 第 3、4 节；TASKS.md AD-14。\n"
     "现状证据（下面 attach 的源码里能直接看到）：l2/data.py 的 8 通道 BEV 是手工画出来的（可行驶区/车道线/"
     "路线走廊/前车/曲率标量），l2/model.py 输入 8×16×16，不是从图像算出来的。\n"
     "要做：给出从多相机图像到 BEV 特征、再到 3D 占据的最小实现方案——网络结构（视锥投影 + 可变形注意力聚合）、"
     "训练数据从哪来、如何在 x86 上先跑通、int8 量化后的算力预算。\n"
     "交付：改法要具体到模块与函数签名；验收要给可跑命令与期望输出（含单帧时延）。禁止用合成数据冒充感知能力。",
     str(SRC / "src" / "l2")),
    ("T204", "AD-15 在线建图：BEV 语义 → 矢量化车道 → 跨帧融合", "yanzhou", 1,
     "依据：ADR-008 第 3 节 online_map 层、第 4 节 P1；TASKS.md AD-15。\n"
     "要做：给出在线建图管线设计——BEV 语义栅格 → 骨架提取 → 折线拟合 → 拓扑拼接（lane graph），"
     "跨帧用位姿做局部地图缓存与回环；输出与 lanelet2 轻量格式兼容以便回退有图模式。\n"
     "交付：模块划分、关键函数签名、精度指标怎么算（lane 精确率/召回率、100m 拓扑连通率）、验收命令。",
     str(SRC / "src" / "bridge")),
    ("T205", "AD-16 无图定位：VIO + ESKF 融合", "changeng", 1,
     "依据：ADR-008 第 3 节 locate 层、第 4 节 P2；TASKS.md AD-16。\n"
     "要做：视觉惯性里程计 + ESKF（GNSS/IMU/轮速）融合的工程方案；无图时以 SLAM 为主、GNSS 给全局锚点、"
     "道路结构给横向约束；GNSS 丢星 30s 的退化处理；定位协方差如何进健康度并驱动降级。\n"
     "交付：状态量定义、观测模型、异常处理、ATE/RPE 的评测方法与验收命令。",
     str(SRC / "src" / "adipc")),
    ("T206", "AD-17 规划层：在线 lane graph 上的行为决策与轨迹优化", "moyan", 1,
     "依据：ADR-008 第 3 节 plan 层、ADR-006（端到端只做候选）、TASKS.md AD-17。\n"
     "现状：l2 直接回归轨迹，route 是外部给的 13 维向量，没有行为层。\n"
     "要做：路由（标清导航路网 + 在线 lane graph 修正）→ 行为（跟车/变道/路口/让行）→ 安全走廊 → 轨迹优化"
     "（动力学与舒适性约束）；端到端候选与规划轨迹冲突时由 selector 仲裁、冲突默认都不用。\n"
     "交付：状态机与接口、每个行为的触发条件、验收场景表与命令。",
     str(SRC / "src" / "bridge")),
    ("T207", "AD-18 ODD 监测与 MRM（安全底线）", "bailu", 1,
     "依据：ADR-008 第 5 节 ODD 与边界、第 3 节 safety 层；TASKS.md AD-18。\n"
     "要做：ODD 判定输入（感知置信度、定位协方差、在线地图新鲜度、天气/时段）→ 状态机（ODD 内/边缘/外）"
     "→ 降级为 L2 → 请求接管 → 超时 MRM 靠边停；配套用例表，越界必须 100% 触发。\n"
     "交付：状态机图 + 转移条件 + 用例表（每条给触发条件与期望动作）+ 可跑的单元测试骨架。\n"
     "纪律：默认分支必须是「不确定就停」，不能是「猜着走」。",
     str(SRC / "src" / "bridge")),
    ("T208", "AD-19 真实数据集与许可证台账", "yanzhou", 2,
     f"依据：{SRC / 'docs' / 'ADR-008-mapless-l4.md'} 第 7 节风险第 1 条；TASKS.md AD-19。\n"
     "要做：给出 docs/DATASETS.md 的完整内容——数据集名、发布方、许可证、体积、用途（感知/建图/定位/规划）、"
     "是否需申请、能否商用、样例下载命令。覆盖 nuScenes、Argoverse 2、Waymo Open、KITTI、以及可商用的替代项。\n"
     "纪律：许可不明的一律标「不可商用」，不许含糊。",
     ""),
    ("T209", "AD-20 无图能力对外口径", "songjian", 2,
     f"依据：{SRC / 'docs' / 'ADR-008-mapless-l4.md'} 全文；TASKS.md AD-20。\n"
     "要做：给 README.md 与 ARCHITECTURE.md 增「无图 L4」章节的**完整可粘贴文本**——当前能力等级（P0 都还没到）、"
     "已具备与未具备的分层表、l2/ 明确标注为「合成数据基线、非 L4 能力」、四域各自的无图含义。\n"
     "纪律：不得出现「已支持无图 L4」这类表述，只能写路线与已验证边界。",
     ""),
]

TAIL = (
    "\n\n【交付形态】不要贴整文件代码，也不要因为看不到完整文件而 blocked。产出四段即可："
    "1) 定位（改/建哪个文件、哪个接口，为什么）2) 方案（关键函数签名与数据结构）"
    "3) 验收（可跑命令与期望输出）4) 风险（与四域、与现有 l2/bridge 的冲突点）。"
    "材料不足就明确写「需要主控提供 X」，不要空转。"
)

for tid, title, owner, pr, detail, attach in TASKS:
    item = {
        "id": tid, "title": title, "owner": owner, "status": "pending",
        "priority": pr, "mode": "text", "scope": "autodrive-os",
        "detail": detail + TAIL,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "by": "main",
    }
    if attach:
        item["attach"] = attach
    b["tasks"].append(item)

b["next_id"] = max(b["next_id"], 210)
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("已派单:", [t[0] for t in TASKS])
print("看板总数:", len(b["tasks"]))