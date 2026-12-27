"""团队自检与自愈（selfcheck）——老板 2026-12-27：「像这样的问题让团队自己检查并修复」。

背景：今天连出三个同类事故，都是"人肉发现"的：
  ① PATH_RE 不认盘符 → 只读附件静默为空，成员回"读不到文件"；
  ② P0 计划里写的 team/plugins/distill.py、scripts/privacy_scrub.py、eval/suite/eval_set_v1.jsonl
     在 D 盘根本不存在，却写着"已读源码确认存在"；
  ③ Copilot 每小时 60 次上限，一天触发 989 次 copilot_quota_skip，批量活被拖成超时。
这三件事的共同点：**都属于"可以用一条命令查出来"的事实**，不该等老板追问。

所以这里做成一个可重复跑的检查表：每条 check 有 detect()（查事实）和 heal()（能自动修的自动修，
修不了的自动开任务派给责任人）。站会跑之前先跑一遍，结果写进日报；定时循环也会跑。

用法：
  python ops/selfcheck.py            # 只检查，不改任何东西
  python ops/selfcheck.py --fix      # 能自愈的直接修，其余自动开任务
  python ops/selfcheck.py --json     # 机器可读
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import orchestrator as O  # noqa: E402

D_REPO = Path(r"D:\AmikaNG")
C_REPO = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest")
DOCS = D_REPO / "docs"
DAILY = HERE / "daily"
STATE = HERE / "data" / "selfcheck_state.json"
REPORT = DOCS / "team" / f"自检-{datetime.now():%Y-%m-%d}.md"

# C→D 必须存在的镜像目录（老板要求「所有内容优存 D 盘」）
MIRROR_DIRS = ["team/plugins", "scripts", "eval", "team/ops"]
SKIP_PARTS = {"logs", "data", "outbox", "artifacts", "secrets", "__pycache__", "node_modules", ".git"}
KEEP_EXT = {".py", ".json", ".md", ".txt", ".yml", ".yaml", ".ps1", ".cmd", ".jsonl", ".iss", ".toml", ".cfg", ".ini"}

PATHISH = re.compile(r"(?:[A-Za-z][:：][\\/])?(?:[\w\-.一-龥]+[\\/])*[\w\-.一-龥]+"
                     r"\.(?:py|md|json|jsonl|txt|yml|yaml|ps1|cmd|iss|toml|cfg|ini)(?![\w\-])")

# "文档里点到这个路径"不等于"承诺这个文件存在"，下面四类先分流再判缺件：
RUNTIME_PARTS = {"logs", "log", "runtime", "data", "secrets", "profiles", ".kaggle",
                 "artifacts", "outbox", "__pycache__", "node_modules", "cache", "temp", "tmp"}
RUNTIME_FILES = {"journal.json", "usage.json", "usage.jsonl", "revenue.json", "kaggle.json",
                 "selfcheck_state.json", "growth_ledger.json", "board.json", "context_usage.json"}
PLAN_WORDS = ("计划", "拟", "待建", "待补", "新建", "新增", "将创建", "要建", "落地项", "落点",
              "规划", "建议", "打算", "目标路径", "TODO", "尚未创建", "还没创建", "未创建",
              "要么补出", "占位", "将补", "需补", "缺件", "建台账")
PROPOSAL_MARK = ("新想法-", "提案", "ideas-")
PLACEHOLDER = re.compile(r"YYYY|yyyy|xxx|XXX|\{\{|<[^>]{0,40}>|路径\.|文件名\.|示例\.|\.\.\.?")
# 文档自己承认"这个还没建"（缺失/不存在/待建）——不算文档与事实不符，但**必须挂单**，
# 否则就是"写在文档里的欠账没人认领"，比误报更危险。
GAP_WORDS = ("缺失", "不存在", "未创建", "尚未创建", "还没创建", "待建", "待补", "TODO", "缺件")


def _is_runtime_path(s: str) -> bool:
    low = s.lower().replace("/", "\\")
    if Path(low).name in RUNTIME_FILES:
        return True
    return bool(RUNTIME_PARTS & set(p for p in low.split("\\") if p))


# ---------- 工具 ----------
def _lines() -> list[dict]:
    out = []
    p = HERE / "logs" / "journal.jsonl"
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            pass
    return out


def _today() -> str:
    return f"{datetime.now():%Y-%m-%d}"


def _repo_names() -> set[str]:
    """全仓文件名词典（带缓存，1 天有效）。

    为什么不全量 rglob：C 盘工作副本里还挂着 runtime/pydeps、datasets 等几万个文件，
    每次自检都爬一遍会把 5 分钟的检查拖成半小时——自检本身不能成为新的卡点。
    """
    cache = STATE.parent / "selfcheck_names.json"
    try:
        if cache.exists() and time.time() - cache.stat().st_mtime < 86400:
            return set(json.loads(cache.read_text(encoding="utf-8")))
    except Exception:  # noqa: BLE001
        pass
    names: set[str] = set()
    targets = ([D_REPO / d for d in ("docs", "team", "scripts", "eval", "amika_ng", "tests")]
               + [C_REPO / d for d in ("team", "scripts", "eval", "amika_ng")])
    for root in targets:
        if not root.exists():
            continue
        for f in root.rglob("*"):
            try:
                if f.is_file() and f.suffix.lower() in KEEP_EXT:
                    names.add(f.name.lower())
            except OSError:
                continue
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(sorted(names), ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return names


def _board() -> dict:
    return json.loads((HERE / "board.json").read_text(encoding="utf-8"))


def _save_board(b: dict) -> None:
    bak = HERE / f"board.json.bak-selfcheck-{datetime.now():%H%M%S}"
    shutil.copy2(HERE / "board.json", bak)
    (HERE / "board.json").write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")


def _new_task(b: dict, title: str, owner: str, detail: str, priority: int = 2) -> str:
    n = max(int(re.sub(r"\D", "", t["id"]) or 0) for t in b["tasks"]) + 1
    tid = f"T{n}"
    b["tasks"].append({
        "id": tid, "title": title, "detail": detail, "owner": owner, "status": "pending",
        "priority": priority, "rejects": 0, "tries": 0, "result": "",
        "created": datetime.now().isoformat(timespec="seconds"),
        "updated": datetime.now().isoformat(timespec="seconds"), "source": "selfcheck",
    })
    return tid


# ---------- 检查项 ----------
def check_mirror(fix: bool) -> dict:
    """C 盘有、D 盘没有的关键目录 → 镜像过去（老板要求全部落 D）。"""
    missing, copied = [], 0
    for rel in MIRROR_DIRS:
        src, dst = C_REPO / rel, D_REPO / rel
        if not src.exists() or dst.exists():
            continue
        missing.append(rel)
        if fix:
            for f in src.rglob("*"):
                if not f.is_file() or f.suffix.lower() not in KEEP_EXT:
                    continue
                if SKIP_PARTS & set(part.lower() for part in f.parts):
                    continue
                tgt = dst / f.relative_to(src)
                tgt.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, tgt)
                copied += 1
    return {"name": "D盘镜像", "ok": not missing, "detail": f"缺 {missing}" if missing else "关键目录齐全",
            "fixed": copied > 0, "note": f"已镜像 {copied} 个文件" if copied else ""}


def check_doc_refs(fix: bool) -> dict:
    """"文档里点名的文件到底在不在"——只追问**声称已存在却查不到**的那类。

    2026-12-27 第二版（老板追问"这个也要 100%"）。第一版报了 42 条，其中三类根本不是欠账：
      · 运行时产物（logs/usage.jsonl、data/、runtime/、profiles/、.kaggle/kaggle.json）——
        本来就不入库，文档写"结果落在这里"是说明位置，不是承诺已有；
      · 提案里的文件名（docs/team/新想法-*.md）——成员写的是"我打算新增这个文件"；
      · 模板占位（result-YYYYMMDD.md、experiments/xxx.py）——不是真实路径。
    这些混进来会让"缺件数"永远清不到 0，真正的欠账反被淹掉。所以按四类分流，逐类计数公开，
    只有第四类（文档**断言**存在、实际两边都没有、且没有任何"计划/待建"措辞）才算缺陷。
    """
    cutoff = time.time() - 3 * 86400
    texts: list[tuple[str, str]] = []
    for p in DOCS.rglob("*.md"):
        try:
            if p.stat().st_mtime >= cutoff:
                texts.append((str(p.relative_to(D_REPO)), p.read_text(encoding="utf-8", errors="ignore")))
        except Exception:  # noqa: BLE001
            continue
    dead: dict[str, str] = {}
    gaps: dict[str, str] = {}
    names = _repo_names()
    n_runtime = n_planned = n_placeholder = n_proposal = 0
    for where, txt in texts:
        proposal = any(m in where for m in PROPOSAL_MARK)
        first_row, header_planned = True, False
        for line in txt.splitlines():
            if not line.strip().startswith("|"):
                first_row, header_planned = True, False
            elif first_row:                       # 表头决定整张表是"计划表"还是"现状表"
                header_planned = any(w in line for w in PLAN_WORDS)
                first_row = False
            for raw in PATHISH.findall(line):
                if raw.startswith("http"):
                    continue
                s = raw.replace("：", ":").replace("/", "\\")
                if "\\n" in s or "\\t" in s:      # 转义残渣，不是路径
                    continue
                if "\\" not in s:                 # 只报"像项目产物"的（含目录层级）
                    continue
                # C_REPO.parent：文档里常有 `AmikaTest/local_model/x.py` 这种"相对 DoubaoWork"的写法
                cands = ([Path(s)] if re.match(r"^[A-Za-z]:", s)
                         else [D_REPO / s, C_REPO / s, C_REPO.parent / s])
                if any(c.is_file() for c in cands):
                    continue
                if Path(s).name.lower() in names:  # 同名文件在别处存在，不算缺件
                    continue
                if PLACEHOLDER.search(s):
                    n_placeholder += 1
                    continue
                if _is_runtime_path(s):
                    n_runtime += 1
                    continue
                if proposal:
                    n_proposal += 1
                    n_planned += 1
                    continue
                if header_planned or any(w in line for w in PLAN_WORDS):
                    n_planned += 1
                    continue
                if any(w in line for w in GAP_WORDS):
                    # 文档自己写明"这个还没有"——不算撒谎，但必须在看板上有认领任务
                    gaps.setdefault(s, where)
                    continue
                dead.setdefault(s, where)
    b = _board()
    hay = " ".join(f"{t.get('title', '')} {t.get('detail', '')}" for t in b["tasks"])

    def _covered(path: str) -> bool:
        return path in hay or Path(path).name in hay

    unowned = {s: w for s, w in gaps.items() if not _covered(s)}
    made = []
    if fix and (dead or unowned):
        for s, where in list(dead.items())[:3]:
            if _covered(s):
                continue
            tid = _new_task(b, f"自检：文档引用的文件不存在——{s}",
                            "moyan", f"来源 {where}。要么补出该文件，要么改文档不引用它。"
                                     f"交付时必须给出 `Test-Path` 或 `Get-ChildItem` 的真实输出。", 3)
            made.append(f"{tid}:{s}")
        for s, where in list(unowned.items())[:10]:
            tid = _new_task(b, f"自检：文档自认缺口必须补上——{s}",
                            "moyan", f"来源 {where}。文档已写明该产物缺失，看板上必须有认领的任务；"
                                     f"补出产物或把缺口写进 P0 计划并给出到期日。", 2)
            made.append(f"{tid}:{s}")
        if made:
            _save_board(b)
            hay += " " + " ".join(made)
    unowned = [s for s in unowned if not _covered(s)] if fix else list(unowned)
    triage = (f"分流：运行时产物 {n_runtime}｜提案 {n_proposal}｜模板占位 {n_placeholder}"
              f"｜带计划措辞 {n_planned - n_proposal}｜自认缺口 {len(gaps)}")
    ok = not dead and not unowned
    detail = (f"{len(dead)} 个「文档断言存在、实际查不到」" + (f"：{list(dead)[:4]}" if dead else "（0）")
              + f"｜{len(unowned)} 个「文档自认缺口」没有在册任务"
              + (f"：{unowned[:4]}" if unowned else "")
              + "｜" + triage)
    return {"name": "文档引用", "ok": ok, "detail": detail,
            "fixed": bool(made), "note": "已开任务 " + "、".join(made) if made else ""}


def check_attach_silent(fix: bool) -> dict:
    """只读附件静默为空：context_assembled 里 evidence=0 的占比。"""
    ev = [e for e in _lines() if e.get("event") == "context_assembled" and str(e.get("ts", "")).startswith(_today())]
    if not ev:
        return {"name": "附件静默", "ok": True, "detail": "今日无装配记录（未跑装配器或还没派活）",
                "fixed": False, "note": ""}
    zero = sum(1 for e in ev if not e.get("evidence"))
    rate = zero / len(ev)
    return {"name": "附件静默", "ok": rate <= 0.6, "detail": f"今日 {len(ev)} 次装配，其中 {zero} 次无证据块（{rate:.0%}）",
            "fixed": False,
            "note": "任务本身没点名文件属正常；若点名了却没附上，看 PATH_RE 与 _resolve_readable" if rate > 0.6 else ""}


def _usage_rows_since(since: datetime) -> int:
    """窗口内的真实调用行数（近似"派活量"），只读尾部 5000 行。"""
    p = HERE / "logs" / "usage.jsonl"
    if not p.exists():
        return 0
    n = 0
    try:
        tail = p.read_text(encoding="utf-8", errors="ignore").splitlines()[-5000:]
    except Exception:  # noqa: BLE001
        return 0
    for line in tail:
        try:
            r = json.loads(line)
            t = datetime.fromisoformat(str(r.get("ts"))[:19])
        except Exception:  # noqa: BLE001
            continue
        if t >= since:
            n += 1
    return n


def check_quota(fix: bool) -> dict:
    """Copilot 配额——按「最近 1 小时」窗口判，不按日累计。

    2026-12-27 修（老板：「这个也要 100%」）。原口径是「今日累计跳过 > 上限×3」，
    这个判定本身是错的：拿"一整天"的累计去比"每小时"的上限，只要团队跑满一天必然红。
    实测今天 1000+ 次跳过绝大多数发生在 cap 12→40→150 的调整之前，09:52 之后
    （cap=150、峰值用量 66/小时）一次都没有。真正的缺陷是两条，都已修：
      · 配额定得太低 → 改为按窗口峰值重新定价（峰值×1.5，封顶 240）；
      · 每派一次活就写一条 skip 日志 → orchestrator 改为每小时首条状态 + 一条汇总。
    """
    now = datetime.now()
    win = now - timedelta(hours=1)
    lines = _lines()

    def _t(e: dict):
        try:
            return datetime.fromisoformat(str(e.get("ts"))[:19])
        except Exception:  # noqa: BLE001
            return None

    n_skip, hourly = 0, {}
    for e in lines:
        ev = e.get("event")
        if ev not in ("copilot_quota_skip", "copilot_quota_rollup"):
            continue
        t = _t(e) or now
        if t >= win:
            n_skip += 1 + (int(e.get("suppressed") or 0) if ev == "copilot_quota_rollup" else 0)
        if ev == "copilot_quota_skip" and t.date() == now.date():
            key = str(e.get("ts"))[:13]
            hourly[key] = hourly.get(key, 0) + 1
    cap = int(O.usage_cfg().get("copilot_max_per_hour") or 60)
    disp = _usage_rows_since(win)
    rate = (n_skip / disp) if disp else 0.0
    peak = max(hourly.values()) if hourly else 0
    bad = n_skip > cap or rate > 0.35
    note, fixed = "", False
    if bad and fix:
        want = min(max(cap, int(max(peak, 1) * 1.5) + 1, 60), 240)
        if want != cap:
            cfgp = HERE / "usage_config.json"
            cfg = json.loads(cfgp.read_text(encoding="utf-8"))
            cfg["copilot_max_per_hour"] = want
            cfg["copilot_note_updated"] = (f"{now:%Y-%m-%d %H:%M} 自检按窗口峰值重新定价 "
                                           f"{cap}→{want}（分流率 {rate:.0%}，今日峰值 {peak}/小时）")
            cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            note, fixed = f"配额 {cap}→{want}（窗口分流率 {rate:.0%}，今日峰值 {peak} 次/小时）", True
        else:
            note = f"上限已是 {cap} 仍被分流 → 该改负载（并发/批大小）而不是继续抬上限"
    return {"name": "通道配额", "ok": not bad,
            "detail": (f"最近1小时 copilot 分流 {n_skip} 次 / 派活 {disp} 次（{rate:.0%}），"
                       f"上限 {cap}/小时；今日峰值 {peak}"),
            "fixed": fixed, "note": note}


def check_unlanded(fix: bool) -> dict:
    """"只说不写"被打回的任务：先重派一次；仍不落盘就**必须进会议议程**，不许无限重派。

    2026-12-27 修：原来 ok = 没有这类任务，于是"重派过一次仍失败"的条目会永远把检查压红，
    机器再怎么跑也不可能把它变绿——这正是"永远到不了 100%"的那类假红。现在口径改成：
    没有**未处理**的条目（未重派的、未进议程的）才算通过；重派后仍失败的进议程并留痕，
    由站会裁决，属于「已处置」而不是「已修好」，报告里分开写。
    """
    b = _board()
    rows = [t for t in b["tasks"] if t["status"] == "blocked" and "落盘失败" in str(t.get("result", ""))]
    fresh = [t for t in rows if "自检重派" not in str(t.get("result", ""))]
    still = [t for t in rows if "自检重派" in str(t.get("result", ""))]
    unesc = [t for t in still if not t.get("escalated")]
    changed = False
    if fix:
        for t in fresh[:60]:
            t["status"] = "pending"
            t["priority"] = min(int(t.get("priority", 2)), 1)
            t["rejects"] = 0
            t["tries"] = 0
            t["result"] = "（自检重派：上一轮没落盘，本轮必须先给 ```file: 再谈结论）"
            t["updated"] = datetime.now().isoformat(timespec="seconds")
            changed = True
        if unesc:
            agenda_p = HERE / "data" / "meeting_agenda.json"
            try:
                agenda = json.loads(agenda_p.read_text(encoding="utf-8")) if agenda_p.exists() else []
            except Exception:  # noqa: BLE001
                agenda = []
            have = {a.get("id") for a in agenda if isinstance(a, dict)}
            for t in unesc:
                t["escalated"] = True
                t["escalated_at"] = datetime.now().isoformat(timespec="seconds")
                changed = True
                if t["id"] not in have:
                    agenda.append({"id": t["id"], "title": t.get("title", ""), "owner": t.get("owner", ""),
                                   "why": "重派一次仍未落盘", "at": t["escalated_at"]})
            agenda_p.parent.mkdir(parents=True, exist_ok=True)
            agenda_p.write_text(json.dumps(agenda, ensure_ascii=False, indent=2), encoding="utf-8")
        if changed:
            _save_board(b)
    ok = not fresh and not unesc
    return {"name": "未落盘任务", "ok": ok,
            "detail": (f"{len(rows)} 条 blocked 是「没产出任何 file/patch」；未重派 {len(fresh)} 条、"
                       f"已重派 {len(still)} 条、其中已进会议议程 {len(still) - len(unesc)} 条"),
            "fixed": changed and fix,
            "note": (f"已重派 {len(fresh)} 条" if fix and fresh else "")
                    + (f"；{len(unesc)} 条已进会议议程（data/meeting_agenda.json）" if fix and unesc else "")}


def check_stuck(fix: bool) -> dict:
    """doing 挂着不动的任务：只报数，不乱杀。"""
    b = _board()
    now = datetime.now()
    stale = []
    for t in b["tasks"]:
        if t["status"] != "doing":
            continue
        try:
            upd = datetime.fromisoformat(str(t.get("updated") or t.get("created")))
        except Exception:  # noqa: BLE001
            continue
        if now - upd > timedelta(hours=6):
            stale.append(t["id"])
    return {"name": "长驻doing", "ok": len(stale) <= 3, "detail": f"{len(stale)} 条 doing 超 6 小时未更新"
            + (f"：{stale[:6]}" if stale else ""), "fixed": False, "note": ""}


def check_compile(fix: bool) -> dict:
    """team 目录 python 语法自检。"""
    bad = []
    py = sys.executable
    for f in HERE.glob("*.py"):
        r = subprocess.run([py, "-m", "py_compile", str(f)], capture_output=True, text=True)
        if r.returncode != 0:
            bad.append(f"{f.name}: {(r.stderr or '').strip().splitlines()[-1][:80] if r.stderr else '?'}")
    return {"name": "语法自检", "ok": not bad, "detail": f"{len(bad)} 个文件编译失败" + (f"：{bad[:3]}" if bad else ""),
            "fixed": False, "note": ""}


def check_standup(fix: bool) -> dict:
    """今天的站会日报在不在。"""
    p = DAILY / f"{_today()}-站会.md"
    if p.exists():
        return {"name": "站会日报", "ok": True, "detail": f"已生成 {p.name}", "fixed": False, "note": ""}
    return {"name": "站会日报", "ok": False, "detail": "今天的 daily/*-站会.md 还不存在",
            "fixed": False, "note": "meeting 正在跑或未跑（本检查不自启，避免与站会互相打断）"}


def check_config(fix: bool) -> dict:
    """仓库根漂移：code_root 指向别的聊天目录时，团队读写的是旧副本，D 盘仓库没人动。"""
    cfgp = HERE / "roster.json"
    cfg = json.loads(cfgp.read_text(encoding="utf-8"))
    cr = str(cfg.get("code_root") or "")
    want = str(D_REPO)
    drift = Path(cr).resolve() != Path(want).resolve()
    note, fixed = "", False
    if drift and fix and D_REPO.exists():
        shutil.copy2(cfgp, HERE / f"roster.json.bak-selfcheck-{datetime.now():%H%M%S}")
        cfg["code_root"] = want
        cfgp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        note, fixed = f"code_root 已改回 {want}（改完要重启编排器才生效）", True
    return {"name": "仓库根", "ok": not drift,
            "detail": f"code_root={cr}" + ("（与 D 盘主仓不一致）" if drift else "（一致）"),
            "fixed": fixed, "note": note}


CHECKS = [check_config, check_mirror, check_doc_refs, check_attach_silent, check_quota,
          check_unlanded, check_stuck, check_compile, check_standup]

# 自愈分三档，成功的口径不一样，混在一起算"成功率"就是自欺：
#   auto   机器能独立修好 → 必须 100%，复检不通过就是缺陷
#   assign 修不了，但必须 100% 变成带责任人的任务（人/成员去写文件、定策略）
#   report 只报数不动手（长驻 doing、附件空转率），需要人看趋势
KIND = {"仓库根": "auto", "D盘镜像": "auto",
        "文档引用": "assign", "通道配额": "assign", "未落盘任务": "assign",
        "附件静默": "report", "长驻doing": "report", "语法自检": "report", "站会日报": "report"}


def run(fix: bool = False, quiet: bool = False) -> list[dict]:
    res = []
    for fn in CHECKS:
        try:
            r = fn(fix)
        except Exception as exc:  # noqa: BLE001  单项炸了不能拖垮整张表
            r = {"name": fn.__name__, "ok": False, "detail": f"检查自身出错：{type(exc).__name__}: {exc}",
                 "fixed": False, "note": ""}
        # 修复后必须复检：不看"我改过了"，只看"改完还报不报"。
        # 老板要求自愈成功率 100%，这个数只能由复检算出来，不能自己说。
        if fix and not r["ok"]:
            try:
                again = fn(False)
                r["after_ok"] = bool(again["ok"])
                r["detail_after"] = again["detail"]
            except Exception as exc:  # noqa: BLE001
                r["after_ok"] = False
                r["detail_after"] = f"复检失败：{type(exc).__name__}: {exc}"
        res.append(r)
    bad = [r for r in res if not r["ok"]]
    for r in res:
        r["kind"] = KIND.get(r["name"], "report")
    auto = [r for r in res if r["kind"] == "auto"]
    auto_bad = [r for r in auto if not r["ok"]]
    auto_ok = len(auto) - len(auto_bad)
    auto_rate = auto_ok / len(auto) * 100 if auto else 100.0
    assigned = [r for r in res if r["kind"] == "assign"]
    tried = [r for r in res if r.get("fixed")]
    healed = [r for r in tried if r.get("after_ok")]
    pending = [r for r in tried if not r.get("after_ok")]
    rate = (len(healed) / len(tried) * 100) if tried else 100.0
    if not quiet:
        for r in res:
            mark = "OK  " if r["ok"] else ("TODO" if r["kind"] == "assign" else "WARN")
            extra = ""
            if r.get("fixed"):
                extra = " → 复检" + ("通过" if r.get("after_ok") else "未通过：" + str(r.get("detail_after"))[:60])
            print(f"{mark} [{r['kind']:6}] {r['name']:8} {r['detail']}" + (f" | {r['note']}{extra}" if (r["note"] or extra) else ""))
        print(f"\nA类(机器自愈) {auto_ok}/{len(auto)} = **{auto_rate:.1f}%**"
              f"｜B类(必须落成任务) {len(assigned)} 项｜本轮触发修复 {len(tried)} 项，复检通过 {len(healed)} 项")
        if pending:
            print("未收敛：" + "、".join(r["name"] for r in pending))
    try:
        O.journal("selfcheck", total=len(res), bad=len(bad), fixed=len(tried), healed=len(healed),
                  heal_rate=round(rate, 1), auto_total=len(auto), auto_ok=auto_ok,
                  auto_rate=round(auto_rate, 1), names=[r["name"] for r in bad])
    except Exception:  # noqa: BLE001
        pass
    md = [f"# 团队自检 {datetime.now():%Y-%m-%d %H:%M}", "",
          f"- A类（机器自愈）：**{auto_ok}/{len(auto)} = {auto_rate:.1f}%**",
          f"- B类（必须落成带责任人的任务）：{len(assigned)} 项",
          f"- 本轮触发修复 {len(tried)} 项，复检通过 {len(healed)} 项", "",
          "| 档 | 检查 | 结果 | 说明 | 自动处置 | 复检 |", "|---|---|---|---|---|---|"]
    for r in res:
        after = "—" if not r.get("fixed") else ("通过" if r.get("after_ok") else "**未通过**")
        md.append(f"| {r['kind']} | {r['name']} | {'通过' if r['ok'] else '**异常**'} | {r['detail']} "
                  f"| {r['note'] or '—'} | {after} |")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(md) + "\n", encoding="utf-8")
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"),
                                 "heal_rate": round(rate, 1), "results": res},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--require-100", action="store_true",
                    help="自愈没到 100%% 就返回非零，给定时任务当闸门")
    a = ap.parse_args(argv)
    res = run(a.fix, quiet=a.json or a.quiet)
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    tried = [r for r in res if r.get("fixed")]
    healed = [r for r in tried if r.get("after_ok")]
    if a.require_100:
        auto = [r for r in res if KIND.get(r["name"], "report") == "auto"]
        if any(not r["ok"] for r in auto):      # A 类必须全绿
            return 2
        if len(healed) != len(tried):           # 修过的必须复检通过
            return 2
    return 0 if all(r["ok"] for r in res) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))