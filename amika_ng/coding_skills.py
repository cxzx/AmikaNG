"""编程技能模块（0.8.0）：把 Matt Pocock Skills 收编进 AmikaNG，让本地/远端模型按真正的工程流程写代码。

上游：https://github.com/vinvcn/mattpocock-skills （mattpocock/skills 中文社区镜像，MIT）
随程序分发在 `amika_ng/coding_skills_pack/`，零第三方依赖。

能力：
- 技能目录：解析每个 SKILL.md 的 YAML frontmatter（name/description/disable-model-invocation）与分类；
- 全文检索：中英文关键词与触发词（如“测试驱动/TDD”→tdd，“修 bug/调试”→diagnose）；
- 技能注入：聊天/网关/工具 Agent 自动识别编程任务，注入匹配技能的完整流程；用户也可用 `/tdd`、`/diagnose`
  等斜杠命令显式调用；只在 `coding_skills.enabled` 时生效；
- 项目脚手架：按 `setup-matt-pocock-skills` 生成 `docs/agents/*.md` 与 AGENTS.md/CLAUDE.md 的 `## Agent skills` 区块；
- 离线可用：不调用模型也能列出/检索/渲染技能提示词。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from .config import resolve_config_path

DEFAULT_CODING_SKILLS_CONFIG = {
    "enabled": True,
    "auto_inject": True,
    "max_inject_chars": 9000,     # 自动注入到系统提示词的技能正文预算
    "max_skills": 2,              # 一次自动注入最多带几个技能
    "extra_dirs": [],             # 额外技能目录（每个子目录含 SKILL.md，可放自己的技能）
    "custom_dir": "data/custom_skills",  # find-skills 安装的第三方技能落盘目录（相对配置文件目录）
}

CATEGORY_LABELS = {
    "engineering": "工程",
    "productivity": "效率",
    "misc": "杂项",
    "personal": "个人",
    "in-progress": "试验中",
    "design": "设计",
    "story": "故事创作",
    "voice": "语音",
    "image": "图像",
    "discovery": "技能发现",
    "cad": "CAD 图纸",
    "business": "商业经营",
    "custom": "自定义",
}

# 中英文触发词：把用户口语映射到具体技能（上游只写英文，这里补充中文习惯说法）
TRIGGER_HINTS: dict[str, list[str]] = {
    "tdd": ["tdd", "test-driven", "red-green-refactor", "测试驱动", "先写测试", "测试优先", "单元测试", "写测试",
            "补测试", "写单测", "单测", "测试", "test", "pytest", "jest"],
    "diagnose": ["diagnose", "debug", "调试", "排错", "排查", "修 bug", "修bug", "修复 bug", "修复bug", "报错",
                 "异常", "崩溃", "性能回归", "变慢", "不工作", "broken", "throwing", "failing"],
    "grill-with-docs": ["grill-with-docs", "需求澄清", "拷问需求", "追问需求", "方案评审", "评审方案", "统一术语",
                        "stress-test", "shared language"],
    "grill-me": ["grill-me", "追问我", "问我问题", "拷问我", "澄清需求"],
    "to-prd": ["to-prd", "prd", "产品需求文档", "需求文档", "写需求"],
    "to-issues": ["to-issues", "拆任务", "拆成 issue", "拆分任务", "工单", "ticket", "issues"],
    "triage": ["triage", "分诊", "缺陷分类", "问题分类", "issue 分类", "处理 issue"],
    "improve-codebase-architecture": ["架构改进", "改进架构", "重构机会", "优化架构", "代码架构", "解耦",
                                      "architecture", "refactor", "重构"],
    "zoom-out": ["zoom-out", "全局视角", "整体把握", "代码库概览", "通读代码", "理解代码库"],
    "prototype": ["prototype", "原型", "做原型", "试验性实现", "验证想法", "快速验证", "prototype this"],
    "setup-matt-pocock-skills": ["setup-matt-pocock-skills", "初始化技能", "项目技能配置", "配置 issue tracker"],
    "handoff": ["handoff", "交接", "交接文档", "会话交接", "工作总结"],
    "write-a-skill": ["write-a-skill", "写技能", "创建技能", "新技能"],
    "review": ["code review", "代码审查", "代码评审", "review", "cr"],
    "git-guardrails-claude-code": ["git 保护", "git 防误删", "防误删", "危险 git", "git guardrail", "git-guardrails"],
    "setup-pre-commit": ["pre-commit", "提交钩子", "precommit", "格式化钩子"],
    "caveman": ["caveman", "省 token", "极简回复", "压缩输出"],
    # 0.8.1 创作技能包：界面设计 / 故事创作 / 语音 / 图像 / 技能发现
    "ui-design": ["界面设计", "ui 设计", "ui设计", "页面设计", "网页设计", "设计稿", "设计一个页面", "设计页面",
                  "小程序设计", "海报设计", "幻灯片设计", "简历设计", "数据大屏", "产品界面", "ui", "ux", "ui kit"],
    "inkos": ["写小说", "小说创作", "故事创作", "网文", "连载小说", "长篇小说", "写故事", "剧本", "互动影游", "分镜",
              "novel", "story writing", "screenplay"],
    "inkos-long-writing": ["长篇小说", "连载", "网文", "写章节", "续写", "小说大纲", "小说", "长篇写作"],
    "inkos-short-writing": ["短篇小说", "短篇", "商业短篇", "写短篇"],
    "inkos-script-writing": ["剧本", "短剧", "分镜脚本", "影视脚本", "剧本写作"],
    "inkos-story-review": ["审稿", "小说审稿", "章节评审", "review chapter"],
    "inkos-story-deslop": ["去ai味", "去 ai 味", "去AI味", "ai 味", "deslop", "文风自然"],
    "inkos-story-cover": ["小说封面", "封面设计", "书封", "cover"],
    "inkos-translation": ["小说翻译", "长文翻译", "文学翻译", "译文"],
    "voicestudio": ["配音", "语音克隆", "声音克隆", "一键配音", "旁白", "朗读", "语音合成", "语音转写", "音频转写",
                    "字幕生成", "转录", "voice clone", "dubbing", "transcribe", "narration", "tts"],
    "install-dsh-image-gen": ["画图", "生图", "生成图片", "生成图像", "画一张", "画个", "绘图", "插图", "配图", "动图",
                              "gif", "image generation", "generate image", "paint"],
    "find-skills": ["找技能", "寻找技能", "安装技能", "技能市场", "有什么技能", "技能库", "find skills", "install skill",
                    "skills.sh"],
    "NewbimAI-CADViewer-Skill": ["dwg", "dxf", "cad", "cadviewer", "图纸", "看图", "打开图纸", "图层", "图块",
                                 "块统计", "实体统计", "图纸范围", "图纸对比", "图纸比对", "测量距离", "测面积",
                                 "天正", "t3", "导出图纸", "出图预览", "施工图", "工程图"],
    # 0.21.0 商业经营技能包（主动做生意）
    "proactive-business-ops": ["主动生意", "主动经营", "做生意", "做买卖", "经营诊断", "机会与风险", "经营日报",
                               "补货建议", "催收", "现金流预警", "生意不好", "提高营业额", "proactive business"],
    "business-pricing-margin": ["定价", "怎么定价", "涨价", "降价", "毛利", "毛利率", "盈亏平衡", "报价", "利润",
                                "pricing", "margin", "markup", "breakeven"],
    "sales-prospecting": ["获客", "找客户", "开发客户", "开发信", "销售线索", "引流", "拉新", "销售话术", "找客源",
                          "lead generation", "cold email", "sales"],
    "customer-followup-retention": ["客户回访", "回访", "复购", "老客户", "客户流失", "召回", "会员", "维护客户",
                                    "retention", "follow up", "repeat customer"],
    "inventory-cashflow-control": ["库存", "补货", "断货", "积压", "清库存", "现金流", "资金链", "回款", "账期",
                                   "应收", "欠款", "inventory", "cash flow", "restock"],
    "business-plan-fundraising": ["商业计划书", "创业计划书", "bp", "商业计划", "融资", "找投资", "路演", "商业模式画布",
                                  "business plan", "fundraising", "pitch deck"],
    "contract-negotiation": ["谈判", "商务谈判", "砍价", "合同", "合同条款", "签约", "协议", "合作条款", "异议处理",
                             "negotiation", "contract"],
    "marketing-growth": ["营销", "推广", "活动策划", "促销", "文案", "海报文案", "增长", "宣传", "广告", "拉新活动",
                         "marketing", "growth", "promotion"],
}

CODING_KEYWORDS = [
    "代码", "编程", "函数", "类", "模块", "接口", "脚本", "算法", "数据库", "前端", "后端", "重构", "调试",
    "单元测试", "集成测试", "测试用例", "编译", "运行报错", "报错", "堆栈", "依赖", "仓库", "项目架构",
    "code", "coding", "program", "function", "class", "module", "api", "script", "bug", "debug", "test",
    "refactor", "compile", "stack trace", "repository", "repo", "issue", "prd", "pull request", "commit",
]

_FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.S)
_LINK_MD_RE = re.compile(r"\[[^\]]*\]\(([^)\s]+\.md)\)")
_SLASH_RE = re.compile(r"^\s*/(?:skill\s+)?([A-Za-z0-9][A-Za-z0-9_\-]*)\b[ \t]*(.*)$", re.S)
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


class CodingSkillsError(Exception):
    pass


# --------------------------------------------------------------------------- 配置与路径
def pack_dir() -> Path:
    """随程序收编的技能包目录。"""
    return Path(__file__).resolve().parent / "coding_skills_pack"


def default_skills_dir() -> Path:
    return pack_dir() / "skills"


def templates_dir() -> Path:
    return pack_dir() / "templates"


def coding_skills_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_CODING_SKILLS_CONFIG)
    raw = (config or {}).get("coding_skills") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def _extra_dirs(cfg: dict, config: Optional[dict] = None) -> list[Path]:
    raw = cfg.get("extra_dirs") or []
    if isinstance(raw, str):
        raw = [x for x in re.split(r"[;\n]", raw) if x.strip()]
    out: list[Path] = []
    for item in raw:
        try:
            p = Path(str(item)).expanduser()
            if not p.is_absolute() and config is not None:
                p = resolve_config_path(config, p)
            if p.is_dir():
                out.append(p)
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------- 技能解析
def parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 SKILL.md 的简单 YAML frontmatter；返回 (meta, body)。"""
    raw = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    m = _FM_RE.match(raw)
    if not m:
        return {}, raw
    meta: dict[str, Any] = {}
    last_key = ""
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[:1] in (" ", "\t") and last_key:
            # 多行折叠描述（如 caveman）
            meta[last_key] = (str(meta.get(last_key) or "") + " " + line.strip()).strip()
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lower()
        value = value.strip().strip('"').strip("'")
        meta[key] = value
        last_key = key
    return meta, raw[m.end():]


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for tok in _TOKEN_RE.findall(str(text or "").lower()):
        if re.match(r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$", tok):
            if len(tok) == 1:
                out.append(tok)
            else:
                out.extend(tok[i:i + 2] for i in range(len(tok) - 1))
        else:
            out.append(tok)
    return out


@dataclass
class Skill:
    name: str
    description: str
    category: str
    path: Path
    body: str = ""
    disable_model_invocation: bool = False
    resources: list[str] = field(default_factory=list)

    @property
    def dir(self) -> Path:
        return self.path.parent

    def to_dict(self, *, include_body: bool = False) -> dict:
        d = {
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "category_label": CATEGORY_LABELS.get(self.category, self.category),
            "command": "/" + self.name,
            "disable_model_invocation": self.disable_model_invocation,
            "resources": list(self.resources),
        }
        if include_body:
            d["body"] = self.body
        return d


class CodingSkillsLibrary:
    """技能库：默认加载随程序收编的 pack，可叠加 extra_dirs 里的自定义技能。"""

    def __init__(self, roots: Optional[Iterable[str | os.PathLike]] = None):
        self._skills: dict[str, Skill] = {}
        roots = list(roots) if roots is not None else [default_skills_dir()]
        for root in roots:
            self.add_root(root)

    # -- 加载
    def add_root(self, root: str | os.PathLike) -> int:
        base = Path(root).expanduser()
        if not base.is_dir():
            return 0
        added = 0
        for skill_md in sorted(base.rglob("SKILL.md")):
            try:
                skill = self._load_one(skill_md, base)
            except Exception:
                continue
            if skill is None:
                continue
            self._skills[skill.name.lower()] = skill
            added += 1
        return added

    def _load_one(self, path: Path, base: Path) -> Optional[Skill]:
        raw = path.read_text(encoding="utf-8", errors="replace")
        meta, body = parse_frontmatter(raw)
        name = str(meta.get("name") or path.parent.name).strip()
        if not name:
            return None
        rel = path.parent.relative_to(base).parts
        if len(rel) >= 2:
            category = rel[0]
        else:
            category = "custom" if base.resolve() != default_skills_dir().resolve() else "root"
        # 收编目录里的一级分类目录（engineering/xxx）；自定义目录直接 custom
        desc = str(meta.get("description") or "").strip()
        if not desc:
            for line in body.split("\n"):
                if line.strip() and not line.startswith("#"):
                    desc = line.strip()
                    break
        resources = []
        for child in sorted(path.parent.rglob("*")):
            if child.is_file() and child != path:
                resources.append(child.relative_to(path.parent).as_posix())
        disabled = str(meta.get("disable-model-invocation") or "").strip().lower() in ("true", "yes", "1")
        return Skill(name=name, description=desc, category=category, path=path,
                     body=body.strip() + "\n", disable_model_invocation=disabled, resources=resources)

    def reload(self) -> None:
        roots = sorted({s.path.parent for s in self._skills.values()})
        keep = [p for p in (default_skills_dir(),) if p.is_dir()] if roots else [default_skills_dir()]
        # 额外目录在 reload 时重新扫描原 root：简单起见记录在实例上
        extra = getattr(self, "_extra_roots", [])
        self._skills.clear()
        for root in list(keep) + list(extra):
            self.add_root(root)

    # -- 查询
    def __len__(self) -> int:
        return len(self._skills)

    def names(self) -> list[str]:
        return [s.name for s in self._ordered()]

    def categories(self) -> list[str]:
        seen: list[str] = []
        for s in self._ordered():
            if s.category not in seen:
                seen.append(s.category)
        return seen

    def _ordered(self) -> list[Skill]:
        order = list(CATEGORY_LABELS)
        return sorted(self._skills.values(), key=lambda s: (order.index(s.category) if s.category in order else 99,
                                                            s.name.lower()))

    def list_skills(self, category: Optional[str] = None) -> list[Skill]:
        cat = (category or "").strip().lower()
        out = self._ordered()
        if cat:
            out = [s for s in out if s.category.lower() == cat]
        return out

    def get(self, name: str) -> Optional[Skill]:
        key = str(name or "").strip().lstrip("/").lower()
        if key.startswith("skill "):
            key = key[6:].strip()
        skill = self._skills.get(key)
        if skill is not None:
            return skill
        # 允许只写前半段，例如 "setup-matt" 唯一匹配
        matches = [s for k, s in self._skills.items() if k.startswith(key) and key]
        return matches[0] if len(matches) == 1 else None

    def catalog_text(self, *, category: Optional[str] = None) -> str:
        lines: list[str] = []
        current = None
        for s in self.list_skills(category):
            if s.category != current:
                current = s.category
                lines.append(f"\n[{CATEGORY_LABELS.get(current, current)} · {current}]")
            desc = re.sub(r"\s+", " ", s.description).strip()
            if len(desc) > 220:
                desc = desc[:217] + "…"
            lines.append(f"- /{s.name}: {desc}")
        return "\n".join(lines).strip()

    # -- 检索
    def search(self, query: str, top_k: int = 5) -> list[dict]:
        q = str(query or "").strip()
        if not q:
            return []
        ql = q.lower()
        tokens = set(tokenize(q))
        qtokens = [t for t in tokens if len(t) >= 2 or re.match(r"^[\u3400-\u9fff]$", t)]
        scored: list[tuple[float, Skill]] = []
        for s in self._skills.values():
            score = 0.0
            name_l = s.name.lower()
            if ql.lstrip("/") == name_l:
                score += 1000
            elif name_l in ql or ql.lstrip("/") in name_l:
                score += 60
            desc_l = s.description.lower()
            body_l = s.body.lower()
            for hint in TRIGGER_HINTS.get(s.name, []):
                if hint.lower() in ql:
                    score += 40 + min(len(hint), 8)
            for tok in qtokens:
                if tok in name_l:
                    score += 12
                if tok in desc_l:
                    score += 6
                if tok in body_l:
                    score += min(3, body_l.count(tok))
            if score > 0:
                scored.append((score, s))
        scored.sort(key=lambda x: (-x[0], x[1].name))
        return [{"name": s.name, "category": s.category, "description": s.description,
                 "score": round(sc, 2)} for sc, s in scored[:max(1, int(top_k or 5))]]

    # -- 渲染
    def render(self, name: str, *, include_refs: bool = True, max_chars: int = 12000) -> dict:
        skill = self.get(name)
        if skill is None:
            raise CodingSkillsError(f"未找到技能：{name}（可用：{', '.join(self.names())}）")
        parts = [skill.body.strip()]
        refs_used: list[str] = []
        if include_refs:
            seen: set[str] = set()
            total = sum(len(p) for p in parts)
            for m in _LINK_MD_RE.finditer(skill.body):
                rel = m.group(1).strip()
                if rel in seen:
                    continue
                seen.add(rel)
                try:
                    ref = (skill.dir / rel).resolve()
                    ref.relative_to(skill.dir.resolve())
                except Exception:
                    continue
                if not ref.is_file():
                    continue
                text = ref.read_text(encoding="utf-8", errors="replace").strip()
                if not text:
                    continue
                block = f"\n\n===== 参考文档：{rel} =====\n{text}\n"
                remain = max_chars - total
                if remain < 300:
                    break
                if len(block) > remain:
                    block = block[:remain] + "\n…（已截断）"
                parts.append(block)
                refs_used.append(rel)
                total += len(block)
        text = "".join(parts)
        truncated = False
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + "\n…（内容过长已截断）"
            truncated = True
        return {"name": skill.name, "category": skill.category, "description": skill.description,
                "command": "/" + skill.name, "text": text, "refs": refs_used, "truncated": truncated,
                "chars": len(text)}

    # -- 匹配与注入
    def parse_slash(self, text: str) -> tuple[Optional[Skill], str]:
        m = _SLASH_RE.match(str(text or ""))
        if not m:
            return None, str(text or "")
        skill = self.get(m.group(1))
        if skill is None:
            return None, str(text or "")
        remainder = m.group(2).strip()
        return skill, remainder

    def looks_like_coding(self, text: str) -> bool:
        low = str(text or "").lower()
        if not low.strip():
            return False
        for kw in CODING_KEYWORDS:
            if re.search(r"^[a-z0-9 -]+$", kw):
                if re.search(rf"\b{re.escape(kw)}\b", low):
                    return True
            elif kw in low:
                return True
        # 明确出现某个技能的触发词也算
        for hints in TRIGGER_HINTS.values():
            for hint in hints:
                if hint.lower() in low:
                    return True
        return False

    def match(self, text: str, *, top_k: int = 2) -> list[Skill]:
        low = str(text or "").lower()
        picked: list[tuple[float, Skill]] = []
        for s in self._skills.values():
            score = 0.0
            for hint in TRIGGER_HINTS.get(s.name, []):
                h = hint.lower()
                if re.match(r"^[a-z0-9 -]+$", h):
                    if re.search(rf"(?<![a-z0-9]){re.escape(h)}(?![a-z0-9])", low):
                        score += 30 + min(len(h), 10)
                elif h in low:
                    score += 30 + min(len(h), 10)
            if score > 0:
                picked.append((score, s))
        if not picked:
            for row in self.search(text, top_k=top_k):
                s = self.get(row["name"])
                if s is not None:
                    picked.append((row["score"] / 20.0, s))
        picked.sort(key=lambda x: (-x[0], x[1].name))
        out: list[Skill] = []
        seen: set[str] = set()
        for _, s in picked:
            if s.name in seen:
                continue
            seen.add(s.name)
            out.append(s)
            if len(out) >= max(1, int(top_k or 2)):
                break
        return out

    def build_block(self, text: str, config: Optional[dict] = None, *,
                    force: bool = False, skill_name: Optional[str] = None) -> dict:
        """为一段用户输入生成要注入的系统提示词块。

        返回 {"block": str, "skills": [name], "explicit": bool, "remainder": str}；
        不需要注入时 block 为空字符串。
        """
        cfg = coding_skills_cfg(config)
        if not cfg.get("enabled", True) and not force:
            return {"block": "", "skills": [], "explicit": False, "remainder": str(text or "")}
        raw = str(text or "")
        explicit_skill, remainder = self.parse_slash(raw)
        if skill_name:
            explicit_skill = self.get(skill_name)
            if explicit_skill is None:
                raise CodingSkillsError(f"未找到技能：{skill_name}")
            remainder = raw
        max_chars = max(1500, int(cfg.get("max_inject_chars") or 9000))
        max_skills = max(1, int(cfg.get("max_skills") or 2))

        if explicit_skill is not None:
            rendered = self.render(explicit_skill.name, max_chars=min(max(max_chars, 12000), 24000))
            block = (
                "## 编程技能已加载（Matt Pocock Skills）\n"
                f"用户显式调用了 /{explicit_skill.name}。请严格遵循下面的技能流程与用户协作，"
                "用用户使用的语言回复；技能中的检查清单、提问步骤和输出格式必须执行，不得跳过。\n\n"
                f"### 技能 /{explicit_skill.name}（{CATEGORY_LABELS.get(explicit_skill.category, explicit_skill.category)}）\n"
                f"{rendered['text']}\n"
            )
            return {"block": block, "skills": [explicit_skill.name], "explicit": True, "remainder": remainder}

        if not cfg.get("auto_inject", True):
            return {"block": "", "skills": [], "explicit": False, "remainder": raw}
        if not self.looks_like_coding(raw):
            return {"block": "", "skills": [], "explicit": False, "remainder": raw}

        skills = self.match(raw, top_k=max_skills)
        parts = [
            "## 编程能力已启用（Matt Pocock Skills 工程技能库）\n"
            "当前请求被识别为编程/工程任务。按下面的工程技能方法工作：先理解问题与代码库，"
            "再制定小步验证的计划；不要凭空编造未读过的文件内容；用用户的语言回复。\n"
        ]
        budget = max_chars
        used_names: list[str] = []
        for s in skills:
            rendered = self.render(s.name, include_refs=False, max_chars=max(1500, budget - 600))
            chunk = f"\n### 技能 /{s.name}（{CATEGORY_LABELS.get(s.category, s.category)}）\n{rendered['text']}\n"
            if len(chunk) + 250 > budget and used_names:
                break
            if len(chunk) > budget:
                chunk = chunk[:budget].rstrip() + "\n…（已截断）\n"
            parts.append(chunk)
            budget -= len(chunk)
            used_names.append(s.name)

        others = [s.name for s in self._ordered() if s.name not in used_names]
        if budget > 400:
            if used_names:
                parts.append("\n其他可调用技能（需要时用工具 coding_skill_get 读取完整流程）：" +
                             "、".join("/" + n for n in others[:16]) + "\n")
            else:
                catalog = self.catalog_text()
                if len(catalog) > budget - 200:
                    catalog = catalog[:budget - 200].rstrip() + "…"
                parts.append("\n可用技能目录（按任务选择最相关的一个并遵循其流程；也可用 coding_skill_get 读取全文）：\n"
                             + catalog + "\n")
        block = "".join(parts)
        return {"block": block, "skills": used_names, "explicit": False, "remainder": raw}


def custom_skills_dir(config: Optional[dict] = None) -> Path:
    cfg = coding_skills_cfg(config or {})
    raw = cfg.get("custom_dir") or "data/custom_skills"
    try:
        if config:
            return resolve_config_path(config, raw)
    except Exception:
        pass
    return Path(raw).expanduser().resolve()


def library_from_config(config: Optional[dict]) -> CodingSkillsLibrary:
    cfg = coding_skills_cfg(config)
    roots: list[Path] = [default_skills_dir()]
    custom = custom_skills_dir(config)
    if custom.is_dir():
        roots.append(custom)
    roots.extend(_extra_dirs(cfg, config))
    lib = CodingSkillsLibrary(roots)
    lib._extra_roots = roots[1:]  # type: ignore[attr-defined]
    return lib


# --------------------------------------------------------------------------- 技能发现（find-skills / skills.sh）
def registry_search(query: str, *, limit: int = 8, timeout: float = 15.0) -> dict:
    """查询 skills.sh 公开检索接口，无需 Node/npx。网络失败抛出 CodingSkillsError。"""
    import urllib.parse
    import urllib.request
    q = str(query or "").strip()
    if not q:
        return {"query": "", "results": [], "source": "skills.sh"}
    url = "https://skills.sh/api/search?q=" + urllib.parse.quote(q)
    req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG-coding-skills/1.0",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        raise CodingSkillsError(f"skills.sh 检索失败：{type(exc).__name__}: {exc}") from exc
    rows = []
    for item in (data.get("skills") or [])[:max(1, int(limit or 8))]:
        rows.append({
            "id": item.get("id") or "",
            "source": item.get("source") or "",
            "skill_id": item.get("skillId") or item.get("name") or "",
            "name": item.get("name") or item.get("skillId") or "",
            "installs": int(item.get("installs") or 0),
            "url": f"https://skills.sh/{item.get('source') or ''}/{item.get('skillId') or item.get('name') or ''}",
        })
    return {"query": q, "count": len(rows), "results": rows, "source": "skills.sh",
            "search_type": data.get("searchType") or ""}


def _http_get(url: str, *, timeout: float = 20.0, max_bytes: int = 2_000_000) -> bytes:
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG-coding-skills/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise CodingSkillsError(f"文件过大：{url}")
    return data


def install_skill(source: str, skill_id: str = "", *, dest: str | os.PathLike | None = None,
                  ref: str = "HEAD", force: bool = False, timeout: float = 25.0,
                  config: Optional[dict] = None) -> dict:
    """从 GitHub 仓库安装一个技能到自定义技能目录（无需 npx）。

    source: "owner/repo"；skill_id: 技能目录名或 frontmatter name（如 vercel-react-best-practices）。
    优先用 GitHub trees API 定位含 SKILL.md 的目录，失败时尝试常见路径。
    """
    src = str(source or "").strip().strip("/")
    if src.startswith("https://github.com/"):
        src = src[len("https://github.com/"):].removesuffix(".git")
    parts = src.split("/")
    if len(parts) >= 3 and not skill_id:
        source, skill_id = "/".join(parts[:2]), "/".join(parts[2:])
    else:
        source = "/".join(parts[:2])
    sid = str(skill_id or "").strip().strip("/")
    if len(parts) < 2 or not sid:
        raise CodingSkillsError("请提供 GitHub 仓库（owner/repo）和技能名（skill_id）")
    dest_root = Path(dest) if dest else custom_skills_dir(config)
    repo_api = f"https://api.github.com/repos/{source}/git/trees/{ref}?recursive=1"
    entries: list[dict] = []
    try:
        tree = json.loads(_http_get(repo_api, timeout=timeout).decode("utf-8", errors="replace"))
        entries = [e for e in (tree.get("tree") or []) if e.get("type") == "blob"]
    except Exception:
        entries = []
    candidates: list[str] = []
    for e in entries:
        p = str(e.get("path") or "")
        if p.endswith("/SKILL.md") or p == "SKILL.md":
            d = p[:-len("/SKILL.md")] if p.endswith("/SKILL.md") else "."
            # 目录名等于 skill_id，或路径中包含 /skill_id/
            segs = d.split("/")
            if segs[-1].lower() == sid.lower() or f"/{sid.lower()}/" in f"/{d.lower()}/":
                candidates.append(d)
    # frontmatter name 匹配（目录名与技能名不一致时）
    if not candidates and entries:
        skill_paths = [str(e.get("path") or "") for e in entries if str(e.get("path") or "").endswith("SKILL.md")]
        for sp in skill_paths[:60]:
            try:
                raw = _http_get(f"https://raw.githubusercontent.com/{source}/{ref}/{sp}", timeout=timeout, max_bytes=200_000)
                meta, _ = parse_frontmatter(raw.decode("utf-8", errors="replace"))
                if str(meta.get("name") or "").strip().lower() == sid.lower():
                    candidates.append(sp[:-len("/SKILL.md")] if "/" in sp else ".")
                    break
            except Exception:
                continue
    if not candidates:
        # 常见路径兜底
        candidates = [f"skills/{sid}", sid, f".claude/skills/{sid}", f".agents/skills/{sid}"]
    chosen = None
    files_map: list[tuple[str, bytes]] = []
    for c in candidates:
        prefix = "" if c == "." else c.rstrip("/") + "/"
        if entries:
            related = [e for e in entries if (str(e.get("path") or "").startswith(prefix)
                                              and str(e.get("path") or "").endswith("/SKILL.md") or
                                              (str(e.get("path") or "") == prefix + "SKILL.md"))]
            if not related:
                continue
            dir_files = [e for e in entries if str(e.get("path") or "").startswith(prefix)]
            if len(dir_files) > 60:
                continue
            try:
                for e in dir_files:
                    p = str(e.get("path") or "")
                    raw = _http_get(f"https://raw.githubusercontent.com/{source}/{ref}/{p}", timeout=timeout)
                    files_map.append((p[len(prefix):], raw))
                chosen = c
                break
            except Exception:
                files_map = []
                continue
        else:
            try:
                raw = _http_get(f"https://raw.githubusercontent.com/{source}/{ref}/{prefix}SKILL.md",
                                timeout=timeout, max_bytes=400_000)
                files_map = [("SKILL.md", raw)]
                chosen = c
                break
            except Exception:
                continue
    if not chosen or not files_map:
        raise CodingSkillsError(f"未在 {source} 找到技能 {sid}（可检查仓库路径或技能名）")
    first_name = ""
    for rel, raw in files_map:
        if rel == "SKILL.md":
            meta, _ = parse_frontmatter(raw.decode("utf-8", errors="replace"))
            first_name = str(meta.get("name") or sid).strip()
            break
    safe_name = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "-", first_name).strip("-") or sid
    target = dest_root / safe_name
    if target.exists() and not force:
        return {"ok": True, "installed": False, "reason": "already_exists", "name": safe_name,
                "path": str(target), "source": source, "skill_id": sid}
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for rel, raw in files_map:
        try:
            rel_path = Path(rel)
            if rel_path.is_absolute() or ".." in rel_path.parts:
                continue
            out = target / rel_path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(raw)
            written.append(rel_path.as_posix())
        except Exception:
            continue
    return {"ok": True, "installed": True, "name": safe_name, "path": str(target),
            "source": source, "skill_id": sid, "files": written, "url": f"https://skills.sh/{source}/{sid}"}


