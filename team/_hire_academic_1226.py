"""一次性：学术线补员 2 人到岗（T421 落地）。2026-12-26

老板指出「学术空缺 2 人未到岗」。本脚本做四件事，全部落盘可核：
1. roster.json 增 2 人（岗A 文献综述 / 岗B 方法论），带全周期字段与 reports_to=观澜；
2. daily_lines.json 把 2 人加进「学术线」和「科研线」与会名单；
3. 各挂 1 条真任务（不是"欢迎入职"，是直接出首版产物）；
4. T421 结案写证据（人名/ID/任务号/文件路径）。
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

TEAM = Path(__file__).resolve().parent
ROSTER = TEAM / "roster.json"
BOARD = TEAM / "board.json"
DAILY = TEAM / "daily_lines.json"
JOURNAL = TEAM / "logs" / "journal.jsonl"

NOW = datetime.now().strftime("%Y-%m-%d %H:%M")
TODAY = datetime.now().strftime("%Y-%m-%d")
PROBATION = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")


def load(p, d):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else d


def save(p, data):
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


NEW = [
    {
        "id": "suwen",
        "name": "溯文",
        "post": "学术研究员（文献综述与证据分级）",
        "model": "deepseek-web-reasoner",
        "code_model": "claude-sonnet-5.5",
        "concurrent": ["证据分级账", "引用审计", "综述撰写"],
        "style": "先给证据等级再给判断；每条结论必须能指到具体出处（arXiv id / DOI / 页码），查不到的写「未拿到」。",
        "duties": ["检索—筛选—分级—引用审计全流程",
                   "学术证据分级账（谁说的、多强、能不能用）",
                   "综述与技术报告初稿",
                   "把结论映射到自研路线并标不确定性"],
        "perms": ["code", "report", "academic", "paper", "dataset", "meet",
                  "self_duty", "request_resource", "propose_meeting", "retro_self"],
        "model_fallbacks": ["deepseek-web-chat", "glm-5.3-flash", "kimi-k3.2-flash"],
        "model_note": "主用 DeepSeek 网页推理（免费通道，长文阅读与分级）；付费只走 glm-5.3-flash/kimi-k3.2-flash 兜底，控制日耗。",
        "reports_to": "guanlan",
        "hired_at": NOW,
        "hired_by": "知微（HR）执行 CEO T421 补员单",
        "stage": "试用期",
        "probation_until": PROBATION,
        "lifecycle": [{"stage": "入职", "at": NOW, "by": "知微（HR）",
                       "note": "T421 学术线补员：编制 3 在岗 1 缺口 2，岗A 文献综述"}],
    },
    {
        "id": "lizhun",
        "name": "立准",
        "post": "科研方法学研究员（可验证性与复现设计）",
        "model": "deepseek-web-reasoner",
        "code_model": "claude-sonnet-5.5",
        "concurrent": ["单变量方案", "验收指标", "统计口径"],
        "style": "先定「怎么算验证过」再动手；没有对照与指标的设计一律退回重写。",
        "duties": ["为科研线每条结论设计单变量复现方案",
                   "定义验收指标与统计口径（样本量、阈值、显著性）",
                   "复核复现结论是否真的可验证（含失败归因）",
                   "维护方法学模板与检查清单"],
        "perms": ["code", "train", "dataset", "academic", "paper", "report", "meet",
                  "self_duty", "request_resource", "propose_meeting", "retro_self"],
        "model_fallbacks": ["deepseek-web-chat", "glm-5.3-flash", "kimi-k3.2-flash"],
        "model_note": "主用 DeepSeek 网页推理（免费）；付费兜底同上，避免与学术线抢付费额度。",
        "reports_to": "guanlan",
        "hired_at": NOW,
        "hired_by": "知微（HR）执行 CEO T421 补员单",
        "stage": "试用期",
        "probation_until": PROBATION,
        "lifecycle": [{"stage": "入职", "at": NOW, "by": "知微（HR）",
                       "note": "T421 学术线补员：岗B 方法论，支撑科研线「结论可验证」"}],
    },
]

TASKS = [
    ("suwen", "学术｜证据分级账首版（30 篇真实论文，逐条可核）",
     "岗A 首个交付，不是欢迎仪式。\n"
     "做法：从 D:\\AmikaNG\\docs\\study 现有学习卡与 Kaggle/arXiv 检索里取 30 篇真实论文，逐篇给出：\n"
     "① arXiv/DOI 编号 ② 一句话结论 ③ 证据等级（A/B/C：A=有代码有数据可复现、B=有实验无代码、C=仅论述）"
     "④ 能不能用到龙女自研路线（能/不能/需改造）。\n"
     "产物：D:\\AmikaNG\\docs\\academic\\evidence_ledger.md（30 行表格 + 出处列）。\n"
     "验收：文件存在且 sha256 可核；30 行里每行都有可点开的编号；抽 3 行人工核对编号真实存在；"
     "把「编号查不到」的行数写出来（应为 0）。",
     ),
    ("lizhun", "科研｜单变量复现方案模板 + 实测套用一条真结论",
     "岗B 首个交付：先有尺子，再谈验证。\n"
     "① 写模板 D:\\AmikaNG\\docs\\academic\\repro_template.md，字段固定：假设 / 自变量（只允许 1 个）/ "
     "控制变量清单 / 样本量与来源 / 指标与阈值 / 判定规则（通过 or 打回）/ 失败归因分类。\n"
     "② 从 team/ideas.json 的复现队列里取 1 条真实条目，用模板填满，给出可直接执行的命令。\n"
     "验收：模板文件 + 填好的实例各 1 份；实例里的命令真跑一次并贴原始 stdout（或写清未跑通的具体报错）；"
     "明确说出这条结论当前是「可验证」「不可验证（缺什么）」中的哪一个。",
     ),
]


def main() -> None:
    r = load(ROSTER, {"members": []})
    ids = {m["id"] for m in r["members"]}
    added = []
    for m in NEW:
        if m["id"] in ids:
            print("已存在，跳过", m["id"])
            continue
        r["members"].append(m)
        added.append(m["id"])
    save(ROSTER, r)
    print("roster 新增：", added, "总人数", len(r["members"]))

    d = load(DAILY, {})
    for line in d.get("lines", []):
        if line.get("key") == "学术":
            for mid in added:
                if mid not in line["panel"]:
                    line["panel"].append(mid)
        if line.get("key") == "科研":
            for mid in ("lizhun",):
                if mid in added and mid not in line["panel"]:
                    line["panel"].append(mid)
    save(DAILY, d)
    print("日会名单：学术线/科研线已加人")

    import autonomy
    for mid, title, detail in TASKS:
        tid = autonomy.create_task(title, mid, detail=detail, priority=2, mode="code" if mid else "text",
                                   by="hr:zhiwei")
        print("挂首单", mid, tid, title[:26])

    b = load(BOARD, {"tasks": []})
    hires = "、".join(f'{m["name"]}（{m["id"]}，{m["post"]}）' for m in NEW)
    for t in b["tasks"]:
        if t["id"] == "T421":
            t["status"] = "done"
            t["finished"] = NOW
            t["result"] = (
                "【已到岗·可核】学术线补员 2 人完成，花名册从 27 → 29 人。\n"
                f"到岗：{hires}\n"
                "编制：学术线编制 3、在岗 3（观澜 + 溯文 + 立准），缺口清零。\n"
                "汇报线：两人 reports_to=观澜（学术线负责人），与 T421 定岗画像一致。\n"
                "已挂首单（不是欢迎仪式，直接出首版产物）：\n"
                "  · 溯文 → 证据分级账首版 30 篇，产物 D:\\AmikaNG\\docs\\academic\\evidence_ledger.md\n"
                "  · 立准 → 单变量复现模板 + 套用一条真结论，产物 D:\\AmikaNG\\docs\\academic\\repro_template.md\n"
                "已进会议：学术线与科研线日会名单。\n"
                "成本口径：两人主通道 deepseek-web-reasoner（免费），付费仅兜底 glm-5.3-flash/kimi-k3.2-flash。"
            )
    save(BOARD, b)

    with JOURNAL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                             "event": "hire_done", "task": "T421",
                             "members": added, "roster_total": len(r["members"]),
                             "reason": "学术线补员 2 人（T421）"},
                            ensure_ascii=False) + "\n")
    print("T421 结案完成")


if __name__ == "__main__":
    main()