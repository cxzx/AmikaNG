# -*- coding: utf-8 -*-
"""修 board id 冲突：T210/T211 被上一批数据集台账任务占用（且有重复副本），
本轮 GPU 训练与 held-out 评测集改用 T215/T216 重派。"""
import json
import shutil
from datetime import datetime
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json")
K = Path(r"C:\Users\Terry\DoubaoWork\kaggle_publish")

shutil.copy(P, P.with_suffix(".json.bak-fixid-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
b = json.load(open(P, encoding="utf-8"))

# 1) 去重：每个 id 只留第一条
seen, keep, dropped = set(), [], []
for t in b["tasks"]:
    if t["id"] in seen:
        dropped.append((t["id"], t["title"][:30]))
        continue
    seen.add(t["id"])
    keep.append(t)
b["tasks"] = keep

TAIL = (
    "\n\n【交付形态】不要贴整文件代码，不要因看不到文件而 blocked。给四段："
    "1) 定位（哪个文件/哪段逻辑，为什么）2) 改法（关键函数签名与参数）"
    "3) 验收（可跑命令 + 期望输出，含指标阈值）4) 风险（对已有训练与评测的影响）。"
    "材料不足就写「需要主控提供 X」，不要空转。"
)

NEW = [
    ("T215", "P0-1 训练上 GPU：capability 主线迁到 Kaggle T4 跑 5 万步", "changeng", 1,
     f"【现状证据】{K / 'capability_tiny' / 'train_hard_21000.log'} 结尾是 "
     "`{\"done\": true, \"steps\": 21000, \"best_gate\": 0.2211, \"device\": \"cpu\"}`；"
     f"{K / 'p1_train_gpu.py'} 存在但目录里 0 MB 产物，说明 GPU 路线写了没跑通。\n"
     "【要做的】(1) 审计现有 kit（amika-ng-p1-kit/train.py）在 GPU 上跑不起来的原因，逐条列出"
     "（设备选择、bfloat16、显存、dataloader 等）；(2) 给出 GPU 版训练脚本的改造点与关键参数"
     "（batch、grad_accum、amp、checkpoint 间隔）；(3) 给出 Kaggle 上的提交与监控命令，"
     "以及在 T4 16GB 上 5 万步的预计耗时与显存占用估算。\n"
     "【验收】脚本能在 CUDA 上打印 `device=cuda` 并完成 ≥200 步不 OOM；给出日志片段格式。",
     str(K / "amika-ng-p1-kit")),

    ("T216", "P0-2 建独立 held-out 评测集，拿一个可对外的真实基线", "bailu", 1,
     f"【现状证据】{K / 'capability_tiny' / 'capability_knowledge_eval_21000.json'} 报 92.12%（495 过 456），"
     f"但 {K / 'cap_v2' / 'capability_knowledge_eval_3000.json'} 只有 21.21%（495 过 105）——"
     "同一套题同源，高准确率是记忆不是泛化。\n"
     "【要做的】(1) 设计 held-out 集的构造规则：与训练语料零重叠（给出可执行的去重判据，"
     "如字符 n-gram Jaccard 阈值 + 名称精确匹配）；(2) 题目来源与配比（能力名/描述/分类三类各多少，"
     "覆盖 12 个能力类别）；(3) 评分口径：什么算通过，desc_from_name 的二元组召回阈值怎么定；"
     "(4) 给出评测脚本的接口与输出 schema（含 n/passed/accuracy/by_kind/by_category）。\n"
     "【验收】给出 200+ 题的评测集规格 + 一份可跑的评测命令；明确写出「这套题不参与训练」的落地方式。",
     str(K / "capability_tiny" / "corpus")),
]

for tid, title, owner, pr, detail, attach in NEW:
    b["tasks"].append({
        "id": tid, "title": title, "owner": owner, "status": "pending",
        "priority": pr, "mode": "text", "scope": "amika-ng",
        "detail": detail + TAIL,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "by": "main", "attach": attach,
    })

b["next_id"] = 217
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("删除重复:", dropped)
print("新派:", [t[0] for t in NEW])
print("看板总数:", len(b["tasks"]))