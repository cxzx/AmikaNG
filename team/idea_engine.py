#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · 创新任务引擎（v1）

解决的真问题：看板上的活全靠外部压单，待办一空团队就打印「待办空了，等新任务…」空转。
本引擎让团队**自己找活**：

  1. 采集真实信号（不看情绪，只看证据）
     - 看板：blocked 清单、最近完成、当前 pending
     - 仓库：最新 docs、失败实验记录、评测数字（L1/L2/L3、遗忘率、loss）
     - 上一条任务的 result（哪里卡住过）
  2. 让研究总监模型（网关，默认 claude-sonnet-5.5）基于信号产出候选任务
  3. 硬闸门后才进队（team/ideas.json，由 orchestrator.refill 取走）
     - 必须写清「为什么这是新的」+「可测验收」
     - 纯补测试/纯写文档的活最多 1 条，其余必须是能力/机制/评测创新
     - 与看板或队列里已有标题字符二元组相似度 ≥0.45 直接丢（防换皮重复）
  4. 配额：每天 ≤12 条、每人 ≤2 条、队列 ≤10 条，避免堆板与刷单

用法：
  python idea_engine.py once            # 生成一轮就退出
  python idea_engine.py watch           # 常驻：每 600s 一轮，队列 < 下限就补
  python idea_engine.py watch --interval 300 --min-queue 4
  python idea_engine.py audit           # 看最近生成了什么、丢掉了什么
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
BOARD = TEAM / "board.json"
ROSTER = TEAM / "roster.json"
IDEAS = TEAM / "ideas.json"
STATE = TEAM / "ideas_state.json"
LOGS = TEAM / "logs"
LOG = LOGS / "idea_engine.log"
JOURNAL = LOGS / "journal.jsonl"
REPO = Path(r"D:\AmikaNG")
GATEWAY = "http://127.0.0.1:5800/v1/chat/completions"
MODEL = os.environ.get("AMIKA_IDEA_MODEL", "claude-sonnet-5.5")

MAX_PER_DAY = 60          # 6 条线（2 产品 + 4 职能）都要转，原来的 20 会互相挤占
MAX_PER_OWNER_DAY = 6
MAX_QUEUE = 16
LOCK_PORT = 5898


# ------------------------------------------------------------------ 基础
def log(msg: str) -> None:
    LOGS.mkdir(parents=True, exist_ok=True)
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}\n"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line)
    print(line.rstrip())


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def load_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def save_json(p: Path, data) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def board() -> dict:
    return load_json(BOARD, {"tasks": [], "next_id": 1})


def roster_ids() -> list[str]:
    data = load_json(ROSTER, {"members": []})
    return [m["id"] for m in data.get("members") or [] if m.get("id")]


def members_hint() -> dict:
    """id → 「岗位｜职责」一行摘要，用于让模型知道这批人各自能干什么。"""
    data = load_json(ROSTER, {"members": []})
    out = {}
    for m in data.get("members") or []:
        duties = "、".join((m.get("duties") or [])[:2])[:60]
        out[m.get("id", "")] = f"{m.get('post', '')}｜{duties}"
    return out


MEMBERS_HINT = members_hint()


# ------------------------------------------------------------------ 信号
STOP = re.compile(r"^[\s#>*\-\d\.\|`]+")


def read_head(p: Path, n: int = 40) -> str:
    try:
        lines = p.read_text(encoding="utf-8", errors="ignore").splitlines()
    except Exception:  # noqa: BLE001
        return ""
    return "\n".join(lines[:n])


def metrics_lines() -> list[str]:
    """从评测/训练文档里抽带数字的行，作为创新依据（不是复述结论）。"""
    out: list[str] = []
    if not REPO.exists():
        return out
    picks = []
    for name in ("p0_gpu_50k_result.md", "p0_heldout_baseline.md", "p0_openset_router.md",
                 "p0_forgetting.md", "p1_status.md"):
        p = REPO / "docs" / name
        if p.exists():
            picks.append(p)
    latest = sorted((REPO / "docs").glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:6]
    for p in picks + latest:
        for ln in read_head(p, 60).splitlines():
            s = STOP.sub("", ln).strip()
            if len(s) < 8:
                continue
            if re.search(r"\d", s) and re.search(r"%|loss|保持率|准确|步|L1|L2|L3|gate|率", s):
                out.append(f"{p.name}: {s[:160]}")
    seen, uniq = set(), []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq[:24]


