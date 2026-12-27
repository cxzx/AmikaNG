#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · HR 主动履职引擎（hr_duty.py）

老板要求：HR 不能只在花名册上挂着，要自己找活干、把职权用起来。
所以 HR 每轮主动做四件事，全部落成台账 + 派单，不等别人安排：

1. **负载盘点**：谁手上没活（doing=0 且 pending 少）、谁堆了太多，产出「闲置/超载名单」；
2. **编制缺口**：按职能统计在岗人数（开发线/学术线/科研线/HR 线），算缺口并给出补编建议；
3. **权限与岗责一致性**：拿每个岗位该有的权限清单（REQUIRED_PERMS）对花名册做审计，列出缺权；
4. **主动派单**：把上面三类问题写成「职能｜」任务进 team/ideas.json，由调度器派给 HR 自己或招聘专员。

台账写到 D:\\AmikaNG\\docs\\hr\\YYYY-MM-DD_hr.md，可追溯。

用法：
  python hr_duty.py once
  python hr_duty.py watch --interval 21600    # 默认 6 小时一轮
  python hr_duty.py status                    # 只看负载与缺口，不写任何文件
"""
from __future__ import annotations

import json
import socket
import sys
import time
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
REPO = Path(r"D:\AmikaNG")
OUT = REPO / "docs" / "hr"
ROSTER = TEAM / "roster.json"
BOARD = TEAM / "board.json"
IDEAS = TEAM / "ideas.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"
LOG = TEAM / "logs" / "hr_duty.log"
LOCK_PORT = 5895

HR_OWNERS = ["zhiwei", "caiwei"]
DEV_OWNERS = ["zhushan", "shiqu", "m13", "tingyun", "changeng"]
ACADEMIC_OWNERS = ["guanlan", "songjian", "xuanpu"]
RESEARCH_OWNERS = ["gewu", "xinhui", "xuanpu", "yanzhou"]
VISUAL_OWNERS = ["ninghui"]
DESIGN_OWNERS = ["qinglan"]
FINANCE_OWNERS = ["jiran"]
RND_OWNERS = ["tanyuan", "yanwei"]
EXEC_OWNERS = ["mingshu"]
TARGET = {"开发线": 4, "学术线": 2, "科研线": 2, "HR线": 2, "视觉线": 1, "设计线": 1}

# 岗位该有的权限（缺了就报，不自动改；由 HR 任务去申请）
REQUIRED_PERMS = {
    "开发负责人（交付与发版）": ["code", "git", "ci", "release", "deploy", "report"],
    "开发工程师（安装包与客户端交付）": ["code", "git", "ci", "release", "report"],
    "学术研究负责人": ["code", "academic", "paper", "report"],
    "科研工程师（论文复现与实验）": ["code", "train", "dataset", "report"],
    "招聘与编制专员（HR）": ["hire", "roster", "report"],
    "人力资源与编制负责人": ["hire", "roster", "dispatch", "report"],
    "财务负责人（CFO）": ["ledger_write", "budget_propose", "report", "spend"],
    "首席执行官（CEO·全权）": ["ceo_all", "dispatch", "hire", "reassign", "arbitrate", "final_review", "report"],
    "研发工程师（实验与实现）": ["code", "git", "train", "colab", "report"],
    "科研负责人（Research Lead）": ["code", "train", "dataset", "colab", "kaggle", "dispatch", "report"],
    "视觉负责人（立绘与品牌视觉）": ["code", "git", "dispatch", "report"],
    "设计负责人（UI/交互与产品设计）": ["code", "git", "dispatch", "report"],
    "研发负责人（R&D Lead）": ["code", "git", "train", "dispatch", "report"],
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(msg: str) -> None:
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def load(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


# ------------------------------------------------------------------ 盘点
def survey() -> dict:
    roster = load(ROSTER, {"members": []})
    board = load(BOARD, {"tasks": []})
    ms = roster.get("members") or []
    ts = board.get("tasks") or []
    doing, pending = {}, {}
    for t in ts:
        o = t.get("owner")
        if not o:
            continue
        if t.get("status") == "doing":
            doing[o] = doing.get(o, 0) + 1
        elif t.get("status") == "pending":
            pending[o] = pending.get(o, 0) + 1
    idle = [m["id"] for m in ms if doing.get(m["id"], 0) == 0 and pending.get(m["id"], 0) <= 1]
    overloaded = [o for o, c in pending.items() if c >= 4]
    perm_gaps = []
    for m in ms:
        need = REQUIRED_PERMS.get(m.get("post", ""))
        if not need:
            continue
        lack = [p for p in need if p not in (m.get("perms") or [])]
        if lack:
            perm_gaps.append({"id": m["id"], "name": m.get("name"), "post": m.get("post"), "lack": lack})
    headcount = {
        "开发线": len([o for o in DEV_OWNERS if any(m["id"] == o for m in ms)]),
            "财务线": len([o for o in FINANCE_OWNERS if any(m["id"] == o for m in ms)]),
            "研发线": len([o for o in RND_OWNERS if any(m["id"] == o for m in ms)]),
            "管理线": len([o for o in EXEC_OWNERS if any(m["id"] == o for m in ms)]),
        "学术线": len([o for o in ACADEMIC_OWNERS if any(m["id"] == o for m in ms)]),
        "科研线": len([o for o in RESEARCH_OWNERS if any(m["id"] == o for m in ms)]),
        "视觉线": len([o for o in VISUAL_OWNERS if any(m["id"] == o for m in ms)]),
        "设计线": len([o for o in DESIGN_OWNERS if any(m["id"] == o for m in ms)]),
        "HR线": len([o for o in HR_OWNERS if any(m["id"] == o for m in ms)]),
    }
    gaps = {k: max(0, TARGET.get(k, v) - v) for k, v in headcount.items()}
    return {"members": len(ms), "doing": doing, "pending": pending, "idle": idle,
            "overloaded": overloaded, "perm_gaps": perm_gaps, "headcount": headcount, "gaps": gaps,
            "board_total": len(ts)}


def status() -> dict:
    s = survey()
    print(f"成员 {s['members']}｜看板 {s['board_total']} 条｜进行中 {sum(s['doing'].values())}｜待办 {sum(s['pending'].values())}")
    print("闲置（doing=0 且待办≤1）：", "、".join(s["idle"]) or "无")
    print("超载（待办≥4）：", "、".join(s["overloaded"]) or "无")
    print("编制：", s["headcount"], "缺口：", s["gaps"])
    for g in s["perm_gaps"]:
        print(f"缺权：{g['name']}（{g['post']}）缺 {','.join(g['lack'])}")
    return s


# ------------------------------------------------------------------ 派单
def enqueue(title: str, owner: str, detail: str, accept: str, novelty: str) -> bool:
    q = load(IDEAS, [])
    if any((x.get("title") or "")[:18] == title[:18] for x in q):
        return False
    if any((t.get("title") or "")[:18] == title[:18] for t in (load(BOARD, {"tasks": []}).get("tasks") or [])):
        return False
    q.append({"kind": "role", "title": title, "owner": owner, "priority": 2, "mode": "ops",
              "area": "hr", "detail": detail, "novelty": novelty, "accept": accept,
              "scope": "idea", "attach": "", "origin": "hr_duty", "focus": "hr", "created": now()})
    save(IDEAS, q)
    return True


def once() -> int:
    s = status()
    day = datetime.now().strftime("%Y-%m-%d")
    OUT.mkdir(parents=True, exist_ok=True)
    report = OUT / f"{day}_hr.md"
    lines = [f"# HR 履职台账 {day}", "", f"生成时间：{now()}（hr_duty 自动巡检）", "",
             f"- 成员数：{s['members']}；看板任务：{s['board_total']}",
             f"- 进行中：{sum(s['doing'].values())}；待办：{sum(s['pending'].values())}",
             f"- 闲置成员（doing=0 且待办≤1）：{'、'.join(s['idle']) or '无'}",
             f"- 超载成员（待办≥4）：{'、'.join(s['overloaded']) or '无'}",
             f"- 编制：{s['headcount']}；缺口：{s['gaps']}", "", "## 岗位负载"]
    for m in sorted(set(list(s["doing"].keys()) + list(s["pending"].keys()))):
        lines.append(f"- {m}：进行中 {s['doing'].get(m,0)}｜待办 {s['pending'].get(m,0)}")
    lines += ["", "## 权限与岗责一致性"]
    if s["perm_gaps"]:
        for g in s["perm_gaps"]:
            lines.append(f"- {g['name']}（{g['post']}）缺权：{', '.join(g['lack'])}")
    else:
        lines.append("- 无缺口")
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    added = 0
    if s["idle"]:
        if enqueue(f"职能｜把闲置成员拉回任务：{'/'.join(s['idle'][:4])}",
                   "zhiwei",
                   f"台账：{report}\n闲置名单：{', '.join(s['idle'])}\n"
                   "要求：逐个确认闲置原因（没活 / 不会 / 被卡住），能派的当场派单，"
                   "不会的安排带教，被卡的升级给墨岩；产出更新后的派单记录与原因分类表。",
                   "产物：docs/hr 下的闲置归因表 + 每条派单记录（成员/任务号/原因/跟进时间）",
                   "此前闲置成员无人盘点，HR 第一次形成闲置→派单闭环台账"):
            added += 1
    if any(v > 0 for v in s["gaps"].values()):
        lack = "、".join(f"{k}缺{v}人" for k, v in s["gaps"].items() if v > 0)
        if enqueue(f"职能｜编制缺口评估与补编方案：{lack[:20]}",
                   "caiwei",
                   f"台账：{report}\n缺口：{lack}\n现有人数：{s['headcount']}\n"
                   "要求：给出每个缺口岗位的招聘画像（职责/硬技能/验收方式）、招聘渠道、到岗时间预期，"
                   "并同步到花名册编制表；不要只写结论，要给可执行的招聘动作。",
                   "产物：docs/hr 下补编方案表（岗位画像/渠道/时间）+ 招聘任务派单记录",
                   "编制缺口此前没有量化，HR 第一次按职能算清缺口并给补编方案"):
            added += 1
    if s["perm_gaps"]:
        names = "、".join(f"{g['name']}缺{','.join(g['lack'])}" for g in s["perm_gaps"][:3])
        if enqueue("职能｜权限与岗责一致性审计并申请补权",
                   "zhiwei",
                   f"台账：{report}\n缺权明细：{names}\n"
                   "要求：逐条核对岗位职责与现有权限，列出必须补的权限清单与理由，"
                   "提交给墨岩走 review 闸门，并在花名册 perm_grants 留痕。",
                   "产物：docs/hr 下权限审计表 + perm_grants 新增记录 + 审批留痕",
                   "此前权限按人发、不按岗核，HR 第一次做岗责与权限一致性审计"):
            added += 1

    # 常设职责（HR 不能只在有人闲着时才动）：人力周报/试用跟踪、技能矩阵与带教、
    # 招聘管道维护——每周固定动作，做过的会被去重，所以不会堆。
    if enqueue("职能｜人力周报与试用期跟踪台账",
               "zhiwei",
               f"台账：{report}\n在册 {s['members']} 人，进行中 {sum(s['doing'].values())}、"
               f"待办 {sum(s['pending'].values())}。\n"
               "要求：本周每人一行——在做什么、产出是什么、有没有卡住、试用/转正节点；"
               "把上周承诺但没交付的成员单独列出并追因。",
               "产物：docs/hr 下人力周报（每人一行含产出与卡点）+ 上周未交付追因表",
               "此前没有周期性人力台账，HR 第一次形成周报与试用跟踪机制"):
        added += 1
    if enqueue("职能｜岗位技能矩阵与带教配对表",
               "caiwei",
               f"台账：{report}\n开发线 {DEV_OWNERS}\n学术线 {ACADEMIC_OWNERS}\n科研线 {RESEARCH_OWNERS}\n"
               "要求：给每个成员标注当前能力等级（能独立/需带教/不能），配出「谁带谁」，"
               "并给每个需带教的人一份 2 周带教清单（学什么、验收什么）。",
               "产物：docs/hr 下技能矩阵表（成员/等级/带教人/2周计划）",
               "此前没有能力盘点与带教机制，HR 第一次把「育」落到人和清单"):
        added += 1

    # 轮换职责池：固定几件事会因去重变成 0 条，HR 会看起来"没干活"。
    # 这里按天轮换一批真实缺口，保证每轮都有新单可派（做过的不重复派）。
    rotating = [
        ("职能｜值班与交接编排：把 19 人排进 7×24 值守表", "zhiheng",
         "要求：按岗位与负载排出每日值守人、备份人、交接清单（在做什么/卡在哪/下一班注意什么），"
         "标出无人覆盖的时间段并说明补位方案。",
         "产物：docs/hr 下值守排班表 + 交接模板 + 空档补位说明"),
        ("职能｜绩效复盘：本周产出与承诺差异逐人对照", "zhiwei",
         "要求：逐人列出本周承诺 vs 实际交付（任务号+产物路径），差异要写原因分类（没做完/做错方向/被阻塞），"
         "连续两周零交付的人要给出改进计划或岗位调整建议。",
         "产物：docs/hr 下周度绩效对照表（承诺/交付/差异原因/处置）"),
        ("职能｜阻塞任务归因与解封：把 blocked 逐条定责", "zhiheng",
         "要求：看板里所有 blocked 任务逐条判因（缺权限/缺数据/方案不明/被审核驳回/等人），"
         "每条给解封动作、责任人、时限；能当场解封的直接改回 pending 并写理由。",
         "产物：docs/hr 下阻塞归因表 + 已解封任务清单（含改状态留痕）"),
        ("职能｜带教与技能补强：给需带教成员排 2 周实训", "caiwei",
         "要求：按技能矩阵挑出 3 名最需要补强的成员，各给一份 2 周实训清单"
         "（每天学什么、用什么材料、验收用什么可运行命令或产物），并指定带教人。",
         "产物：docs/hr 下实训计划（3 人 × 2 周，含验收命令）"),
        ("职能｜招聘管道维护：渠道与候选人跟进台账", "caiwei",
         "要求：列出当前在用的招聘渠道、每条渠道的候选人状态（初筛/面试/待定/淘汰），"
         "给下一条要触达的渠道和话术，并记录本轮实际发出的触达动作。",
         "产物：docs/hr 下招聘管道台账（渠道/候选人/状态/下一步动作）"),
        ("职能｜团队健康度调研：负载、卡点与离职风险", "zhiwei",
         "要求：按最近 7 天每人任务量、平均耗时、被驳回次数算负载指数，"
         "标出过载与长期闲置两类人，给出调配方案（谁的任务转给谁）。",
         "产物：docs/hr 下负载指数表 + 调配方案（含任务号迁移记录）"),
    ]
    day_idx = int(datetime.now().strftime("%j")) % len(rotating)
    for k in range(2):
        title, owner, detail, accept = rotating[(day_idx + k) % len(rotating)]
        if enqueue(title, owner, f"台账：{report}\n{detail}",
                   accept, "HR 主动找活：按日轮换职责池，避免只做固定几件事"):
            added += 1

    journal("hr_round", idle=len(s["idle"]), overloaded=len(s["overloaded"]),
            gaps=s["gaps"], perm_gaps=len(s["perm_gaps"]), enqueued=added, report=str(report))
    log(f"台账 → {report.name}；新派 HR 任务 {added} 条")
    return added


def watch(interval: int) -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
    except OSError:
        log(f"端口 {LOCK_PORT} 被占，已有 HR 引擎在跑，退出")
        return
    globals()["_LOCK"] = s
    log(f"HR 履职引擎启动 interval={interval}s")
    while True:
        try:
            once()
        except Exception as exc:  # noqa: BLE001
            log(f"本轮异常：{type(exc).__name__}: {exc}")
        time.sleep(interval)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "once"
    if cmd == "once":
        once()
    elif cmd == "status":
        status()
    elif cmd == "watch":
        iv = 21600
        if "--interval" in sys.argv:
            iv = int(sys.argv[sys.argv.index("--interval") + 1])
        watch(iv)
    else:
        print(__doc__)


