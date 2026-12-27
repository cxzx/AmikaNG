"""proactive.py — 自主 / 主动 / 创造性 的落地引擎（老板 2026-12-26 要求）

三种要求对应的机器动作（不是口号）：

  自主（谁说了算）
    - 每人每周至少 1 条「自主｜」任务：目标、路径、验收口径由成员自己写，不等派单、不回问老板。
    - 生成的是"占位壳"，第一动作就是成员自己改写 detail 定义目标；引擎只保证"这件事有人认领"。

  主动（什么时候动）
    - 闲置但不空转审计：doing=0 而名下有待办 → 说明是"人没动"而不是"没活"，本轮把其最高优先待办
      提到 priority=1 并在 journal 记 proactive_kick，让调度器下一轮先给他。
    - 真正手上一件没有的人（doing=0 且 pending=0）→ 立刻补一条自己的活，不让他闲着等安排。

  创造性 / 创新性（三轨配额）
    - 创造｜（0→1，此前不存在） / 研发｜（未知→已知，要前后可对比数字） / 开发｜（方案→产品，
      可执行命令+产物 sha256+回滚）每轨每日 ≥ 2 条，验收口径各不同，不共用一把尺。
    - 只给"真空转的人"补，缺人承接就记 quota_blocked，不往满载成员身上堆单。

CLI:
  py proactive.py status               # 今日三轨配额 / 空转名单 / 主动性得分
  py proactive.py run [--dry]          # 执行：kick 空转 + 补自主/三轨（受 idle 承接人约束）
  py proactive.py watch --interval 1800
"""
from __future__ import annotations

import argparse
import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

TEAM = Path(__file__).resolve().parent
BOARD = TEAM / "board.json"
IDEAS = TEAM / "ideas.json"
ROSTER = TEAM / "roster.json"
STATE = TEAM / "data" / "proactive_state.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"

TRACKS = ("创造", "研发", "开发")
QUOTA = {"创造": 2, "研发": 2, "开发": 2}
AUTO_GOAL_PER_WEEK = 1
MAX_NEW_PER_ROUND = 4          # 单轮新造任务上限，防止看板膨胀
KICK_COOLDOWN_H = 3            # 同一人被 kick 的冷却，避免每轮刷优先级
KICK_PRIORITY = 1

