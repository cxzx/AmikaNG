# -*- coding: utf-8 -*-
"""派 2 条「权限实证」任务：让成员自己用 train/shell 通道真干活，正文贴真实输出。

已改（orchestrator.py）：
  · run_shell 按命令类别校验 perms（只读 git 放行，写 git 要 git，pytest 要 code，训练脚本要 train）
  · 新增 run_train + [[train:]] 长任务通道（train 权限，后台起、回 pid 与日志路径）
  · mode=code 的任务若 owner 无 code 权限，自动降级 text 并在看板记 perm_note
  · 成员提示新增 exec_perm_line：逐条告诉成员自己能干什么、怎么触发
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
P = TEAM / "board.json"
AM = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")

shutil.copy(P, P.with_suffix(".json.bak-perm-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
b = json.load(open(P, encoding="utf-8"))

TASKS = [
    ("T218", "权限实证·训练：你自己起一次训练，把 pid 和日志贴回来", "yanzhou", 1,
     "【背景】老板把执行权下放给你了。调度器新增 `[[train:命令]]` 长任务通道：后台启动、立刻返回 pid 与日志路径，"
     "超过 240 秒的活必须用它，不要用 shell（会超时被杀）。\n\n"
     "【你要做的】在你的回复里写这一行（调度器会真的执行，不要只描述）：\n"
     "`[[train:python experiments/_verify_replay_nested.py]]`\n\n"
     "执行后你会拿到 pid、状态、日志路径和日志尾部。然后把下面四项原样贴回：\n"
     "1) pid 是多少、状态是「运行中」还是「已退出」；\n"
     "2) 日志里 `[selfmodel] 开始训练` 那行原文；\n"
     "3) 日志里最后出现的 step 行；\n"
     "4) 这次训练用的 device 是 cpu 还是 cuda（从日志或 meta 判断）。\n\n"
     "如果你拿不到这些输出，就说明通道没通，直接写「通道未通 + 你看到的原文」，不要编。\n\n"
     "【顺带判断】这条实验是 40 步、约 110 秒。按这个速率外推，5 万步在本机 CPU 上要多久？"
     "这个数字决定了 T215 的 GPU 方案值不值得等。\n\n"
     "【验收】四项都有真实数字，且第 4 项明确写了 device。",
     str(AM)),

    ("T219", "权限实证·回归：你自己跑一遍测试，给出预存失败清单", "bailu", 1,
     "【背景】你已有 code 权限，可以自己跑命令和测试，不用等人代跑。用 `[[shell:命令]]` 触发，单条上限 240 秒。\n\n"
     "【你要做的】在回复里写这两行（调度器会真的执行）：\n"
     "`[[shell:pytest tests/test_features_022.py tests/test_selfmodel_coding_eval.py -q -k \"image_condition or text_only or multimodal_v022 or roundtrip_keeps_spaces\"]]`\n"
     "`[[shell:git log --oneline -3]]`\n\n"
     "然后把结果整理成三件事：\n"
     "1) 通过的条数 / 失败的条数 / 跳过的条数，原样贴 pytest 的 summary 行；\n"
     "2) 四个失败用例的完整名字，逐条判断：是预存问题还是最近改动引入的"
     "（提示：主控在 96ad8cc 只改了 curriculum 解析与 retention 集，可用 `git show --stat 96ad8cc` 核对改动范围）；\n"
     "3) 对每个预存失败，给出「该谁修 + 一句话修法」，标题前加 `@对方名字`，PMO 会转派。\n\n"
     "【红线】不许把没跑的测试写成通过。拿不到输出就写「通道未通」并贴原始报错。\n\n"
     "【验收】summary 行原样出现 + 四个失败用例点名 + 每条有责任人和修法。",
     str(AM)),
]

for tid, title, owner, pr, detail, attach in TASKS:
    b["tasks"].append({
        "id": tid, "title": title, "owner": owner, "status": "pending",
        "priority": pr, "mode": "text", "scope": "amika-ng",
        "detail": detail, "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "by": "main", "attach": attach,
    })
b["next_id"] = 220
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("已派:", [t[0] for t in TASKS], "总数", len(b["tasks"]))