def prepare_messages(messages: list[dict], config: Optional[dict] = None, *,
                     skill_name: Optional[str] = None) -> list[dict]:
    """网关/对话入口：识别最后一条用户消息并注入技能系统提示词（不修改原列表）。"""
    if not isinstance(messages, list) or not messages:
        return messages
    cfg = coding_skills_cfg(config)
    if not cfg.get("enabled", True):
        return messages
    try:
        lib = library_from_config(config)
    except Exception:
        return messages
    idx = -1
    last_text = ""
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if isinstance(msg, dict) and msg.get("role") == "user":
            content = msg.get("content")
            if isinstance(content, str):
                last_text = content
                idx = i
                break
            if isinstance(content, list):
                texts = []
                for part in content:
                    if isinstance(part, dict) and part.get("type") in ("text", "input_text"):
                        texts.append(str(part.get("text") or ""))
                last_text = "\n".join(texts)
                idx = i
                break
    if idx < 0 or not last_text.strip():
        return messages
    try:
        plan = lib.build_block(last_text, config, skill_name=skill_name)
    except Exception:
        return messages
    block = plan.get("block") or ""
    if not block:
        return messages
    out = [dict(m) if isinstance(m, dict) else m for m in messages]
    # 显式斜杠命令：去掉 /tdd 前缀，把剩余任务交给模型
    if plan.get("explicit") and isinstance(out[idx].get("content"), str):
        remainder = str(plan.get("remainder") or "").strip()
        out[idx]["content"] = remainder or "请按照该技能流程处理当前任务。"
    # 合并进已有的首条 system 消息，避免某些本地模板不接受多条 system
    if out and isinstance(out[0], dict) and out[0].get("role") == "system" and isinstance(out[0].get("content"), str):
        out[0]["content"] = block + "\n\n" + out[0]["content"]
    else:
        out.insert(0, {"role": "system", "content": block})
    return out


