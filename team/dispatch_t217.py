# -*- coding: utf-8 -*-
"""派 T217：任务边界 + 两阶段训练 + 真 BWT/FWT 测量。

背景：T212 已定位三个根因，其中两条主控已修并提交（96ad8cc）：
  1) 回放配置键路径（嵌套 curriculum 被忽略 → replay_ratio 恒 0）；
  2) retention 集取训练集最短 1/4（量的是拟合度不是遗忘）。
剩下第三条「没有任务边界」是真活，单独派单。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
P = TEAM / "board.json"
AM = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")

shutil.copy(P, P.with_suffix(".json.bak-t217-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
b = json.load(open(P, encoding="utf-8"))

detail = (
    "【已修，不要再动】主控已在 `amika_ng/selfmodel/train.py` 提交 96ad8cc：\n"
    "· replay_ratio / snapshot_steps 现在兼容 `training.curriculum.*` 嵌套写法（原来只读 training 顶层，"
    "所以 growth 的 curriculum_hint 塞进去等于没开回放）；\n"
    "· retention_pairs 默认改用留出集 val_pairs，meta 新增 `retention_source=holdout_val`（原先是训练集最短 1/4）。\n"
    "实测：嵌套 curriculum 跑 40 步 → stages=3 / replay_ratio=0.25 / replay_batches=26 / snapshots=4，PASS。\n\n"
    "【要做的·真活】单阶段训练测不出真遗忘，因为 retention 与 val 同源。需要引入任务边界：\n"
    "1) 任务切分：`corpus_stats()` 天然有四组 seed 133 / multilingual 160 / multimodal 98 / domain 43，"
    "按组定义 T1..T4，并给出每条样本打 task 标签的代码位置（哪个函数、改哪几行）；\n"
    "2) 两阶段协议：阶段1 只训 T1+T2 → 存 ckpt-A；阶段2 训 T3+T4（开回放）→ 存 ckpt-B；"
    "在 ckpt-B 上分别评 T1+T2（保持）与 T3+T4（新学）；\n"
    "3) 指标：BWT = mean(acc_T1T2@B) − mean(acc_T1T2@A)，forgetting = mean(max_acc − acc@B)，"
    "并说明每个任务用多少样本、什么算通过（top1 精确匹配还是 token 级）；\n"
    "4) 消融：同一协议下 replay_ratio ∈ {0, 0.15, 0.25} 三档，给出预期曲线形状与"
    "「回放有效」的判据（如 forgetting 至少降一半）；\n"
    "5) 指出 val_pairs 与 retention 解耦方案：两阶段下 retention 用阶段1 的留出集，val 用阶段2 的。\n\n"
    "【验收】给出可跑的协议脚本接口 + 一个 SKIP 安全的单测（样本不足时 skip 而非报错）+ "
    "一张「阶段×任务」准确率矩阵的 JSON schema。\n"
    "【风险】改任务切分会影响历史 run 的可比性，需在 meta 里记 task_split 版本号。\n\n"
    "【材料】仓库根 %s；关键文件 amika_ng/selfmodel/train.py（334-360 行是 curriculum 解析，"
    "已改）、amika_ng/selfmodel/corpus.py（corpus_stats）、amika_ng/selfmodel/growth.py（curriculum_hint）。" % AM
)

b["tasks"].append({
    "id": "T217",
    "title": "P1-4 任务边界与两阶段训练：把「真遗忘」测出来",
    "owner": "yanzhou", "status": "pending", "priority": 1, "mode": "text",
    "scope": "amika-ng", "detail": detail,
    "created": datetime.now().strftime("%Y-%m-%d %H:%M"), "by": "main",
    "attach": str(AM / "amika_ng" / "selfmodel"),
})
b["next_id"] = 218
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("已派 T217 → yanzhou；看板总数", len(b["tasks"]))