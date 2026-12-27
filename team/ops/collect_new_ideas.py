"""收齐 29 份「Agent 笔记 V2」新想法：逐个私下派活 → 落盘 → 出汇总裁决表。

背景：T724 连跑两次都只收到 1/29，原因是「CEO 坐在原地查 inbox」，没人真去催。
这件事必须由调度器扇出，不能指望一个任务自己长出手。

用法：
  python ops/collect_new_ideas.py            # 全组，3 并发
  python ops/collect_new_ideas.py --only moyan,bailu
  python ops/collect_new_ideas.py --workers 4
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import orchestrator as O  # noqa: E402

OUT = Path(r"D:\AmikaNG\docs\team\新想法-2026-12-27")
NOTES = Path(r"D:\AmikaNG\docs\team\agent-notes-v2-会议纪要.md")
SUMMARY = Path(r"D:\AmikaNG\docs\team\新想法-汇总裁决-2026-12-27.md")

PROMPT = """【收想法·一轮定稿】老板要求今天把 29 份个人新想法收齐，你这份现在写。

先读这份会议纪要（只读）：{notes}

然后按你自己的岗位写 1 条**你自己的、不是抄纪要的**新想法，满足：
1) 只写 1 条，最多 300 字；
2) 必须能落地到具体文件/函数/流程，写清"改哪个文件、加什么、怎么验证"；
3) 不许写"加强沟通""提升质量"这类空话；
4) 如果你认为纪要里已有结论覆盖了，就写"我这条比它多走一步在哪"。

交付格式：用 ```file:{out} 围栏把整篇写出来，正文结构：
# {name}（{post}）· 新想法
- 一句话主张：
- 落点（文件/函数）：
- 怎么做（3 步内）：
- 怎么验证（可执行命令或指标）：
- 与纪要已有的区别：
"""

CATS = [
    ("上下文隔离", ("上下文", "污染", "召回", "检索", "摘要", "chunk", "窗口", "记忆")),
    ("编排与复核", ("编排", "复核", "审核", "派单", "规划", "执行分离", "自检", "重试")),
    ("评测与证据", ("评测", "指标", "证据", "基线", "回归", "对照")),
    ("成本与通道", ("成本", "通道", "token", "额度", "本地", "缓存")),
    ("产品与交互", ("语音", "龙女", "交互", "界面", "体验", "数字人")),
]


def classify(text: str) -> str:
    low = text.lower()
    best, score = "其它", 0
    for name, keys in CATS:
        s = sum(1 for k in keys if k.lower() in low)
        if s > score:
            best, score = name, s
    return best


def one(args: tuple[str, str]) -> tuple[str, str, str]:
    mid, model = args
    m = O.MEMBERS[mid]
    out = OUT / f"{mid}.md"
    q = PROMPT.format(notes=NOTES, out=out, name=m["name"], post=m["post"])
    t0 = time.time()
    try:
        # 会员主模型常是 claude-opus 走 Copilot，单次可能拖到分钟级；
        # 收想法是短活，统一压到最快通道 + 只重试一次，否则 29 份要跑一下午。
        O.dispatch(mid, q, tag="ideas", max_tokens=900, model=model,
                   retries=1, timeout=100)
    except Exception as exc:  # noqa: BLE001
        return mid, "fail", f"{type(exc).__name__}: {exc}"[:160]
    if not out.exists():
        # 没按围栏写文件，就把它的回复原样存下来，别丢
        try:
            path = O.TRANSCRIPTS
            cands = sorted(path.glob(f"*-{mid}-ideas.md"), key=lambda p: p.stat().st_mtime)
            if cands:
                out.write_text(cands[-1].read_text(encoding="utf-8"), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    ok = out.exists() and out.stat().st_size > 80
    return mid, "ok" if ok else "empty", f"{round(time.time() - t0, 1)}s"


def build_summary() -> int:
    rows = []
    for mid, m in O.MEMBERS.items():
        p = OUT / f"{mid}.md"
        if not p.exists():
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore")
        idea = ""
        for line in txt.splitlines():
            if "一句话主张" in line:
                idea = re.sub(r"^[-\s*]*一句话主张[：:]\s*", "", line).strip()
                break
        if not idea:
            body = [l.strip() for l in txt.splitlines() if l.strip() and not l.startswith(("#", "```", "-"))]
            idea = (body[0] if body else "")[:120]
        rows.append((mid, m["name"], m["post"], classify(txt), idea[:120], p.name))
    SUMMARY.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# 29 人新想法汇总与裁决（2026-12-27）", "",
             f"- 收齐：**{len(rows)}/29**（每人一份，原文在 `docs/team/新想法-2026-12-27/`）",
             "- 裁决口径：① 是否首轮已采纳（重复则退回作者补差异）② 能否 3 步内落地 ③ 有无可执行验证",
             "", "| 成员 | 岗位 | 归类 | 一句话主张 | 状态 |", "|---|---|---|---|---|"]
    for mid, name, post, cat, idea, fn in sorted(rows, key=lambda r: r[3]):
        lines.append(f"| {name} | {post} | {cat} | {idea.replace('|','／')} | 待墨岩裁决 |")
    SUMMARY.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(rows)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--model", default="copilot")
    a = ap.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    ids = [x.strip() for x in a.only.split(",") if x.strip()] or list(O.MEMBERS)
    done, fail = [], []
    with ThreadPoolExecutor(max_workers=max(1, a.workers)) as ex:
        futs = {ex.submit(one, (mid, a.model)): mid for mid in ids}
        for f in as_completed(futs):
            mid, state, note = f.result()
            (done if state == "ok" else fail).append((mid, note))
            print(f"{mid:10} {state:5} {note}", flush=True)
    n = build_summary()
    O.journal("ideas_collected", ok=len(done), fail=len(fail), total=len(ids), with_doc=n)
    print(f"\n收齐 {len(done)}/{len(ids)}；汇总裁决表：{SUMMARY}")
    if fail:
        print("未交：" + "、".join(m for m, _ in fail))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))