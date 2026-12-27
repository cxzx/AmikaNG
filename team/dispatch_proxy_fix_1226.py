# -*- coding: utf-8 -*-
"""2026-12-26 出站中断事故（15:10-18:39）后续：代码评审 + 复盘 + 巡检 + 回归测试 + 文档。

背景：一元机场「🇺🇸美国 02/03 专线」节点劣化 → 经代理的 TLS 请求大面积超时；
netguard 把「出口 IP 查询接口」当硬闸门且无重试 → 全通道 fail-closed 停摆 3.5 小时。
已做处置：分组切到「故障转移」（日本 01，出口 212.135.214.5），netguard 增加隧道探针分层。
下面 6 张单把处置固化成代码、巡检、测试和文档。
"""
import json
import os
import shutil
import time

TEAM = os.path.expanduser(r"~\DoubaoWork\AmikaTest\team")
BOARD = os.path.join(TEAM, "board.json")

TASKS = [
    {
        "title": "评审 netguard 改动：隧道探针与 IP 基线分层（出站中断事故后续）",
        "owner": "moyan",
        "priority": 1,
        "mode": "code",
        "detail": (
            "【改了什么】`amika_ng/netguard.py` 新增 `probe_tunnel()`（经代理 GET generate_204，双端点），"
            "并把 `check_egress()` 改成：IP 查询接口失败时先探隧道，隧道通即判定『查询接口故障』不阻断；"
            "隧道不通仍 fail-closed 抛错。\n\n"
            "【为什么】今天 15:10–18:39 全通道停摆的直接原因是 netguard 把 api.ipify.org / ifconfig.me 当成硬闸门且没有重试，"
            "而真正该守的红线是『请求必须经代理出去』，不是『IP 查询接口必须活着』。\n\n"
            "【要审】\n"
            "1) 分层是否成立：端口活着 → 隧道探针 → IP 基线（仅告警），有没有绕过泄露的缝（IPv6、CONNECT 直连、browser_args 路径）；\n"
            "2) 探针端点选择是否会带来新的单点（现在就 gstatic 两个）；超时 6s 是否与调用链总超时冲突；\n"
            "3) `probe_tunnel` 只在 IP 检查失败时触发，是否需要在 install() 里也做一次快速体检；\n"
            "4) 结论必须落成『通过 / 打回重写』，打回要给出最小修改点。\n\n"
            "【验收】`team/docs/review-netguard-tunnel-2026-12-26.md`：逐条意见 + 结论 + 必要的补丁。\n"
            "【约束】不得把 strict 直接改 false 了事；不得删掉 IP 基线漂移告警。"
        ),
    },
    {
        "title": "事故复盘：出站中断 3.5 小时（时间线 / 根因 / 影响 / 遗留）",
        "owner": "shiqu",
        "priority": 3,
        "mode": "text",
        "detail": (
            "【事实】`team/logs/usage.jsonl` 最后一条成功记录 15:10:37，之后到 18:39:41 零产出；"
            "`~/.amika/netguard.log`（运行时以 `runtime/amika_cp/netguard.json` 为准）在 18:37:12、18:37:28 有 "
            "`egress_error: 出口 IP 自检失败：URLError: <urlopen error timed out>`；"
            "`/v1/status` 三后端 last_error 全为超时；T582 触发 dispatch_wall_timeout 360s。\n"
            "【已定位】Clash Verge（verge-mihomo v1.19.35）当前 profile『一元机场』选中的『🇺🇸美国 02/03 专线』劣化："
            "generate_204 可通但 ipify/muchenyun 等 TLS 目标 12s 超时；分组切到『故障转移』后立刻恢复。\n"
            "【要写】1) 5 分钟粒度时间线（含 orchestrator 1073807364 退出与守护重启）；"
            "2) 根因两层：节点劣化（直接）+ netguard 无重试、把 IP 查询接口当硬闸门（放大成 3.5 小时全停）；"
            "3) 影响面：任务墙钟超时数、blocked 增量、成员空转人数；4) 遗留风险：出口 IP 从 157.254.23.2 变 212.135.214.5，"
            "Copilot/DeepSeek 网页通道可能被判异地登录；Clash Verge 重启后选择是否保持需验证。\n\n"
            "【验收】`team/ops/incidents/2026-12-26-egress-outage.md`，必须区分『观察到的事实』与『推断』。"
        ),
    },
    {
        "title": "代理健康巡检脚本：连续失败自动切「故障转移」并留痕",
        "owner": "caiwei",
        "priority": 3,
        "mode": "code",
        "detail": (
            "【目标】把今天靠人工切的动作自动化。写 `team/ops/proxy_watch.ps1`：\n"
            "1) 每轮经 `http://127.0.0.1:7897` 探 `http://www.gstatic.com/generate_204` 与 `https://api.ipify.org?format=json`；\n"
            "2) 连续 2 轮失败 → 通过 mihomo 管道 API 把分组『一元机场』和『GLOBAL』切到『故障转移』"
            "（现成脚本：`team/ops/mihomo_pipe.ps1`，用法 `-Path /proxies/<urlencoded group> -Method PUT -Body '{\"name\":\"故障转移\"}'`）；\n"
            "3) 切完再探一次，结果写 `team/logs/proxy_watch.jsonl`（ts/ok/exit_ip/action）；\n"
            "4) 输出去重：同一分钟内不重复切换。\n\n"
            "【验收】脚本文件 + 连续跑 3 轮的真实输出（正常场景不应误切）；计划任务注册命令写好但先不注册，等 CTO 评审。"
        ),
    },
    {
        "title": "固化『僵尸 doing 自动复位』：orchestrator 异常退出后的状态修复",
        "owner": "m19",
        "priority": 3,
        "mode": "code",
        "detail": (
            "【问题】orchestrator 以 1073807364 退出后，正在跑的任务停在 doing，工作进程已消失，占着并发位，"
            "今天人工复位过 T328。\n"
            "【要做】在守护侧（`forever.py` 或独立 watchdog）加规则：进程重启后扫描 doing 任务，"
            "若对应 worker 已不存在（或 doing 超过 N 分钟无心跳更新），自动改回 pending 并追加 `reset_reason` 字段；"
            "同时写 `team/logs/state_fix.jsonl`。\n"
            "【验收】改动 + 单元测试（用假 board 造 2 条 doing：一条该复位、一条不该复位）；先出补丁说明，CTO 通过后入库。"
        ),
    },
    {
        "title": "netguard 回归测试：隧道通不阻断 / 隧道断必须 fail-closed",
        "owner": "m27",
        "priority": 2,
        "mode": "code",
        "detail": (
            "【要写的用例】`tests/test_netguard_tunnel.py`（mock 掉 socket 与 urllib，不打真网）：\n"
            "1) 代理端口不可达 + strict=true → install() 抛 RuntimeError；\n"
            "2) 端口可达、IP 端点超时、隧道探针成功 → check_egress() 返回 ok=True 且 note 提到查询接口不可达；\n"
            "3) 端口可达、IP 端点超时、隧道探针也失败 → 抛异常（fail-closed 不能被改动破坏）；\n"
            "4) IP 正常但与 expected_exit_ip 不一致 → ok=False 但 guard() 默认不抛（仅告警）。\n\n"
            "【验收】4 个用例全绿 + `pytest -q` 输出贴进 `team/docs/netguard-regression-2026-12-26.md`。"
        ),
    },
    {
        "title": "文档：出站加固的三层判定写进 ADR/README",
        "owner": "suwen",
        "priority": 3,
        "mode": "text",
        "detail": (
            "【要写】把 netguard 的判定顺序写清楚，避免下次又有人把 IP 查询接口当唯一闸门：\n"
            "第 1 层 代理端口可达（socket）→ 第 2 层 经代理隧道探针（generate_204，双端点）→ "
            "第 3 层 出口 IP 基线比对（只告警，不改判定）；任一层的失败语义、日志事件名、以及『为什么不能静默直连』。\n"
            "同时补一节『代理节点故障的运维动作』：切故障转移、复核出口 IP、重钉基线、网页通道可能被要求重登。\n\n"
            "【验收】`docs/adr/ADR-0xx-netguard-layers.md`（新建或并入现有 ADR）+ README『出站加固』小节更新。"
        ),
    },
]


def main() -> None:
    with open(BOARD, encoding="utf-8") as f:
        board = json.load(f)
    backup = BOARD + ".bak-proxyfix-" + time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(BOARD, backup)

    nid = int(board.get("next_id") or 1)
    created = time.strftime("%Y-%m-%d %H:%M")
    for t in TASKS:
        board["tasks"].append(
            {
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
            }
        )
        print("dispatch T%d -> %s : %s" % (nid, t["owner"], t["title"]))
        nid += 1

    board["next_id"] = nid
    board["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    with open(BOARD, "w", encoding="utf-8") as f:
        json.dump(board, f, ensure_ascii=False, indent=1)
    print("board saved, next_id =", nid, "backup =", os.path.basename(backup))


if __name__ == "__main__":
    main()