def gather_signals() -> str:
    b = board()
    tasks = b.get("tasks") or []
    by = lambda st: [t for t in tasks if t.get("status") == st]  # noqa: E731
    blocked = by("blocked")[-12:]
    done = by("done")[-8:]
    pend = by("pending")

    parts = []
    parts.append("## 看板现状")
    parts.append(f"总数 {len(tasks)}，done {len(by('done'))}，blocked {len(blocked)+max(0,len(by('blocked'))-12)}，pending {len(pend)}")
    if pend:
        parts.append("待办：" + "；".join(f"{t['id']} {t['title'][:40]}({t.get('owner')})" for t in pend))
    if blocked:
        parts.append("### 阻塞项（这些是团队真实卡点）")
        for t in blocked:
            parts.append(f"- {t['id']} {t['title'][:50]}｜owner={t.get('owner')}｜result={(str(t.get('result') or ''))[:90]}")
    if done:
        parts.append("### 最近完成（不要重复这些）")
        for t in done:
            parts.append(f"- {t['id']} {t['title'][:60]}")

    m = metrics_lines()
    if m:
        parts.append("### 评测/训练真实数字（创新要从这些短板里长出来）")
        parts.extend("- " + s for s in m)

    # 仓库里自己写下的「下一步」
    todo = []
    for p in sorted((REPO / "docs").glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True)[:10] if REPO.exists() else []:
        for ln in read_head(p, 80).splitlines():
            if re.search(r"下一步|待做|TODO|未做|尚未|缺口|局限|边界", ln):
                s = STOP.sub("", ln).strip()
                if 8 < len(s) < 160:
                    todo.append(f"{p.name}: {s}")
    if todo:
        parts.append("### 文档里写下的缺口/局限")
        parts.extend("- " + s for s in todo[:15])
    return "\n".join(parts)[:6000]


# ------------------------------------------------------------------ 生成
KINDS = {
    "create": {
        "label": "创造",
        "prefix": "创造｜",
        "def": "从零做出此前不存在的东西：新机制、新能力、新评测范式、新的自我表达方式。"
               "判断标准是「仓库里此前没有同类实现」",
        "rules": (
            "1. 标题必须以「创造｜」开头。\n"
            "2. novelty 必须写清「仓库此前没有同类实现」以及你的依据（在哪几个模块/文件里找不到对应能力）。\n"
            "3. accept 必须是：可运行脚本路径 + 一次真实运行的输出 + 存在性校验方式"
            "（例如 git grep 同类函数名为空、目标文件此前不存在）。\n"
            "4. 允许概念/机制/表达上的首创，但必须落成能跑的东西，禁止只交设想或设计文档。\n"
            "5. detail 第一行必须写成：新建文件：<相对仓库的路径.py 或 .md>；再写最小实现边界。"
        ),
    },
    "dev": {
        "label": "开发",
        "prefix": "开发｜",
        "def": "把已有方案做成稳定可用、能交付给用户的东西：工程量产、打包安装、兼容与回滚、"
               "上线与迭代。判断标准是「用户拿到手能不能装上、跑通、坏了能不能退回去」",
        "rules": (
            "1. 标题必须以「开发｜」开头。\n"
            "2. 不打首创牌：novelty 字段改写成「交付对象 + 现状缺口」，说清现在用户拿到什么、缺哪一步。\n"
            "3. accept 必须包含：可执行命令 + 真实产物（安装包/构建产物路径与 sha256）或真实退出码，"
            "并且要有一次「从零安装→跑通」的记录；必须写明回滚方式（旧版本在哪、怎么退）。\n"
            "4. 禁止纯重构、纯加日志、纯改注释；每个开发任务都要让用户侧行为发生变化或减少一步人工操作。\n"
            "5. detail 写明要改的现有文件与构建脚本路径，以及不能碰的边界（data/、runtime/、.git/）。"
        ),
    },
    "innovate": {
        "label": "研发",
        "prefix": "研发｜",
        "def": "在现有基础上做改造、重组或落地：优化流程、升级模块、换一种机制或商业模式。"
               "判断标准是「相对已有模块/任务有可量化收益」",
        "rules": (
            "1. 标题必须以「创新｜」开头。\n"
            "2. novelty 必须指明改造对象（哪个模块、哪条已完成任务），并说明原先的瓶颈在哪。\n"
            "3. accept 必须是改造前后可对比的数字：阈值、提升幅度、耗时、成本，任一量化口径。\n"
            "4. detail 必须写明要改的现有文件路径与不可越界的范围，禁止「重构整个模块」。"
        ),
    },
    "role": {
        "label": "职能",
        "prefix": "职能｜",
        "def": "把自己的职权真正用起来：主动找出本科室职能范围内的缺口，自己发起动作、自己留下可核对记录。"
               "判断标准是「这条任务做完，职权范围里某件一直没人干的事第一次有了台账」",
        "rules": (
            "1. 标题必须以「职能｜」开头。\n"
            "2. novelty 必须写清：本科室职责清单里的哪一条此前只是写在花名册上、没有实际动作与记录。\n"
            "3. accept 必须包含：可核对的产物（台账/名单/审计表/派单记录/报告路径）+ 一次真实执行记录"
            "（谁被派了什么、结果如何、文件在哪）。\n"
            "4. detail 必须写明产物文件路径（.md/.json/.py 均可）与不可越界的边界；"
            "禁止只写「优化流程」「加强管理」这类空话。\n"
            "5. 职能岗自己发起、自己执行、自己记账，不许等别人派单。"
        ),
    },
}