# --------------------------------------------------------------------------- 项目脚手架
_SKILLS_BLOCK_HEAD = "## Agent skills"


def _apply_labels(template: str, labels: Optional[dict]) -> str:
    mapping = {
        "needs-triage": "needs-triage",
        "needs-info": "needs-info",
        "ready-for-agent": "ready-for-agent",
        "ready-for-human": "ready-for-human",
        "wontfix": "wontfix",
    }
    if labels:
        for k, v in labels.items():
            key = str(k).strip()
            val = str(v or "").strip()
            if key in mapping and val:
                mapping[key] = val
    out = template
    for role, actual in mapping.items():
        out = re.sub(rf"(\|\s*`{re.escape(role)}`\s*\|\s*)`[^`]*`(\s*\|)",
                     lambda m: f"{m.group(1)}`{actual}`{m.group(2)}", out)
    return out


def _upsert_agent_skills_block(text: str, block: str) -> str:
    text = str(text or "")
    lines = text.split("\n")
    start = None
    for i, line in enumerate(lines):
        if line.strip() == _SKILLS_BLOCK_HEAD:
            start = i
            break
    if start is None:
        base = text.rstrip()
        return (base + "\n\n" if base else "") + block.rstrip() + "\n"
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if re.match(r"^##\s+\S", lines[j]):
            end = j
            break
    new_lines = lines[:start] + block.rstrip().split("\n") + [""] + lines[end:]
    return "\n".join(new_lines).rstrip() + "\n"


