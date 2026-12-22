"""设计工作台（Design Studio）模块（0.9.0）：吸收 dsh-design-studio 的 ui-design 技能资产并提供原生脚手架/规范读取/静态检查。

上游参考：https://github.com/OrderG-X/dsh-design-studio （MIT）—— 随技能库收编在
`coding_skills_pack/skills/design/ui-design/`（SKILL.md、references/*.md、tokens.css、tokens-ha.css、diagram.css、frames/dsh/*）。
本模块零第三方依赖：不依赖 DSH 工作台进程，直接在 AmikaNG 内生成可打开的 HTML/CSS 设计工程。
"""
from __future__ import annotations

import html as html_lib
import json
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional

from .config import resolve_config_path

DEFAULT_DESIGN_STUDIO_CONFIG = {
    "enabled": True,
    "output_dir": "data/design_studio",
    "default_kind": "web",
    "default_width": 1440,
    "default_height": 900,
}

KIND_REFERENCES: dict[str, tuple[str, str, int, int]] = {
    # kind: (中文标签, references 文件, 默认宽, 默认高)
    "web": ("Web 页面", "web.md", 1440, 900),
    "app": ("移动 App", "app.md", 390, 844),
    "tablet": ("平板", "app.md", 820, 1180),
    "miniprogram": ("小程序", "miniprogram.md", 390, 844),
    "desktop": ("桌面端", "desktop.md", 1440, 900),
    "embedded": ("嵌入式/设备屏", "embedded.md", 800, 480),
    "poster": ("海报", "poster.md", 1080, 1440),
    "slides": ("幻灯片", "slides.md", 1920, 1080),
    "email": ("邮件", "email.md", 640, 900),
    "resume": ("简历", "resume.md", 794, 1123),
    "document": ("文档", "document.md", 900, 1273),
    "bigscreen": ("数据大屏", "bigscreen.md", 1920, 1080),
    "diagram": ("图表/路线图", "diagram.md", 1200, 800),
    "dshplugin": ("DSH 插件", "dshplugin.md", 960, 720),
    "framed": ("设备框/外壳", "frames.md", 1280, 800),
    "homeassistant": ("Home Assistant", "homeassistant.md", 390, 844),
}

GUIDE_TOPICS = {
    "craft": "craft.md", "techniques": "techniques.md", "components": "components.md",
    "mock": "mock.md", "workflow-extra": "workflow-extra.md", "tweaks": "tweaks.md",
    "annotations": "annotations.md", "diagram-fx": "diagram-fx.md", "frames": "frames.md",
}

VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
             "source", "track", "wbr", "path", "circle", "rect", "line", "polyline", "polygon", "use", "stop"}


class DesignStudioError(Exception):
    pass


def design_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_DESIGN_STUDIO_CONFIG)
    raw = (config or {}).get("design_studio") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def skill_dir() -> Path:
    """随程序分发的 ui-design 技能目录。"""
    return Path(__file__).resolve().parent / "coding_skills_pack" / "skills" / "design" / "ui-design"


def _require_enabled(config: Optional[dict]) -> dict:
    cfg = design_cfg(config)
    if not cfg.get("enabled", True):
        raise DesignStudioError("设计工作台已禁用（design_studio.enabled=false）")
    return cfg


def output_dir(config: Optional[dict] = None, override: Optional[str | Path] = None) -> Path:
    cfg = design_cfg(config)
    raw = override or cfg.get("output_dir") or "data/design_studio"
    if config is not None:
        try:
            p = resolve_config_path(config, raw)
        except Exception:
            p = Path(str(raw)).expanduser().resolve()
    else:
        p = Path(str(raw)).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def list_kinds() -> list[dict]:
    base = skill_dir() / "references"
    out = []
    for kind, (label, ref, w, h) in KIND_REFERENCES.items():
        out.append({"kind": kind, "label": label, "reference": ref, "exists": (base / ref).is_file(),
                    "width": w, "height": h})
    return out


