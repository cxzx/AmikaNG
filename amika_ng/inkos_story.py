"""故事创作（inkos）模块（0.9.0）：吸收 Narcooo/inkos 的长篇创作方法，在 AmikaNG 内本地管理小说/剧本项目。

上游参考：https://github.com/Narcooo/inkos （AGPL-3.0）—— 20 个 inkos-* 技能已随技能库收编到
`coding_skills_pack/skills/story/`；本模块以原生 Python 实现其核心闭环：
项目 → 大纲 → 逐章写作（自动带入前情摘要/最近正文/大纲/文风规则）→ 审稿（评分+问题清单）→ 改写 → 导出。
不依赖 Node / inkos CLI；LLM 走 AmikaNG 的 ProviderRouter（本地 llama.cpp 或远端 OpenAI 兼容接口均可）。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Optional

from .config import resolve_config_path

DEFAULT_STORY_CONFIG = {
    "enabled": True,
    "workspace": "data/story_projects",
    "language": "zh",
    "target_chars": 2200,
    "max_context_chars": 12000,
    "max_tokens": 4096,
}

GENRES = {
    "玄幻": "东方玄幻/仙侠：修炼体系、宗门/家族、地图升级与长线伏笔",
    "都市": "现代都市：主角现实困境、职场/情感/逆袭，节奏明快",
    "悬疑": "推理悬疑：信息差、误导与反转，线索可回收",
    "科幻": "科幻：单一核心设定推演到社会与人物选择，避免设定堆砌",
    "言情": "言情：关系推进与情绪拉扯，人物动机清晰",
    "历史": "历史/架空历史：时代质感、权谋与人物命运",
    "短剧": "竖屏短剧脚本：强钩子、每集 1-2 个反转、对白驱动",
    "剧本": "影视/舞台剧本：场次、场景、人物、动作与对白格式",
    "互动影游": "互动影游：主线+分支节点、选择后果与结局回收",
    "无限流": "无限流：副本规则、队伍博弈、规则漏洞与长线主线",
}

_CHAPTER_HEADING_RE = re.compile(r"^\s{0,3}#{1,4}\s*第\s*(\d+)\s*章[ \t]*[:：\-—]?[ \t]*(.*)$")
_CHAPTER_PLAIN_RE = re.compile(r"^\s*第\s*(\d+)\s*章[ \t]*[:：\-—]?[ \t]*(.*)$")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:['\-][A-Za-z0-9]+)*")


class StoryError(Exception):
    pass


def story_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_STORY_CONFIG)
    raw = (config or {}).get("story") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def workspace_dir(config: Optional[dict] = None) -> Path:
    cfg = story_cfg(config or {})
    raw = cfg.get("workspace") or "data/story_projects"
    if config:
        try:
            p = resolve_config_path(config, raw)
        except Exception:
            p = Path(str(raw)).expanduser().resolve()
    else:
        p = Path(str(raw)).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def _require_enabled(config: Optional[dict]) -> dict:
    cfg = story_cfg(config)
    if not cfg.get("enabled", True):
        raise StoryError("故事创作模块已禁用（story.enabled=false）")
    return cfg


def _slug(name: str) -> str:
    s = re.sub(r"\s+", "-", str(name or "").strip())
    s = re.sub(r"[^\w\u4e00-\u9fff\-.]+", "-", s).strip(".-")
    if not s or s in (".", ".."):
        raise StoryError("项目名不能为空")
    return s[:60]


def count_words(text: str) -> int:
    """中文按字计，英文/数字按词计。"""
    return len(_CJK_RE.findall(text or "")) + len(_LATIN_WORD_RE.findall(text or ""))


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def genres() -> list[dict]:
    return [{"name": k, "hint": v} for k, v in GENRES.items()]


# --------------------------------------------------------------------------- 项目存取
def _project_dir(name: str, config: Optional[dict] = None) -> Path:
    ws = workspace_dir(config)
    slug = _slug(name)
    direct = ws / slug
    if direct.is_dir():
        return direct
    # 允许用标题/部分名称模糊定位（唯一命中时）
    low = str(name or "").strip().lower()
    hits = []
    for d in ws.iterdir():
        if not d.is_dir():
            continue
        mf = d / "project.json"
        if not mf.is_file():
            continue
        try:
            meta = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if str(meta.get("title", "")).lower() == low or str(meta.get("name", "")).lower() == low:
            hits.append(d)
    if len(hits) == 1:
        return hits[0]
    raise StoryError(f"故事项目不存在：{name}（工作区 {ws}）")


def _load_project(project_dir: Path) -> dict:
    mf = project_dir / "project.json"
    if not mf.is_file():
        raise StoryError(f"项目缺少 project.json：{project_dir}")
    try:
        meta = json.loads(mf.read_text(encoding="utf-8"))
    except Exception as exc:
        raise StoryError(f"project.json 解析失败：{exc}") from exc
    meta.setdefault("chapters", {})
    return meta


def _save_project(project_dir: Path, meta: dict) -> None:
    meta["updated_at"] = _now()
    (project_dir / "project.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _public_project(project_dir: Path, meta: dict, config: Optional[dict] = None) -> dict:
    chapters = _chapter_rows(project_dir, meta)
    total_words = sum(c["words"] for c in chapters)
    total_chars = sum(c["chars"] for c in chapters)
    outline_path = project_dir / "outline.md"
    outline_text = outline_path.read_text(encoding="utf-8", errors="replace") if outline_path.is_file() else ""
    outline_chapters = parse_outline(outline_text)
    return {
        "name": meta.get("name") or project_dir.name,
        "title": meta.get("title") or meta.get("name") or project_dir.name,
        "genre": meta.get("genre") or "",
        "premise": meta.get("premise") or "",
        "language": meta.get("language") or "zh",
        "target_chapters": int(meta.get("target_chapters") or 10),
        "target_chars": int(meta.get("target_chars") or story_cfg(config or {}).get("target_chars") or 2200),
        "created_at": meta.get("created_at") or "",
        "updated_at": meta.get("updated_at") or "",
        "project_dir": str(project_dir),
        "chapters": chapters,
        "chapter_count": len(chapters),
        "total_chars": total_chars,
        "total_words": total_words,
        "outline_path": str(outline_path),
        "outline_chapters": len(outline_chapters),
        "has_outline": bool(outline_text.strip()) and len(outline_chapters) > 0,
        "style_path": str(project_dir / "style.md"),
        "exports": meta.get("exports") or [],
    }


def _chapter_rows(project_dir: Path, meta: dict) -> list[dict]:
    rows = []
    stored = meta.get("chapters") or {}
    nums = set()
    for k, v in stored.items():
        try:
            n = int(k)
        except Exception:
            continue
        nums.add(n)
        file_rel = (v or {}).get("file") if isinstance(v, dict) else None
        p = project_dir / (file_rel or f"chapters/{n:04d}.md")
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        rows.append({"number": n, "title": (v or {}).get("title") or "", "file": str(p),
                     "chars": len(text), "words": count_words(text),
                     "created_at": (v or {}).get("created_at") or ""})
    ch_dir = project_dir / "chapters"
    extra = sorted(ch_dir.glob("[0-9][0-9][0-9][0-9]*.md")) if ch_dir.is_dir() else []
    for p in extra:
        m = re.match(r"^(\d+)", p.name)
        if not m:
            continue
        n = int(m.group(1))
        if n in nums:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        rows.append({"number": n, "title": "", "file": str(p), "chars": len(text),
                     "words": count_words(text), "created_at": ""})
    return sorted(rows, key=lambda r: r["number"])


def create_project(title: str, *, genre: str = "", premise: str = "", language: Optional[str] = None,
                   target_chapters: int = 10, target_chars: Optional[int] = None,
                   config: Optional[dict] = None, force: bool = False) -> dict:
    """创建一个故事项目目录：project.json + outline.md（待生成）+ style.md + chapters/exports/reviews。"""
    cfg = _require_enabled(config)
    clean_title = re.sub(r"\s+", " ", str(title or "").strip())
    if not clean_title:
        raise StoryError("项目标题不能为空")
    slug = _slug(clean_title)
    ws = workspace_dir(config)
    pdir = ws / slug
    if pdir.exists() and (pdir / "project.json").is_file() and not force:
        raise StoryError(f"故事项目已存在：{pdir}（使用 force=True / --force 覆盖元数据）")
    (pdir / "chapters").mkdir(parents=True, exist_ok=True)
    (pdir / "exports").mkdir(parents=True, exist_ok=True)
    (pdir / "reviews").mkdir(parents=True, exist_ok=True)
    lang = str(language or cfg.get("language") or "zh")
    tch = max(1, min(int(target_chapters or 10), 500))
    tchars = int(target_chars or cfg.get("target_chars") or 2200)
    meta = {"name": slug, "title": clean_title, "genre": str(genre or "").strip(), "premise": str(premise or "").strip(),
            "language": lang, "target_chapters": tch, "target_chars": tchars,
            "outline": "outline.md", "style": "style.md", "chapters": {}, "exports": [],
            "created_at": _now(), "updated_at": _now(), "source": "Narcooo/inkos method"}
    _save_project(pdir, meta)
    outline = (f"# 《{clean_title}》大纲\n\n"
               f"- 类型：{meta['genre'] or '未定'}\n- 目标章数：{tch}\n- 目标字数/章：{tchars}\n\n"
               f"## 一句话梗概\n\n{meta['premise'] or '（待补充）'}\n\n"
               f"## 分章大纲（尚未生成，可运行 `amika-ng story outline {slug}` 由大模型生成）\n")
    (pdir / "outline.md").write_text(outline, encoding="utf-8")
    style = ("# 文风与写作规则\n\n"
             "- 叙事视角：第三人称限知（或按大纲指定）\n"
             "- 句式：长短句交错，少用形容词堆砌与总结式抒情\n"
             "- 禁止：大段解释设定、人物复述已知信息、结尾强行升华、\"仿佛/似乎/空气中弥漫\"等 AI 套话\n"
             "- 对话：每句有目的（推进信息/暴露性格/制造冲突），避免寒暄式水对话\n")
    (pdir / "style.md").write_text(style, encoding="utf-8")
    meta = _load_project(pdir)
    return {"ok": True, ** _public_project(pdir, meta, config)}


def list_projects(config: Optional[dict] = None) -> list[dict]:
    ws = workspace_dir(config)
    rows = []
    for d in sorted(ws.iterdir()):
        if not d.is_dir() or not (d / "project.json").is_file():
            continue
        try:
            meta = _load_project(d)
            rows.append(_public_project(d, meta, config))
        except Exception:
            continue
    return rows


def get_project(name: str, config: Optional[dict] = None) -> dict:
    pdir = _project_dir(name, config)
    meta = _load_project(pdir)
    return {"ok": True, **_public_project(pdir, meta, config)}


def set_style_rules(name: str, rules: str, *, config: Optional[dict] = None) -> dict:
    pdir = _project_dir(name, config)
    text = str(rules or "").strip()
    if not text:
        raise StoryError("文风规则不能为空")
    (pdir / "style.md").write_text(text + "\n", encoding="utf-8")
    meta = _load_project(pdir)
    return {"ok": True, "style_path": str(pdir / "style.md"), "chars": len(text), "project": meta.get("title")}


# --------------------------------------------------------------------------- 大纲
def parse_outline(outline_text: str) -> list[dict]:
    """从 Markdown 大纲中解析章节：识别 `## 第N章 标题`（或 `###` / 普通行）。"""
    rows: list[dict] = []
    current: Optional[dict] = None
    for raw in str(outline_text or "").splitlines():
        m = _CHAPTER_HEADING_RE.match(raw) or _CHAPTER_PLAIN_RE.match(raw)
        if m:
            if current is not None:
                current["brief"] = "\n".join(current.pop("_lines")).strip()
                rows.append(current)
            number = int(m.group(1))
            title = (m.group(2) or "").strip().strip("*# ")
            if number <= 0:
                continue
            current = {"number": number, "title": title, "brief": "", "_lines": []}
            continue
        if current is not None:
            current["_lines"].append(raw)
    if current is not None:
        current["brief"] = "\n".join(current.pop("_lines")).strip()
        rows.append(current)
    # 去重（同号保留首个）并排序
    seen: set[int] = set()
    out = []
    for r in rows:
        if r["number"] in seen:
            continue
        seen.add(r["number"])
        out.append(r)
    return sorted(out, key=lambda r: r["number"])


def _outline_prompt(meta: dict, n_chapters: int, config: dict) -> list[dict]:
    tchars = int(meta.get("target_chars") or config.get("target_chars") or 2200)
    genre = meta.get("genre") or "未指定"
    hint = GENRES.get(genre, "")
    user = (
        f"请为下面的故事创作一份可直接指导逐章写作的 Markdown 大纲。\n\n"
        f"书名：{meta.get('title')}\n类型：{genre}（{hint}）\n目标章数：{n_chapters}\n每章目标字数：约 {tchars} 字\n"
        f"一句话梗概/设定：{meta.get('premise') or '（未提供，请基于书名与类型自行设计有辨识度的核心设定）'}\n\n"
        f"要求：\n"
        f"1. 先给「核心设定」「主要人物（姓名/身份/欲望/秘密/成长弧）」「主线冲突」「分卷节奏」「伏笔表（埋设章→回收章）」。\n"
        f"2. 然后严格按 `## 第1章 标题`、`## 第2章 标题` … 一直到第 {n_chapters} 章列出分章大纲；"
        f"每章包含：核心事件、人物选择/冲突、结尾钩子（1-2 句）。\n"
        f"3. 第 1 章必须在 300 字内抛出主角的具体困境与异常事件；每 3-5 章要有一次小高潮，卷末有大转折。\n"
        f"4. 只输出大纲正文，不要解释。"
    )
    return [{"role": "system", "content": "你是资深长篇小说策划编辑，擅长设计强钩子、可回收伏笔与清晰人物弧光。"},
            {"role": "user", "content": user}]


def plan_outline(name: str, *, chapters: Optional[int] = None, config: Optional[dict] = None,
                 force: bool = False) -> dict:
    """调用大模型生成大纲并写入 outline.md；已存在真实大纲且 force=False 时拒绝覆盖。"""
    cfg = _require_enabled(config)
    pdir = _project_dir(name, config)
    meta = _load_project(pdir)
    existing = parse_outline((pdir / "outline.md").read_text(encoding="utf-8", errors="replace")) if (pdir / "outline.md").is_file() else []
    if existing and not force:
        raise StoryError(f"项目已有 {len(existing)} 章大纲；如需重新生成请传 force=True / --force")
    n = int(chapters or meta.get("target_chapters") or 10)
    n = max(1, min(n, 200))
    messages = _outline_prompt(meta, n, cfg)
    text = _call_llm(config or {}, messages, max_tokens=int(cfg.get("max_tokens") or 4096), temperature=0.8)
    text = _strip_fence(text).strip()
    if not text:
        raise StoryError("模型返回了空大纲")
    (pdir / "outline.md").write_text(text + "\n", encoding="utf-8")
    meta["target_chapters"] = n
    _save_project(pdir, meta)
    parsed = parse_outline(text)
    return {"ok": True, "project": meta.get("name"), "title": meta.get("title"), "outline_path": str(pdir / "outline.md"),
            "chars": len(text), "chapters_detected": len(parsed), "chapters": parsed, "outline": text}


def set_outline(name: str, outline: str, *, config: Optional[dict] = None) -> dict:
    pdir = _project_dir(name, config)
    text = str(outline or "").strip()
    if not text:
        raise StoryError("大纲内容为空")
    (pdir / "outline.md").write_text(text + "\n", encoding="utf-8")
    parsed = parse_outline(text)
    return {"ok": True, "outline_path": str(pdir / "outline.md"), "chars": len(text),
            "chapters_detected": len(parsed), "chapters": parsed}


# --------------------------------------------------------------------------- LLM 调用
def _call_llm(config: dict, messages: list[dict], *, max_tokens: Optional[int] = None,
              temperature: float = 0.8) -> str:
    """通过 AmikaNG ProviderRouter 调用当前已配置的大模型（本地或远端）。测试可 monkeypatch。"""
    from .router import ProviderRouter
    external = (config or {}).get("_router_override")
    router = external if external is not None else ProviderRouter.from_config(config or {})
    try:
        res = router.chat(messages, max_tokens=max_tokens, temperature=temperature)
    except Exception as exc:
        raise StoryError(f"调用大模型失败：{type(exc).__name__}: {exc}") from exc
    finally:
        if external is None:
            try:
                router.close()
            except Exception:
                pass
    content = str(getattr(res, "content", "") or "").strip()
    if not content:
        raise StoryError("大模型返回了空内容")
    return content


def _strip_fence(text: str) -> str:
    t = str(text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[A-Za-z0-9_\-]*\s*\n?", "", t)
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3].rstrip()
    return t.strip()


def _clean_chapter(text: str, number: int) -> str:
    t = _strip_fence(text)
    lines = t.splitlines()
    # 若模型重复输出“第N章 标题”标题行，去掉（标题在大纲与文件名中管理）
    if lines:
        first = lines[0].strip().strip("#* ")
        if re.match(rf"^第\s*{number}\s*章\b", first) or re.match(rf"^Chapter\s+{number}\b", first, re.I):
            lines = lines[1:]
            while lines and not lines[0].strip():
                lines = lines[1:]
    return "\n".join(lines).strip()


def _extractive_summary(text: str, limit: int = 220) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    for sep in ("。", "！", "？", ".", "!", "?"):
        idx = cut.rfind(sep)
        if idx >= limit * 0.5:
            return cut[:idx + 1]
    return cut + "…"


def _summaries(project_dir: Path) -> dict:
    sp = project_dir / "summaries.json"
    if not sp.is_file():
        return {}
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_summary(project_dir: Path, number: int, summary: str) -> None:
    rows = _summaries(project_dir)
    rows[str(number)] = summary
    (project_dir / "summaries.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def _chapter_text(project_dir: Path, meta: dict, number: int) -> Optional[str]:
    for rel in [f"chapters/{number:04d}.md", str(((meta.get("chapters") or {}).get(str(number)) or {}).get("file") or "")]:
        if not rel:
            continue
        p = project_dir / rel
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace")
    return None


def build_context(project_dir: Path, meta: dict, number: int, config: Optional[dict] = None) -> str:
    """拼装第 number 章的受限前情上下文：大纲 + 前情摘要 + 最近正文结尾，总长受 max_context_chars 约束。"""
    cfg = story_cfg(config or {})
    budget = int(cfg.get("max_context_chars") or 12000)
    parts: list[str] = []
    outline_path = project_dir / "outline.md"
    if outline_path.is_file():
        outline = outline_path.read_text(encoding="utf-8", errors="replace").strip()
        outline_budget = min(4000, max(1200, budget // 3))
        parts.append("【全书大纲】\n" + (outline[:outline_budget] + ("\n…（大纲已截断）" if len(outline) > outline_budget else "")))
    summaries = _summaries(project_dir)
    sum_lines: list[str] = []
    for n in range(1, number):
        text = _chapter_text(project_dir, meta, n)
        if text is None:
            continue
        s = summaries.get(str(n)) or _extractive_summary(text)
        sum_lines.append(f"第{n}章：{s}")
    if sum_lines:
        block = "\n".join(sum_lines)
        sb = max(800, budget // 4)
        parts.append("【前情摘要】\n" + (block[-sb:] if len(block) > sb else block))
    # 最近两章正文结尾（保人物语气与行文连贯）
    recent_parts: list[str] = []
    recent_nums = [n for n in range(max(1, number - 2), number) if _chapter_text(project_dir, meta, n) is not None]
    rb = max(800, budget // 4)
    per = max(400, rb // max(1, len(recent_nums)))
    for n in recent_nums:
        text = (_chapter_text(project_dir, meta, n) or "").strip()
        if text:
            recent_parts.append(f"第{n}章结尾：\n…{text[-per:]}")
    if recent_parts:
        parts.append("【最近正文】\n" + "\n\n".join(recent_parts))
    out = "\n\n".join(parts)
    return out[-budget:] if len(out) > budget else out


def _chapter_outline_brief(outline_text: str, number: int) -> str:
    for row in parse_outline(outline_text):
        if row["number"] == number:
            return f"第{number}章 {row['title']}\n{row['brief']}".strip()
    return ""


def _chapter_messages(project_dir: Path, meta: dict, number: int, *, instructions: str = "",
                      config: Optional[dict] = None, existing: Optional[str] = None,
                      word_count: Optional[int] = None) -> list[dict]:
    cfg = story_cfg(config or {})
    tchars = int(word_count or meta.get("target_chars") or cfg.get("target_chars") or 2200)
    outline_text = (project_dir / "outline.md").read_text(encoding="utf-8", errors="replace") if (project_dir / "outline.md").is_file() else ""
    brief = _chapter_outline_brief(outline_text, number)
    style_path = project_dir / "style.md"
    style = style_path.read_text(encoding="utf-8", errors="replace").strip() if style_path.is_file() else ""
    ctx = build_context(project_dir, meta, number, config)
    sys_parts = [
        f"你是一位擅长中文长篇连载的小说家，正在写《{meta.get('title')}》第 {number} 章。",
        "只输出本章正文（叙事、动作、对白），不要输出解释、大纲复述、总结或 Markdown 代码块；不要写“第N章”标题行。",
        f"目标字数：约 {tchars} 字。结尾必须留一个推动下一章的钩子，并自然衔接前文，不要突然跳出设定。",
    ]
    if style:
        sys_parts.append("【文风与规则】\n" + style)
    user_parts = []
    if ctx:
        user_parts.append(ctx)
    if brief:
        user_parts.append("【本章大纲】\n" + brief)
    else:
        user_parts.append(f"【本章大纲】\n（大纲未列第 {number} 章，请依据全书大纲与前文自然推进主线，不要收束过快）")
    if existing is not None:
        user_parts.append("【需要改写的原章节】\n" + existing)
        user_parts.append("【改写要求】\n保留原章节中有效的情节信息与人物状态，按以下意见重写整章：\n" + (instructions or "提升冲突密度、对话效率与画面感，删去解释性废话，保持人物一致。"))
    elif instructions:
        user_parts.append("【本章额外指令】\n" + instructions)
    return [{"role": "system", "content": "\n\n".join(sys_parts)},
            {"role": "user", "content": "\n\n".join(user_parts)}]


def _chapter_title(outline_text: str, number: int) -> str:
    for row in parse_outline(outline_text):
        if row["number"] == number:
            return row["title"]
    return ""


def write_chapter(name: str, number: Optional[int] = None, *, instructions: str = "",
                  config: Optional[dict] = None, word_count: Optional[int] = None) -> dict:
    """写下一章（或指定章号）：自动带入大纲、前情摘要、最近正文与文风规则，调用大模型生成整章。"""
    cfg = _require_enabled(config)
    pdir = _project_dir(name, config)
    meta = _load_project(pdir)
    rows = _chapter_rows(pdir, meta)
    existing_nums = {r["number"] for r in rows}
    n = int(number) if number is not None else (max(existing_nums) + 1 if existing_nums else 1)
    if n < 1:
        raise StoryError("章号必须 >= 1")
    if n in existing_nums:
        raise StoryError(f"第 {n} 章已存在；如需改写请用 rewrite_chapter / story rewrite")
    messages = _chapter_messages(pdir, meta, n, instructions=instructions, config=config, word_count=word_count)
    raw = _call_llm(config or {}, messages, max_tokens=int(cfg.get("max_tokens") or 4096), temperature=0.85)
    body = _clean_chapter(raw, n)
    if not body:
        raise StoryError("模型返回了空章节")
    outline_text = (pdir / "outline.md").read_text(encoding="utf-8", errors="replace") if (pdir / "outline.md").is_file() else ""
    title = _chapter_title(outline_text, n)
    path = pdir / "chapters" / f"{n:04d}.md"
    path.write_text(body + "\n", encoding="utf-8")
    meta.setdefault("chapters", {})[str(n)] = {"title": title, "file": f"chapters/{n:04d}.md", "chars": len(body),
                                              "words": count_words(body), "created_at": _now()}
    _save_project(pdir, meta)
    _save_summary(pdir, n, _extractive_summary(body))
    return {"ok": True, "project": meta.get("name"), "number": n, "title": title, "path": str(path),
            "chars": len(body), "words": count_words(body), "preview": body[:240], "content": body,
            "next": n + 1}


def rewrite_chapter(name: str, number: int, *, instructions: str = "", config: Optional[dict] = None,
                    word_count: Optional[int] = None) -> dict:
    """按意见重写已有章节（原章节备份到 chapters/.backup/）。"""
    cfg = _require_enabled(config)
    pdir = _project_dir(name, config)
    meta = _load_project(pdir)
    n = int(number)
    existing = _chapter_text(pdir, meta, n)
    if existing is None:
        raise StoryError(f"第 {n} 章不存在，无法改写")
    messages = _chapter_messages(pdir, meta, n, instructions=instructions, config=config, existing=existing,
                                 word_count=word_count)
    raw = _call_llm(config or {}, messages, max_tokens=int(cfg.get("max_tokens") or 4096), temperature=0.8)
    body = _clean_chapter(raw, n)
    if not body:
        raise StoryError("模型返回了空章节")
    path = pdir / "chapters" / f"{n:04d}.md"
    backup_dir = pdir / "chapters" / ".backup"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / f"{n:04d}_{time.strftime('%Y%m%d_%H%M%S')}.md"
    shutil.copy2(path, backup)
    path.write_text(body + "\n", encoding="utf-8")
    titles = (meta.get("chapters") or {}).get(str(n)) or {}
    outline_text = (pdir / "outline.md").read_text(encoding="utf-8", errors="replace") if (pdir / "outline.md").is_file() else ""
    title = (titles.get("title") if isinstance(titles, dict) else "") or _chapter_title(outline_text, n)
    meta.setdefault("chapters", {})[str(n)] = {"title": title, "file": f"chapters/{n:04d}.md", "chars": len(body),
                                              "words": count_words(body), "created_at": _now()}
    _save_project(pdir, meta)
    _save_summary(pdir, n, _extractive_summary(body))
    return {"ok": True, "project": meta.get("name"), "number": n, "title": title, "path": str(path),
            "backup": str(backup), "chars": len(body), "words": count_words(body), "content": body}


# --------------------------------------------------------------------------- 审稿
REVIEW_RUBRIC = """你是严格的小说主编，请审校下面这一章。按以下维度逐项给出可执行意见：
1. 开篇钩子与本章冲突（是否 300 字内进入事件）
2. 剧情推进与信息量（是否推进主线/人物关系，有无注水）
3. 人物一致性（动机、说话方式、能力边界）
4. 对话与动作描写（是否高效、有潜台词、有画面）
5. 节奏与结尾钩子（是否愿意点下一章）
6. 语言与“去 AI 味”（是否出现套话、解释性总结、重复句式）
7. 与前文/大纲的衔接（有无设定冲突、伏笔遗漏）