# 三轨题库：每条 (轨道, 标题, detail 里的真实验收口径)
# 只放和 AmikaNG / 龙女主线有关、且确实"还没做"的东西；引擎会先跟看板+ideas 去重。
TRACK_IDEAS: list[tuple[str, str, str, str]] = [
    # ---- 创造：0→1，此前仓库里不存在 ----
    ("创造", "龙女「未说完的话」续接机制",
     "做一件仓库里没有的东西：用户话说到一半被打断/超时，龙女能记住未完成意图并在下一轮主动接回。\n"
     "验收：`git grep -i unfinished_intent` 在改动前为空；新增脚本跑一次真实 stdout（贴原始输出）；"
     "给出至少 1 条「被打断→下一轮接回」的端到端日志片段。",
     "memory"),
    ("创造", "龙女「同一问题换三种人格说法」生成器",
     "同一事实按当前情绪状态机三种档位（平静/兴奋/低落）给出措辞不同的回答，此前不存在。\n"
     "验收：`git grep -i persona_rephrase` 改动前为空；一条命令产出 3 条真实输出（贴 stdout）；"
     "人工判断语义一致、措辞确实不同。",
     "persona"),
    ("创造", "互动事件协议 v0 的「打断」事件族",
     "在现有互动事件协议里补一个此前不存在的语义：打断（barge-in）事件族，含开始/取消/恢复。\n"
     "验收：协议文件里 `git grep -i barge_in` 改动前为空；给出事件样例 JSON 与一次回放验证输出。",
     "protocol"),
    ("创造", "学习卡 → 可运行练习题的自动出题器",
     "把 D:\\AmikaNG\\docs\\study 的学习卡自动变成可运行练习题（含期望输出），此前不存在。\n"
     "验收：`git grep -i study_to_exercise` 改动前为空；对 1 张真实学习卡生成 3 道题，并真的跑通其中 1 道。",
     "study"),
    # ---- 研发：未知→已知，必须给前后可对比数字 ----
    ("研发", "记忆召回 top-k 与回答准确率的曲线",
     "在固定 30 条评测问句上扫 k=1/3/5/10，量出召回条数与答对率的对应关系。\n"
     "验收：一张表（k / 命中率 / 答对率 / 平均 token 成本），改造前后同一脚本同一数据集可复现；"
     "给出最优 k 与理由。",
     "memory"),
    ("研发", "流式 TTS 首字延迟 vs 断句粒度的权衡",
     "同一批 20 句文本，比较按标点断句与按 6/10/16 字滑窗断句的首包延迟与打断响应时间。\n"
     "验收：三项数字（首包 ms、打断响应 ms、拼接瑕疵数）各自有前后对比，样本量与命令写清。",
     "voice"),
    ("研发", "端侧量化档位对龙女回复质量的影响",
     "q4/q8/fp16 三档在同一 50 条问句上的困惑度与人工可读性评分。\n"
     "验收：三档各一组真实数字 + 一次单变量改动记录（其余参数不动）。",
     "model"),
    ("研发", "情绪状态机阈值敏感性分析",
     "把情绪切换阈值扫 ±20%，看误切率与用户可感知突兀度的变化。\n"
     "验收：阈值-误切率曲线上的真实数字，指出当前阈值是否在平台区。",
     "persona"),
    # ---- 开发：方案→产品，要能装能跑能回滚 ----
    ("开发", "龙女桌面端一键安装→启动→卸载全链路",
     "把已有安装包做成可重复的端到端链路，而不是「能装上就算」。\n"
     "验收：执行 `执行安装命令`；记录退出码、安装产物路径与 sha256；完成一次从零安装→启动→卸载；"
     "失败时给出明确回滚步骤（卸载命令 + 残留目录清单）。",
     "release"),
    ("开发", "每日看板 HTML 快照的可发布版",
     "把看板导出成单文件 HTML，任何人打开就能看到今日三轨产出与阻塞。\n"
     "验收：一条命令生成 HTML，产物路径 + sha256；浏览器打开截图 1 张；旧版本保留可回滚。",
     "ops"),
    ("开发", "语音链路健康自检命令（一条命令出结论）",
     "把麦克风→ASR→LLM→TTS 的连通性做成一条自检命令，输出人可读结论。\n"
     "验收：执行命令；贴真实输出（各段耗时与通过/失败）；故意断一段能正确报错；给出回滚方式。",
     "voice"),
    ("开发", "团队日志可读化 CLI（journal → 人话日报）",
     "journal.jsonl 有坏字节、事件杂，做一条命令出人话日报。\n"
     "验收：执行命令；产物路径 + sha256；坏字节行不会崩（用 errors=replace）；对照原始日志抽 3 条核对无误。",
     "ops"),
]

AUTO_GOAL_TMPL = (
    "这条活由 {name} 自己定，不用等派单：\n"
    "① 目标：今天你自己判断最该推进的一件事是什么（写下来，一句话）。\n"
    "② 为什么是它：不等安排的依据（哪个阻塞/哪条线断了/哪个机会在窗口期）。\n"
    "③ 验收：你自己定口径，要么给数字（前后对比），要么给布尔（存在/不存在、跑通/没跑通）。\n"
    "④ 对齐：属于 {line} 线，做完在 result 里写清产物路径与命令。\n"
    "定完直接干，不要回问老板。"
)


# ------------------------------------------------------------------ 基础
def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def log(msg: str) -> None:
    print(f"[{now()}] {msg}", flush=True)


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


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def tasks() -> list[dict]:
    return (load(BOARD, {}) or {}).get("tasks") or []


def roster() -> list[dict]:
    return (load(ROSTER, {}) or {}).get("members") or []


def duty_of(mid: str = "") -> dict:
    d, p, b = {}, {}, {}
    for t in tasks():
        o = t.get("owner")
        st = t.get("status")
        if st == "doing":
            d[o] = d.get(o, 0) + 1
        elif st in ("pending", "review"):
            p[o] = p.get(o, 0) + 1
        elif st == "blocked":
            b[o] = b.get(o, 0) + 1
    return {"doing": d, "pending": p, "blocked": b}


def track_of(title: str) -> str | None:
    s = str(title or "")
    for tr in TRACKS:
        if s.startswith(tr + "｜"):
            return tr
    if s.startswith("自主｜"):
        return "自主"
    return None


def today_counts() -> dict:
    c = {tr: 0 for tr in TRACKS}
    c["自主"] = 0
    d0 = today()
    for t in tasks():
        if str(t.get("created") or "")[:10] != d0:
            continue
        # 被判废/阻塞的单不计入配额：否则一条假完成的重复单就能把当日轨道"填满"
        if t.get("status") == "blocked":
            continue
        tr = track_of(t.get("title") or "")
        if tr:
            c[tr] += 1
    return c