def setup_project(path: str | os.PathLike, *, tracker: str = "local", labels: Optional[dict] = None,
                  layout: str = "single", main_file: Optional[str] = None,
                  create_context: bool = True, force: bool = False) -> dict:
    """在项目目录生成 docs/agents/{issue-tracker,triage-labels,domain}.md 并在 AGENTS.md/CLAUDE.md 写入 `## Agent skills`。

    tracker: local（默认，零依赖，问题放 .scratch/）/ github / gitlab。
    main_file: 指定写入哪个文件（AGENTS.md 或 CLAUDE.md）；默认 CLAUDE.md 存在就改它，否则 AGENTS.md。
    """
    root = Path(path or ".").expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise CodingSkillsError(f"不是目录：{root}")
    root.mkdir(parents=True, exist_ok=True)
    tracker = str(tracker or "local").strip().lower()
    if tracker not in ("local", "github", "gitlab"):
        raise CodingSkillsError("tracker 仅支持 local / github / gitlab")
    layout = "multi" if str(layout or "").strip().lower() == "multi" else "single"
    tdir = templates_dir()
    docs_dir = root / "docs" / "agents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    skipped: list[str] = []

    def put(rel: str, content: str) -> None:
        target = root / rel
        if target.exists() and not force:
            skipped.append(rel)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        written.append(rel)

    tracker_text = (tdir / f"issue-tracker-{tracker}.md").read_text(encoding="utf-8") if (tdir / f"issue-tracker-{tracker}.md").is_file() else ""
    put("docs/agents/issue-tracker.md", tracker_text)
    labels_tpl = (tdir / "triage-labels.md").read_text(encoding="utf-8") if (tdir / "triage-labels.md").is_file() else ""
    put("docs/agents/triage-labels.md", _apply_labels(labels_tpl, labels))
    domain_text = (tdir / "domain.md").read_text(encoding="utf-8") if (tdir / "domain.md").is_file() else ""
    put("docs/agents/domain.md", domain_text)

    if create_context and not (root / "CONTEXT.md").exists() and not (root / "CONTEXT-MAP.md").exists():
        ctx = ("# CONTEXT\n\n本项目的领域语言与关键上下文（供 AI 编程技能读取）。\n\n"
               "## 领域术语\n\n- （待补充：领域名词、含义、不要使用的近义词）\n\n"
               "## 关键约束\n\n- （待补充：架构决策、外部依赖、不可违反的规则）\n")
        put("CONTEXT.md", ctx)

    if main_file:
        chosen = Path(main_file).name
        if chosen not in ("AGENTS.md", "CLAUDE.md"):
            chosen = "AGENTS.md"
    elif (root / "CLAUDE.md").exists():
        chosen = "CLAUDE.md"
    else:
        chosen = "AGENTS.md"
    tracker_summary = {"local": "本地 Markdown（`.scratch/<feature>/`）", "github": "GitHub Issues（`gh` CLI）",
                       "gitlab": "GitLab Issues（`glab` CLI）"}[tracker]
    label_summary = "canonical: needs-triage / needs-info / ready-for-agent / ready-for-human / wontfix"
    if labels:
        label_summary += "（自定义映射见 docs/agents/triage-labels.md）"
    layout_summary = "multi-context（CONTEXT-MAP.md）" if layout == "multi" else "single-context（根目录 CONTEXT.md + docs/adr/）"
    block = (
        "## Agent skills\n\n"
        "### Issue tracker\n\n"
        f"{tracker_summary}。见 `docs/agents/issue-tracker.md`。\n\n"
        "### Triage labels\n\n"
        f"{label_summary}。见 `docs/agents/triage-labels.md`。\n\n"
        "### Domain docs\n\n"
        f"{layout_summary}。见 `docs/agents/domain.md`。\n"
    )
    main_path = root / chosen
    before = main_path.read_text(encoding="utf-8", errors="replace") if main_path.exists() else ""
    after = _upsert_agent_skills_block(before, block)
    if after != before:
        main_path.write_text(after, encoding="utf-8")
        written.append(chosen)
    else:
        skipped.append(chosen)
    return {"ok": True, "root": str(root), "tracker": tracker, "layout": layout, "main_file": chosen,
            "written": written, "skipped": skipped,
            "skills_to_use": ["setup-matt-pocock-skills", "to-prd", "to-issues", "triage", "diagnose", "tdd",
                              "improve-codebase-architecture", "zoom-out"]}


def status(config: Optional[dict] = None) -> dict:
    lib = library_from_config(config or {})
    cfg = coding_skills_cfg(config or {})
    cats: dict[str, int] = {}
    for s in lib.list_skills():
        cats[s.category] = cats.get(s.category, 0) + 1
    return {"enabled": bool(cfg.get("enabled", True)), "auto_inject": bool(cfg.get("auto_inject", True)),
            "count": len(lib), "categories": cats, "skills": lib.names(),
            "pack_dir": str(pack_dir()), "max_inject_chars": cfg.get("max_inject_chars"),
            "max_skills": cfg.get("max_skills")}