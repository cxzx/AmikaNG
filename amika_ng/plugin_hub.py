"""DSH 插件市场自研镜像与原生吸收（0.15.0）。

参考 https://github.com/dshplugin/dsh-plugin-hub （DeepSeek Harness 社区插件市场，数据源 api.dsh-plugin.org）：
DSH 插件是跑在 Cordis/Node 运行时上的；AmikaNG 坚持「单进程、自研并入」，不引入 Node/DSH 运行时，而是把
市场里的 **11 大类能力** 对应到 AmikaNG 自己的原生模块（``NATIVE_COVERAGE`` / ``cover``），并提供两条实用路径：

  * 市场检索：``fetch_catalog`` / ``search`` / ``get`` / ``stats`` —— 直接读官方公开目录
    ``GET /plugins.zh.json``（约 30,000 条，短键载荷：s/o/n/vr/c/t/f/d/r/ic/v/u/a/sg/fk），落盘缓存（默认 24h，
    离线可用旧缓存），可按 11 大类过滤、按 Star/更新时间/收录时间排序、关键词全文匹配；
  * 原生吸收：对「技能型」插件（仓库里带 ``SKILL.md`` 的，如各种 skill pack / agent skills），``import_skill``
    直接抓取其 ``SKILL.md`` 安装进 AmikaNG 自研技能库（``coding_skills.custom_skills_dir``），之后对话/Agent
    会自动按技能注入使用，完全不需要 Node / pnpm / DSH；对其它插件，``native_advice`` 给出 AmikaNG 里对应的
    原生能力与用法。

配置段 ``plugin_hub``：``enabled`` / ``api_base`` / ``lang`` / ``cache_ttl_s`` / ``timeout_s``。
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

DEFAULT_PLUGIN_HUB_CONFIG = {
    "enabled": True,
    "api_base": "https://api.dsh-plugin.org",
    "lang": "zh",
    "cache_ttl_s": 86400,
    "timeout_s": 90.0,
}

CATEGORIES = {
    "interface": "界面与体验",
    "session": "会话与消息",
    "memory": "记忆与上下文",
    "tools": "工具能力",
    "agent": "技能与智能体",
    "workflow": "工作流与自动化",
    "integration": "集成与连接",
    "model": "模型与推理",
    "dev": "开发运维",
    "knowledge": "数据与知识",
    "fun": "娱乐",
}

# 11 大类 → AmikaNG 自研原生能力（全部在单进程内，不依赖 DSH / Node）
NATIVE_COVERAGE = [
    {"key": "interface", "label": "界面与体验",
     "modules": ["amika_ng/live2d_3d.py", "amika_ng/live2d_gl.py", "amika_ng/pet_app.py", "amika_ng/pet_chat.py", "amika_ng/tray.py", "amika_ng/settings_ui.py"],
     "native": "透明置顶 3D 龙女桌宠（纯 Python + OpenGL 自研渲染/骨骼）、对话面板、上传按钮、托盘、三语设置界面",
     "note": "主题/皮肤类网页插件对桌宠无意义；界面类能力已由自研渲染与面板覆盖"},
    {"key": "session", "label": "会话与消息",
     "modules": ["amika_ng/pet_assistant.py", "amika_ng/gateway.py", "amika_ng/router.py"],
     "native": "多轮对话 + 长期记忆检索 + 附件上下文注入 + /上传 /生成 /记账 /生意 等直令 + OpenAI/Ollama 兼容网关",
     "note": "会话管理、提示词与消息增强走 pet_assistant 与 gateway"},
    {"key": "memory", "label": "记忆与上下文",
     "modules": ["amika_ng/memory/store.py", "amika_ng/longdoc.py", "amika_ng/booklib.py", "amika_ng/attachments.py", "amika_ng/selfmodel/distill.py"],
     "native": "SQLite 长期记忆；长文分块检索与上下文压缩；5000 本书级两阶段索引；附件正文注入；教师对话蒸馏续训",
     "note": "上下文压缩/长时记忆类插件对应 longdoc + memory + booklib"},
    {"key": "tools", "label": "工具能力",
     "modules": ["amika_ng/agent.py", "amika_ng/localapps.py", "amika_ng/attachments.py", "amika_ng/vision.py", "amika_ng/voice_studio.py"],
     "native": "60+ 内置工具：时间/计算/工作区文件读写搜索/记忆/视觉看屏/语音/长文问答/图像/语音/设计/故事/CAD/本机软件探测启动安装/内容生成/商业测算与台账",
     "note": "搜索/文件/命令类工具由 agent.py 统一 ReAct 调度"},
    {"key": "agent", "label": "技能与智能体",
     "modules": ["amika_ng/coding_skills.py", "amika_ng/selfmodel/train.py", "amika_ng/selfmodel/distill.py", "amika_ng/plugin_hub.py"],
     "native": "技能库（SKILL.md 解析/检索/斜杠命令/自动注入）+ 自研 NumPy 微型 Transformer 自进化 + 教师蒸馏 + DSH 技能一键吸收",
     "note": "技能型 DSH 插件可用 /学 <插件名> 或 amika-ng hub import-skill 直接装进自研技能库"},
    {"key": "workflow", "label": "工作流与自动化",
     "modules": ["amika_ng/agent.py", "amika_ng/pet_assistant.py", "amika_ng/selfmodel/train.py", "amika_ng/business.py"],
     "native": "ReAct 多步工具循环、自动收集对话续训自进化、经营台账自动出报表、生成器一句话产出交付物",
     "note": "任务编排/审批策略由 agent 工具循环 + 本地确认流程承担"},
    {"key": "integration", "label": "集成与连接",
     "modules": ["amika_ng/gateway.py", "amika_ng/router.py", "amika_ng/bootstrap.py"],
     "native": "OpenAI/Ollama 兼容网关（供任意外部客户端调用）、多后端统一路由、环境自举（缺组件自动安装）",
     "note": "MCP/通知/协议桥类：外部系统可经 gateway 或本地文件/命令接入"},
    {"key": "model", "label": "模型与推理",
     "modules": ["amika_ng/router.py", "amika_ng/selfmodel/", "amika_ng/backends/", "amika_ng/catalog.py"],
     "native": "多后端路由（自研 Amika-Super / NumPy 主核 / Copilot / 任意 OpenAI 兼容）；自研 NumPy 微型 Transformer",
     "note": "模型适配/路由/成本类插件对应 router + selfmodel + catalog"},
    {"key": "dev", "label": "开发运维",
     "modules": ["amika_ng/coding_skills.py", "amika_ng/cad_viewer.py", "amika_ng/design_studio.py", "amika_ng/hardware.py", "amika_ng/storage.py", "amika_ng/maker.py"],
     "native": "编程技能包（TDD/诊断/重构/评审流程）、DXF/DWG 读图测量对比导出、设计工作台脚手架与规范、硬件/显存规划、磁盘探测自动换盘、DOCX/XLSX/PPTX/PDF/SVG 自生成",
     "note": "调试/测试/诊断/安全类插件对应 coding_skills + storage + hardware"},
    {"key": "knowledge", "label": "数据与知识",
     "modules": ["amika_ng/booklib.py", "amika_ng/longdoc.py", "amika_ng/research/", "amika_ng/maker.py", "amika_ng/image_gen.py"],
     "native": "5000 本书级本地书库（SQLite 两阶段检索+引用问答）、长文解析问答、独立学术/科研模块、自研文档与 SVG 图表生成、AI 图像生成",
     "note": "可视化/研究/知识库类插件对应 booklib + research + maker"},
    {"key": "fun", "label": "娱乐",
     "modules": ["amika_ng/live2d_3d.py", "amika_ng/pet_app.py", "amika_ng/inkos_story.py", "amika_ng/voice_studio.py"],
     "native": "3D 龙女桌宠互动（摸头/拖拽旋转/缩放/桌面漫游/动作直令）、故事创作工作室、语音合成与转写",
     "note": "游戏/宠物/趣味类插件的能力由桌宠本体与故事/语音模块覆盖"},
]

_LOG = None


class PluginHubError(Exception):
    """DSH 插件市场模块错误。"""


def hub_cfg(config: Optional[dict] = None) -> dict:
    cfg = dict(DEFAULT_PLUGIN_HUB_CONFIG)
    if isinstance(config, dict):
        part = config.get("plugin_hub")
        if isinstance(part, dict):
            cfg.update({k: v for k, v in part.items() if v is not None})
    return cfg


def cache_dir(config: Optional[dict] = None) -> Path:
    if isinstance(config, dict):
        try:
            from .config import resolve_config_path
            p = resolve_config_path(config, "data/plugin_hub")
            p.mkdir(parents=True, exist_ok=True)
            return p
        except Exception:
            pass
    p = Path.cwd() / "data" / "plugin_hub"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _catalog_file(config, lang: str) -> Path:
    return cache_dir(config) / f"plugins.{lang}.json"


def _norm_item(raw: dict) -> dict:
    rel = raw.get("r") or {}
    if isinstance(rel, dict):
        repo = rel.get("repo") or ""
        npm = rel.get("npmPackage") or ""
    else:
        repo, npm = str(rel or ""), ""
    slug = str(raw.get("s") or raw.get("n") or "").strip()
    owner = str(raw.get("o") or "").strip()
    cat = str(raw.get("c") or "").strip()
    tags = raw.get("t") if isinstance(raw.get("t"), list) else []
    feats = raw.get("f") if isinstance(raw.get("f"), list) else []
    return {
        "slug": slug, "owner": owner, "name": str(raw.get("n") or slug), "version": str(raw.get("vr") or ""),
        "category": cat, "category_label": CATEGORIES.get(cat, cat or "未分类"),
        "tags": [str(x) for x in tags], "features": [str(x) for x in feats],
        "description": str(raw.get("d") or ""), "repo": repo, "npm": npm,
        "install_cmd": str(raw.get("ic") or ""), "github_cmd": str(raw.get("igc") or ""),
        "verified": str(raw.get("v") or "") in ("verified", "1", "true", "True"),
        "updated": str(raw.get("u") or ""), "added": str(raw.get("a") or ""),
        "stars": int(raw.get("sg") or 0), "forks": int(raw.get("fk") or 0),
        "url": f"https://dsh-plugin.org/plugin/{owner}/{slug}" if owner and slug else "",
    }


def _http_get(url: str, timeout: float = 90.0) -> bytes:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (AmikaNG plugin-hub mirror)",
        "Accept": "application/json,text/plain,*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_catalog(config: Optional[dict] = None, *, lang: Optional[str] = None, refresh: bool = False,
                  timeout_s: Optional[float] = None, log: Optional[Callable[[str], None]] = None) -> list[dict]:
    """获取 DSH 插件目录（缓存优先；网络失败回退旧缓存；都不可用才抛错）。返回规范化条目列表。"""
    cfg = hub_cfg(config)
    if cfg.get("enabled", True) is False:
        raise PluginHubError("plugin_hub.enabled=false，已禁用 DSH 插件市场")
    lang = str(lang or cfg.get("lang") or "zh").lower()
    path = _catalog_file(config, lang)
    ttl = float(cfg.get("cache_ttl_s") or 0)
    raw_items = None
    if path.is_file() and not refresh:
        try:
            age = time.time() - path.stat().st_mtime
            if ttl > 0 and age < ttl:
                raw_items = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw_items = None
    if raw_items is None:
        url = f"{str(cfg.get('api_base') or '').rstrip('/')}/plugins.{lang}.json"
        try:
            if log:
                log(f"[hub] 正在拉取 DSH 插件目录：{url}")
            t0 = time.time()
            body = _http_get(url, float(timeout_s or cfg.get("timeout_s") or 90.0))
            data = json.loads(body.decode("utf-8", errors="replace"))
            if not isinstance(data, list):
                raise PluginHubError("目录数据格式异常（不是列表）")
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
            raw_items = data
            try:
                (cache_dir(config) / "last_refresh.json").write_text(
                    json.dumps({"ts": time.time(), "count": len(data), "seconds": round(time.time() - t0, 2),
                                "source": url}, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        except Exception as exc:
            if path.is_file():
                try:
                    raw_items = json.loads(path.read_text(encoding="utf-8"))
                    if log:
                        log(f"[hub] 网络不可用（{type(exc).__name__}），已回退本地缓存目录")
                except Exception:
                    raw_items = None
            if raw_items is None:
                raise PluginHubError(f"拉取 DSH 插件目录失败：{type(exc).__name__}: {exc}") from exc
    return [_norm_item(x) for x in raw_items if isinstance(x, dict)]


def _filter_sort(items: list[dict], query: str = "", category: Optional[str] = None,
                 verified_only: bool = False, sort: str = "stars", limit: int = 10) -> list[dict]:
    rows = items
    if category:
        cat = str(category).strip().lower()
        if cat not in CATEGORIES and cat not in CATEGORIES.values():
            # 允许中文分类名
            for k, v in CATEGORIES.items():
                if cat in v.lower() or v in cat:
                    cat = k
                    break
        rows = [r for r in rows if r["category"] == cat or r["category_label"] == category]
    if verified_only:
        rows = [r for r in rows if r["verified"]]
    q = str(query or "").strip().lower()
    if q:
        terms = [t for t in re.split(r"[\s,，]+", q) if t]

        def hay(r):
            return " ".join([r["slug"], r["name"], r["owner"], r["description"], r["category_label"],
                             " ".join(r["features"]), " ".join(r["tags"])]).lower()
        scored = []
        for r in rows:
            h = hay(r)
            if all(t in h for t in terms):
                score = 0
                for t in terms:
                    if t in r["slug"].lower() or t in r["name"].lower():
                        score += 5
                    if any(t in f.lower() for f in r["features"]):
                        score += 2
                    if t in r["description"].lower():
                        score += 1
                scored.append((score, r))
        scored.sort(key=lambda x: (-x[0], -x[1]["stars"]))
        rows = [r for _, r in scored]
        if q and sort == "relevance":
            return rows[: max(1, int(limit or 10))]
    if sort == "updated":
        rows = sorted(rows, key=lambda r: (r["updated"], r["stars"]), reverse=True)
    elif sort == "added":
        rows = sorted(rows, key=lambda r: (r["added"], r["stars"]), reverse=True)
    elif sort == "name":
        rows = sorted(rows, key=lambda r: r["slug"].lower())
    elif sort == "forks":
        rows = sorted(rows, key=lambda r: (r["forks"], r["stars"]), reverse=True)
    else:
        rows = sorted(rows, key=lambda r: (r["stars"], r["forks"]), reverse=True)
    return rows[: max(1, int(limit or 10))]


def search(query: str = "", *, category: Optional[str] = None, limit: int = 10, sort: str = "stars",
           verified_only: bool = False, config: Optional[dict] = None, refresh: bool = False) -> dict:
    """搜索 DSH 插件市场：关键词（空格分词全部命中）+ 分类 + 排序。"""
    items = fetch_catalog(config, refresh=refresh)
    rows = _filter_sort(items, query, category, verified_only, sort, limit)
    return {"query": query, "category": category, "count": len(rows), "total": len(items), "results": rows}


def get(slug: str, *, config: Optional[dict] = None, refresh: bool = False) -> Optional[dict]:
    """按 slug / owner/slug / 仓库名精确或模糊取一条插件。"""
    key = str(slug or "").strip().lower()
    if not key:
        return None
    items = fetch_catalog(config, refresh=refresh)
    for r in items:
        if r["slug"].lower() == key or r["repo"].lower() == key or r["npm"].lower() == key:
            return r
    hits = [r for r in items if key in r["slug"].lower()]
    hits.sort(key=lambda r: -r["stars"])
    return hits[0] if hits else None


def stats(config: Optional[dict] = None, refresh: bool = False) -> dict:
    items = fetch_catalog(config, refresh=refresh)
    by = {k: 0 for k in CATEGORIES}
    ver = npm = 0
    for r in items:
        by[r["category"]] = by.get(r["category"], 0) + 1
        ver += 1 if r["verified"] else 0
        npm += 1 if r["npm"] else 0
    last = {}
    try:
        lp = cache_dir(config) / "last_refresh.json"
        if lp.is_file():
            last = json.loads(lp.read_text(encoding="utf-8"))
    except Exception:
        last = {}
    return {"total": len(items), "verified": ver, "with_npm": npm, "by_category": by,
            "categories": CATEGORIES, "last_refresh": last, "source": str(hub_cfg(config).get("api_base"))}


def native_advice(item_or_category) -> dict:
    """给出某个 DSH 插件/分类在 AmikaNG 中的自研原生对应能力。"""
    cat = item_or_category if isinstance(item_or_category, str) else (item_or_category or {}).get("category", "")
    cat = str(cat or "").strip().lower()
    for c in NATIVE_COVERAGE:
        if c["key"] == cat:
            return dict(c)
    return {"key": cat, "label": CATEGORIES.get(cat, cat or "未知"),
            "modules": [], "native": "未分类插件：请优先按关键词在 AmikaNG 里查找对应原生能力（/技能 <关键词>）", "note": ""}


def cover(config: Optional[dict] = None, refresh: bool = False) -> list[dict]:
    """11 大类能力覆盖表：市场插件数量 + AmikaNG 原生模块与实现。"""
    counts = None
    try:
        counts = stats(config, refresh=refresh)["by_category"]
    except Exception:
        counts = None
    out = []
    for c in NATIVE_COVERAGE:
        row = dict(c)
        row["market_plugins"] = (counts or {}).get(c["key"])
        row["native_status"] = "已内置（自研）"
        out.append(row)
    return out


def format_item(item: dict, *, with_advice: bool = True) -> str:
    lines = [f"{item.get('name')}  {item.get('version') or ''}  [{item.get('category_label')}]  "
             f"★{item.get('stars', 0)}  Fork {item.get('forks', 0)}  {'已验证' if item.get('verified') else '未验证'}",
             f"  仓库：{item.get('repo') or '—'}    npm：{item.get('npm') or '—'}",
             f"  简介：{item.get('description') or '（无）'}"]
    if item.get("features"):
        lines.append("  能力：" + "；".join(item["features"][:6]))
    if item.get("install_cmd"):
        lines.append(f"  DSH 安装命令：{item['install_cmd']}")
    if with_advice:
        adv = native_advice(item)
        lines.append(f"  AmikaNG 原生对应：{adv.get('native')}")
        if adv.get("modules"):
            lines.append("  原生模块：" + "、".join(adv["modules"]))
        lines.append("  提示：技能型插件可运行 `amika-ng hub import-skill " + str(item.get("slug")) + "` 或对我说「/学 "
                     + str(item.get("slug")) + "」直接吸收进自研技能库（无需 Node/DSH）")
    return "\n".join(lines)


def format_results(res: dict) -> str:
    rows = res.get("results") or []
    head = f"DSH 插件市场：命中 {res.get('count', len(rows))} 条（目录共 {res.get('total', 0)} 条）"
    if res.get("category"):
        head += f"  分类：{res['category']}"
    if res.get("query"):
        head += f"  关键词：{res['query']}"
    lines = [head]
    for r in rows:
        lines.append(f"  · {r['name']} [{r['category_label']}] ★{r['stars']} — {r['description'][:70]}")
    return "\n".join(lines)


def format_cover(rows: list[dict]) -> str:
    lines = ["DSH 插件市场 11 大类 → AmikaNG 自研原生能力覆盖："]
    for r in rows:
        cnt = "?" if r.get("market_plugins") is None else str(r["market_plugins"])
        lines.append(f"  · {r['label']}（市场 {cnt} 个）→ {r['native']}")
    lines.append("说明：DSH 插件跑在 Node/Cordis 运行时；AmikaNG 以自研模块提供同类能力，"
                 "技能型插件（含 SKILL.md）可一键吸收进自研技能库，其余插件不执行其 JS 代码。")
    return "\n".join(lines)


def format_stats(st: dict) -> str:
    lines = [f"DSH 插件目录：共 {st['total']} 个，已验证 {st['verified']} 个，带 npm 包 {st['with_npm']} 个（来源 {st['source']}）"]
    for k, label in CATEGORIES.items():
        lines.append(f"  · {label}：{st['by_category'].get(k, 0)}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- 原生吸收：SKILL.md 技能导入
def _github_tree(repo: str, timeout: float = 25.0) -> list[dict]:
    api = f"https://api.github.com/repos/{repo}/git/trees/HEAD?recursive=1"
    data = json.loads(_http_get(api, timeout).decode("utf-8", errors="replace"))
    return [e for e in (data.get("tree") or []) if e.get("type") == "blob"]


def _ensure_frontmatter(text: str, name: str, desc: str) -> str:
    if text.lstrip().startswith("---"):
        return text
    safe_desc = re.sub(r'[\r\n"]+', " ", desc or "").strip()[:300]
    return f"---\nname: {name}\ndescription: \"{safe_desc}\"\n---\n\n{text}"


def import_skill(slug: str, *, config: Optional[dict] = None, refresh: bool = False, force: bool = False,
                 timeout: float = 30.0, log: Optional[Callable[[str], None]] = None) -> dict:
    """把 DSH 市场里的技能型插件（GitHub 仓库含 SKILL.md）吸收进 AmikaNG 自研技能库。

    只下载 SKILL.md（文本技能定义），不下载/执行任何 JS/TS 代码；装好后由 coding_skills 库自动发现，
    对话或 Agent 遇到匹配任务时会自动注入该技能流程。
    """
    item = get(slug, config=config, refresh=refresh)
    if item is None:
        raise PluginHubError(f"DSH 市场里没有找到插件：{slug}")
    repo = item.get("repo") or ""
    if not repo or "/" not in repo:
        raise PluginHubError(f"{slug} 没有公开的 GitHub 仓库，无法吸收技能")
    try:
        entries = _github_tree(repo, timeout=timeout)
    except Exception as exc:
        raise PluginHubError(f"读取仓库 {repo} 目录失败：{type(exc).__name__}: {exc}") from exc
    skill_paths = [e["path"] for e in entries if str(e.get("path") or "").lower().endswith("skill.md")]
    if not skill_paths:
        raise PluginHubError(f"{repo} 里没有 SKILL.md —— 它不是技能型插件，AmikaNG 已用原生模块提供同类能力："
                             f"{native_advice(item).get('native')}")
    skill_paths.sort(key=lambda p: (p.count("/"), len(p)))
    target = skill_paths[0]
    raw_url = f"https://raw.githubusercontent.com/{repo}/HEAD/{urllib.request.quote(target)}"
    try:
        raw = _http_get(raw_url, timeout=timeout).decode("utf-8", errors="replace")
    except Exception as exc:
        raise PluginHubError(f"下载 {raw_url} 失败：{type(exc).__name__}: {exc}") from exc
    if not raw.strip():
        raise PluginHubError(f"{target} 内容为空")
    from . import coding_skills
    dest_root = coding_skills.custom_skills_dir(config)
    sid = re.sub(r"[^A-Za-z0-9_.-]+", "-", item["slug"]).strip("-") or "dsh-skill"
    dest = dest_root / sid / "SKILL.md"
    if dest.exists() and not force:
        return {"ok": True, "already": True, "slug": sid, "path": str(dest), "source": repo, "skill_path": target,
                "note": "该 DSH 技能已吸收过（force=True 可覆盖）"}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(_ensure_frontmatter(raw, sid, item.get("description") or ""), encoding="utf-8")
    if log:
        log(f"[hub] 已吸收 DSH 技能 {sid} → {dest}")
    return {"ok": True, "already": False, "slug": sid, "name": item.get("name"), "path": str(dest),
            "source": repo, "skill_path": target, "bytes": dest.stat().st_size,
            "note": "已装进 AmikaNG 自研技能库：无需 Node/DSH，对话与 Agent 遇到匹配任务会自动注入该技能流程"}


def list_local_skills(config: Optional[dict] = None) -> list[dict]:
    """列出已吸收进自研技能库（自定义目录）的 DSH 技能。"""
    try:
        from . import coding_skills
        root = coding_skills.custom_skills_dir(config)
    except Exception:
        return []
    out = []
    if root.is_dir():
        for p in sorted(root.rglob("SKILL.md")):
            try:
                head = p.read_text(encoding="utf-8", errors="replace")[:400]
            except Exception:
                head = ""
            m = re.search(r"name:\s*([^\n]+)", head)
            out.append({"slug": p.parent.name, "name": (m.group(1).strip() if m else p.parent.name), "path": str(p)})
    return out