def title_keys() -> set[str]:
    keys = set()
    for x in tasks() + (load(IDEAS, []) or []):
        keys.add(str(x.get("title") or "")[:16])
    return keys


def _bigrams(s: str) -> set[str]:
    s = "".join(ch for ch in str(s or "") if ch.strip())
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) > 1 else {s}


def near_dup(title: str, exclude: set[str] | None = None, th: float = 0.25) -> str | None:
    """按字符二元组重叠率判重：前 16 字一样算重，语义近似（换皮）也算重。
    T472「开发｜龙女桌面端一键安装→启动→卸载全链路」撞上已有 T248「开发｜龙女桌面版一键安装与卸载」，
    就是只比前 16 字漏掉的那种换皮重复。"""
    a = _bigrams(str(title).split("｜", 1)[-1])
    for x in tasks() + (load(IDEAS, []) or []):
        t = str(x.get("title") or "")
        if exclude and t in exclude:
            continue
        b = _bigrams(t.split("｜", 1)[-1])
        if not a or not b:
            continue
        j = len(a & b) / max(1, len(a | b))
        if j >= th:
            return t
    return None


# ------------------------------------------------------------------ 建任务
def create_task(title: str, owner: str, detail: str, priority: int = 2, by: str = "proactive") -> str:
    import autonomy  # 取号自愈 + 代码/文本降级都在这里
    mode = "code" if ("脚本" in detail or "命令" in detail or "git grep" in detail) else "text"
    return autonomy.create_task(title, owner,
                                detail=detail, priority=priority, mode=mode, by=by)


def free_members(excl: set[str], post_hint: str = "", need_perm: str = "") -> list[str]:
    """真空转的人：doing=0 且 pending=0；post 命中提示者优先；need_perm 要求有对应权限
    （三轨都是写码/跑命令的活，派给没有 code 权限的人会被降级成纯文本，交付线就断了）。"""
    d = duty_of()
    out = []
    for m in roster():
        mid = m.get("id")
        if not mid or mid in excl:
            continue
        if need_perm:
            try:
                import autonomy
                if not autonomy.can(mid, need_perm):
                    continue
            except Exception:  # noqa: BLE001
                pass
        if d["doing"].get(mid, 0) == 0 and d["pending"].get(mid, 0) == 0:
            hit = 1 if (post_hint and post_hint in str(m.get("post") or "")) else 0
            out.append((hit, mid))
    out.sort(key=lambda x: -x[0])
    return [mid for _, mid in out]


# ------------------------------------------------------------------ 主流程
def kick_idle(state: dict) -> list[str]:
    """闲置但有 backlog → 提优先级 + 记 journal（人没动，不是没活）。"""
    d = duty_of()
    locks = state.setdefault("kick_at", {})
    nowdt = datetime.now()
    kicked = []
    for m in roster():
        mid = m.get("id")
        if not mid or d["doing"].get(mid, 0) > 0:
            continue
        if d["pending"].get(mid, 0) <= 0:
            continue
        last = locks.get(mid)
        if last:
            try:
                if nowdt - datetime.strptime(last, "%Y-%m-%d %H:%M:%S") < timedelta(hours=KICK_COOLDOWN_H):
                    continue
            except Exception:  # noqa: BLE001
                pass
        mine = [t for t in tasks()
                if t.get("owner") == mid and t.get("status") in ("pending", "review")]
        if not mine:
            continue
        mine.sort(key=lambda t: (int(t.get("priority") or 3), str(t.get("created") or "")))
        top = mine[0]
        old = int(top.get("priority") or 3)
        if old > KICK_PRIORITY:
            board = load(BOARD, {})
            for t in board.get("tasks") or []:
                if t.get("id") == top.get("id"):
                    t["priority"] = KICK_PRIORITY
                    t["kicked_at"] = now()
                    break
            save(BOARD, board)
            journal("proactive_kick", member=mid, task=top.get("id"),
                    old_priority=old, reason="闲置未动：doing=0 但手上有待办")
            kicked.append(f"{mid}:{top.get('id')}")
            locks[mid] = now()
    return kicked