PRODUCT_FOCUS = {
    "amika": "【本轮产品焦点：超级大模型 Amika】\n"
             "至少一半任务必须直接动模型本身：架构（注意力/路由/专家/位置编码）、训练目标与损失、"
             "分词与词表、量化与推理加速、增量学习与遗忘控制、长上下文与记忆耦合、能力路由。"
             "禁止把「写脚本调 API」当成模型工作；每条都要能被训练/推理代码直接跑出来。",
    "longnv": "【本轮产品焦点：龙女（东方青龙）】\n"
              "至少一半任务必须直接动用户可感知的产品能力：人格与情绪状态机、表达与语气、"
              "多轮互动事件协议、语音/口型/表情/动作联动、2.5D 或数字人呈现、长期陪伴记忆。"
              "禁止第三方角色化身；每条都要有可演示 demo 与可测指标。",
}

# 职能焦点：让开发、HR、学术、科研各自主动找活，而不是只等产品任务派下来。
# 每个职位都有「自己发起、自己执行、自己记账」的职权范围，这里给的是它该主动覆盖的缺口方向。
ROLE_FOCUS = {
    "develop": (
        "【本轮焦点：开发交付线】\n"
        "只产出能交给用户装、能跑、能回滚的活：安装包编译与签名、从零安装自测、升级与回滚、"
        "兼容性、发版清单、端到端验收脚本。每条都必须写出产物路径与可执行命令；"
        "禁止把研究性探索和空设计塞进这一轨。",
        ["zhushan", "shiqu", "m13", "tingyun", "changeng"],
    ),
    "hr": (
        "【本轮焦点：人力与编制（HR 主动履职）】\n"
        "HR 要自己找活：编制缺口评估（哪个职能人手不足、哪个岗位空缺已久）、"
        "招聘画像与渠道执行、候选人跟进台账、岗位匹配与负载调配、试用与转正跟踪、"
        "离职风险预警、权限与岗责一致性审计、绩效记录。产物必须是台账/名单/审计表/派单记录，"
        "不能写「加强管理」这种空话。",
        ["zhiwei", "caiwei"],
    ),
    "academic": (
        "【本轮焦点：学术能力（独立自主）】\n"
        "学术线自己选题、自己找证据：论文巡检与选题、综述与技术报告、证据分级与引用核验、"
        "把前沿思想映射到自研路线的可行性判断。所有结论必须有可核验出处（arXiv/DOI/链接），"
        "禁止无出处的论断，禁止抄别人论文正文当自己的产出。",
        ["guanlan", "songjian", "xuanpu"],
    ),
    "research": (
        "【本轮焦点：科研实验（自主复现）】\n"
        "科研线自己复现、自己跑数：论文实验复现、对照实验与消融、复现偏差归因、"
        "把复现结论交给研发落地。验收必须是真实跑出来的数字（脚本路径 + 运行命令 + 指标对比），"
        "禁止只写读书笔记。",
        ["xinhui", "xuanpu", "yanzhou"],
    ),
}

