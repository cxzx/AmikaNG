# -*- coding: utf-8 -*-
"""2026-12-26 第二批：把 anthropics 组织扫描并入已有派单，并补两张新单。

材料新增：team/inbox/2026-12-26-优化评议/01-anthropics-org-全景扫描.md
不覆盖原 detail，只在末尾追加「补充材料」段，便于回溯。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
P = TEAM / "board.json"
INBOX = TEAM / "inbox" / "2026-12-26-优化评议"
SCAN = INBOX / "01-anthropics-org-全景扫描.md"

shutil.copy(P, P.with_name("board.json.bak-scan-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
b = json.load(open(P, encoding="utf-8"))
tasks = {x["id"]: x for x in b["tasks"]}
MARK = "【补充 2026-12-26·anthropics 组织扫描】"

def append(tid, text):
    t = tasks.get(tid)
    if not t:
        print("缺任务", tid); return
    if MARK in (t.get("detail") or ""):
        print("已追加过", tid); return
    t["detail"] = (t.get("detail") or "") + "\n\n" + MARK + "\n" + text
    print("已追加", tid, "→", t["title"][:26])

append("T582", (
    "新增评议材料：`{SCAN}`（125 个仓库全量扫描，含 12 个相关仓库逐个核对 README）。\n"
    "评议时请把这篇的结论并进你的采纳表，特别是三条纠正：\n"
    "1) `evals` 是 2024 年旧库，不得当作现评测标准；\n"
    "2) `sandbox-runtime` 无 Windows 后端，Windows 等价方案是 Job Object + AppContainer + WFP，不能只说\"用 srt\"；\n"
    "3) `single-agent-loop-kit`/`cwc-long-running-agents`/`oncall-kit` 均为 Not maintained，只借思想不引依赖。\n"
    "另请评估：`honeytokens`（推理 hook 埋蜜标记追数据外流）是否可用于\"插件数据被模型带离本地\"这个老 bug。"
    .replace("{SCAN}", str(SCAN))
))

append("T585", (
    "按扫描结论，把 C 提案从\"只做内存上限\"扩成两层：\n"
    "1) **Job Object**：ProcessMemoryLimit + KILL_ON_JOB_CLOSE（原计划不变）；\n"
    "2) **隔离层**：参考 `anthropics/sandbox-runtime` 的设计（文件系统受限 + 网络走代理白名单），"
    "但注意它没有 Windows 后端，Windows 侧用 AppContainer（文件/注册表隔离）+ WFP 过滤实现最小可用版。\n"
    "验收加一条：注入一次\"子进程尝试写仓库外目录\"与\"子进程尝试直连外网\"，两条都必须被拦住并留日志。\n"
    "材料：`{SCAN}` 第 1 节④。" .replace("{SCAN}", str(SCAN))
))

append("T586", (
    "你的判据要改，不许再用\"质量提升 <10% 就砍\"这种拍脑袋阈值。\n"
    "按 `anthropics/single-agent-loop-kit` 的口径：**同一套 eval，改前改后各打一次分，分数不降才允许合并/砍人**。\n"
    "另外参考 `anthropics/multi-agent-political-economy`（五个多 Agent 仿真实验，含控制组/干预组与 prompt），"
    "借它的实验设计，不要再自己发明。\n"
    "材料：`{SCAN}` 第 1 节①⑨。" .replace("{SCAN}", str(SCAN))
))

new_plan = [
    dict(owner="bailu", priority=1,
         title="trace schema 与评测指标：按 Anthropic 遥测口径定下来（补 T542）",
         detail=(
             "【背景】`trace_eval` 至今没有一条真实 trace，T542（trace 落盘）未完成；而我们把优化效果说清楚全靠它。\n\n"
             "【参照】`anthropics/claude-code-monitoring-guide`（Prometheus + OpenTelemetry 遥测、成本分析、"
             "生产力与 ROI 指标定义）。材料：`{SCAN}` 第 1 节③。\n\n"
             "【要做】\n"
             "1) 定 `trace` 字段 schema（每轮至少：trace_id/任务号/成员/模型/档位、prompt_tokens、completion_tokens、"
             "耗时、工具名与参数摘要、成功/失败与失败原因、折算成本、是否降级、是否命中缓存）；\n"
             "2) 明确与 OpenTelemetry 语义的映射（哪些字段对应 span attribute），保证以后能接 Prometheus；\n"
             "3) 落盘格式与轮转策略（jsonl + 按日切分），单文件上限与磁盘水位保护；\n"
             "4) 从现有 logs/usage.jsonl 与 journal.jsonl 回填出**至少 1 条真实 trace**，证明链路通；\n"
             "5) 给出 3 个可直接算的指标：每任务成本、每任务 token、降级率。\n\n"
             "【验收】schema 文档 + 回填打印样例（真数据，不许造）+ 单测。\n"
             "【约束】不得改动现有 usage.jsonl 格式，只新增。" .replace("{SCAN}", str(SCAN))
         )),
    dict(owner="songjian", priority=2,
         title="技能格式合规审计：对齐 Agent Skills 标准（agentskills.io）",
         detail=(
             "【参照】`anthropics/skills`（212k★）与标准文档 agentskills.io：Skill = 文件夹（指令 + 脚本 + 资源），"
             "带元数据、**按需动态加载**、渐进披露。材料：`{SCAN}` 第 1 节⑤。\n\n"
             "【要做】\n"
             "1) 盘点我们现有技能库（`team/skills`、DSH 侧技能目录），列出每个技能的：入口文件、元数据完整性、"
             "是否有脚本、是否有依赖声明；\n"
             "2) 出一张\"合规 / 不合规 / 需改造\"三分类表，给出每类的最小改造动作；\n"
             "3) 关键判断：我们的技能能否被第三方工具直接装载？反过来能否把自家技能导出给别人？给出结论；\n"
             "4) 若改造量小于 1 天，直接改最常用的 3 个做示范；否则只出方案不动手。\n\n"
             "【验收】`team/docs/skills-format-audit-2026-12-26.md`：盘点表 + 三分类 + 示范改造 diff（如适用）。\n"
             "【约束】不改技能语义，只改结构与元数据；改造前后各跑一次技能调用验证。" .replace("{SCAN}", str(SCAN))
         )),
]

added = []
nid = b.get("next_id", 587)
have = {x.get("title", "")[:20] for x in b["tasks"]}
for p in new_plan:
    if p["title"][:20] in have:
        print("跳过（已存在）：", p["title"]); continue
    tid = "T%d" % nid
    nid += 1
    b["tasks"].append({
        "id": tid, "title": p["title"], "owner": p["owner"], "status": "pending",
        "priority": p["priority"], "mode": "text", "scope": "amika-ng",
        "detail": p["detail"],
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"), "by": "main",
        "attach": str(INBOX),
    })
    added.append((tid, p["owner"], p["title"]))

b["next_id"] = nid
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("新派：")
for t in added:
    print("  ", t[0], "→", t[1], "|", t[2])
print("看板总数", len(b["tasks"]), "next_id", b["next_id"])