def fill_quota(state: dict) -> list[str]:
    """三轨配额缺口：只给真空转的人补，没人承接就记 quota_blocked。"""
    counts = today_counts()
    keys = title_keys()
    made = []
    used: set[str] = set()
    for tr in TRACKS:
        need = QUOTA[tr] - counts.get(tr, 0)
        if need <= 0:
            continue
        pool = []
        for x in TRACK_IDEAS:
            if x[0] != tr:
                continue
            if near_dup(f"{tr}｜{x[1]}"):
                log(f"跳过换皮重复：{tr}｜{x[1]}")
                continue
            pool.append(x)
        for i in range(need):
            if i >= len(pool):
                journal("quota_blocked", track=tr, reason="题库已用完，需人工补题")
                break
            cand = free_members(used, need_perm="code")
            if not cand:
                journal("quota_blocked", track=tr, reason="no_idle_member_with_code")
                log(f"{tr} 轨缺 {need - i} 条，但没有空转且有写码权限的人，暂不堆单")
                break
            owner = cand[0]
            _, title, detail, area = pool[i]
            if near_dup(f"{tr}｜{title}"):
                log(f"跳过换皮重复（落单前复核）：{title}")
                continue
            if len(made) >= MAX_NEW_PER_ROUND:
                journal("quota_blocked", track=tr, reason="round_cap")
                break
            tid = create_task(f"{tr}｜{title}", owner, detail, priority=2)
            used.add(owner)
            made.append(f"{tid}:{tr}:{owner}")
            log(f"补 {tr} 轨 → {tid} {owner} {title}")
    state["round_members"] = sorted(used)
    return made


def push_auto_goal(state: dict) -> list[str]:
    """每人每周 ≥1 条「自主｜」自选目标；只推给真空转的人。"""
    d = duty_of()
    week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    had = set()
    for t in tasks():
        if str(t.get("title") or "").startswith("自主｜") and str(t.get("created") or "")[:10] >= week_ago:
            had.add(t.get("owner"))
    made = []
    for m in roster():
        mid = m.get("id")
        if not mid or mid in had:
            continue
        if d["doing"].get(mid, 0):
            continue
        # 手上有 2 件以上待办的人先消化积压；≤1 件的人可以自己起一条目标
        if d["pending"].get(mid, 0) > 1:
            continue
        if len(made) >= 2:
            break
        line = "通用"
        for t in tasks():
            if t.get("owner") == mid:
                tr = track_of(t.get("title") or "")
                if tr:
                    line = tr
                    break
        title = f"自主｜{m.get('name') or mid} 本周自选目标（自己定，不等派单）"
        detail = AUTO_GOAL_TMPL.format(name=m.get("name") or mid, line=line)
        tid = create_task(title, mid, detail, priority=2)
        made.append(f"{tid}:{mid}")
        log(f"推自主目标 → {tid} {mid}")
    return made


TRIAGE_MARK = "【自主裁决·本周一次】"
TRIAGE_TMPL = (
    "\n\n" + TRIAGE_MARK + "开动之前先花两分钟把你自己名下这 {n} 件重排一遍："
    "哪些保留、哪些合并成一条、哪些直接砍掉（砍了就在 board 里置 cancelled 并写一句理由）。"
    "然后写一句「我为什么先做这件」。顺序你定，定完就干，不许回问老板，"
    "也别把「重排」本身当成交付。"
)


def push_triage(state: dict) -> list[str]:
    """忙人（积压>1）不发新活——那只会把积压堆更高；
    改成在他最老的一条待办前贴一次「自己重排」的裁决要求：不新增任务，但要求他行使排序权。"""
    d = duty_of()
    week_ago = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    got = set()  # 近 7 天已经拿到自选目标或已被要求裁决的人
    for t in tasks():
        if str(t.get("title") or "").startswith("自主｜") and str(t.get("created") or "")[:10] >= week_ago:
            got.add(t.get("owner"))
        if str(t.get("triage_prompted") or "") >= week_ago:
            got.add(t.get("owner"))
    board = load(BOARD, {}) or {}
    touched = []
    for m in roster():
        mid = m.get("id")
        if not mid or mid in got or d["pending"].get(mid, 0) <= 1:
            continue
        mine = sorted([t for t in board.get("tasks") or []
                       if t.get("owner") == mid and t.get("status") == "pending"],
                      key=lambda t: int(re.sub(r"\D", "", str(t.get("id") or "0")) or 0))
        tgt = next((t for t in mine if TRIAGE_MARK not in str(t.get("detail") or "")), None)
        if not tgt:
            continue
        tgt["detail"] = str(tgt.get("detail") or "") + TRIAGE_TMPL.format(n=d["pending"].get(mid, 0))
        tgt["triage_prompted"] = today()
        touched.append(f"{tgt.get('id')}:{mid}")
        if len(touched) >= 4:  # 每轮最多 4 人，避免一次性改太多单
            break
    if touched:
        save(BOARD, board)
        for x in touched:
            journal("triage_prompted", task=x.split(":")[0], owner=x.split(":")[1])
    return touched


