"""skills_lib.py — 给团队成员用的「写作/设计技能库」（老板 2026-12-26：这些相关插件安装上给他们使用）

为什么要有这层：技能仓库 clone 下来只是文本，成员根本不知道有、也不会去读。
这里做三件事，让它真的被用到：
  1. 扫描 team/skills/*/SKILL.md，生成 INDEX.md（一行一技能，含触发场景与路径）；
  2. for_prompt(text) 按任务内容匹配技能，产出**有预算上限**的注入块（只给命令+要点，不塞全文，省 token）；
  3. cli: status / index / match "<任务描述>"，可人工核对匹配是否合理。

已装技能（GitHub 开源，MIT/公开仓库，clone 在 team/skills/ 下，升级用 git pull）：
  文字去 AI 味：humanizer / Humanizer-zh / stop-slop / stop-slop-zh / qu-ai-wei
  学术专用：academic-humanizer（去论文与基金申请里的 AI 味，保留学术语气、把结论绑到证据）
  人物思维蒸馏：nuwa-skill（心智模型 / 决策启发式 / 表达 DNA）→ 龙女人格与文风一致性
  前端设计：superdesign-skill（把 AI-slop 界面改成可交付的有品味前端）
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

TEAM = Path(__file__).resolve().parent
SKILLS = TEAM / "skills"
INDEX = SKILLS / "INDEX.md"

# skill 目录名 → (中文一句话用途, 触发关键词)
META: dict[str, tuple[str, tuple[str, ...]]] = {
    "Humanizer-zh": ("中文去 AI 味：清空话、拆排比、换具体细节，保留原意与口气",
                     ("中文", "润色", "文案", "去ai", "去 ai", "人味", "口语", "公众号", "介绍", "说明文",
                      "正文", "写作", "成稿", "报告", "文档", "稿")),
    "qu-ai-wei": ("中文去 AI 味（另一套规则）：名词化、抽象主语、三件套排比逐条改",
                  ("中文", "润色", "去ai", "去 ai", "空话", "空泛")),
    "stop-slop-zh": ("中文去 AI 套路：先评分再改，改完列出前后变化",
                     ("中文", "润色", "评分", "套路", "去ai")),
    "humanizer": ("英文去 AI 味：删套话、破对称结构、恢复具体性",
                  ("english", "英文", "en ", "paper", "translate", "manuscript")),
    "stop-slop": ("英文去 AI 套路：识别 slop 特征并重写",
                  ("english", "英文", "slop", "prose")),
    "academic-humanizer": ("学术专用去 AI 味：论文/基金申请，保留学术语气，结论必须绑证据，不许加没出处的话",
                           ("论文", "摘要", "引言", "相关工作", "学术", "投稿", "manuscript", "paper", "基金")),
    "nuwa-skill": ("蒸馏一个人的思维方式（心智模型/决策启发式/表达 DNA），产出可调用的人格技能",
                   ("人格", "口吻", "语气", "文风", "龙女", "persona", "风格一致", "说话方式")),
    "humanizer-ru": ("俄语去 AI 味：去掉俄文里的套话与翻译腔，保留原意与语气（客户邮件、Avito 文案、文档）",
                     ("俄语", "俄文", "russian", "клиент", "avito", "переписк", "文案", "客户", "邮件")),
    "workflow-producer": ("写作工作流编排：按素材与平台产出可执行的多步写作流程（选题→素材→结构→成稿→校对）",
                          ("长文", "公众号", "工作流", "流程", "分镜", "多步", "流水线", "选题", "脚本", "成稿")),
    "style-modeler": ("风格建模：从已有语料提炼作者文风（句长/用词/结构），产出可复用的文风卡",
                      ("文风", "风格", "口吻", "语气", "仿写", "调性", "语气一致")),
    "web-article-extractor": ("网页正文抽取：把链接里的正文与结构抽成可引用的素材卡",
                              ("链接", "网页", "抓取", "正文抽取", "素材", "引用", "http")),
    "superdesign": ("前端/UI 设计：先定审美方向再出页面，避免模板化的 AI 味界面",
                          ("页面", "界面", "ui", "ux", "设计", "前端", "视觉", "html", "landing")),
}

BUDGET = 2200          # 注入块总字符上限
PER_SKILL = 900        # 单个技能注入上限


def scan() -> list[dict]:
    """递归扫所有 SKILL.md：一个仓库可能带多个技能（writing-agent 的 .claude/skills/* 三件套）。
    同一技能在 claude-runtime/、plugins/ 下有同尺寸副本时只留第一份；examples/ 里的是示例人格，不算技能。"""
    out, seen = [], set()
    if not SKILLS.exists():
        return out
    for md in sorted(SKILLS.rglob("SKILL.md")):
        parts = md.relative_to(SKILLS).parts
        if len(parts) < 2:
            continue
        name = parts[-2]
        if any(x in parts[:-2] for x in ("examples", "node_modules", "docs", "tests", "test")):
            continue
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            continue
        if name in seen:
            continue
        seen.add(name)
        desc = ""
        m = re.search(r"^description:\s*(.+)$", text, re.M)
        if m:
            desc = m.group(1).strip().strip("\"'")
        use, kws = META.get(name, (desc[:80] or "未分类", ()))
        out.append({"name": name, "path": str(md), "bytes": len(text.encode("utf-8")),
                    "use": use, "kws": kws, "body": text, "desc": desc})
    return out


def match(text: str, limit: int = 2) -> list[dict]:
    t = (text or "").lower()
    scored = []
    for s in scan():
        score = sum(1 for k in s["kws"] if k and k.lower() in t)
        if score:
            scored.append((score, s))
    scored.sort(key=lambda x: -x[0])
    return [s for _, s in scored[:limit]]


def _distill(body: str, cap: int) -> str:
    """只取方法论骨架：去掉 frontmatter 与代码块，压成连续文本再截断。"""
    body = re.sub(r"^---.*?---", "", body, flags=re.S)
    body = re.sub(r"```.*?```", "", body, flags=re.S)
    body = re.sub(r"[#>*`|-]{1,}", " ", body)
    body = " ".join(body.split())
    return body[:cap]


def for_prompt(text: str) -> str:
    hits = match(text)
    if not hits:
        return ""
    used, chunks = 0, []
    for s in hits:
        room = min(PER_SKILL, BUDGET - used)
        if room < 300:
            break
        body = _distill(s["body"], room - 200)
        chunks.append(
            f"— {s['name']}：{s['use']}\n"
            f"  用法：先 read 全文 {s['path']}（{s['bytes']}B），按里面的检查项逐条改，改完列出改前/改后。\n"
            f"  要点：{body}"
        )
        used += len(chunks[-1])
    if not chunks:
        return ""
    return ("\n\n【可用写作/设计技能（本地已装，直接 read 用，不要凭印象编）】\n"
            + "\n".join(chunks)
            + "\n交付要求：如果这条活涉及成文/成稿，result 里必须写「用了哪个技能、改前改后差异各 3 条」。"
            )


def write_index() -> Path:
    rows = ["# 团队技能库（team/skills）", "",
            "安装日期 2026-12-26，来源为 GitHub 开源仓库，升级：进对应目录 `git pull`。", "",
            "| 技能 | 用途 | 大小 | 路径 |", "|---|---|---|---|"]
    for s in scan():
        rows.append(f"| {s['name']} | {s['use']} | {round(s['bytes']/1024,1)}KB | `{s['path']}` |")
    rows += ["", "## 怎么用", "",
             "1. 写论文/报告/文案 → 先 `read` 对应技能全文，按其检查项逐条改，不许只凭印象「润色一下」。",
             "2. 改完必须在结果里列「改前 / 改后」各 3 条差异，否则视为没使用。",
             "3. 论文类以 `academic-humanizer` 为准（不许在润色阶段新增没出处的判断）；中文稿配 `Humanizer-zh`；英文稿配 `humanizer`。",
             "4. 需要固定某种口吻（龙女/某个作者）用 `nuwa-skill` 蒸馏成可调用的人格技能，再写正文。",
             "5. 界面/页面类用 `superdesign-skill`，先定审美方向再动手。", ""]
    SKILLS.mkdir(parents=True, exist_ok=True)
    INDEX.write_text("\n".join(rows), encoding="utf-8")
    return INDEX


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", nargs="?", default="status", choices=("status", "index", "match"))
    ap.add_argument("text", nargs="?", default="")
    a = ap.parse_args()
    if a.cmd == "index":
        print("已写", write_index())
    elif a.cmd == "match":
        block = for_prompt(a.text)
        print(block or "（没匹配到技能）")
    else:
        rows = scan()
        print(f"技能 {len(rows)} 个：")
        for s in rows:
            print(f"  {s['name']:20} {round(s['bytes']/1024,1):>6}KB  {s['use'][:44]}")
        print("索引：", INDEX if INDEX.exists() else "（未生成，跑 index）")


if __name__ == "__main__":
    main()