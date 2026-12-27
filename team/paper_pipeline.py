"""paper_pipeline.py — 团队独立写学术论文的七段流水线（带门禁，不靠自觉）

老板 2026-12-26 要求：「团队相关需要能独立写学术论文」。团队不缺模型，缺的是**能被验收的流程**：
以前"学术线产出"就是一张学习卡和几句判断，谁也没法说清一篇论文现在到哪一步、能不能投。
这里把一篇论文拆成 7 段，每段有唯一产物路径 + 硬门禁（字符数/必备小节/引用条数/可解析比例），
没过门禁不许进下一段；派单时把验收口径整段写进任务，成员不需要猜。

已装能力（老板已授权的技能）：
  · doubao-academic-researcher —— 文献调研、引用真实性核验、证据分级（P1 用）
  · doubao-academic-polish（paper-write-zh / paper-write-en）—— 论文正文章节写作（P4 用）
  · doubao-journal-format + word/pdf —— 期刊格式排版与投稿包（P6 用）
  · seed_scholar_search（工具）—— 学术检索取真实题录（P1 用）

CLI:
  py paper_pipeline.py status                     # 所有论文、所有阶段的门禁状态
  py paper_pipeline.py init --slug x --title "..."  # 建目录与选题模板
  py paper_pipeline.py gate --slug x --stage P1   # 体检某段，PASS/FAIL + 原因
  py paper_pipeline.py dispatch [--slug x]        # 把第一个未过门禁的阶段派给对口成员
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from pathlib import Path

TEAM = Path(__file__).resolve().parent
ROOT = Path(r"D:\AmikaNG\docs\academic\papers")
STATE = TEAM / "data" / "paper_pipeline.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"

# 每段：产物、负责人、门禁（min_bytes / 必备标记 / 额外规则）
STAGES: list[dict] = [
    {"key": "P0", "name": "选题与问题定义", "owner": "guanlan", "file": "00_topic.md",
     "min_bytes": 900, "marks": ["【研究问题】", "【为什么现在】", "【与龙女主线的关系】", "【目标期刊或会议】"],
     "hint": "研究问题必须是一句可证伪的话；「为什么现在」要写清哪条线缺这个答案；目标期刊/会议没有就写「先投 workshop」。"},
    {"key": "P1", "name": "文献调研与证据分级", "owner": "suwen", "file": "01_related_work.md",
     "min_bytes": 6000, "marks": ["【研究现状】", "【争议】", "【空白】", "【参考文献】"],
     "extra": "refs", "hint": "用 doubao-academic-researcher 的方法：双轴定级（研究设计 × 学科适配），编不出来的引用一律不用；refs.csv 每行要有 arXiv/DOI。"},
    {"key": "P2", "name": "方法与可验证性设计", "owner": "lizhun", "file": "02_method.md",
     "min_bytes": 2500, "marks": ["【假设】", "【自变量】", "【控制变量】", "【指标与阈值】", "【判定规则】"],
     "hint": "自变量只允许 1 个；判定规则要能机器判（通过 / 打回），不要写「效果更好」这种无口径的话。"},
    {"key": "P3", "name": "实验与结果", "owner": "xinhui", "file": "03_results.md",
     "min_bytes": 1800, "marks": ["【命令】", "【原始输出】", "【数字表】"],
     "hint": "贴真实 stdout，禁止改写数字；跑到一半失败就贴报错并写清卡在哪；表格要有样本量。"},
    {"key": "P4", "name": "正文写作", "owner": "guanlan", "file": "04_paper.md",
     "min_bytes": 9000, "marks": ["【摘要】", "【引言】", "【相关工作】", "【方法】", "【实验】", "【讨论】", "【结论】", "【参考文献】"],
     "alt": ["04_paper.tex"],
     "hint": "用 doubao-academic-polish 的 paper-write-zh（中文稿）或 paper-write-en（英文稿）写；成稿后必须过 team/skills/academic-humanizer（去 AI 味、结论绑证据、不许加没出处的判断），中文稿再配 Humanizer-zh。本节只做文体转换，不许新增未经 P1–P3 支撑的判断或引用。"},
    {"key": "P5", "name": "引用与合规审计", "owner": "zhiheng", "file": "05_audit.md",
     "min_bytes": 900, "marks": ["【引用核验】", "【素材与版权】", "【AI 生成标注】", "【数据可得性】"],
     "hint": "逐条核 refs.csv：能解析的标 ✓，解析失败或标题对不上的标 ✗ 并删除；AI 参与的部分必须写明（academic-humanizer 不用于规避 AI 使用披露）；不得复制第三方角色/源码/素材。"},
    {"key": "P6", "name": "排版与投稿包", "owner": "songjian", "file": "06_cover_letter.md",
     "min_bytes": 300, "marks": ["【投稿去向】", "【一句话贡献】", "【声明】"],
     "needs": ["06_manuscript.docx"], "hint": "用 doubao-journal-format 套目标期刊模板出 docx；正文与参考文献原样排版，不改内容。"},
]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def load(p: Path, d):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return d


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


def paper_dir(slug: str) -> Path:
    return ROOT / slug


def papers() -> list[str]:
    if not ROOT.exists():
        return []
    return sorted(p.name for p in ROOT.iterdir() if p.is_dir())


# ------------------------------------------------------------------ 门禁
def check_refs(pd: Path) -> tuple[bool, str]:
    f = pd / "refs.csv"
    if not f.exists():
        return False, "缺 refs.csv（每条引用要有编号/作者/年份/venue/arXiv 或 DOI/证据等级）"
    rows = [r for r in f.read_text(encoding="utf-8", errors="replace").splitlines() if r.strip()]
    if len(rows) < 2:
        return False, "refs.csv 只有表头或为空"
    body = rows[1:]
    good = [r for r in body if re.search(r"(\d{4}\.\d{4,5}|10\.\d{4,}/|arXiv:\s*\d{4}\.\d{4,5})", r)]
    ratio = len(good) / max(1, len(body))
    if len(body) < 25:
        return False, f"引用只有 {len(body)} 条，P1 要求 ≥25 条真实文献"
    if ratio < 0.8:
        return False, f"可解析标识占比 {ratio:.0%}（{len(good)}/{len(body)}），要求 ≥80%：查不到编号的就是编的"
    return True, f"{len(body)} 条，可解析 {ratio:.0%}"


def check_stage(slug: str, st: dict) -> tuple[bool, str]:
    pd = paper_dir(slug)
    cand = [pd / st["file"]] + [pd / a for a in st.get("alt") or []]
    hit = next((p for p in cand if p.exists()), None)
    if not hit:
        return False, f"缺产物 {st['file']}"
    body = hit.read_text(encoding="utf-8", errors="replace")
    if len(body.encode("utf-8")) < st["min_bytes"]:
        return False, f"{hit.name} 只有 {len(body.encode('utf-8'))} 字节，要求 ≥{st['min_bytes']}（空壳不算交付）"
    miss = [m for m in st["marks"] if m not in body]
    if miss:
        return False, f"缺小节 {miss}"
    for need in st.get("needs") or []:
        if not (pd / need).exists():
            return False, f"缺 {need}"
    if st.get("extra") == "refs":
        ok, why = check_refs(pd)
        if not ok:
            return False, why
        return True, f"正文 {len(body.encode('utf-8'))}B；{why}"
    return True, f"{hit.name} {len(body.encode('utf-8'))}B，小节齐全"


def gate(slug: str, skey: str) -> tuple[bool, str]:
    st = next(s for s in STAGES if s["key"] == skey)
    return check_stage(slug, st)


def first_open(slug: str) -> dict | None:
    for st in STAGES:
        ok, _ = check_stage(slug, st)
        if not ok:
            return st
    return None


def status_rows() -> list[tuple[str, list[tuple[str, bool, str]]]]:
    out = []
    for slug in papers():
        out.append((slug, [(st["key"], *check_stage(slug, st)) for st in STAGES]))
    return out


# ------------------------------------------------------------------ 命令
def cmd_status(_a=None) -> None:
    rows = status_rows()
    if not rows:
        print(f"还没有在写的论文（目录 {ROOT}）。用 init 建一篇。")
        return
    for slug, cells in rows:
        print(f"== {slug}")
        for key, ok, why in cells:
            print(f"   {key} {'PASS' if ok else 'FAIL'}  {why}")
        nxt = first_open(slug)
        print(f"   → 下一步：{nxt['key']} {nxt['name']}（{nxt['owner']}）" if nxt else "   → 全段通过，可投稿")


TOPIC_TMPL = """# 选题：{title}