def _safe_ref(name: str) -> str:
    n = str(name or "").strip().lower()
    n = n[:-3] if n.endswith(".md") else n
    if n in GUIDE_TOPICS:
        n = GUIDE_TOPICS[n]
    else:
        n = n + ".md"
    if not re.match(r"^[a-z0-9][a-z0-9\-]*\.md$", n):
        raise DesignStudioError(f"无效的规范名：{name}")
    return n


def read_reference(name: str, max_chars: int = 12000) -> dict:
    """读取 references/<name>.md；name 可为 craft / web / components / workflow-extra 等。"""
    n = _safe_ref(name)
    p = skill_dir() / "references" / n
    if not p.is_file():
        avail = sorted(x.name[:-3] for x in (skill_dir() / "references").glob("*.md"))
        raise DesignStudioError(f"未找到设计规范 {n}；可用：{', '.join(avail)}")
    text = p.read_text(encoding="utf-8", errors="replace")
    truncated = len(text) > max_chars
    return {"name": n[:-3], "path": str(p), "text": text[:max_chars], "length": len(text), "truncated": truncated}


def design_guide(kind: str = "web", *, include_skill: bool = True, max_chars: int = 14000) -> dict:
    """返回某类界面动工前必读的规范（SKILL.md + references/<kind>.md）。"""
    k = str(kind or "web").strip().lower()
    if k not in KIND_REFERENCES:
        raise DesignStudioError(f"不支持的界面类型 {kind}；可用：{', '.join(KIND_REFERENCES)}")
    label, ref, w, h = KIND_REFERENCES[k]
    parts: list[str] = []
    if include_skill:
        sp = skill_dir() / "SKILL.md"
        if sp.is_file():
            parts.append("# ui-design/SKILL.md\n" + sp.read_text(encoding="utf-8", errors="replace"))
    rp = skill_dir() / "references" / ref
    if rp.is_file():
        parts.append(f"# references/{ref}\n" + rp.read_text(encoding="utf-8", errors="replace"))
    text = "\n\n".join(parts)
    return {"kind": k, "label": label, "reference": ref, "width": w, "height": h,
            "text": text[:max_chars], "length": len(text), "truncated": len(text) > max_chars}


def tokens_css(variant: str = "default") -> str:
    v = str(variant or "default").lower()
    fn = "tokens-ha.css" if v in ("ha", "homeassistant") else "tokens.css"
    p = skill_dir() / fn
    if not p.is_file():
        raise DesignStudioError(f"未找到设计变量文件：{fn}")
    return p.read_text(encoding="utf-8", errors="replace")


def list_frames() -> list[str]:
    frames = skill_dir() / "frames" / "dsh"
    return sorted(x.name for x in frames.iterdir() if x.is_file()) if frames.is_dir() else []


def _slug(name: str) -> str:
    s = re.sub(r"\s+", "-", str(name or "").strip())
    s = re.sub(r"[^\w\u4e00-\u9fff\-.]+", "-", s).strip(".-")
    if not s or s in (".", ".."):
        raise DesignStudioError("项目名不能为空")
    return s[:60]


def _kind_size(kind: str, cfg: dict, width: Optional[int], height: Optional[int]) -> tuple[int, int]:
    if kind not in KIND_REFERENCES:
        raise DesignStudioError(f"不支持的界面类型 {kind}；可用：{', '.join(KIND_REFERENCES)}")
    _, _, dw, dh = KIND_REFERENCES[kind]
    if kind == "web":
        dw = int(cfg.get("default_width") or dw)
        dh = int(cfg.get("default_height") or dh)
    w = int(width or dw)
    h = int(height or dh)
    if not (120 <= w <= 8192 and 120 <= h <= 8192):
        raise DesignStudioError("尺寸超出范围（120~8192）")
    return w, h