PROMPT = """你是青龙研发组的研究总监。团队 {team_n} 人，产品是东方青龙（龙女）——自研模型 + 记忆 + 表达能力，对标「持续学习/阶段成长/创作推理编程情感交互」路线，但绝不做第三方角色化身。

本轮只产出【{kind_label}】类任务 {n} 条。

【{kind_label}】的定义：{kind_def}

硬要求：
{kind_rules}
{tweak}
6. 每条都要写 novelty（为什么它属于{kind_label}）与 accept（验收）。
7. 相对现有看板必须真有区分度，换个说法的重复活会被程序按标题相似度丢掉。
8. 单人当天最多 2 条，owner 请分散到不同成员。
9. 禁止补测试、补文档、改注释、重命名这类维护活。
10. mode 固定 code；detail 里写明仓库 D:\\AmikaNG 的目标路径与最小改动边界。

可选 owner：{owners}

只输出 JSON 数组，不要解释，不要 markdown 代码块。每条字段：
{{"kind":"{kind}","title":"{kind_prefix}<30字内标题>","owner":"<id>","priority":1-3,"mode":"code","area":"<cap|mem|train|eval|express|tool|art>","novelty":"...","accept":"...","detail":"..."}}

{focus_line}

## 真实信号
{signals}
"""


def call_model(prompt: str) -> str:
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.85,
        "max_tokens": 3000,
    }).encode("utf-8")
    req = urllib.request.Request(GATEWAY, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=240) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    return data["choices"][0]["message"]["content"]


def parse_ideas(text: str) -> list[dict]:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    i, j = text.find("["), text.rfind("]")
    if i < 0 or j <= i:
        return []
    try:
        data = json.loads(text[i:j + 1])
    except Exception:  # noqa: BLE001
        # 容错：单条对象拼成数组
        objs = re.findall(r"\{[^{}]*\}", text[i:j + 1], flags=re.S)
        data = []
        for o in objs:
            try:
                data.append(json.loads(o))
            except Exception:  # noqa: BLE001
                pass
    return [x for x in data if isinstance(x, dict)]


# ------------------------------------------------------------------ 闸门
KEEP = re.compile(r"[\u4e00-\u9fa5A-Za-z0-9]+")
MAINT = re.compile(r"补测试|补单元测试|写文档|说明文档|注释|重命名|格式化|README")


def sig(title: str) -> set[str]:
    s = "".join(KEEP.findall(re.sub(r"^[^｜|]*[｜|]", "", title)))
    return {s[i:i + 2] for i in range(len(s) - 1)} or {s}


def too_similar(title: str, pool: list[str], th: float = 0.45) -> str | None:
    a = sig(title)
    if not a:
        return None
    for t in pool:
        b = sig(t)
        if not b:
            continue
        inter = len(a & b)
        j = inter / (len(a) + len(b) - inter)
        if j >= th:
            return t
    return None