【研究问题】
（一句话、可被实验证伪。例：在端侧 8GB 显存约束下，记忆时效衰减重排能否在角色一致性上带来可测提升？）

【为什么现在】
（哪条线现在缺这个答案、不回答会卡住什么）

【与龙女主线的关系】
（属于 感知 / 认知与记忆 / 人格表达 / 呈现 的哪一块；或属于团队机制本身）

【目标期刊或会议】
（没有就写「先投 workshop」，并写清截稿时间；不允许空着）

【不做什么】
（明确划掉的范围，防止写完发现跑偏）
"""


def cmd_init(a) -> None:
    pd = paper_dir(a.slug)
    pd.mkdir(parents=True, exist_ok=True)
    t = pd / "00_topic.md"
    if not t.exists():
        t.write_text(TOPIC_TMPL.format(title=a.title or a.slug), encoding="utf-8")
        print("已建", t)
    else:
        print("已存在", t)
    hdr = "编号,作者,年份,venue,标识(arXiv/DOI),证据等级,可复现性,一句话结论\n"
    rc = pd / "refs.csv"
    if not rc.exists():
        rc.write_text(hdr, encoding="utf-8")
        print("已建", rc)


def cmd_gate(a) -> None:
    ok, why = gate(a.slug, a.stage)
    state = load(STATE, {})
    state.setdefault(a.slug, {})[a.stage] = {"pass": ok, "at": now(), "note": why}
    save(STATE, state)
    journal("paper_gate", slug=a.slug, stage=a.stage, ok=ok, note=why[:160])
    print(("PASS " if ok else "FAIL ") + f"{a.slug} {a.stage}：{why}")


DETAIL_TMPL = """【论文流水线 · {stage} {name}】论文：{slug}