BASE_APP_CSS = """/* 设计工程公共样式：变量来自 tokens.css；每屏独立 HTML 只写该屏特有布局。 */
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  font-family: var(--font-sans, system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif);
  color: var(--text-primary, #17181c);
  background: var(--bg-page, #f5f6f8);
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}
.screen {
  width: 100%;
  max-width: var(--screen-max-width, 1440px);
  min-height: 100vh;
  margin: 0 auto;
  padding: var(--space-6, 24px);
}
.stack { display: flex; flex-direction: column; gap: var(--space-4, 16px); }
.row { display: flex; align-items: center; gap: var(--space-3, 12px); }
.card {
  background: var(--bg-surface, #ffffff);
  border: 1px solid var(--border-subtle, #e4e6eb);
  border-radius: var(--radius-lg, 16px);
  padding: var(--space-5, 20px);
  box-shadow: var(--shadow-sm, 0 1px 2px rgba(16, 24, 40, .06));
}
.btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 8px;
  min-height: 40px; padding: 0 16px; border-radius: var(--radius-md, 10px);
  border: 1px solid var(--border-subtle, #e4e6eb); background: var(--bg-surface, #fff);
  color: var(--text-primary, #17181c); font: inherit; cursor: pointer;
}
.btn-primary { background: var(--accent, #2f6bff); border-color: var(--accent, #2f6bff); color: var(--text-on-accent, #fff); }
.h1 { font-size: var(--font-size-2xl, 30px); line-height: 1.2; margin: 0; font-weight: 700; }
.muted { color: var(--text-secondary, #667085); }
"""


INDEX_HTML_TEMPLATE = """<!doctype html>
<html lang="{lang}" data-state="default">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="dsh-design" content="{kind} {width}x{height}">
  <title>{title} · {name}</title>
  <link rel="stylesheet" href="tokens.css">
  <link rel="stylesheet" href="app.css">
  {extra_css}  <!-- 在此追加本屏特有样式；公共组件样式放 app.css -->
</head>
<body>
  <main class="screen" data-screen="{kind}">
    <header class="row" style="justify-content: space-between; margin-bottom: 24px;">
      <div class="stack" style="gap: 6px;">
        <p class="muted" style="margin: 0; font-size: 13px; letter-spacing: .04em;">{kind_label}</p>
        <h1 class="h1">{title}</h1>
      </div>
      <button class="btn btn-primary" type="button" data-action="primary">开始</button>
    </header>

    <section class="card stack" aria-label="内容区">
      <p class="muted" style="margin: 0;">这里是「{name}」的首屏内容区，按 references/{reference} 的规范替换为真实产品内容。</p>
      <div class="row">
        <button class="btn" type="button" data-back>返回</button>
        <button class="btn" type="button" data-action="secondary">次要操作</button>
      </div>
    </section>
  </main>
  <script>
    // 最小交互骨架：点击 [data-action] 记录状态，真交互按设计稿补充。
    document.addEventListener("click", function (event) {{
      var btn = event.target.closest("[data-action]");
      if (!btn) return;
      btn.dataset.pressed = "1";
    }});
  </script>
</body>
</html>
"""

PROJECT_MANIFEST = "project.json"


