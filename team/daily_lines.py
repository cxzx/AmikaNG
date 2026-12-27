"""每一条线每天开会（daily_lines.py · 注册表驱动）

老板 2026-12-26 两次定调：
  「学术、科研、技术方面、设计方面都需要每天开会讨论！」
  「等等……都需要每天开会讨论！」（=不止这五条，同类线都算）

所以线不写死在代码里，全在 team/daily_lines.json：
    学习 / 学术 / 科研 / 技术 / 设计 / 产品 / 经营 / 评测 / 语音 / 人力 / 法务 / 文档
加一条线只改 json。每线每天一次，时间错开 45 分钟，议题必须带当天真实材料。

用法：
    python daily_lines.py status                # 今天各线开没开
    python daily_lines.py run --line 技术       # 立刻开一条（后台）
    python daily_lines.py run --line 技术 --dry # 只看议题
    python daily_lines.py serial                # 今天没开的线依次开完（前台阻塞）
    python daily_lines.py watch                 # 常驻：按表开、错过补开
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from datetime import datetime, date
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
DATA = TEAM / "data"
REPO = Path(r"D:\AmikaNG")
DOCS = REPO / "docs" / "study"
JOURNAL = TEAM / "logs" / "journal.jsonl"
REGISTRY = TEAM / "daily_lines.json"
PYW = Path(r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\pythonw.exe")
DETACHED = 0x00000008 | 0x08000000

sys.path.insert(0, str(TEAM))
import problem_meeting  # noqa: E402


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def load_registry() -> tuple[list[dict], float]:
    try:
        d = json.loads(REGISTRY.read_text(encoding="utf-8"))
        lines = [l for l in d.get("lines", []) if l.get("key") and l.get("panel")]
        return lines, float(d.get("budget_cap_ratio", 0.6))
    except Exception as exc:  # noqa: BLE001
        journal("daily_lines_registry_fail", err=str(exc)[:200])
        return [], 0.6


LINES, CAP = load_registry()
BY_KEY = {l["key"]: l for l in LINES}


def _mark_path(key: str, day: str) -> Path:
    return DATA / f"daily_line_{key}_{day}.json"


def done_today(key: str) -> bool:
    return _mark_path(key, date.today().isoformat()).exists()


def _mark(key: str, **kw) -> None:
    p = _mark_path(key, date.today().isoformat())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **kw},
                            ensure_ascii=False), encoding="utf-8")


def _board() -> list[dict]:
    try:
        b = json.loads((TEAM / "board.json").read_text(encoding="utf-8"))
        return b["tasks"] if isinstance(b, dict) else b
    except Exception:  # noqa: BLE001
        return []


def _recent_fails(n: int = 3000) -> dict:
    out: dict[str, int] = {}
    try:
        for line in JOURNAL.open(encoding="utf-8", errors="replace").readlines()[-n:]:
            try:
                ev = json.loads(line).get("event", "")
            except Exception:  # noqa: BLE001
                continue
            if ev.endswith("_fail") or ev in ("paid_guard_skip", "expensive_skip", "meeting_fail"):
                out[ev] = out.get(ev, 0) + 1
    except FileNotFoundError:
        pass
    return out


# ---------- 材料（每条线按 material 类型取当天真数） ----------

def m_study() -> str:
    p = DATA / "kaggle_digest.json"
    d = None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    if not d or d.get("day") != date.today().isoformat():
        import kaggle_daily
        d = kaggle_daily.collect()
        kaggle_daily.write_brief(d)
        p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    c = (d.get("comps") or [{}])[0].get("ref", "无")
    k = (d.get("kernels") or [{}])[0].get("title", "无")
    x = (d.get("datasets") or [{}])[0].get("ref", "无")
    return (f"Kaggle 今日比赛 {c}；最高赞 notebook《{str(k)[:26]}》；数据集 {x}。"
            f"只留 1-3 条今天动手并写成 [[task:]]；学不到的写原因")


def m_arxiv() -> str:
    today = date.today().isoformat()
    cards = sorted(DOCS.glob(f"{today}_*.md"))[:3] if DOCS.exists() else []
    if not cards:
        cards = sorted([p for p in DOCS.glob("*_*.md") if not p.name.startswith("kaggle_")],
                       key=lambda p: p.stat().st_mtime, reverse=True)[:2]
    if not cards:
        return "今天没有学习卡（学术线先定读哪几篇，别空转）"
    bits, empty = [], []
    for c in cards:
        try:
            txt = c.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            txt = ""
        if len(txt) < 120:
            empty.append(c.name)
            continue
        # 取卡里的核心思想那一段，会议直接看内容而不是看文件名
        m = re.search(r"【核心思想】(.*?)(?=【|$)", txt, re.S)
        core = " ".join((m.group(1) if m else txt).split())[:120]
        bits.append(f"《{c.stem[-30:]}》{core}")
    txt = "；".join(bits) or "卡片全是空的"
    if empty:
        txt += f"（另有 {len(empty)} 张空卡待修：{empty[0][:24]}）"
    # 论文流水线状态：学术线每天必须看一眼「这篇论文走到第几段、卡在哪条门禁」
    try:
        import paper_pipeline as PP
        rows = PP.status_rows()
        if rows:
            seg = []
            for slug, cells in rows:
                nxt = PP.first_open(slug)
                bad = [k for k, ok, _ in cells if not ok]
                seg.append(f"{slug}：{len(cells) - len(bad)}/{len(cells)} 段过门禁"
                           + (f"，卡在 {nxt['key']} {nxt['name']}（{nxt['owner']}）" if nxt else "，可投稿"))
            txt += "｜论文流水线：" + "；".join(seg)
        else:
            txt += "｜论文流水线：还没有在建的论文（今天是立项还是继续读论文，会上定）"
    except Exception as exc:  # noqa: BLE001
        txt += f"｜论文流水线状态读取失败：{exc!r}"[:120]
    return f"学习卡正文：{txt}。每条给「能不能用、缺什么证据、下一步验证方式」"


def m_ideas() -> str:
    try:
        items = json.loads((TEAM / "ideas.json").read_text(encoding="utf-8"))
        items = items if isinstance(items, list) else items.get("ideas", [])
    except Exception:  # noqa: BLE001
        items = []
    pend = [i for i in items if isinstance(i, dict) and str(i.get("status", "pending")) in ("pending", "new", "")]
    top = "；".join(str(i.get("title", ""))[:24] for i in pend[:3]) or "队列为空"
    return f"复现队列待办 {len(pend)} 条，前三：{top}。定今天复现哪条、单变量怎么控、验收看什么数"


def m_wallet() -> str:
    try:
        w = json.loads((DATA / "muchenyun_wallet.json").read_text(encoding="utf-8"))
        bal = w.get("balance_yuan") or w.get("balance")
        spend = w.get("today_actual_cost") or w.get("today_cost")
        util = w.get("daily_budget_yuan") or w.get("daily_budget")
        return (f"沐晨云余额 {bal} 元、今日实花 {spend} 元、日额度 {util} 元。"
                f"定今天：钱够不够撑到月底、接单和降本各做一件什么")
    except Exception as exc:  # noqa: BLE001
        return f"钱包数据读不到（{str(exc)[:50]}），会上先查 mcy_wallet.py"


def m_board(cfg: dict) -> str:
    owners = set(cfg.get("panel") or [])
    tasks = _board()
    mine = [t for t in tasks if t.get("owner") in owners]
    cnt = {s: sum(1 for t in mine if t.get("status") == s) for s in ("doing", "pending", "blocked")}
    pick = [t for t in mine if t.get("status") in ("doing", "blocked")][:3]
    names = "；".join(f"{t.get('id')} {str(t.get('title'))[:18]}（{t.get('status')}）" for t in pick)[:220]
    fails = _recent_fails()
    ftxt = "、".join(f"{k}×{v}" for k, v in sorted(fails.items(), key=lambda kv: -kv[1])[:3]) or "无"
    return (f"本线在办 {cnt['doing']}、待办 {cnt['pending']}、受阻 {cnt['blocked']}；"
            f"近期失败事件：{ftxt}。在办样本：{names or '无'}。"
            f"定今天推进哪一件、谁做、怎么验")


MATERIALS = {"study": m_study, "arxiv": m_arxiv, "ideas": m_ideas, "wallet": m_wallet, "board": m_board}


def topic_for(cfg: dict) -> str:
    key = cfg["key"]
    fn = MATERIALS.get(cfg.get("material", "board"), m_board)
    try:
        mat = fn() if fn is not m_board else fn(cfg)
    except Exception as exc:  # noqa: BLE001
        mat = f"材料读取失败（{str(exc)[:60]}），会上自己查"
    return f"{key}线日会（{date.today().isoformat()}）：{cfg.get('purpose', '今天推进什么')}。材料：{mat}"


def budget_ok() -> tuple[bool, str]:
    """花钱闸：今日实花超过日额度×CAP 就少开几条，只保学习/技术。"""
    spend = cap = 0.0
    try:
        w = json.loads((DATA / "muchenyun_wallet.json").read_text(encoding="utf-8"))
        spend = float(w.get("today_actual_cost") or w.get("today_cost") or 0)
        cap = float(w.get("daily_budget_yuan") or w.get("daily_budget") or 0)
    except Exception:  # noqa: BLE001
        pass
    if not cap:
        try:
            c = json.loads((TEAM / "usage_config.json").read_text(encoding="utf-8"))
            cap = float(c.get("paid_daily_budget_synced") or 0) or float(c.get("hard_stop_yuan") or 0)
        except Exception:  # noqa: BLE001
            cap = 0.0
    if not cap:
        return True, f"今日 {spend:.2f} 元（无额度数据，按默认可开）"
    cap *= CAP
    if spend > cap:
        return False, f"今日已花 {spend:.2f} > 上限 {cap:.2f}"
    return True, f"今日 {spend:.2f}/{cap:.2f}"


def run_one(key: str, dry: bool = False, block: bool = False) -> str:
    cfg = BY_KEY.get(key)
    if not cfg:
        return f"注册表里没有这条线：{key}（改 daily_lines.json）"
    topic = topic_for(cfg)
    if dry:
        print(f"[{key}] {topic}")
        return "dry"
    sig = f"dailyline-{key}-{date.today().isoformat()}"
    if block:
        try:
            problem_meeting.run_meeting(topic, cfg["panel"], sig, "mingshu")
        except Exception as exc:  # noqa: BLE001
            journal("daily_line_fail", line=key, err=str(exc)[:200])
            _mark(key, state="failed", err=str(exc)[:160])
            return f"{key} 线会失败：{exc}"
        _mark(key, state="done", topic=topic[:200])
        journal("daily_line", line=key, mode="serial", topic=topic[:150])
        return f"{key} 线会已开完"
    note = problem_meeting.convene(topic, cfg["panel"], sig=sig, cooldown_h=20, convener="mingshu")
    _mark(key, state="spawned", topic=topic[:200])
    journal("daily_line", line=key, mode="spawn", topic=topic[:150])
    return note


def serial_all(force: bool = False) -> int:
    for cfg in LINES:
        key = cfg["key"]
        if done_today(key) and not force:
            print(f"[{key}] 今天已开过，跳过", flush=True)
            continue
        ok, why = budget_ok()
        if not ok and key not in ("学习", "技术"):
            print(f"[{key}] 跳过：{why}", flush=True)
            _mark(key, state="skipped_budget", why=why)
            continue
        t0 = time.time()
        print(f"[{datetime.now():%H:%M}] 开 {key} 线会（{why}）…", flush=True)
        print("      " + run_one(key, block=True), flush=True)
        print(f"[{datetime.now():%H:%M}] {key} 用时 {time.time()-t0:.0f}s", flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--line"); r.add_argument("--all", action="store_true")
    r.add_argument("--dry", action="store_true")
    s = sub.add_parser("serial"); s.add_argument("--force", action="store_true")
    sub.add_parser("status"); sub.add_parser("watch")
    a = ap.parse_args()

    if not LINES:
        print("注册表为空或读不到：", REGISTRY); return 2

    if a.cmd == "status":
        ok, why = budget_ok()
        print(f"预算：{why}（上限系数 {CAP}）")
        for cfg in LINES:
            k = cfg["key"]
            p = _mark_path(k, date.today().isoformat())
            st, extra = "未开", ""
            if p.exists():
                st = "已开"
                try:
                    extra = json.loads(p.read_text(encoding="utf-8")).get("state", "")
                except Exception:  # noqa: BLE001
                    pass
            print(f"  {k:4s}（{cfg['hour']:02d}:{cfg['minute']:02d}）{st} {extra}")
        return 0

    if a.cmd == "serial":
        return serial_all(force=a.force)

    if a.cmd == "run":
        if a.all:
            subprocess.Popen([str(PYW), str(Path(__file__).resolve()), "serial"],
                             cwd=str(TEAM), creationflags=DETACHED, close_fds=True)
            print(f"后台串行开今天没开的线（{len(LINES)} 条，一条接一条）")
            return 0
        if not a.line:
            print("需要 --line 或 --all"); return 2
        print(run_one(a.line, dry=a.dry))
        return 0

    fired: dict[str, str] = {}
    while True:
        now = datetime.now()
        day = now.date().isoformat()
        for cfg in LINES:
            k = cfg["key"]
            if fired.get(k) == day:
                continue
            due = (now.hour, now.minute) >= (cfg["hour"], cfg["minute"])
            if not due:
                continue
            if done_today(k):
                fired[k] = day
                continue
            ok, why = budget_ok()
            if not ok and k not in ("学习", "技术"):
                _mark(k, state="skipped_budget", why=why)
                fired[k] = day
                journal("daily_line_skip", line=k, why=why)
                print(f"[{now:%H:%M}] {k} 跳过：{why}", flush=True)
                continue
            print(f"[{now:%H:%M}] {run_one(k)}", flush=True)
            fired[k] = day
        time.sleep(120)


if __name__ == "__main__":
    raise SystemExit(main())