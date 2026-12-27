#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""青龙研发组 · 学术与自主学习引擎（study_engine.py）

目标：让学术线（观澜）和科研线（薪火/玄圃）**自己找题、自己读、自己记账**，不等产品任务派下来。

每轮做什么：
1. 用 arXiv 官方 API 按团队真实技术方向巡检最新论文（不是随机关键词，是产品要用到的方向）；
2. 去重（study_seen.json 记已读 arXiv ID，永不复读同一篇）；
3. 把论文摘要喂给模型，产出「学习卡」：核心思想 / 与自研实现的关系 / 可落地的具体改动 / 证据等级；
4. 写进 docs/study/YYYY-MM-DD_<id>.md（带 arXiv 链接与抓取时间，可溯源）；
5. 同时给科研线发一条可复现任务（进 team/ideas.json，由调度器派给薪火/玄圃）。

用法：
  python study_engine.py once --n 2          # 读 2 篇，出 2 张学习卡 + 2 条复现任务
  python study_engine.py watch --interval 3600 --n 1
  python study_engine.py list                # 看已读过的论文
"""
from __future__ import annotations

import json
import re
import socket
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
REPO = Path(r"D:\AmikaNG")
DOCS = REPO / "docs" / "study"
STATE = TEAM / "study_seen.json"
IDEAS = TEAM / "ideas.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"
LOG = TEAM / "logs" / "study_engine.log"
LOCK_PORT = 5896

GATEWAY = "http://127.0.0.1:5800/v1/chat/completions"
MODEL = "copilot"          # 主通道优先；网关侧会自动落到健康通道
ARXIV = "http://export.arxiv.org/api/query"

# 巡检方向 = 产品真实需要的能力，不是泛 AI。
# 第三列是相关性闸门：标题/摘要必须命中至少一个词，否则 arXiv 的宽松匹配会拉进无关论文。
TOPICS = [
    ("mem", 'abs:"long-term memory" AND abs:"language model"',
     ["memory", "memories", "retrieval"]),
    ("moe", 'abs:"mixture of experts" AND abs:"routing"',
     ["mixture of experts", "moe", "expert routing", "router"]),
    ("incremental", 'abs:"continual learning" AND abs:"catastrophic forgetting"',
     ["continual", "catastrophic", "forgetting", "incremental learning"]),
    ("emotion", 'abs:"emotional speech" AND abs:"text-to-speech"',
     ["emotional", "emotion", "prosody", "speech"]),
    ("persona", 'abs:"persona" AND abs:"dialogue" AND abs:"consistency"',
     ["persona", "character", "dialogue", "consistency"]),
    ("quant", 'abs:"quantization" AND abs:"inference" AND abs:"large language model"',
     ["quantization", "quantized", "low-bit", "int4", "int8"]),
    ("agent", 'abs:"tool use" AND abs:"agent" AND abs:"planning"',
     ["tool", "agent", "planning", "tool-use"]),
]

ACADEMIC_OWNERS = ["guanlan", "xinhui", "xuanpu", "yanzhou"]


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


# ------------------------------------------------------------------ arXiv
def fetch(topic_query: str, maxn: int = 8) -> list[dict]:
    q = urllib.parse.urlencode({"search_query": topic_query, "start": 0, "max_results": maxn,
                                "sortBy": "submittedDate", "sortOrder": "descending"})
    with urllib.request.urlopen(f"{ARXIV}?{q}", timeout=30) as r:
        xml = r.read().decode("utf-8", "ignore")
    out = []
    for ent in re.findall(r"<entry>(.*?)</entry>", xml, re.S):
        aid = re.search(r"<id>http://arxiv.org/abs/([\w\.\-/]+)</id>", ent)
        title = re.search(r"<title>(.*?)</title>", ent, re.S)
        summ = re.search(r"<summary>(.*?)</summary>", ent, re.S)
        pub = re.search(r"<published>(.*?)</published>", ent)
        if not (aid and title and summ):
            continue
        out.append({
            "id": aid.group(1).strip(),
            "title": " ".join(title.group(1).split()),
            "summary": " ".join(summ.group(1).split()),
            "published": (pub.group(1) if pub else "")[:10],
            "url": f"https://arxiv.org/abs/{aid.group(1).strip()}",
        })
    return out


def pick_new(maxn: int) -> list[dict]:
    seen = load(STATE, {"seen": []})
    done = set(seen.get("seen") or [])
    picked: list[dict] = []
    for tag, query, kws in TOPICS:
        if len(picked) >= maxn:
            break
        try:
            rows = fetch(query, maxn=12)
        except Exception as exc:  # noqa: BLE001
            log(f"arXiv 拉取失败（{tag}）：{type(exc).__name__}")
            continue
        for r in rows:
            if r["id"] in done:
                continue
            blob = (r["title"] + " " + r["summary"]).lower()
            if not any(k in blob for k in kws):
                continue          # 相关性闸门：不相关直接丢
            r["tag"] = tag
            picked.append(r)
            done.add(r["id"])
            break
    if picked:
        seen["seen"] = sorted(done)
        seen["updated"] = now()
        save(STATE, seen)
    return picked[:maxn]


# ------------------------------------------------------------------ 模型
def ask(prompt: str, max_tokens: int = 1400) -> str:
    body = json.dumps({"model": MODEL, "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.3, "max_tokens": max_tokens}).encode("utf-8")
    req = urllib.request.Request(GATEWAY, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.loads(r.read().decode("utf-8", "ignore"))
    return (data["choices"][0]["message"].get("content") or "").strip()


CARD_PROMPT = """你在为「东方青龙（龙女）」自研项目做论文精读。产品是自研大模型 + 长期记忆 + 情感表达的数字人，绝不做第三方角色化身。

