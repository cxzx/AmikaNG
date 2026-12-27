# -*- coding: utf-8 -*-
"""派单：训练线 5 条（P0 GPU 训练、P0 held-out 评测集、P1 回放修复、P1 人形复测、P1 训练值守）。

依据（2026-12-25 实测）：
  · 所有训练最后一次活动停在 12-23 15:52，12-24 / 12-25 两天零训练；
  · 全部训练日志结尾都是 "device": "cpu"；
  · capability 记忆型评测 92.12%（495 过 456），换数据 cap_v2 掉到 21.21%；
  · coding 1500 步 pass@1 = 10%（10 过 1）；
  · growth_ledger 三条全 passed=false，旧任务保持率 0.281 → 0.0。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
P = TEAM / "board.json"
K = Path(r"C:\Users\Terry\DoubaoWork\kaggle_publish")
AM = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")
OS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\os-src\AutoDriveOS")

shutil.copy(P, P.with_suffix(".json.bak-train-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
b = json.load(open(P, encoding="utf-8"))

TAIL = (
    "\n\n【交付形态】不要贴整文件代码，不要因看不到文件而 blocked。给四段："
    "1) 定位（哪个文件/哪段逻辑，为什么）2) 改法（关键函数签名与参数）"
    "3) 验收（可跑命令 + 期望输出，含指标阈值）4) 风险（对已有训练与评测的影响）。"
    "材料不足就写「需要主控提供 X」，不要空转。"
)

TASKS = [
    # ---------- P0-1 GPU 训练落地 ----------
    ("T210", "P0-1 训练上 GPU：capability 主线迁到 Kaggle T4 跑 5 万步", "changeng", 1,
     f"【现状证据】{K / 'capability_tiny' / 'train_hard_21000.log'} 结尾是 "
     "`{\"done\": true, \"steps\": 21000, \"best_gate\": 0.2211, \"device\": \"cpu\"}`；"
     f"{K / 'p1_train_gpu.py'} 存在但目录里 0 MB 产物，说明 GPU 路线写了没跑通。\n"
     "【要做的】(1) 审计现有 kit（amika-ng-p1-kit/train.py）在 GPU 上跑不起来的原因，逐条列出"
     "（设备选择、bfloat16、显存、dataloader 等）；(2) 给出 GPU 版训练脚本的改造点与关键参数"
     "（batch、grad_accum、amp、checkpoint 间隔）；(3) 给出 Kaggle 上的提交与监控命令，"
     "以及在 T4 16GB 上 5 万步的预计耗时与显存占用估算。\n"
     "【验收】脚本能在 CUDA 上打印 `device=cuda` 并完成 ≥200 步不 OOM；给出日志片段格式。",
     str(K / "amika-ng-p1-kit")),

    # ---------- P0-2 held-out 评测集 ----------
    ("T211", "P0-2 建独立 held-out 评测集，拿一个可对外的真实基线", "bailu", 1,
     f"【现状证据】{K / 'capability_tiny' / 'capability_knowledge_eval_21000.json'} 报 92.12%（495 过 456），"
     f"但 {K / 'cap_v2' / 'capability_knowledge_eval_3000.json'} 只有 21.21%（495 过 105）——"
     "同一套题同源，高准确率是记忆不是泛化。\n"
     "【要做的】(1) 设计 held-out 集的构造规则：与训练语料零重叠（给出可执行的去重判据，"
     "如字符 n-gram Jaccard 阈值 + 名称精确匹配）；(2) 题目来源与配比（能力名/描述/分类三类各多少，"
     "覆盖 12 个能力类别）；(3) 评分口径：什么算通过，desc_from_name 的二元组召回阈值怎么定；"
     "(4) 给出评测脚本的接口与输出 schema（含 n/passed/accuracy/by_kind/by_category）。\n"
     "【验收】给出 200+ 题的评测集规格 + 一份可跑的评测命令；明确写出「这套题不参与训练」的落地方式。",
     str(K / "capability_tiny" / "corpus")),

    # ---------- P1-1 回放修复 ----------
    ("T212", "P1-1 修回放机制：旧任务保持率从 0 救回 ≥0.6", "yanzhou", 1,
     f"【现状证据】{AM / 'experiments' / 'eval_runs' / 'growth_ledger' / 'growth_ledger.json'} 三条记录全 false："
     "A_selflm BWT +0.0107、B_latent −0.0130、C_latent_v3 −0.0226，"
     "retention 列全部从 0.28125 掉到 0.0。配置里 `replay_ratio=0.25 / replay_batches=26` 存在但没起作用。\n"
     "【要做的】(1) 诊断回放为什么没生效：是样本池没按任务分组、还是回放批次被主损失淹没、"
     "还是回放样本与当前任务同分布（等于没回放）；(2) 给出修复方案：按任务配额采样、"
     "回放损失加权、任务边界显式记录；(3) 给出保持率的计算口径（retention 任务怎么构造、"
     "什么阈值算通过）。\n"
     "【验收】改法要能让「旧任务保持率 ≥0.6 且 BWT ≥ -0.01」成为可测断言；给出对比实验设计（修前/修后）。",
     str(AM / "experiments")),

    # ---------- P1-2 人形复测 ----------
    ("T213", "P1-2 人形策略复测：把「1.8s 跌倒」变成可对照的数字", "xuanpu", 2,
     f"【现状证据】{OS / 'src' / 'humanoid' / 'policy' / 'walk_ppo_residual_v4.zip'} 559 KB，"
     "时间 2026-12-19 13:16，此后 6 天没有任何新策略或评测 json；"
     "`src/humanoid/` 下只有代码（train_walk.py / eval_walk.py / gait_controller.py），无 checkpoint 记录、无评测结果文件。\n"
     "【要做的】(1) 给出 eval_walk.py 的评测口径：走多久算成功、速度/抬脚高度/漂移怎么量、"
     "跌倒怎么判定；(2) 给出一次完整复测的执行步骤与输出格式（JSON 字段）；"
     "(3) 基于现有 PPO 160k 步策略与 CPG 控制器的已知结果（1.8s 跌倒、0.080 m/s、抬脚 1.4 cm），"
     "指出下一步最该调的三件事（奖励项、观测项、控制频率）。\n"
     "【验收】给出可跑的评测命令 + 期望的 JSON 结构；不许编造没测过的数字。",
     str(OS / "src" / "humanoid")),

    # ---------- P1-3 训练值守 ----------
    ("T214", "P1-3 训练值守：不许再出现「停两天没人知道」", "moyan", 1,
     f"【现状证据】所有训练最后一次活动 12-23 15:52，12-24、12-25 零训练；"
     f"同期 {K} 下 20+ 个训练目录没有一个守护/告警机制。\n"
     "【要做的】(1) 给出训练心跳方案：每个训练进程定期写 heartbeat 文件（含 step/loss/epoch 时间戳），"
     "超过 N 分钟没更新即视为 stalled；(2) 给出告警落地方式（写日志 + 在团队看板生成一条 blocked 任务 + 可选 webhook）；"
     "(3) 给出「训练任务登记表」字段：任务名、目标步数、启动时间、预计完成、状态，"
     "让任何人一眼看出哪条线停了。\n"
     "【验收】给出文件格式、阈值建议、检测脚本签名；明确「无 GPU 时也要能检测到未启动」。",
     str(K)),
]

for tid, title, owner, pr, detail, attach in TASKS:
    item = {
        "id": tid, "title": title, "owner": owner, "status": "pending",
        "priority": pr, "mode": "text", "scope": "amika-ng",
        "detail": detail + TAIL,
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "by": "main",
    }
    if attach:
        item["attach"] = attach
    b["tasks"].append(item)

b["next_id"] = max(b["next_id"], 215)
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("已派单:", [t[0] for t in TASKS])
print("看板总数:", len(b["tasks"]))