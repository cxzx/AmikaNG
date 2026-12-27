"""Kaggle 社区每日学习 + 团队开会（kaggle_daily.py）

老板 2026-12-26 定：Kaggle 社区每天要学，而且**学完必须和团队开会讨论**，
把「看到什么」变成「我们改什么」。

流程：
1. 只读抓 Kaggle 社区：进行中的比赛、高分 notebook、热门数据集（按 Amika 的真实技术方向搜）；
2. 落一份学习简报 docs/study/kaggle_YYYY-MM-DD.md（带链接与抓取时间，可溯源）；
3. 组会：召集明枢，参会玄圃（算法）/砚舟（数据训练）/观澜（学术）/长庚（后端），
   议题就是今天学到的东西 + 必须产出的动作（[[task:...]] 由 autonomy 当场派下去）；
4. 每天只跑一次（signature = kaggle-study-YYYY-MM-DD）。

用法：
    python kaggle_daily.py brief              # 只抓简报
    python kaggle_daily.py meet               # 抓 + 开会
    python kaggle_daily.py watch --hour 21    # 常驻：每天 21 点跑一次
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import subprocess
import sys
import time
from datetime import datetime, date
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
REPO = Path(r"D:\AmikaNG")
DOCS = REPO / "docs" / "study"
DATA = TEAM / "data"
JOURNAL = TEAM / "logs" / "journal.jsonl"
PY = r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
CLI_TIMEOUT = 180

# 与产品真实能力对应的检索词（不是泛 AI）。Kaggle 搜索是单词匹配，"LLM memory" 这种短语会查不到东西。
SEARCHES = ["LLM", "agent", "memory", "continual learning", "mixture of experts", "quantization", "speech"]
# 结果必须命中这些词，才算跟 Amika 有关（Kaggle 高分榜里混着脑肿瘤分割这类无关热门）
RELEVANT = ["llm", "language model", "agent", "memory", "continual", "incremental", "moe",
            "mixture of experts", "quantiz", "lora", "peft", "rlhf", "distill", "instruct",
            "speech", "emotion", "voice", "tts", "asr", "persona", "prompt"]
PANEL = ["mingshu", "xuanpu", "yanzhou", "guanlan", "changeng"]
CONVENER = "mingshu"


def journal(event: str, **kw) -> None:
    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass


def kaggle(args: list[str]) -> list[dict]:
    """跑一条 kaggle CLI 只读命令，按 CSV 解析成字典列表。"""
    cmd = [PY, "-m", "kaggle", *args, "--csv"]
    try:
        cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=CLI_TIMEOUT)
    except Exception as exc:  # noqa: BLE001
        journal("kaggle_daily_fail", args=" ".join(args)[:80], err=str(exc)[:160])
        return []
    out = (cp.stdout or "").strip()
    if not out:
        return []
    try:
        return list(csv.DictReader(io.StringIO(out)))
    except Exception:  # noqa: BLE001
        return []


def today_str() -> str:
    return date.today().isoformat()


def relevant(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in RELEVANT)


def collect() -> dict:
    comps, kernels, datas = [], [], []
    for kw in SEARCHES:
        for row in kaggle(["competitions", "list", "-s", kw]):
            ref = row.get("ref") or ""
            dl = (row.get("deadline") or "")[:10]
            if not ref or len(dl) < 10:
                continue
            if not relevant(ref.replace("-", " ")):
                continue
            if ref not in {c["ref"] for c in comps}:
                comps.append({"kw": kw, "ref": ref.rsplit("/", 1)[-1], "deadline": dl,
                              "reward": row.get("reward", ""), "teams": row.get("teamCount", ""),
                              "category": row.get("category", "")})
        for row in kaggle(["kernels", "list", "--sort-by", "voteCount", "-s", kw, "-p", "1"]):
            ref = row.get("ref") or ""
            title = row.get("title", "")
            if not ref or not relevant(title):
                continue
            if ref not in {k["ref"] for k in kernels}:
                kernels.append({"kw": kw, "ref": ref, "title": title,
                                "author": row.get("author", ""), "votes": row.get("totalVotes", ""),
                                "lastRun": (row.get("lastRunTime") or "")[:10]})
        for row in kaggle(["datasets", "list", "--sort-by", "votes", "-s", kw]):
            ref = row.get("ref") or ""
            title = row.get("title", "")
            if not ref or not relevant(title):
                continue
            if ref not in {d["ref"] for d in datas}:
                datas.append({"kw": kw, "ref": ref, "title": title,
                              "votes": row.get("voteCount", ""), "updated": (row.get("lastUpdated") or "")[:10]})

    def _votes(x):
        try:
            return int(float(str(x.get("votes") or 0).replace(",", "")))
        except Exception:  # noqa: BLE001
            return 0

    # 比赛：只留还没结束的，越早截止越相关
    live = [c for c in comps if c["deadline"] >= today_str()]
    live.sort(key=lambda c: c["deadline"])
    kernels.sort(key=_votes, reverse=True)
    datas.sort(key=_votes, reverse=True)
    return {"day": today_str(), "comps": live[:6], "kernels": kernels[:6], "datasets": datas[:6],
            "raw_counts": {"comps": len(comps), "kernels": len(kernels), "datasets": len(datas)}}


def write_brief(d: dict) -> Path:
    DOCS.mkdir(parents=True, exist_ok=True)
    p = DOCS / f"kaggle_{d['day']}.md"
    lines = [f"# Kaggle 社区学习简报 {d['day']}", "",
             f"- 抓取时间：{datetime.now():%Y-%m-%d %H:%M}（只读 CLI，无提交动作）",
             f"- 检索方向：{'、'.join(SEARCHES)}",
             f"- 抓到：比赛 {d['raw_counts']['comps']}、notebook {d['raw_counts']['kernels']}、数据集 {d['raw_counts']['datasets']}", "",
             "## 进行中的相关比赛", ""]
    if d["comps"]:
        lines += ["| 比赛 | 截止 | 奖金 | 队伍 | 分类 |", "|---|---|---|---|---|"]
        for c in d["comps"]:
            lines.append(f"| [{c['ref']}](https://www.kaggle.com/competitions/{c['ref']}) | {c['deadline']} | "
                         f"{c['reward']} | {c['teams']} | {c['category']} |")
    else:
        lines.append("（今天没抓到进行中的相关比赛）")
    lines += ["", "## 高分 notebook", ""]
    if d["kernels"]:
        lines += ["| 标题 | 作者 | 投票 | 最近运行 |", "|---|---|---|---|"]
        for k in d["kernels"]:
            lines.append(f"| [{k['title'][:60]}](https://www.kaggle.com/{k['ref']}) | {k['author']} | {k['votes']} | {k['lastRun']} |")
    else:
        lines.append("（无）")
    lines += ["", "## 热门数据集", ""]
    if d["datasets"]:
        lines += ["| 数据集 | 投票 | 更新 |", "|---|---|---|"]
        for x in d["datasets"]:
            lines.append(f"| [{x['title'][:60]}](https://www.kaggle.com/datasets/{x['ref']}) | {x['votes']} | {x['updated']} |")
    else:
        lines.append("（无）")
    lines += ["", "## 开会要求（写进议程）", "",
              "1. 每条「候选」必须回答：对 Amika（记忆/持续学习/MoE/量化/情感语音/Agent）哪一块有用，能落到哪个文件或哪个实验；",
              "2. 只留 1-3 条今天就动手的，写成 `[[task:...]]` 派给具体人；其余进 ideas.json 常备队列；",
              "3. 学不到的也要写：为什么学不到（数据不够/算力不够/方向不匹配）。"]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def meet_topic(d: dict) -> str:
    bits = []
    if d["comps"]:
        c = d["comps"][0]
        bits.append(f"比赛 {c['ref']}（{c['deadline']} 截止）")
    if d["kernels"]:
        k = d["kernels"][0]
        bits.append(f"notebook《{k['title'][:24]}》{k['votes']} 赞")
    if d["datasets"]:
        x = d["datasets"][0]
        bits.append(f"数据集 {x['ref'].split('/')[-1][:24]}")
    tail = "；".join(bits) or "今日无新东西"
    return f"Kaggle 社区今日学习讨论（{d['day']}）：{tail}。定下今天学什么、改哪个文件"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("brief")
    sub.add_parser("meet")
    w = sub.add_parser("watch"); w.add_argument("--hour", type=int, default=21)
    a = ap.parse_args()

    if a.cmd == "brief":
        d = collect()
        print(write_brief(d))
        return 0
    if a.cmd == "meet":
        d = collect()
        p = write_brief(d)
        (DATA / "kaggle_digest.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
        sys.path.insert(0, str(TEAM))
        import problem_meeting
        note = problem_meeting.convene(meet_topic(d), PANEL, sig=f"kaggle-study-{d['day']}",
                                       cooldown_h=20, convener=CONVENER)
        journal("kaggle_daily", day=d["day"], brief=str(p), comps=len(d["comps"]),
                kernels=len(d["kernels"]), datasets=len(d["datasets"]), meeting=note[:120])
        print(f"简报：{p}\n{note}")
        return 0

    # watch：每天到点跑一次
    last_day = ""
    while True:
        now = datetime.now()
        if now.hour == a.hour and last_day != now.date().isoformat():
            try:
                d = collect()
                p = write_brief(d)
                (DATA / "kaggle_digest.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
                sys.path.insert(0, str(TEAM))
                import problem_meeting
                note = problem_meeting.convene(meet_topic(d), PANEL, sig=f"kaggle-study-{d['day']}",
                                               cooldown_h=20, convener=CONVENER)
                journal("kaggle_daily", day=d["day"], brief=str(p), meeting=note[:120], via="watch")
                print(f"[{now:%H:%M}] 简报 {p} {note}", flush=True)
            except Exception as exc:  # noqa: BLE001
                journal("kaggle_daily_fail", err=str(exc)[:200])
                print(f"[{now:%H:%M}] 失败：{exc}", flush=True)
            last_day = now.date().isoformat()
        time.sleep(120)


if __name__ == "__main__":
    raise SystemExit(main())