论文信息：
- 标题：{title}
- arXiv：{url}
- 方向：{tag}
- 摘要：{summary}

产出一张学习卡，严格用下面四段，每段 2-4 句，必须具体、可执行，禁止空话：
【核心思想】论文真正的新东西是什么（一句话说清，不要复述摘要）
【能借什么】把它映射到我们已有模块（amika_ng/ 下注意力、路由、记忆、训练、TTS/表达），指出可借的具体机制
【落地动作】一条最小可验证的改动：改哪个文件/加什么实验、用什么指标判定有效
【风险与证据等级】证据强度（A 有开源代码与实验/ B 只有实验/ C 只有论述），以及照搬的风险

不要抄摘要原句。中文回答。"""


def make_card(paper: dict, path: Path | None = None) -> Path:
    try:
        body = ask(CARD_PROMPT.format(**paper))
    except Exception as exc:  # noqa: BLE001
        body = f"（模型不可用：{type(exc).__name__}）\n【核心思想】待补\n【能借什么】待补\n【落地动作】待补\n【风险与证据等级】待评"
    # 清掉模型偶尔带出的引用标记碎片（citeturn1view2、【1-24718c】），保持卡片干净可引用
    body = re.sub(r"cite\w+|turn\d+view\d+|【\d+-\w+】", "", body)
    body = re.sub(r"[ \t]{2,}", " ", body).strip()
    if len(body) < 80:  # 模型回空/回短：不许落一张空卡骗下游会议
        body = (f"（本卡正文生成失败：模型只回 {len(body)} 字）\n"
                "【核心思想】待补\n【能借什么】待补\n【落地动作】待补\n【风险与证据等级】待评")
        log(f"学习卡正文过短，已标失败：{paper['id']}")
    DOCS.mkdir(parents=True, exist_ok=True)
    if path is None:
        safe = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", paper["title"])[:40]
        pub = paper.get("published") or datetime.now().strftime("%Y-%m-%d")
        path = DOCS / f"{pub}_{paper['tag']}_{safe}.md"
    text = (f"# {paper['title']}\n\n"
            f"- arXiv：{paper['url']}\n- 方向：{paper['tag']}\n- 发表：{paper['published']}\n"
            f"- 抓取：{now()}（study_engine 自动巡检）\n- 原文摘要：{paper['summary']}\n\n"
            f"## 学习卡\n\n{body}\n\n"
            f"> 本卡片由青龙研发组学术线自动生成，结论需研发线复现验证后再采用。\n")
    # 原子写：先写临时文件再替换，避免并发/崩溃留下 0 字节空卡
    tmp = path.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)
    return path


def enqueue_task(paper: dict, card: Path, owner: str) -> None:
    q = load(IDEAS, [])
    title = f"科研｜复现《{paper['title'][:28]}》并给出可落地结论"
    if any(title[:20] in (x.get("title") or "") for x in q):
        return
    q.append({
        "kind": "role",
        "title": title,
        "owner": owner,
        "priority": 2,
        "mode": "code",
        "area": "research",
        "detail": (f"论文：{paper['title']}\narXiv：{paper['url']}\n方向：{paper['tag']}\n"
                   f"学习卡：{card}\n\n"
                   "要求：按学习卡【落地动作】做最小实验复现，产出脚本与指标对比；"
                   "跑不动就降规模，但必须给出真实数字与偏差归因。"),
        "novelty": f"学界新成果（{paper['published']}）首次进入本组复现清单，此前无同类实验",
        "accept": "复现脚本路径 + 运行命令 + 与论文指标对比表 + 偏差归因（真实跑出的数字）",
        "scope": "idea",
        "attach": "",
        "origin": "study_engine",
        "focus": "research",
        "created": now(),
    })
    save(IDEAS, q)


def repair(min_bytes: int = 120) -> int:
    """扫空卡/残卡：能按文件名里的 arXiv 号重抓就重生成，抓不到就写明失败，绝不留空文件。"""
    fixed = 0
    for p in sorted(DOCS.glob("*.md")):
        if p.name.startswith("kaggle_"):
            continue
        try:
            if p.stat().st_size >= min_bytes:
                continue
        except OSError:
            continue
        m = re.search(r"(\d{4}\.\d{4,5})", p.name)
        tag_m = re.search(r"^\d{4}-\d{2}-\d{2}_([a-z]+)_", p.name)
        paper = None
        if m:
            try:
                rows = fetch(f"id:{m.group(1)}", maxn=1)
                if rows:
                    paper = rows[0]
                    paper["tag"] = tag_m.group(1) if tag_m else "misc"
            except Exception as exc:  # noqa: BLE001
                log(f"重抓失败 {m.group(1)}：{type(exc).__name__}")
        if paper:
            path = make_card(paper, path=p)  # 写回原文件名，避免同一篇留下两份
            log(f"空卡已重生成 → {path.name}")
            fixed += 1
        else:
            title = p.stem
            p.write_text(f"# {title}\n\n- 状态：内容生成失败（原文件 {p.stat().st_size} 字节），"
                         f"无法按文件名重抓 arXiv，待下一轮巡检或人工指定论文重跑。\n"
                         f"- 修复时间：{now()}\n", encoding="utf-8")
            log(f"空卡无法重生成，已标记失败 → {p.name}")
            fixed += 1
    return fixed


def once(n: int = 2) -> int:
    papers = pick_new(n)
    if not papers:
        log("没有新论文（已读过的都跳过）")
        return 0
    for i, p in enumerate(papers):
        card = make_card(p)
        owner = ACADEMIC_OWNERS[i % len(ACADEMIC_OWNERS)]
        enqueue_task(p, card, owner)
        log(f"学习卡 → {card.name}（{p['tag']}，派给 {owner}）")
    journal("study_round", papers=[p["id"] for p in papers], n=len(papers))
    return len(papers)


def watch(interval: int, n: int) -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        s.listen(1)
    except OSError:
        log(f"端口 {LOCK_PORT} 被占，已有学习引擎在跑，退出")
        return
    globals()["_LOCK"] = s
    log(f"学术学习引擎启动 interval={interval}s n={n}")
    while True:
        try:
            once(n)
        except Exception as exc:  # noqa: BLE001
            log(f"本轮异常：{type(exc).__name__}: {exc}")
        time.sleep(interval)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "once"
    if cmd == "once":
        n = 2
        if "--n" in sys.argv:
            n = int(sys.argv[sys.argv.index("--n") + 1])
        once(n)
    elif cmd == "watch":
        iv, n = 3600, 1
        if "--interval" in sys.argv:
            iv = int(sys.argv[sys.argv.index("--interval") + 1])
        if "--n" in sys.argv:
            n = int(sys.argv[sys.argv.index("--n") + 1])
        watch(iv, n)
    elif cmd == "repair":
        n = repair()
        print(f"修复 {n} 张空/残卡")
    elif cmd == "list":
        seen = load(STATE, {"seen": []})
        print(f"已读 {len(seen.get('seen') or [])} 篇：")
        for x in (seen.get("seen") or [])[-20:]:
            print(" -", x)
    else:
        print(__doc__)