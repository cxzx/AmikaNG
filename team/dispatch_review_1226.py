# -*- coding: utf-8 -*-
"""派 2026-12-26 优化评议与落实单（5 条）。

材料在 team/inbox/2026-12-26-优化评议/：
  00-评议包-主控提案.md                  ← 主控提案（A/B/C/D + 启动项报错诊断）
  两份Agent文档-全文通读报告与落点.md
  raw-doc1-agent实战笔记V2.txt
  raw-doc2-Agent手册.txt
  自动驾驶系统方案-技术拆解与AutoDriveOS判据.md
"""
import collections
import json
import shutil
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
P = TEAM / "board.json"
INBOX = TEAM / "inbox" / "2026-12-26-优化评议"
AM = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")

shutil.copy(P, P.with_name("board.json.bak-review-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
b = json.load(open(P, encoding="utf-8"))
modes = collections.Counter(x.get("mode") for x in b["tasks"])
print("现有 mode 分布：", dict(modes))

# 已经派过就不重复派（幂等）
have = {x.get("title", "")[:24] for x in b["tasks"]}
plan = []
# 占位符统一替换，避免 % 格式化与正文里的 50% 冲突


plan.append(dict(
    owner="mingshu", mode="text", priority=1,
    title="评议：上下文与并发优化提案（A/B/C/D + 启动项报错）",
    detail=(
        "【评议对象】`{INBOX}\\00-评议包-主控提案.md`（另附 4 份材料，同目录）。\n\n"
        "【要求】主席评议，不许只回\"同意\"。逐条回答提案包第 7 节 10 个问题，每条给：采纳/否决/改法，"
        "并写明依据（引用材料章节或本机实测数据）。特别要做的三件事：\n"
        "1) 对 B3（15s 首 token）和 A1（2000 token 阈值）先给实测口径再定数，禁止拍数字；\n"
        "2) 检查提案 D 六条与现有 `team/egress_guard.py`、`team/channel_health.py` 的冲突点；\n"
        "3) 对\"Multi-Agent 不一定优于单 Agent\"给结论：要不要做对照实验、由谁做。\n\n"
        "【产出】`team/docs/REVIEW-2026-12-26-优化提案-评议结论.md`，含一张\"提案号→采纳/否决/改法→owner→验收\"表，"
        "以及被否决项的理由。\n"
        "【风险】否决任何一条必须给出替代方案，否则按\"暂缓\"处理而不是否决。"
    ),
))

plan.append(dict(
    owner="moyan", mode="text", priority=1,
    title="落实 A：上下文瘦身（工具结果 Offload + 前缀稳定 + run_contract）",
    detail=(
        "【材料】`{INBOX}\\00-评议包-主控提案.md` 第 2 节；理论出处见同目录两份 Agent 文档报告"
        "（工具结果 Offload、Context Assembler 四层装配、run_contract）。\n\n"
        "【要做】\n"
        "1) Offload：超过阈值的工具结果落盘 `traces/offload/<trace_id>/<step>.txt`，上下文只留 200 字摘要 + 句柄；"
        "给出\"哪些工具禁止 Offload\"的例外清单（规划器/写文件/终端等）；取用接口要能按行号范围读片段。\n"
        "2) 前缀稳定：装配顺序固定 system→工具 schema→职责池→动态；把时间戳/随机 ID/会话态全部后置；"
        "写一个单测，断言两次不同 run 的 system+schema 字节完全一致。\n"
        "3) run_contract：goal/allowed_actions/state/stop_condition/max_steps/budget/trace_id 落盘；"
        "按岗位或任务类型只下发允许的动作子集（顺带缓解本地 1.5B 选不准工具）。\n\n"
        "【验收】拿 T551 同类长任务改前后复跑，给出 prompt_tokens 总量对比与结果正确性对比；"
        "token 降幅目标 ≥50% 且不退化（达不到就如实写实测值，不许修饰）。\n"
        "【约束】只改 DSH/网关侧调用链，不动成员 prompt 语义；每次改动带可回滚点。"
    ),
))

plan.append(dict(
    owner="changeng", mode="text", priority=1,
    title="落实 B+D：通道调度（队列/熔断/首token超时）+ DeepSeek 登录策略",
    detail=(
        "【材料】`{INBOX}\\00-评议包-主控提案.md` 第 3、5 节。\n\n"
        "【B 部分】\n"
        "1) 单队列三优先级（P0 交互 / P1 定时 / P2 批处理），P2 并发恒 ≤2，始终给 P0 留一条空通道；\n"
        "2) 通道池 + 熔断 + 半开：copilot 主 / deepseekmc 备 / 本地 llama 兜底，429·5xx 立即降级不重试等待；\n"
        "3) 交互请求强制流式，首 token 超时判死降级（阈值先实测 copilot P50 再定，不许拍 15s 直接上线）；\n"
        "4) 长任务拆 sub-step 落 `state.json` 断点续跑；5) 补单/重派加幂等键。\n"
        "先做一件事：压测 copilot 同账号并发上限并写数字进报告——这是全组归因的前提。\n\n"
        "【D 部分】没有 API key。按优先级核实：①`muchenyun` 中转里是否有 deepseek 系模型（有就直接接，0 注册 0 登录）；"
        "②否则把 deepseek-web 移出主链路（纯配置，立即生效）；③官方 key 当前办不了（platform 登录同样要短信码）。\n"
        "若保留网页通道，六条全部落进 `docs/dsweb-session-policy.md`：固定 user-data-dir / 固定出口 IP / "
        "6–12h 首页级轻量保活 / 禁多端并发 / 不清 cookie / 登录态快照备份并演练一次回滚。\n\n"
        "【验收】压测报告（交互 P95 首 token 延迟、降级触发次数、同账号并发上限）+ 策略文档 + 快照回滚演练记录。\n"
        "不得声称\"并发问题已解决\"，除非有实测数字支撑。"
    ),
))

plan.append(dict(
    owner="m13", mode="text", priority=1,
    title="落实 C：内存硬约束（Job Object）+ 单例换出 + 启动项报错复核",
    detail=(
        "【材料】`{INBOX}\\00-评议包-主控提案.md` 第 4、6 节。\n\n"
        "【C 部分】\n"
        "1) 本地模型实例创建时即放入 Job Object，设 `ProcessMemoryLimit` 与 `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`；"
        "1.5B 与 0.5B 各给一个上限值并说明依据；\n"
        "2) 单例 + LRU 换出：切换模型先卸载再加载，禁止两个 gguf 同时驻留；\n"
        "3) mmap 不锁页（不开 mlock）；4) 兜底 ctx 限 2k–4k；5) 成员空闲休眠（序列化到盘再释放进程）。\n\n"
        "【注入测试】父进程被强杀后子进程必须随之消失；连跑 3 轮\"加载→推理→退出\"后 llama 进程数必须回到 0。\n\n"
        "【第 6 节·复核】开局报错：`Startup\\AmikaNG-Gateway.vbs` 行 17 代码 80072EFD 源 msxml6.dll。"
        "主控已先行把探活从 MSXML 改成 netstat 查 5800 LISTENING（`team/ops/AmikaNG-Gateway.vbs`，已替换并试跑 exit=0）。"
        "你要做：复核该改法、验证\"网关未运行时能拉起 / 已运行时正确退出不产生第二实例\"，并写进 `docs/` 留档。\n\n"
        "【验收】注入测试日志 + 进程数为 0 的截图/输出 + 启动项验证记录。"
    ),
))

plan.append(dict(
    owner="yanwei", mode="text", priority=2,
    title="对照实验：单 Agent vs 三人开会（成本×质量双指标）",
    detail=(
        "【材料】两份 Agent 文档报告里\"Multi-Agent 不一定优于单 Agent\"一条（`{INBOX}` 同目录）。\n\n"
        "【设计】选 3 个真实任务（一个写文档、一个改代码、一个排查），每组跑两种配置：\n"
        "  A) 单 agent 一轮完成；B) 三人开会（提案+critic+裁决）；C) 折中：一个写 + 一个 critic 只挑错。\n"
        "记录：总 token、耗时、人工可判质量分（用同一评分表，不许自评）。\n\n"
        "【判据】若 B 相对 A 的质量提升 <10% 而 token 涨 >2 倍，则建议会议只保留\"一写一挑错\"。\n"
        "【验收】`team/out/single-vs-multi-agent-20261226.md`：一张配置×指标的对比表 + 结论 + 对编制/会议制度的建议。\n"
        "【约束】用现有模型档位，不要为此单独买算力。"
    ),
))

for _p in plan:
    _p["detail"] = _p["detail"].replace("{INBOX}", str(INBOX))

added = []
nid = b.get("next_id", 582)
for p in plan:
    if p["title"][:24] in have:
        print("跳过（已存在）：", p["title"])
        continue
    tid = "T%d" % nid
    nid += 1
    b["tasks"].append({
        "id": tid, "title": p["title"], "owner": p["owner"], "status": "pending",
        "priority": p["priority"], "mode": p["mode"], "scope": "amika-ng",
        "detail": p["detail"],
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"), "by": "main",
        "attach": str(INBOX),
    })
    added.append((tid, p["owner"], p["title"]))

b["next_id"] = nid
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("已派：")
for t in added:
    print("  ", t[0], "→", t[1], "|", t[2])
print("看板总数", len(b["tasks"]), "next_id", b["next_id"])