def audit_idea(it: dict, owners: list[str], pool: list[str], kind: str, th: float = 0.45) -> tuple[bool, str]:
    title = str(it.get("title") or "").strip()
    owner = str(it.get("owner") or "").strip()
    detail = str(it.get("detail") or "").strip()
    accept = str(it.get("accept") or "").strip()
    novelty = str(it.get("novelty") or "").strip()
    prefix = KINDS[kind]["prefix"]
    if len(title) < 6:
        return False, "标题太短"
    alts = (prefix, "创新｜") if kind == "innovate" else (prefix,)
    if not title.startswith(alts):
        return False, f"标题必须以「{prefix}」开头（创造/研发/开发必须分开）"
    if owner not in owners:
        return False, f"owner 不在花名册：{owner}"
    if len(detail) < 80:
        return False, "detail 太薄"
    if len(accept) < 12:
        return False, "缺可测验收"
    if len(novelty) < 12:
        return False, "缺 novelty 说明"
    if kind == "create":
        if not re.search(r"docs/|amika_ng/|experiments/|\.py|\.md", detail):
            return False, "创造类必须给出新建文件路径"
        if not re.search(r"运行|脚本|输出|复现|git grep|存在性|此前不存在", accept):
            return False, "创造类验收必须含可运行脚本/真实输出/存在性校验"
    elif kind == "innovate":
        if not re.search(r"\d|提升|下降|降低|缩短", accept):
            return False, "创新类验收必须是改造前后可对比的数字"
    elif kind == "dev":
        if not re.search(r"命令|退出码|安装|产物|sha256|回滚|run|build", accept):
            return False, "开发类验收必须含可执行命令/产物哈希/安装或回滚方式"
        if not re.search(r"\.py|\.iss|\.bat|\.ps1|\.spec|\.toml|\.md|\.json|scripts/|packaging/|installer/|setup|dist/", detail):
            return False, "开发类必须指出要改的构建/安装相关文件"
    elif kind == "role":
        if not re.search(r"台账|名单|审计|派单|记录|报告|表|清单", accept):
            return False, "职能类验收必须是可核对台账/名单/审计/派单记录"
        if not re.search(r"\.md|\.json|\.py|docs/|team/", detail):
            return False, "职能类必须给出产物文件路径"
    dup = too_similar(title, pool, th)
    if dup:
        return False, f"与已有标题高度相似：{dup[:40]}"
    return True, "ok"


def _gen_kind(kind: str, n: int, owners: list[str], signals: str, focus: str = "") -> list[dict]:
    """按单条轨道生成 n 条候选（创造/创新各调一次，保证两条轨道都在）。"""
    focus_line = PRODUCT_FOCUS.get(focus) or (ROLE_FOCUS[focus][0] if focus in ROLE_FOCUS else "")
    prompt = PROMPT.format(n=n, kind=kind, kind_label=KINDS[kind]["label"],
                           kind_prefix=KINDS[kind]["prefix"], kind_def=KINDS[kind]["def"],
                           kind_rules=KINDS[kind]["rules"],
                           tweak="" if kind == "create" else "",
                           team_n=len(roster_ids()),
                           focus_line=focus_line,
                           owners=", ".join(owners), signals=signals)
    try:
        return parse_ideas(call_model(prompt))
    except Exception as exc:  # noqa: BLE001
        log(f"[{KINDS[kind]['label']}] 模型调用失败：{exc}")
        journal("idea_model_error", kind=kind, error=str(exc)[:200])
        return []


