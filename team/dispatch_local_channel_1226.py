# -*- coding: utf-8 -*-
"""2026-12-26 晚：本地 DeepSeek 顶一半（15/29）后的落地任务。

老板口径：本地 deepseek 不是托底，要顶一半；沐晨云栈只占一小部分。
已落地：三槽 8091/8092/8093（chatml 模板）+ 网关 3 个 provider；
花名册 15 本地 / 10 Copilot 订阅 / 4 沐晨云栈；deepseek-web 通道停用。
下面 7 张单把「顶一半」从配置变成能验收的能力。
"""
import json
import os
import shutil
import time

TEAM = os.path.expanduser(r"~\DoubaoWork\AmikaTest\team")
BOARD = os.path.join(TEAM, "board.json")

TASKS = [
    {
        "title": "ADR：本地 1.5B 通道的分工红线（哪些活能压本地，哪些必须升级）",
        "owner": "moyan",
        "priority": 1,
        "mode": "text",
        "detail": (
            "【背景】本地 DeepSeek-R1-Distill-Qwen-1.5B（Q4_K_M）已占主模型位：15 名成员分别挂在 "
            "deepseek-local-1（8091, GPU）/ -2、-3（8092/8093, CPU）。实测：chatml 模板下指令遵循正常、"
            "输出干净，但 34 字结论耗时 10.7s（含思考 token 与 prefill），GPU 普通模板约 13.2 tok/s、CPU 约 9.7 tok/s；"
            "1.5B 不能做代码审查、不能出架构结论、不能在长上下文里保持多约束。\n\n"
            "【要写】`docs/adr/ADR-local-channel-split.md`：\n"
            "1) 白名单：任务类型 → 允许本地（分诊、拆解、摘要、清单、复盘底稿、模板化回复、日志归类）；\n"
            "2) 黑名单：必须升级（代码实现与评审、架构裁决、对外交付、法务/财务结论、评测打分、多步推理）；\n"
            "3) 升级路径与判据：本地超时（>90s）、输出为空/复读、字数不足、被评测判低分 → 升级到 code_model 或 "
            "model_fallbacks 第一条，只升一次，升级要留 trace 字段 `escalated_from`；\n"
            "4) 为什么不是「托底」：给出主模型位的准入条件（有质量基线、有升级路径、有容量数字）。\n\n"
            "【验收】ADR 落盘 + 一张「任务类型 × 通道」对照表；结论必须能让 PMO 直接拿去派单。"
        ),
    },
    {
        "title": "本地通道质量基线：30 个真实任务样本的通过率与可托付边界",
        "owner": "bailu",
        "priority": 1,
        "mode": "code",
        "detail": (
            "【要测】从 `team/board.json` 已完成任务里抽 30 条真实需求（摘要类/清单类/复盘类/分诊类各若干），"
            "分别打三个槽（http://127.0.0.1:8091|8092|8093/v1/chat/completions，model 分别 deepseek-local-1/2/3）。\n"
            "【评什么】每条按四项打分：指令遵循（是否只给结论）、事实正确（是否编造路径/命令）、完整性、可执行性；"
            "记录耗时与出词速度。\n"
            "【产出】`team/outbox/T598_quality_baseline.md` + 可复跑脚本 `team/ops/local_quality_probe.py`；"
            "给出三档结论：可托付 / 需人工复核 / 不可用，并把 30 条样本原始输出留档。\n"
            "【约束】不许只跑 3 条样本就下结论；编造事实的样本必须单独列出。"
        ),
    },
    {
        "title": "三槽并发压测：15 人排队时的真实吞吐、P95 延迟与内存峰值",
        "owner": "m13",
        "priority": 2,
        "mode": "code",
        "detail": (
            "【要测】对 8091/8092/8093 并发发起 15 个真实长度请求（prompt 约 800–2000 token，输出 200–400 token），"
            "测：单槽串行时的排队时间、三槽并行总吞吐、P50/P95 延迟、进程 RSS 与系统可用内存最低点。\n"
            "【要比】三组配置：(a) 当前 1 GPU 槽 + 2 CPU 槽；(b) 全 CPU 三槽；(c) 两槽（少一个槽换内存）。\n"
            "【产出】`team/outbox/T599_capacity.md`：每组一行结论 + 推荐配置；若 15 人排队 P95 超过 120s，"
            "必须给出「减槽/降 n_ctx/限制并发成员数」中的具体动作和理由。\n"
            "【约束】压测期间记录峰值内存，别把机器拖死；单条命令短、分批跑。"
        ),
    },
    {
        "title": "网关：本地通道失败自动升级（超时/空输出/复读 → 升一次云）",
        "owner": "changeng",
        "priority": 1,
        "mode": "code",
        "detail": (
            "【要改】`amika_ng` 网关调用链：当 provider 是 `deepseek-local-*` 时，出现以下任一情况按升级处理，"
            "升级到该成员 `model_fallbacks` 的第一条（当前是 glm-5.3-flash）：\n"
            "1) 超过 90s 未完成；2) 返回内容为空或少于 8 个字；3) 复读（同一句重复 ≥3 次）；4) HTTP 5xx/连接失败。\n"
            "升级只做一次，必须在响应里留 `escalated_from=deepseek-local-N` 与 `escalate_reason`，并写 usage.jsonl。\n"
            "【为什么】本地 1.5B 会截断、会复读、偶尔空输出；不自动升级，成员就会拿着半截结论继续干活。\n"
            "【验收】单测覆盖四种触发条件 + 不重复升级；`/v1/status` 能看到升级计数。"
        ),
    },
    {
        "title": "编制口径同步：本地 15 / Copilot 10 / 沐晨云栈 4，新成员默认通道规则",
        "owner": "zhiwei",
        "priority": 3,
        "mode": "text",
        "detail": (
            "【现状】roster.json 已重排：15 人主模型 deepseek-local-1/2/3（52%）、10 人 Copilot 订阅"
            "（claude-opus/sonnet/fable、gpt）、4 人沐晨云栈付费（changeng kimi、xinhui/zhiwei glm-5.3、zhushan glm-5.3-flash）；"
            "deepseek-web provider 已 enabled=false。\n\n"
            "【要写】`team/docs/channel-plan-20261226.md`：\n"
            "1) 三档通道的定位、成本性质（本地零边际成本 / Copilot 包月 / 沐晨云栈按量）；\n"
            "2) 新招成员默认通道规则：文字岗→本地槽，代码/架构/对外岗→Copilot，付费通道需 CTO 或 CEO 批准；\n"
            "3) 变更登记：本次 16 人模型变动逐条列表（含 deepseek-web 5 人迁出）；\n"
            "4) 复核清单：roster 中不得再出现 deepseek-web-* 作主模型或兜底。\n\n"
            "【验收】文档落盘 + 一条命令能查当前分布（脚本或说明）。"
        ),
    },
    {
        "title": "内存治理：三槽 + qwen 8090 + 网关/DSH 共存时的峰值与回收动作",
        "owner": "yanzhou",
        "priority": 2,
        "mode": "code",
        "detail": (
            "【现状】机器 RAM 16GB，可用约 6GB；当前同时跑：三槽 DeepSeek（每槽 Q4 权重 1.1GB，mmap 共享）、"
            "8090 qwen2.5-1.5b、网关、DSH NEXT、团队引擎。显存 GTX 1050 3GB，只有 8091 全卸载（ngl 99）。\n\n"
            "【要测】分时采样（每 10s 一次、共 5 分钟）记录：三槽进程 WorkingSet/PrivateBytes、系统可用内存、显存占用；"
            "分别在「只有三槽」「三槽+8090」「三槽+8090+一次本地推理」三种状态下测。\n\n"
            "【给结论】1) 8090 qwen 是否还有存在必要（谁在用它、tail_backends 依赖它吗）；"
            "2) n_ctx 8192 是否要降到 4096 换内存；3) 是否需要给槽设 `--min-free-mb` 硬门槛与回收策略；"
            "4) 峰值余量够不够扛一次 DSH 打包编译。\n\n"
            "【产出】`team/outbox/T601_memory.md` + 采样脚本 `team/ops/mem_probe.py`。"
        ),
    },
    {
        "title": "PMO 同步：通道重排写进看板与周报，清掉 deepseek-web 遗留单",
        "owner": "yunchi",
        "priority": 3,
        "mode": "text",
        "detail": (
            "【要办】1) 扫 `team/board.json`：所有 owner 已迁出 deepseek-web 但 detail 里仍写「用 deepseek-web 通道」"
            "的单子，改口径为本地槽或升级路径；2) blocked 里因 deepseek-web 登录失败而阻塞的单子，逐条判定"
            "「可复活 / 应关闭」，复活的重排 pending；3) 写本周通道变更到周报，含 15/10/4 的分布图与下一步。\n\n"
            "【验收】`team/ops/pmo/channel-sync-20261226.md` + board 中不再有依赖 deepseek-web 的 pending 单。"
        ),
    },
]


def main() -> None:
    with open(BOARD, encoding="utf-8") as f:
        board = json.load(f)
    backup = BOARD + ".bak-channel-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(BOARD, backup)
    nid = int(board.get("next_id") or 1)
    created = time.strftime("%Y-%m-%d %H:%M")
    for t in TASKS:
        board["tasks"].append({
            "id": "T%d" % nid,
            "title": t["title"],
            "owner": t["owner"],
            "status": "pending",
            "priority": t["priority"],
            "mode": t["mode"],
            "scope": "amika-ng",
            "detail": t["detail"],
            "created": created,
            "by": "main",
        })
        print("dispatch T%d -> %s : %s" % (nid, t["owner"], t["title"]))
        nid += 1
    board["next_id"] = nid
    board["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(BOARD, "w", encoding="utf-8") as f:
        json.dump(board, f, ensure_ascii=False, indent=1)
    print("board saved, next_id =", nid, "backup =", os.path.basename(backup))


if __name__ == "__main__":
    main()