输出格式（Markdown）：
## 审稿意见
- 总分：xx/100
- 结论：通过 / 小修 / 大修
### 具体问题（按严重程度排序，引用原文短句）
### 修改建议（可直接执行的 3-6 条）
### 值得保留的亮点
"""


def _parse_review_score(text: str) -> Optional[int]:
    for pat in (r"(?:总分|综合评分|总评分|评分|得分)\s*[:：]?\s*(\d{1,3})",
                r"(\d{1,3})\s*/\s*100", r"(?:^|\n)\s*(\d{1,3})\s*分"):
        m = re.search(pat, text or "")
        if m:
            try:
                v = int(m.group(1))
            except Exception:
                continue
            if 0 <= v <= 100:
                return v
    return None


def review_chapter(name: str, number: int, *, focus: str = "", config: Optional[dict] = None,
                   save: bool = True) -> dict:
    """审稿：返回评分（0-100）、结构化意见，并保存到 reviews/。"""
    cfg = _require_enabled(config)
    pdir = _project_dir(name, config)
    meta = _load_project(pdir)
    n = int(number)
    text = _chapter_text(pdir, meta, n)
    if text is None:
        raise StoryError(f"第 {n} 章不存在，无法审稿")
    outline_path = pdir / "outline.md"
    outline = outline_path.read_text(encoding="utf-8", errors="replace") if outline_path.is_file() else ""
    brief = _chapter_outline_brief(outline, n)
    user = (f"书名：《{meta.get('title')}》 第 {n} 章\n"
            f"本章大纲：\n{brief or '（未列出，依据全书大纲判断）'}\n\n"
            f"前情摘要：\n{build_context(pdir, meta, n, config) or '（无）'}\n\n"
            f"本章正文：\n{text}\n\n"
            + (f"额外关注点：{focus}\n" if focus else ""))
    messages = [{"role": "system", "content": REVIEW_RUBRIC}, {"role": "user", "content": user}]
    review = _call_llm(config or {}, messages, max_tokens=min(2048, int(cfg.get("max_tokens") or 4096)), temperature=0.3).strip()
    score = _parse_review_score(review)
    path = pdir / "reviews" / f"{n:04d}.md"
    if save:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# 第 {n} 章审稿\n\n- 评分：{score if score is not None else '未给出'}\n- 时间：{_now()}\n\n{review}\n",
                        encoding="utf-8")
    return {"ok": True, "project": meta.get("name"), "number": n, "score": score, "review": review,
            "path": str(path) if save else "", "saved": bool(save)}


def latest_review(name: str, number: Optional[int] = None, config: Optional[dict] = None) -> Optional[dict]:
    pdir = _project_dir(name, config)
    rdir = pdir / "reviews"
    if not rdir.is_dir():
        return None
    if number is not None:
        p = rdir / f"{int(number):04d}.md"
        if not p.is_file():
            return None
    else:
        files = sorted(rdir.glob("[0-9][0-9][0-9][0-9]*.md"))
        if not files:
            return None
        p = files[-1]
    text = p.read_text(encoding="utf-8", errors="replace")
    m = re.match(r"(\d+)", p.name)
    return {"number": int(m.group(1)) if m else None, "path": str(p), "score": _parse_review_score(text),
            "review": text, "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(p.stat().st_mtime))}


# --------------------------------------------------------------------------- 导出
def export_story(name: str, *, fmt: str = "txt", output: Optional[str] = None,
                 include_outline: bool = False, config: Optional[dict] = None) -> dict:
    """合并全书导出为 txt / md（章节按章号排序，带书名与章节标题）。"""
    f = str(fmt or "txt").lower().lstrip(".")
    if f not in ("txt", "md", "markdown"):
        raise StoryError("导出格式仅支持 txt 或 md")
    f = "md" if f in ("md", "markdown") else "txt"
    pdir = _project_dir(name, config)
    meta = _load_project(pdir)
    rows = _chapter_rows(pdir, meta)
    if not rows:
        raise StoryError("还没有已写章节，无法导出")
    outline_text = (pdir / "outline.md").read_text(encoding="utf-8", errors="replace") if (pdir / "outline.md").is_file() else ""
    title = meta.get("title") or meta.get("name") or pdir.name
    chunks: list[str] = []
    if f == "md":
        chunks.append(f"# 《{title}》\n")
        if meta.get("genre"):
            chunks.append(f"> 类型：{meta['genre']}\n")
        if include_outline and outline_text:
            chunks.append("## 大纲\n\n" + outline_text.strip() + "\n")
    else:
        chunks.append(f"《{title}》\n" + ("=" * 24) + "\n")
        if include_outline and outline_text:
            chunks.append("【大纲】\n" + outline_text.strip() + "\n")
    for r in rows:
        text = Path(r["file"]).read_text(encoding="utf-8", errors="replace").strip()
        ch_title = r.get("title") or _chapter_title(outline_text, r["number"])
        heading = f"第{r['number']}章 {ch_title}".strip()
        if f == "md":
            chunks.append(f"\n## {heading}\n\n{text}\n")
        else:
            chunks.append(f"\n\n{heading}\n" + ("-" * 20) + f"\n{text}\n")
    body = "\n".join(chunks).strip() + "\n"
    if output:
        out = Path(output).expanduser().resolve()
        out.parent.mkdir(parents=True, exist_ok=True)
    else:
        exp_dir = pdir / "exports"
        exp_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[\\/:*?\"<>|]+", "_", title).strip() or pdir.name
        out = exp_dir / f"{safe}.{f}"
    out.write_text(body, encoding="utf-8")
    meta.setdefault("exports", []).append({"path": str(out), "format": f, "chapters": len(rows), "time": _now()})
    meta["exports"] = meta["exports"][-20:]
    _save_project(pdir, meta)
    return {"ok": True, "path": str(out), "format": f, "chapters": len(rows), "chars": len(body),
            "words": count_words(body), "title": title, "bytes": out.stat().st_size}


def story_status(name: str, config: Optional[dict] = None) -> dict:
    p = get_project(name, config)
    nums = [c["number"] for c in p["chapters"]]
    next_n = (max(nums) + 1) if nums else 1
    lr = None
    try:
        lr = latest_review(name, config=config)
    except Exception:
        lr = None
    return {"ok": True, "name": p["name"], "title": p["title"], "genre": p["genre"],
            "project_dir": p["project_dir"], "chapters": p["chapter_count"], "total_chars": p["total_chars"],
            "total_words": p["total_words"], "has_outline": p["has_outline"],
            "outline_chapters": p["outline_chapters"], "target_chapters": p["target_chapters"],
            "target_chars": p["target_chars"], "next_chapter": next_n,
            "latest_review": None if not lr else {"number": lr["number"], "score": lr["score"], "path": lr["path"]},
            "reviews_dir": str(Path(p["project_dir"]) / "reviews")}


def status(config: Optional[dict] = None) -> dict:
    cfg = story_cfg(config or {})
    projects = []
    try:
        for p in list_projects(config):
            projects.append({"name": p["name"], "title": p["title"], "chapters": p["chapter_count"],
                             "total_words": p["total_words"], "has_outline": p["has_outline"]})
    except Exception:
        pass
    return {"enabled": bool(cfg.get("enabled", True)), "workspace": str(workspace_dir(config)),
            "language": cfg.get("language") or "zh", "target_chars": int(cfg.get("target_chars") or 2200),
            "max_context_chars": int(cfg.get("max_context_chars") or 12000),
            "max_tokens": int(cfg.get("max_tokens") or 4096), "genres": genres(), "projects": projects,
            "project_count": len(projects), "upstream": "Narcooo/inkos (AGPL-3.0)"}