def scaffold_project(name: str, *, kind: Optional[str] = None, width: Optional[int] = None,
                     height: Optional[int] = None, title: Optional[str] = None,
                     config: Optional[dict] = None, output_dir: Optional[str | Path] = None,
                     force: bool = False) -> dict:
    """创建一个设计工程目录：tokens.css + app.css + index.html + project.json。"""
    cfg = _require_enabled(config)
    k = str(kind or cfg.get("default_kind") or "web").strip().lower()
    w, h = _kind_size(k, cfg, width, height)
    slug = _slug(name)
    base = Path(output_dir).expanduser().resolve() if output_dir else globals()["output_dir"](config)
    proj = base / slug
    if proj.exists() and any(proj.iterdir()) and not force:
        raise DesignStudioError(f"设计工程已存在：{proj}（使用 force=True / --force 覆盖）")
    proj.mkdir(parents=True, exist_ok=True)
    label, ref, _, _ = KIND_REFERENCES[k]
    clean_title = str(title or name).strip() or slug
    (proj / "tokens.css").write_text(tokens_css("default"), encoding="utf-8")
    (proj / "app.css").write_text(BASE_APP_CSS, encoding="utf-8")
    extra_css = ""
    if k == "diagram":
        dp = skill_dir() / "diagram.css"
        if dp.is_file():
            (proj / "diagram.css").write_text(dp.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            extra_css = '<link rel="stylesheet" href="diagram.css">\n  '
    index = INDEX_HTML_TEMPLATE.format(
        lang="zh-CN", kind=k, width=w, height=h, title=html_lib.escape(clean_title), name=html_lib.escape(slug),
        kind_label=html_lib.escape(label), reference=ref, extra_css=extra_css)
    (proj / "index.html").write_text(index, encoding="utf-8")
    manifest = {"name": slug, "title": clean_title, "kind": k, "kind_label": label, "reference": f"references/{ref}",
                "width": w, "height": h, "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "source": "dsh-design-studio/ui-design", "files": ["index.html", "tokens.css", "app.css"] +
                (["diagram.css"] if extra_css else [])}
    (proj / PROJECT_MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "project_dir": str(proj), "name": slug, "title": clean_title, "kind": k, "kind_label": label,
            "width": w, "height": h, "files": manifest["files"], "index": str(proj / "index.html"),
            "guide": f"amika-ng design-studio guide {k}", "manifest": manifest}


def list_projects(config: Optional[dict] = None, output_dir: Optional[str | Path] = None) -> list[dict]:
    base = Path(output_dir).expanduser().resolve() if output_dir else output_dir(cfg=None, override=None) if config is None else globals()["output_dir"](config)
    if not base.is_dir():
        return []
    rows: list[dict] = []
    for d in sorted(base.iterdir()):
        mf = d / PROJECT_MANIFEST if d.is_dir() else None
        if not mf or not mf.is_file():
            continue
        try:
            meta = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
        htmls = sorted(x.name for x in d.glob("*.html"))
        rows.append({**meta, "project_dir": str(d), "html_files": htmls})
    return rows


def get_project(name: str, config: Optional[dict] = None, output_dir: Optional[str | Path] = None) -> dict:
    slug = _slug(name)
    base = Path(output_dir).expanduser().resolve() if output_dir else (globals()["output_dir"](config) if config else globals()["output_dir"]())
    proj = base / slug
    if not proj.is_dir():
        raise DesignStudioError(f"设计工程不存在：{proj}")
    mf = proj / PROJECT_MANIFEST
    meta: dict[str, Any] = {}
    if mf.is_file():
        try:
            meta = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            meta = {}
    htmls = sorted(x.name for x in proj.glob("*.html"))
    return {**meta, "project_dir": str(proj), "html_files": htmls}


# --------------------------------------------------------------------------- HTML 静态检查
class _HTMLAudit(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.tags: dict[str, int] = {}
        self.imgs: list[dict] = []
        self.scripts_inline: list[dict] = []
        self.links: list[dict] = []
        self.buttons = 0
        self.inline_styles = 0
        self.lang = ""
        self.meta_viewport = False
        self.meta_dsh = ""
        self.title = ""
        self._in_title = False
        self._in_script = False
        self._script_attrs: dict = {}
        self._script_buf: list[str] = []
        self._script_line = 0
        self._has_doctype = False

    def handle_decl(self, decl):
        if decl.strip().lower().startswith("doctype html"):
            self._has_doctype = True

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        line = self.getpos()[0]
        self.tags[t] = self.tags.get(t, 0) + 1
        if t == "html":
            self.lang = a.get("lang", "")
        if t == "meta":
            if a.get("name", "").lower() == "viewport":
                self.meta_viewport = True
            if a.get("name", "").lower() == "dsh-design":
                self.meta_dsh = a.get("content", "")
        if t == "title":
            self._in_title = True
        if t == "img":
            self.imgs.append({"src": a.get("src", ""), "alt": a.get("alt", None), "line": line})
        if t == "a":
            self.links.append({"href": a.get("href", ""), "line": line})
        if t in ("button",):
            self.buttons += 1
        if "style" in a and a["style"].strip():
            self.inline_styles += 1
        if a.get("onclick") or any(k.startswith("on") and k in ("onchange", "oninput", "onsubmit", "onload") for k in a):
            self.warnings.append(f"第 {line} 行 <{t}> 使用内联事件属性，建议改为 addEventListener")
        if t == "script" and "src" not in a:
            self._in_script = True
            self._script_buf = []
            self._script_line = line
        if t not in VOID_TAGS:
            self.stack.append((t, line))

    def handle_startendtag(self, tag, attrs):
        # 自闭合写法（如 <img />）：按开始标签统计，但不入栈
        t = tag.lower()
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        line = self.getpos()[0]
        self.tags[t] = self.tags.get(t, 0) + 1
        if t == "img":
            self.imgs.append({"src": a.get("src", ""), "alt": a.get("alt", None), "line": line})
        if t == "meta" and a.get("name", "").lower() == "viewport":
            self.meta_viewport = True
        if t == "meta" and a.get("name", "").lower() == "dsh-design":
            self.meta_dsh = a.get("content", "")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "title":
            self._in_title = False
        if t == "script" and self._in_script:
            self._in_script = False
            self.scripts_inline.append({"line": self._script_line, "text": "".join(self._script_buf)})
            self._script_buf = []
        if t in VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f"第 {self.getpos()[0]} 行出现多余的闭合标签 </{t}>")
            return
        if self.stack[-1][0] == t:
            self.stack.pop()
            return
        # 找栈内最近的同名标签，中间未闭合的标签全部报错
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == t:
                for open_tag, open_line in self.stack[idx + 1:]:
                    self.errors.append(f"第 {open_line} 行 <{open_tag}> 未闭合（遇到 </{t}>）")
                del self.stack[idx:]
                return
        self.errors.append(f"第 {self.getpos()[0]} 行闭合标签 </{t}> 没有对应的开始标签")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._in_script:
            self._script_buf.append(data)

    def finish(self) -> None:
        for open_tag, open_line in self.stack:
            self.errors.append(f"第 {open_line} 行 <{open_tag}> 未闭合")


_EXT_URL_RE = re.compile(r"https?://|//[a-z0-9.-]+\.[a-z]{2,}/", re.I)
_PLACEHOLDER_RE = re.compile(r"placehold\.co|via\.placeholder|picsum\.photos|example\.com|todo", re.I)


def lint_html(source: str | Path, *, name: str = "", kind: Optional[str] = None) -> dict:
    """对单个 HTML 做静态检查：结构/可访问性/外链/隐私风险，返回 errors/warnings/info。"""
    file_path: Optional[Path] = None
    if isinstance(source, Path) or (isinstance(source, str) and "\n" not in source and len(source) < 400
                                    and Path(source).is_file()):
        file_path = Path(source)
        if not file_path.is_file():
            raise DesignStudioError(f"HTML 文件不存在：{source}")
        text = file_path.read_text(encoding="utf-8", errors="replace")
    else:
        text = str(source)
    audit = _HTMLAudit()
    try:
        audit.feed(text)
        audit.close()
        audit.finish()
    except Exception as exc:
        audit.errors.append(f"HTML 解析失败：{exc}")
    errors = list(audit.errors)
    warnings = list(audit.warnings)
    if not audit._has_doctype:
        warnings.append("缺少 <!doctype html> 声明")
    if audit.tags.get("html", 0) == 0:
        errors.append("缺少 <html> 根元素")
    if audit.tags.get("body", 0) == 0:
        errors.append("缺少 <body> 内容区")
    if audit.tags.get("head", 0) == 0:
        warnings.append("缺少 <head>（样式与 meta 应放在 head 中）")
    if not audit.title.strip():
        warnings.append("缺少非空 <title>")
    if not audit.lang:
        warnings.append("<html> 缺少 lang 属性")
    if not audit.meta_viewport:
        warnings.append("缺少 viewport meta，移动端不会按设备宽度渲染")
    for im in audit.imgs:
        if im["alt"] is None:
            warnings.append(f"第 {im['line']} 行 <img src=\"{im['src'][:60]}\"> 缺少 alt 属性")
    style_blocks = re.findall(r"<style[^>]*>(.*?)</style>", text, re.I | re.S)
    for block in style_blocks:
        if _EXT_URL_RE.search(block):
            warnings.append("内联 <style> 引用了外部 URL，离线交付时可能加载失败或泄露访问")
    for sc in audit.scripts_inline:
        if _EXT_URL_RE.search(sc["text"]):
            warnings.append(f"第 {sc['line']} 行内联脚本包含外部 URL，请确认不是追踪/外链依赖")
    for ln in audit.links:
        href = str(ln.get("href") or "")
        if _EXT_URL_RE.search(href):
            warnings.append(f"第 {ln['line']} 行链接指向外站：{href[:80]}")
        elif href.startswith("javascript:"):
            warnings.append(f"第 {ln['line']} 行使用了 javascript: 链接")
    if _PLACEHOLDER_RE.search(text):
        warnings.append("包含占位图/示例域名（placeholder/example），交付前请替换为真实素材")
    if re.search(r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][A-Za-z0-9_\-]{16,}", text, re.I):
        warnings.append("页面源码疑似包含硬编码密钥/令牌，请移除")
    if re.search(r"sk-[A-Za-z0-9]{20,}", text):
        warnings.append("页面源码疑似包含 API Key（sk-...），请移除")
    if not audit.meta_dsh:
        warnings.append("缺少 <meta name=\"dsh-design\" content=\"类型 宽x高\"> 声明")
    elif kind:
        parts = audit.meta_dsh.split()
        if parts and parts[0].lower() != kind.lower():
            warnings.append(f"meta dsh-design 类型为 {parts[0]}，与期望的 {kind} 不一致")
    info = {"title": audit.title.strip(), "lang": audit.lang, "viewport": audit.meta_viewport,
            "dsh_design": audit.meta_dsh, "screens": audit.tags.get("main", 0) + audit.tags.get("section", 0),
            "buttons": audit.buttons, "images": len(audit.imgs), "links": len(audit.links),
            "inline_styles": audit.inline_styles, "inline_scripts": len(audit.scripts_inline),
            "stylesheets": audit.tags.get("link", 0), "chars": len(text)}
    return {"ok": not errors, "errors": errors, "warnings": warnings, "info": info,
            "stats": {"tags": audit.tags, "bytes": len(text.encode("utf-8", errors="replace"))},
            "file": str(file_path) if file_path else None}


def lint_project(name: str, config: Optional[dict] = None, output_dir: Optional[str | Path] = None) -> dict:
    proj = get_project(name, config=config, output_dir=output_dir)
    pdir = Path(proj["project_dir"])
    files = sorted(pdir.glob("*.html"))
    results = [lint_html(f, kind=proj.get("kind")) for f in files]
    errors = sum(len(r["errors"]) for r in results)
    warnings = sum(len(r["warnings"]) for r in results)
    return {"ok": bool(results) and errors == 0, "project_dir": str(pdir), "kind": proj.get("kind"),
            "files": results, "html_count": len(results), "errors": errors, "warnings": warnings}


def status(config: Optional[dict] = None) -> dict:
    cfg = design_cfg(config)
    sd = skill_dir()
    tokens = sd / "tokens.css"
    refs = sorted(x.name for x in (sd / "references").glob("*.md")) if (sd / "references").is_dir() else []
    proj_count = 0
    try:
        proj_count = len(globals()["list_projects"](config))
    except Exception:
        pass
    return {"enabled": bool(cfg.get("enabled", True)), "skill_dir": str(sd), "skill_exists": (sd / "SKILL.md").is_file(),
            "references": refs, "kinds": list_kinds(), "tokens_css": str(tokens),
            "tokens_variants": [n for n in ("tokens.css", "tokens-ha.css", "diagram.css") if (sd / n).is_file()],
            "frames": list_frames(), "output_dir": str(globals()["output_dir"](config)), "projects": proj_count,
            "upstream": "OrderG-X/dsh-design-studio (MIT)"}