def one_round(n: int = 6, focus: str = "") -> int:
    owners = roster_ids()
    if not owners:
        log("花名册为空，放弃本轮")
        return 0
    # 职能焦点：把 owner 池限制在该职能的岗位上，让「开发/HR/学术/科研」自己产活
    role_pool: list[str] = []
    if focus in ROLE_FOCUS:
        role_pool = [x for x in ROLE_FOCUS[focus][1] if x in owners]
        if not role_pool:
            log(f"焦点 {focus} 没有在册成员，跳过")
            return 0
    st = load_json(STATE, {})
    today = date.today().isoformat()
    if st.get("date") != today:
        st = {"date": today, "count": 0, "owners": {}, "rejected": [], "kinds": {}}
    st.setdefault("owners", {})
    st.setdefault("kinds", {})
    st.setdefault("rejected", [])

    queue = load_json(IDEAS, [])
    b = board()
    pool = [t["title"] for t in b.get("tasks") or []] + [i.get("title", "") for i in queue]
    remain = max(0, MAX_PER_DAY - int(st.get("count", 0)))
    if remain <= 0:
        log(f"今日配额已满（{st.get('count')}/{MAX_PER_DAY}），本轮跳过")
        return 0
    n = min(n, remain, MAX_QUEUE - len(queue))
    if n <= 0:
        return 0

    # 默认三轨都必须有：创造（0→1）/ 研发（改造落地）/ 开发（交付）。
    # 职能焦点（develop/hr/academic/research）只产「职能｜」轨，owner 限定在该岗位池。
    if focus in ROLE_FOCUS:
        plan = [("role", n)]
        gen_owners = role_pool
    else:
        base = max(2, n // 3)
        plan = [("create", base), ("innovate", base), ("dev", max(2, n - 2 * base))]
        gen_owners = owners

    signals = gather_signals()
    if focus in ROLE_FOCUS:
        signals = ROLE_FOCUS[focus][0] + "\n\n" + signals
        signals += "\n\n【本职能在册成员】\n" + "\n".join(
            f"  - {x}：" + (MEMBERS_HINT.get(x) or "") for x in role_pool)
    added, rejected = 0, []
    by_kind = {k: 0 for k in {p[0] for p in plan}}
    for kind, quota in plan:
        if added >= n:
            break
        quota = min(quota, n - added)
        cands = _gen_kind(kind, quota, gen_owners, signals, focus=focus if focus in ROLE_FOCUS else "")
        log(f"[{KINDS[kind]['label']}] 候选 {len(cands)} 条（目标 {quota}），过闸门")
        for it in cands:
            if by_kind[kind] >= quota:
                break
            title = str(it.get("title") or "")
            ok, why = audit_idea(it, gen_owners, pool, kind)
            if ok:
                owner = str(it["owner"]).strip()
                used = int((st.get("owners") or {}).get(owner, 0))
                if used >= MAX_PER_OWNER_DAY:
                    ok, why = False, f"{owner} 今日已派 {used} 条"
            if not ok:
                rejected.append({"kind": kind, "title": title[:60], "why": why})
                continue
            label = KINDS[kind]["label"]
            queue.append({
                "kind": kind,
                "title": (it["title"].strip().replace("创新｜","研发｜",1) if kind=="innovate" else it["title"].strip()),
                "owner": it["owner"].strip(),
                "priority": int(it.get("priority") or 2),
                "mode": it.get("mode") or ("ops" if kind == "role" else "code"),
                "area": it.get("area") or "cap",
                "detail": it["detail"].strip()
                          + f"\n\n【{label}点】" + it["novelty"].strip()
                          + "\n【验收】" + it["accept"].strip()
                          + f"\n【轨道】{label}（0→1 首创 / 现有基础上改造落地）"
                          + "\n【自主派单】本任务由创新引擎基于真实信号自动生成，非人工压单。",
                "scope": "idea",
                "attach": "",
                "origin": "idea_engine",
                "novelty": it["novelty"].strip(),
                "accept": it["accept"].strip(),
                "focus": focus,
                "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
            pool.append(it["title"])
            st["owners"][it["owner"].strip()] = int((st.get("owners") or {}).get(it["owner"].strip(), 0)) + 1
            st["kinds"][kind] = int((st.get("kinds") or {}).get(kind, 0)) + 1
            st["count"] = int(st.get("count", 0)) + 1
            by_kind[kind] += 1
            added += 1

    st["rejected"] = (st.get("rejected") or []) + rejected[-16:]
    st["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_json(IDEAS, queue)
    save_json(STATE, st)
    log(f"本轮入队 {added} 条（"
        + " / ".join(f"{KINDS[k]['label']} {v}" for k, v in by_kind.items())
        + f"），丢弃 {len(rejected)} 条；队列现有 {len(queue)} 条")
    for r in rejected:
        log(f"  ✗ [{r.get('kind')}] {r['title']} ← {r['why']}")
    journal("idea_round", added=added, focus=focus, **{f"k_{k}": v for k, v in by_kind.items()},
            rejected=len(rejected), queue=len(queue), model=MODEL)
    return added


# ------------------------------------------------------------------ 常驻
def single_instance() -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
    except OSError:
        return False
    globals()["_LOCK_SOCK"] = s
    return True


def watch(interval: int, min_queue: int) -> None:
    if not single_instance():
        log(f"端口 {LOCK_PORT} 被占，已有引擎在跑，本次退出")
        return
    log(f"创新引擎常驻启动 interval={interval}s min_queue={min_queue} model={MODEL}")
    # 轮换焦点：两条产品线 + 四条职能线，保证「产品创新」和「职能自主」都在转
    rotation = ["amika", "longnv", "develop", "hr", "academic", "research"]
    turn = 0
    while True:
        try:
            q = load_json(IDEAS, [])
            if len(q) < min_queue:
                fc = rotation[turn % len(rotation)]
                turn += 1
                log(f"—— 本轮焦点：{fc} ——")
                one_round(n=3, focus=fc)
            else:
                log(f"队列 {len(q)} 条 ≥ {min_queue}，暂不生成")
        except Exception as exc:  # noqa: BLE001
            log(f"本轮异常：{exc}")
        time.sleep(interval)


def audit() -> None:
    st = load_json(STATE, {})
    q = load_json(IDEAS, [])
    print("== 状态 ==", json.dumps(st, ensure_ascii=False)[:800])
    print(f"== 队列 {len(q)} 条 ==")
    for i in q:
        print(f"- {i['title']}｜{i['owner']}｜{i.get('novelty', '')[:50]}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "once"
    if cmd == "once":
        args = sys.argv[2:]
        kf = ""
        focus = ""
        n = 5
        for i, a in enumerate(args):
            if a == "--kind" and i + 1 < len(args):
                kf = args[i + 1]
            if a == "--n" and i + 1 < len(args):
                n = int(args[i + 1])
            if a == "--focus" and i + 1 < len(args):
                focus = args[i + 1]
        if kf in ("create", "innovate", "dev"):
            st = load_json(STATE, {})
            st.setdefault("owners", {}); st.setdefault("kinds", {})
            owners = roster_ids()
            q = load_json(IDEAS, [])
            pool = [t["title"] for t in board().get("tasks") or []] + [i.get("title", "") for i in q]
            cands = _gen_kind(kf, n, owners, gather_signals(), focus)
            ok_n = 0
            for it in cands:
                ok, why = audit_idea(it, owners, pool, kf)
                if ok:
                    owner = str(it["owner"]).strip()
                    if int(st["owners"].get(owner, 0)) >= MAX_PER_OWNER_DAY:
                        ok, why = False, f"{owner} 今日已派 {st['owners'][owner]} 条"
                if not ok:
                    log(f"  x [{kf}] {str(it.get('title'))[:50]} <- {why}")
                    continue
                label = KINDS[kf]["label"]
                q.append({"kind": kf, "product": focus, "title": (it["title"].strip().replace("创新｜","研发｜",1) if kf=="innovate" else it["title"].strip()), "owner": it["owner"].strip(),
                          "priority": int(it.get("priority") or 2), "mode": "code",
                          "area": it.get("area") or "cap",
                          "detail": it["detail"].strip() + f"\n\n[{label}点]" + it["novelty"].strip()
                                    + "\n[验收]" + it["accept"].strip()
                                    + f"\n[轨道]{label}\n[自主派单]创新引擎自动生成" ,
                          "scope": "idea", "attach": "", "origin": "idea_engine",
                          "novelty": it["novelty"].strip(), "accept": it["accept"].strip(),
                          "created": datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                st["owners"][owner] = int(st["owners"].get(owner, 0)) + 1
                st["kinds"][kf] = int(st["kinds"].get(kf, 0)) + 1
                st["count"] = int(st.get("count", 0)) + 1
                pool.append(it["title"]); ok_n += 1
            save_json(IDEAS, q); save_json(STATE, st)
            log(f"[{KINDS[kf]['label']}] 单轨补入 {ok_n} 条，队列 {len(q)} 条")
        else:
            one_round(n=n, focus=focus)
    elif cmd == "watch":
        iv, mq = 600, 4
        args = sys.argv[2:]
        for i, a in enumerate(args):
            if a == "--interval" and i + 1 < len(args):
                iv = int(args[i + 1])
            if a == "--min-queue" and i + 1 < len(args):
                mq = int(args[i + 1])
        watch(iv, mq)
    elif cmd == "audit":
        audit()
    else:
        print(__doc__)