产物路径（唯一，缺了就是没交付）：{path}
门禁（机器判，判不过不算完）：
- 文件字节数 ≥ {min_bytes}
- 必含小节：{marks}
{extra}
写作要求：{hint}

可用能力（已授权，不要自己造轮子）：
- 文献调研与引用核验：doubao-academic-researcher（双轴证据分级，编造引用一律不用）
- 正文章节写作：doubao-academic-polish 的 paper-write-zh / paper-write-en
- 排版与投稿包：doubao-journal-format + word/pdf
- 学术检索取真实题录：seed_scholar_search 工具

交付时在 result 里写：产物绝对路径 + 字节数 + 你过了哪几条门禁 + 没过的那条卡在哪。
"""


def cmd_dispatch(a) -> None:
    import autonomy
    slugs = [a.slug] if a.slug else papers()
    if not slugs:
        print("没有论文可派；先 init")
        return
    b = load(TEAM / "board.json", {})
    titles = {str(t.get("title") or "")[:28] for t in b.get("tasks") or []}
    for slug in slugs:
        st = first_open(slug)
        if not st:
            print(f"{slug}：全段通过")
            continue
        title = f"学术论文｜{slug} · {st['key']} {st['name']}"
        if title[:28] in titles:
            print(f"{slug}：{st['key']} 已在看板，跳过")
            continue
        extra = "- refs.csv ≥25 条真实文献，可解析标识占比 ≥80%\n" if st.get("extra") == "refs" else ""
        detail = DETAIL_TMPL.format(
            stage=st["key"], name=st["name"], slug=slug,
            path=str(paper_dir(slug) / st["file"]), min_bytes=st["min_bytes"],
            marks="、".join(st["marks"]), extra=extra, hint=st["hint"])
        tid = autonomy.create_task(title, st["owner"], detail=detail, priority=2, by="paper_pipeline")
        print(f"{slug} → {tid} {st['owner']} {st['key']} {st['name']}")
        journal("paper_dispatch", slug=slug, stage=st["key"], task=tid, owner=st["owner"])


def auto_round() -> None:
    """自动推进：谁的产物已经过门禁就记账，然后把第一个没过门禁的段派出去。
    没有这一轮，七段流水线就只是文档，没人会主动去点 gate。"""
    state = load(STATE, {})
    for slug in papers():
        rec = state.setdefault(slug, {})
        for st in STAGES:
            ok, why = check_stage(slug, st)
            if ok and not (rec.get(st["key"]) or {}).get("pass"):
                rec[st["key"]] = {"pass": True, "at": now(), "note": why}
                journal("paper_gate_pass", slug=slug, stage=st["key"], note=why[:160])
                print(f"[{now()}] {slug} {st['key']} PASS {why}")
        save(STATE, state)
    cmd_dispatch(argparse.Namespace(slug=None))


def watch(interval: int) -> None:
    print(f"[{now()}] paper_pipeline watch 起：{interval}s", flush=True)
    import time as _t
    while True:
        try:
            auto_round()
        except Exception as exc:  # noqa: BLE001
            journal("paper_pipeline_error", err=repr(exc)[:200])
            print(f"[{now()}] 轮次失败：{exc!r}", flush=True)
        _t.sleep(max(600, interval))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status")
    p1 = sub.add_parser("init"); p1.add_argument("--slug", required=True); p1.add_argument("--title", default="")
    p2 = sub.add_parser("gate"); p2.add_argument("--slug", required=True); p2.add_argument("--stage", required=True)
    p3 = sub.add_parser("dispatch"); p3.add_argument("--slug")
    p4 = sub.add_parser("watch"); p4.add_argument("--interval", type=int, default=1800)
    a = ap.parse_args()
    if a.cmd == "watch":
        watch(a.interval)
        return
    {"status": cmd_status, "init": cmd_init, "gate": cmd_gate, "dispatch": cmd_dispatch}[a.cmd or "status"](a)


if __name__ == "__main__":
    main()