def report(state: dict, kicked, made_q, made_g) -> dict:
    counts = today_counts()
    d = duty_of()
    idle = [m.get("id") for m in roster()
            if d["doing"].get(m.get("id"), 0) == 0]
    idle_backlog = [i for i in idle if d["pending"].get(i, 0) > 0]
    self_n = sum(1 for t in tasks() if str(t.get("created") or "")[:10] == today()
                 and str(t.get("by") or "").startswith("self"))
    rep = {
        "date": today(), "counts": counts, "quota": QUOTA,
        "gap": {tr: max(0, QUOTA[tr] - counts.get(tr, 0)) for tr in TRACKS},
        "idle": idle, "idle_with_backlog": idle_backlog,
        "kicked": kicked, "made_quota": made_q, "made_auto_goal": made_g,
        "self_started_today": self_n,
    }
    state["last_report"] = rep
    journal("proactive_report", **{k: rep[k] for k in ("counts", "gap", "self_started_today")},
            idle=len(idle), kicked=len(kicked), new=len(made_q) + len(made_g))
    return rep


def run(dry: bool = False) -> dict:
    state = load(STATE, {})
    if dry:
        counts = today_counts()
        d = duty_of()
        gap = {tr: max(0, QUOTA[tr] - counts.get(tr, 0)) for tr in TRACKS}
        idle = [m.get("id") for m in roster() if d["doing"].get(m.get("id"), 0) == 0]
        return {"counts": counts, "gap": gap, "idle": idle,
                "idle_with_backlog": [i for i in idle if d["pending"].get(i, 0) > 0],
                "free": free_members(set())}
    kicked = kick_idle(state)
    made_q = fill_quota(state)
    made_g = push_auto_goal(state)
    triaged = push_triage(state)
    rep = report(state, kicked, made_q, made_g)
    rep["triaged"] = len(triaged)
    state["updated"] = now()
    save(STATE, state)
    return rep


def status() -> None:
    st = load(STATE, {})
    counts = today_counts()
    d = duty_of()
    print(f"== 主动性看板 {today()} ==")
    for tr in TRACKS:
        got, need = counts.get(tr, 0), QUOTA[tr]
        print(f"  {tr}轨  {got}/{need}  {'OK' if got >= need else '缺口 ' + str(need - got)}")
    print(f"  自主目标 {counts.get('自主', 0)} 条（每周每人 ≥{AUTO_GOAL_PER_WEEK}）")
    print(f"  今日由成员自发（by=self）的任务：{sum(1 for t in tasks() if str(t.get('created') or '')[:10] == today() and str(t.get('by') or '').startswith('self'))}")
    idle = [m.get("id") for m in roster() if d["doing"].get(m.get("id"), 0) == 0]
    print(f"  闲置(doing=0)：{idle}")
    print(f"  其中手上有待办却没动：{[i for i in idle if d['pending'].get(i, 0) > 0]}")
    print(f"  真空转(doing=0 且 pending=0)：{free_members(set())}")
    if st.get("last_report"):
        print(f"  上轮：{st['updated']}  kick={len(st['last_report'].get('kicked') or [])}  "
              f"新增={len(st['last_report'].get('made_quota') or []) + len(st['last_report'].get('made_auto_goal') or [])}")


def watch(interval: int) -> None:
    log(f"proactive watch 起：{interval}s")
    while True:
        try:
            rep = run()
            log(f"轮次完成 gap={rep['gap']} kick={len(rep['kicked'])} "
                f"新增={len(rep['made_quota']) + len(rep['made_auto_goal'])}")
        except Exception as exc:  # noqa: BLE001
            log(f"轮次失败：{exc!r}")
            journal("proactive_error", err=repr(exc)[:300])
        time.sleep(max(300, interval))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="status", choices=("status", "run", "watch"))
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--interval", type=int, default=1800)
    a = ap.parse_args()
    if a.cmd == "status":
        status()
    elif a.cmd == "run":
        r = run(dry=a.dry)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        watch(a.interval)


if __name__ == "__main__":
    main()