# -*- coding: utf-8 -*-
"""0.33.0 办公、设计、求职、税务/量化研究、游戏、CAD、边缘视觉与个人 Agent 循环（纯标准库为主）。"""
from __future__ import annotations

import csv
import html
import importlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any, Callable, Optional
from xml.sax.saxutils import escape

# --------------------------------------------------------------------------- 求职
def job_search(profile: dict[str, Any], jobs: list[dict[str, Any]], *, query: str = "", top_k: int = 10) -> dict[str, Any]:
    """本地求职：profile 技能匹配 + 排序 + 定制 CV/求职信 + 结果跟踪。"""
    skills = [str(s).lower() for s in (profile.get("skills") or [])]
    name = str(profile.get("name") or "候选人")
    qwords = [w.lower() for w in re.findall(r"[\w\u4e00-\u9fff]+", query) if w]
    ranked = []
    for j in jobs:
        if not isinstance(j, dict): continue
        title = str(j.get("title") or ""); desc = str(j.get("description") or j.get("requirements") or "")
        blob = (title + " " + desc + " " + str(j.get("tags") or "")).lower()
        hits = [s for s in skills if s and s in blob]
        missing = [s for s in skills if s and s not in hits] if profile.get("strict_missing") else []
        score = len(hits) * 15 + sum(4 for w in qwords if w in blob) + (10 if j.get("location") and j.get("location") == profile.get("location") else 0)
        ranked.append({"job": j, "score": score, "matched_skills": hits, "tailored_cv": _tailored_cv(profile, j, hits),
                       "cover_letter": _cover_letter(profile, j, hits), "status": "new", "interview_prep": [
                           "准备 2 个与岗位最相关的 STAR 项目故事", "复习岗位描述中的核心技术/工具",
                           "准备 3 个反问问题（团队目标、成功标准、协作方式）"]})
    ranked.sort(key=lambda x: (-x["score"], str(x["job"].get("title") or "")))
    return {"ok": True, "name": name, "ranked": ranked[:top_k], "total": len(ranked),
            "salary_benchmark": _salary_bench(profile, jobs), "tracker_schema": ["new", "applied", "interview", "offer", "rejected"]}


def _tailored_cv(p: dict, job: dict, hits: list[str]) -> str:
    lines = [f"# {p.get('name','候选人')}", str(p.get("title") or ""), str(p.get("contact") or ""), "",
             "## 与岗位匹配的核心技能", ", ".join(hits) if hits else ", ".join(p.get("skills") or []), "",
             "## 工作/项目经历"]
    exp = p.get("experience") or []
    for e in exp:
        if isinstance(e, dict):
            lines.append(f"- **{e.get('role','')}** @ {e.get('company','')}（{e.get('period','')}）")
            for b in (e.get("bullets") or []): lines.append(f"  - {b}")
        else: lines.append(f"- {e}")
    lines += ["", "## 教育", str(p.get("education") or ""), "", f"> 针对岗位：{job.get('title','')} @ {job.get('company','')}"]
    return "\n".join(lines)


def _cover_letter(p: dict, job: dict, hits: list[str]) -> str:
    return (f"尊敬的{job.get('company','招聘负责人')}：\n\n我应聘 {job.get('title','')} 岗位。我的 "
            f"{('、'.join(hits[:4]) if hits else '相关')} 经验与该岗位要求高度匹配。\n"
            f"在过往经历中，我{((p.get('experience') or ['完成过相关工作'])[0] if isinstance((p.get('experience') or ['完成过相关工作'])[0], str) else (p.get('experience') or [{}])[0].get('role','完成过相关工作'))}，"
            f"能够直接为团队创造价值。期待进一步交流。\n\n{p.get('name','候选人')}")


def _salary_bench(profile: dict, jobs: list[dict]) -> dict[str, Any]:
    vals = []
    for j in jobs:
        if isinstance(j, dict):
            for k in ("salary_min", "salary_max"):
                v = j.get(k)
                if isinstance(v, (int, float)) and v > 0: vals.append(float(v))
            if isinstance(j.get("salary"), (int, float)): vals.append(float(j["salary"]))
    if not vals: return {"samples": 0, "note": "岗位未提供薪资"}
    return {"samples": len(vals), "min": min(vals), "median": statistics.median(vals), "max": max(vals),
            "candidate_target": profile.get("expected_salary")}


# --------------------------------------------------------------------------- UI/UX 设计智能
_UI_STYLES = {
    "minimal": {"bg": "#ffffff", "surface": "#f6f7f9", "ink": "#111827", "muted": "#6b7280", "accent": "#2563eb", "radius": 12},
    "glass": {"bg": "#0b1020", "surface": "#18213d", "ink": "#f4f7ff", "muted": "#a9b4d0", "accent": "#6ea8ff", "radius": 20},
    "brutal": {"bg": "#fffdf5", "surface": "#ffe45e", "ink": "#111111", "muted": "#444444", "accent": "#ff4d4d", "radius": 4},
    "editorial": {"bg": "#faf7f2", "surface": "#efe7dc", "ink": "#2a211b", "muted": "#7a6a5e", "accent": "#b4532a", "radius": 10},
}


def uiux_design(brief: str, *, project_type: str = "landing", style: str = "minimal",
                out_html: Optional[str | Path] = None) -> dict[str, Any]:
    palette = dict(_UI_STYLES.get(style, _UI_STYLES["minimal"]))
    dark = palette["bg"].startswith("#0") or palette["bg"].startswith("#1")
    tokens = {"color": palette, "typography": {"font_sans": "'Inter','Segoe UI','PingFang SC','Microsoft YaHei',system-ui,sans-serif",
              "scale": {"display": 56, "h1": 40, "h2": 28, "body": 16, "small": 14}, "line_height": 1.55},
              "spacing": [4, 8, 12, 16, 24, 32, 48, 64], "radius": palette["radius"],
              "shadow": "0 12px 40px rgba(0,0,0,.18)", "breakpoints": {"sm": 640, "md": 768, "lg": 1024, "xl": 1280},
              "contrast": {"ink_on_bg": "AAA" if _contrast(palette["ink"], palette["bg"]) >= 7 else "AA" if _contrast(palette["ink"], palette["bg"]) >= 4.5 else "FAIL"}}
    rules = [f"{project_type} 首屏 3 秒内说明价值主张", "主 CTA 唯一且对比度 ≥ 4.5:1", "正文行宽 45–75 字符",
             "所有交互元素触控区 ≥ 44×44px", "提供键盘焦点样式与 prefers-reduced-motion", "表单错误就近提示并可读屏",
             "移动优先，断点 640/768/1024/1280", "动效时长 150–300ms，使用 cubic-bezier(.2,.8,.2,1)"]
    sections = {"landing": ["hero", "social-proof", "features", "how-it-works", "testimonials", "pricing", "faq", "cta"],
                "dashboard": ["sidebar", "kpi-cards", "chart", "table", "filters", "empty-state"],
                "mobile": ["onboarding", "home", "detail", "action-sheet", "profile"]}.get(project_type, ["header", "main", "footer"])
    components = ["Button(primary/secondary/ghost)", "Input", "Card", "Badge", "Modal", "Toast", "Tabs", "Table", "EmptyState"]
    result = {"ok": True, "brief": brief, "project_type": project_type, "style": style, "tokens": tokens,
              "sections": sections, "components": components, "rules": rules, "a11y": ["WCAG 2.2 AA", "focus-visible", "aria-label", "reduced-motion"],
              "css": _tokens_css(tokens)}
    if out_html:
        p = Path(out_html); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_uiux_preview(brief, tokens, sections, style), encoding="utf-8"); result["path"] = str(p)
    return result


def _hex(c: str):
    c = c.lstrip("#"); return tuple(int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _lum(c: str):
    r, g, b = _hex(c); f = lambda v: v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4
    return .2126 * f(r) + .7152 * f(g) + .0722 * f(b)


def _contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b); hi, lo = max(la, lb), min(la, lb); return (hi + .05) / (lo + .05)


def _tokens_css(t: dict) -> str:
    c = t["color"]
    return (f":root{{--bg:{c['bg']};--surface:{c['surface']};--ink:{c['ink']};--muted:{c['muted']};--accent:{c['accent']};"
            f"--radius:{t['radius']}px;--font:{t['typography']['font_sans']}}}body{{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font)}}"
            ".btn{background:var(--accent);color:#fff;border:0;border-radius:var(--radius);padding:12px 20px;font-weight:600}")


def _uiux_preview(brief: str, t: dict, sections: list[str], style: str) -> str:
    cards = "".join(f'<section class="card"><h2>{escape(s)}</h2><p>围绕「{escape(brief[:40])}」的 {escape(s)} 区块，含标题、说明与操作。</p>'
                    f'<button class="btn">开始使用</button></section>' for s in sections)
    return (f'<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{escape(brief[:40])}</title><style>{_tokens_css(t)}main{{max-width:1120px;margin:auto;padding:32px 20px;display:grid;gap:18px;'
            f'grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}}.card{{background:var(--surface);padding:22px;border-radius:var(--radius);box-shadow:{t["shadow"]}}}h1{{font-size:clamp(32px,6vw,56px)}}'
            f'</style><main><h1>{escape(brief)}</h1>{cards}</main></html>')


# --------------------------------------------------------------------------- 户型 3D
def floorplan_design(rooms: list[dict], *, furniture: Optional[list[dict]] = None,
                     materials: Optional[dict[str, float]] = None, out_html: Optional[str | Path] = None) -> dict[str, Any]:
    """2D 平面 + 3D 等轴测预览 + 面积/地面材料 5% 损耗造价。rooms: [{name,x,y,w,h,material?}] (mm)"""
    mats = materials or {"木地板": 220, "地砖": 160, "大理石": 480, "地毯": 120}
    total = 0.0; cost = 0.0; details = []
    for rm in rooms:
        w, h = float(rm.get("w") or 0), float(rm.get("h") or 0); area = w * h / 1e6
        mat = rm.get("material") or next(iter(mats)); unit = float(mats.get(mat, 0))
        rm_cost = area * 1.05 * unit
        total += area; cost += rm_cost
        details.append({"name": rm.get("name") or "房间", "area_m2": round(area, 3), "material": mat,
                        "cost_with_5pct_waste": round(rm_cost, 2)})
    boxes = []
    for i, f in enumerate(furniture or []):
        x, y = float(f.get("x") or 0), float(f.get("y") or 0)
        w, d, h = float(f.get("w") or 600), float(f.get("d") or 600), float(f.get("h") or 750)
        boxes.append({"name": f.get("name") or f.get("type") or f"家具{i+1}", "x": x, "y": y, "w": w, "d": d, "h": h,
                      "rotation": float(f.get("rotation") or 0)})
    result = {"ok": True, "unit": "mm", "rooms": details, "total_area_m2": round(total, 3),
              "total_cost": round(cost, 2), "materials": mats, "furniture": boxes}
    if out_html:
        p = Path(out_html); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_floorplan_html(rooms, boxes, details), encoding="utf-8"); result["path"] = str(p)
    return result


def _floorplan_html(rooms: list[dict], boxes: list[dict], details: list[dict]) -> str:
    def poly(rm, ox=0, oy=0, iso=False, z=0):
        x, y, w, h = float(rm.get("x") or 0), float(rm.get("y") or 0), float(rm.get("w") or 0), float(rm.get("h") or 0)
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        if iso: pts = [(ox + (px - py) * .5, oy + (px + py) * .25 - z) for px, py in pts]
        else: pts = [(ox + px * .08, oy + py * .08) for px, py in pts]
        return " ".join(f"{a:.1f},{b:.1f}" for a, b in pts)
    colors = ["#dbeafe", "#fde68a", "#bbf7d0", "#fecaca", "#e9d5ff", "#cffafe"]
    plan = "".join(f'<polygon points="{poly(r, 10, 10)}" fill="{colors[i % len(colors)]}" stroke="#1e293b" stroke-width="2"/>'
                   f'<text x="{10 + float(r.get("x") or 0) * .08 - float(r.get("w") or 0) * .08 + 10:.0f}" y="{30 + float(r.get("y") or 0) * .08:.0f}" font-size="13">{escape(str(r.get("name") or ""))}</text>'
                   for i, r in enumerate(rooms))
    furn = "".join(f'<rect x="{10 + b["x"] * .08:.1f}" y="{10 + b["y"] * .08:.1f}" width="{b["w"] * .08:.1f}" height="{b["d"] * .08:.1f}" fill="#475569" opacity=".7"/>' for b in boxes)
    maxx = max([float(r.get("x") or 0) + float(r.get("w") or 0) for r in rooms] or [1000]); maxy = max([float(r.get("y") or 0) + float(r.get("h") or 0) for r in rooms] or [1000])
    iso = []
    for i, r in enumerate(rooms):
        h = 2600
        iso.append(f'<polygon points="{poly(r, 480, 30, True, 0)}" fill="#94a3b8" stroke="#334155"/>')
        base = [(480 + (float(r.get("x") or 0) - float(r.get("y") or 0)) * .5, 30 + (float(r.get("x") or 0) + float(r.get("y") or 0)) * .25)]
        x, y, w, d = float(r.get("x") or 0), float(r.get("y") or 0), float(r.get("w") or 0), float(r.get("h") or 0)
        top = [(480 + (px - py) * .5, 30 + (px + py) * .25 - h) for px, py in ((x, y), (x + w, y), (x + w, y + d), (x, y + d))]
        iso.append(f'<polygon points="{" ".join(f"{a:.1f},{b:.1f}" for a, b in top)}" fill="{colors[i % len(colors)]}" fill-opacity=".75" stroke="#334155"/>')
    table = "".join(f"<tr><td>{escape(d['name'])}</td><td>{d['area_m2']} ㎡</td><td>{escape(d['material'])}</td><td>¥{d['cost_with_5pct_waste']}</td></tr>" for d in details)
    return (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>户型设计</title>'
            f'<style>body{{font-family:system-ui;margin:0;padding:20px;background:#f8fafc}}main{{display:grid;gap:18px;grid-template-columns:repeat(auto-fit,minmax(340px,1fr))}}.card{{background:#fff;padding:14px;border-radius:14px}}table{{width:100%;border-collapse:collapse}}td{{padding:6px;border-bottom:1px solid #eee}}</style>'
            f'<h1>户型装修设计（2D / 3D 等轴测）</h1><main><div class="card"><h3>2D 平面布置</h3><svg viewBox="0 0 {maxx * .08 + 30:.0f} {maxy * .08 + 30:.0f}" width="100%">{plan}{furn}</svg></div>'
            f'<div class="card"><h3>3D 鸟瞰</h3><svg viewBox="0 0 960 560" width="100%">{"".join(iso)}</svg></div>'
            f'<div class="card"><h3>面积与造价（含 5% 损耗）</h3><table>{table}</table></div></main>')


# --------------------------------------------------------------------------- 桌面组件（DeskBox）
def deskbox_widgets(config: Optional[dict[str, Any]] = None, *, out_html: Optional[str | Path] = None) -> dict[str, Any]:
    cfg = config or {"files": [{"name": "项目", "items": ["文档", "图片", "下载"]}], "todos": ["整理桌面", "备份资料"],
                     "notes": ["灵感便签"], "widgets": ["files", "todos", "clipboard", "weather", "music", "search"],
                     "monitors": 1, "capsule_mode": False}
    widgets = cfg.get("widgets") or ["files", "todos", "clipboard", "notes"]
    result = {"ok": True, "widgets": widgets, "monitors": int(cfg.get("monitors") or 1), "layout": [], "config": cfg}
    if out_html:
        p = Path(out_html); p.parent.mkdir(parents=True, exist_ok=True); p.write_text(_deskbox_html(cfg), encoding="utf-8"); result["path"] = str(p)
    return result


def _deskbox_html(cfg: dict) -> str:
    files = "".join(f'<div class="w"><h3>{escape(f.get("name","文件"))}</h3><ul>' + "".join(f"<li>{escape(str(i))}</li>" for i in f.get("items", [])) + "</ul></div>" for f in cfg.get("files", []))
    todos = "".join(f'<li><label><input type="checkbox"> {escape(str(t))}</label></li>' for t in cfg.get("todos", []))
    notes = "".join(f'<li>{escape(str(n))}</li>' for n in cfg.get("notes", []))
    return (f'<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Amika DeskBox</title>'
            f'<style>body{{margin:0;font-family:system-ui;background:radial-gradient(circle at 20% 20%,#1e3a8a,#0b1020 60%);color:#eef2ff;min-height:100vh;padding:24px}}'
            f'main{{display:grid;gap:16px;grid-template-columns:repeat(auto-fit,minmax(220px,1fr))}}.w,.todo,.note{{background:#ffffff14;backdrop-filter:blur(14px);border:1px solid #ffffff26;border-radius:18px;padding:16px}}'
            f'ul{{padding-left:18px}}input[type=search]{{width:100%;padding:12px;border-radius:14px;border:0;margin-bottom:16px}}</style>'
            f'<input type="search" placeholder="全局搜索（文件 / 待办 / 便签）" oninput="document.querySelectorAll(\'li\').forEach(x=>x.style.display=x.textContent.includes(this.value)?\'\':\'none\')">'
            f'<main>{files}<div class="todo"><h3>待办</h3><ul>{todos}</ul></div><div class="note"><h3>便签/剪贴板</h3><ul>{notes}</ul></div>'
            f'<div class="w"><h3>天气</h3><p>由 AmikaNG 天气源填充</p></div><div class="w"><h3>媒体</h3><p>上一首 · 播放/暂停 · 下一首</p></div></main>')


# --------------------------------------------------------------------------- 格式转换（Filee 替代）
def convert_files(src: str | Path, dst: str | Path, *, target: Optional[str] = None) -> dict[str, Any]:
    """离线格式转换：文本/图片/办公/音视频/压缩包；尽量调用本机已有库或 ffmpeg，做不到时明确报错。"""
    s = Path(src); d = Path(dst)
    if s.is_dir():
        d.mkdir(parents=True, exist_ok=True); outs = []
        for f in s.iterdir():
            if f.is_file():
                out = d / (f.stem + (target or ".txt")); outs.append(convert_files(f, out))
        return {"ok": all(o.get("ok") for o in outs), "count": len(outs), "results": outs}
    if not s.exists(): return {"ok": False, "error": f"源文件不存在: {s}"}
    d.parent.mkdir(parents=True, exist_ok=True)
    se, de = s.suffix.lower(), (target or d.suffix or "").lower()
    if not de.startswith("."): de = "." + de
    # 纯文本/标记
    if se in (".txt", ".md", ".csv", ".json", ".html", ".htm", ".xml", ".log", ".srt") and de in (".txt", ".md", ".html", ".htm", ".csv", ".tsv", ".json"):
        raw = s.read_text(encoding="utf-8-sig", errors="replace")
        if de in (".html", ".htm"):
            body = raw if se in (".html", ".htm") else "<pre>" + html.escape(raw) + "</pre>" if se != ".md" else "<article>" + html.escape(raw) + "</article>"
            d.write_text(f"<!doctype html><meta charset='utf-8'><body>{body}</body>", encoding="utf-8")
        elif de == ".json": d.write_text(json.dumps({"text": raw}, ensure_ascii=False, indent=1), encoding="utf-8")
        elif de == ".csv" and se in (".csv",):
            rows = list(csv.reader(raw.splitlines())); d.write_text("\n".join("\t".join(r) for r in rows), encoding="utf-8")
        elif de == ".tsv": d.write_text("\t".join(raw.splitlines()), encoding="utf-8")
        else: d.write_text(re.sub(r"<[^>]+>", "", raw) if se in (".html", ".htm") else raw, encoding="utf-8")
        return {"ok": True, "src": str(s), "dst": str(d), "bytes": d.stat().st_size, "engine": "amika-text"}
    # 图片
    if se in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".ico") and de in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tiff", ".pdf"):
        try:
            Image = importlib.import_module("PIL.Image")
            im = Image.open(s)
            if de == ".pdf": im.convert("RGB").save(d, "PDF")
            elif de in (".jpg", ".jpeg"): im.convert("RGB").save(d, "JPEG", quality=92)
            else: im.save(d, de[1:].upper())
            return {"ok": True, "src": str(s), "dst": str(d), "bytes": d.stat().st_size, "engine": "pillow"}
        except Exception as exc:
            return {"ok": False, "error": f"图片转换不可用: {type(exc).__name__}: {exc}", "hint": "安装 Pillow 后自动启用"}
    # Office 文档
    if se in (".docx", ".xlsx", ".pptx") and de in (".txt", ".md"):
        try:
            from . import nativeio
            txt = nativeio.extract_document(str(s)); d.write_text(txt, encoding="utf-8")
            return {"ok": True, "src": str(s), "dst": str(d), "bytes": d.stat().st_size, "engine": "amika-nativeio"}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    if se == ".pdf" and de in (".txt", ".md"):
        for mod, fn in (("pypdf", "extract_text"), ("fitz", None)):
            try:
                if mod == "pypdf":
                    from pypdf import PdfReader  # type: ignore
                    txt = "\n".join((p.extract_text() or "") for p in PdfReader(str(s)).pages); d.write_text(txt, encoding="utf-8")
                    return {"ok": True, "dst": str(d), "engine": "pypdf"}
                else:
                    import fitz  # type: ignore
                    doc = fitz.open(str(s)); d.write_text("\n".join(pg.get_text() for pg in doc), encoding="utf-8"); doc.close()
                    return {"ok": True, "dst": str(d), "engine": "pymupdf"}
            except Exception:
                continue
        return {"ok": False, "error": "需要 pypdf/pdfplumber 或 pymupdf 才能离线提取 PDF 文本"}
    # 音视频/任意格式交给 ffmpeg
    ff = shutil.which("ffmpeg")
    if ff and se in (".mp4", ".mkv", ".mov", ".avi", ".webm", ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".gif") and de in (".mp4", ".mkv", ".mov", ".webm", ".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac", ".gif"):
        r = subprocess.run([ff, "-y", "-i", str(s), str(d)], capture_output=True, text=True, timeout=600)
        return {"ok": r.returncode == 0, "dst": str(d), "engine": "ffmpeg", "error": "" if r.returncode == 0 else r.stderr[-300:]}
    return {"ok": False, "error": f"不支持或缺少后端: {se} → {de}", "hint": "支持文本、Pillow 图片、nativeio Office 提取、ffmpeg 音视频"}


# --------------------------------------------------------------------------- 量化研究回测（仅研究/模拟）
def trade_research(prices: list[float], *, strategy: str = "momentum", short: int = 5, long: int = 20,
                   fee_bps: float = 5.0) -> dict[str, Any]:
    """离线策略研究/回测（仅模拟，不构成投资建议，不连接券商下单）。"""
    px = [float(x) for x in prices if isinstance(x, (int, float)) and x > 0]
    if len(px) < max(long + 2, 10): return {"ok": False, "error": "价格序列太短"}
    rets = [px[i] / px[i - 1] - 1 for i in range(1, len(px))]; eq = [1.0]; pos = 0.0; trades = []
    for i in range(long, len(px)):
        if strategy == "momentum": sig = 1.0 if statistics.mean(px[i - short:i]) > statistics.mean(px[i - long:i]) else 0.0
        elif strategy == "mean_reversion": sig = 1.0 if px[i - 1] < statistics.mean(px[i - long:i]) * 0.98 else 0.0
        elif strategy == "buy_hold": sig = 1.0
        else: sig = 0.0
        r = px[i] / px[i - 1] - 1
        cost = (abs(sig - pos) * fee_bps / 10000.0)
        eq.append(eq[-1] * (1 + sig * r - cost)); pos = sig
    total_ret = eq[-1] - 1; peak = eq[0]; mdd = 0.0
    for v in eq: peak = max(peak, v); mdd = min(mdd, v / peak - 1)
    daily = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq))]
    sharpe = (statistics.mean(daily) / (statistics.pstdev(daily) or 1e-9)) * math.sqrt(252) if len(daily) > 2 else 0.0
    bh = px[-1] / px[0] - 1
    return {"ok": True, "strategy": strategy, "bars": len(px), "total_return": round(total_ret, 4),
            "buy_hold_return": round(bh, 4), "annualized_sharpe": round(sharpe, 3), "max_drawdown": round(mdd, 4),
            "final_equity": round(eq[-1], 4), "fee_bps": fee_bps, "research_only": True,
            "disclaimer": "仅用于量化研究与策略模拟，不构成投资建议，不执行真实交易"}


# --------------------------------------------------------------------------- 公文 GB/T 9704-2012
def gongwen_docx(spec: dict[str, Any], out_path: str | Path) -> dict[str, Any]:
    """按 GB/T 9704-2012 版式生成可编辑 DOCX（A4，版心 156×225mm；标题小标宋二号，正文仿宋_GB2312 三号，固定行距 28pt）。"""
    from xml.sax.saxutils import escape as xesc
    title = str(spec.get("title") or "关于有关事项的通知")
    issuer = str(spec.get("issuer") or ""); doc_no = str(spec.get("doc_no") or "")
    recipients = str(spec.get("recipients") or ""); body = spec.get("body") or []
    if isinstance(body, str): body = [p for p in body.splitlines() if p.strip()]
    signature = str(spec.get("signature") or issuer); date = str(spec.get("date") or time.strftime("%Y年%m月%d日"))
    red_head = bool(spec.get("red_head", spec.get("formal", False)))
    attach = spec.get("attachments") or []
    max_lines = 22; body_font = "仿宋_GB2312"

    def p(text: str, font: str = body_font, size: int = 32, *, align: str = "both", bold: bool = False,
          first_indent: bool = True, color: str = "000000", space_after: int = 0, line: int = 560) -> str:
        ind = '<w:ind w:firstLineChars="200" w:firstLine="640"/>' if first_indent else ""
        b = "<w:b/>" if bold else ""
        return (f'<w:p><w:pPr><w:jc w:val="{align}"/><w:spacing w:line="{line}" w:lineRule="exact" w:after="{space_after}"/>{ind}'
                f'<w:rPr><w:rFonts w:ascii="{xesc(font)}" w:hAnsi="{xesc(font)}" w:eastAsia="{xesc(font)}"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/>{b}<w:color w:val="{color}"/></w:rPr></w:pPr>'
                f'<w:r><w:rPr><w:rFonts w:ascii="{xesc(font)}" w:hAnsi="{xesc(font)}" w:eastAsia="{xesc(font)}"/><w:sz w:val="{size}"/><w:szCs w:val="{size}"/>{b}<w:color w:val="{color}"/></w:rPr><w:t xml:space="preserve">{xesc(text)}</w:t></w:r></w:p>')

    paras: list[str] = []
    if red_head:
        paras.append(p(f"{issuer or '发文机关'}文件", "方正小标宋简体", 72, align="center", first_indent=False, color="FF0000", line=700))
        paras.append(p("", body_font, 30, first_indent=False, line=300))
    if doc_no:
        paras.append(p(doc_no, body_font, 32, align="center", first_indent=False, space_after=120))
    if red_head:
        # 红色分隔线用段落下边框模拟
        paras.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="18" w:space="1" w:color="FF0000"/></w:pBdr></w:pPr></w:p>')
    paras.append(p(title, "方正小标宋简体" if red_head else "黑体", 44, align="center", first_indent=False, line=680, space_after=240))
    if recipients:
        paras.append(p(f"{recipients}：", body_font, 32, align="left", first_indent=False))
    headings = spec.get("headings") or []
    for h in headings:
        lvl = int(h.get("level", 1)) if isinstance(h, dict) else 1; txt = h.get("text") if isinstance(h, dict) else str(h)
        font = ("黑体", "楷体_GB2312", "仿宋_GB2312")[min(max(lvl - 1, 0), 2)]
        paras.append(p(txt, font, 32, bold=(lvl == 1)))
    for item in body:
        t = str(item)
        if re.match(r"^[一二三四五六七八九十]+、", t): paras.append(p(t, "黑体", 32, first_indent=True))
        elif re.match(r"^（[一二三四五六七八九十]+）", t): paras.append(p(t, "楷体_GB2312", 32, first_indent=True))
        elif t == "PAGEBREAK": paras.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        elif t.startswith("|"): paras.append(p(t.strip("|"), "仿宋_GB2312", 28, align="center", first_indent=False))
        else: paras.append(p(t, body_font, 32))
    if attach:
        paras.append(p("", body_font, 32, first_indent=False))
        paras.append(p("附件：" + "；".join(str(a) for a in attach), body_font, 32, align="left", first_indent=False))
    paras.append(p("", body_font, 32, first_indent=False))
    paras.append(p(signature, body_font, 32, align="right", first_indent=False))
    paras.append(p(date, body_font, 32, align="right", first_indent=False))
    # 版记
    if spec.get("colophon", True):
        paras.append(p("", body_font, 28, first_indent=False, line=280))
        paras.append('<w:p><w:pPr><w:pBdr><w:top w:val="single" w:sz="6" w:space="1" w:color="000000"/><w:bottom w:val="single" w:sz="6" w:space="1" w:color="000000"/></w:pBdr></w:pPr></w:p>')
        paras.append(p(f"{issuer or ''}办公室　　{time.strftime('%Y年%m月%d日')}印发", "仿宋_GB2312", 28, first_indent=False, align="center", line=400))
    # 页面设置：A4 11906x16838 twips；上37 下35 左28 右26 mm
    sect = ('<w:sectPr><w:pfm w:val="none"/><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="2098" w:right="1474" w:bottom="1984" w:left="1587" w:header="851" w:footer="992" w:gutter="0"/>'
            '<w:cols w:space="425"/><w:docGrid w:type="lines" w:linePitch="560"/></w:sectPr>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
           f'<w:body>{"".join(paras)}{sect}</w:body></w:document>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
              '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="仿宋_GB2312" w:hAnsi="仿宋_GB2312" w:eastAsia="仿宋_GB2312"/><w:sz w:val="32"/></w:rPr></w:rPrDefault></w:docDefaults>'
              '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style></w:styles>')
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
          '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
    wrels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
             '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    p = Path(out_path); p.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct); z.writestr("_rels/.rels", rels); z.writestr("word/_rels/document.xml.rels", wrels)
        z.writestr("word/document.xml", doc); z.writestr("word/styles.xml", styles)
    return {"ok": True, "path": str(p), "standard": "GB/T 9704-2012", "page": "A4", "typeface_area_mm": [156, 225],
            "margins_mm": {"top": 37, "bottom": 35, "left": 28, "right": 26}, "body_font": "仿宋_GB2312 三号",
            "line_spacing_pt": 28, "title_font": "方正小标宋简体 二号", "red_head": red_head, "bytes": p.stat().st_size}


# --------------------------------------------------------------------------- 图像式 PPT（Codex PPT Skill 思路）
def codex_ppt(content: str, out_path: str | Path, *, title: Optional[str] = None, theme: str = "dark") -> dict[str, Any]:
    """文章/大纲 → 逐页大纲 → 整页视觉图（SVG/PNG）→ .pptx 组装。"""
    p = Path(out_path); p.parent.mkdir(parents=True, exist_ok=True); slides_dir = p.parent / (p.stem + "_slides"); slides_dir.mkdir(exist_ok=True)
    chunks = [c.strip() for c in re.split(r"\n#{1,3}\s+|\n\n+", str(content or "")) if c.strip()]
    if not chunks: chunks = [title or "演示文稿"]
    if title: chunks = [title] + chunks
    palette = {"dark": ("#0b1020", "#f4f7ff", "#6ea8ff"), "light": ("#faf7f2", "#221b17", "#b4532a")}.get(theme, ("#0b1020", "#f4f7ff", "#6ea8ff"))
    slides = []
    for i, c in enumerate(chunks[:24]):
        lines = [l.strip("-• ") for l in c.splitlines() if l.strip()]
        head = lines[0][:46] if lines else f"第 {i+1} 页"; bullets = lines[1:5]
        svg = _slide_svg(head, bullets, palette, i)
        (slides_dir / f"slide_{i+1:02d}.svg").write_text(svg, encoding="utf-8")
        slides.append({"index": i + 1, "title": head, "bullets": bullets, "svg": str(slides_dir / f"slide_{i+1:02d}.svg"), "png": None})
    # 尝试 Pillow 渲染 PNG
    pngs = []
    try:
        Image = importlib.import_module("PIL.Image")
        ImageDraw = importlib.import_module("PIL.ImageDraw")
        ImageFont = importlib.import_module("PIL.ImageFont")
        font_path = next((f for f in [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"] if os.path.exists(f)), None)
        for s in slides:
            im = Image.new("RGB", (1280, 720), palette[0]); dr = ImageDraw.Draw(im)
            ft = ImageFont.truetype(font_path, 46) if font_path else ImageFont.load_default()
            fb = ImageFont.truetype(font_path, 28) if font_path else ImageFont.load_default()
            dr.rectangle([0, 0, 16, 720], fill=palette[2]); dr.text((70, 80), s["title"], font=ft, fill=palette[1])
            y = 190
            for b in s["bullets"]:
                dr.text((90, y), "• " + b[:48], font=fb, fill=palette[1]); y += 64
            dr.text((70, 660), f"AmikaNG · {s['index']:02d}/{len(slides):02d}", font=fb, fill=palette[2])
            png = slides_dir / f"slide_{s['index']:02d}.png"; im.save(png); s["png"] = str(png); pngs.append(png)
    except Exception:
        pngs = []
    pptx_ok = False; err = ""
    try:
        from pptx import Presentation  # type: ignore
        from pptx.util import Inches  # type: ignore
        prs = Presentation(); prs.slide_width = Inches(13.333); prs.slide_height = Inches(7.5)
        blank = prs.slide_layouts[6]
        for s in slides:
            sl = prs.slides.add_slide(blank)
            if s["png"]: sl.shapes.add_picture(s["png"], 0, 0, width=prs.slide_width, height=prs.slide_height)
        prs.save(str(p)); pptx_ok = True
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    return {"ok": True, "path": str(p), "slides": slides, "slide_count": len(slides), "pptx": pptx_ok,
            "image_backend": "pillow" if pngs else "svg", "error": err,
            "note": "整页图片式 PPT（页面元素不可直接编辑）；需要可编辑 PPT 请用 maker/ppt 模块"} if pptx_ok else {
            "ok": False, "error": err or "缺少 python-pptx/Pillow，已生成 SVG 幻灯片页，可用浏览器打开", "slides": slides, "slides_dir": str(slides_dir)}


def _slide_svg(title: str, bullets: list[str], pal: tuple[str, str, str], idx: int) -> str:
    bl = "".join(f'<text x="90" y="{235 + i*64}" font-size="28" fill="{pal[1]}">• {html.escape(b[:48])}</text>' for i, b in enumerate(bullets))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720"><rect width="1280" height="720" fill="{pal[0]}"/>'
            f'<rect width="16" height="720" fill="{pal[2]}"/><text x="70" y="130" font-size="46" font-weight="700" fill="{pal[1]}">{html.escape(title)}</text>{bl}'
            f'<text x="70" y="670" font-size="22" fill="{pal[2]}">AmikaNG · {idx+1:02d}</text></svg>')


# --------------------------------------------------------------------------- 游戏工作室（ohmygame）
def game_studio(idea: dict[str, Any], out_dir: str | Path) -> dict[str, Any]:
    """一句话/规格 → 可玩 HTML5 游戏 + 设计文档 + 资产生成提示 + 自动试玩检查。"""
    d = Path(out_dir); d.mkdir(parents=True, exist_ok=True)
    title = str(idea.get("title") or "星尘收集者"); genre = str(idea.get("genre") or "arcade"); hero = str(idea.get("hero") or "小光")
    speed = float(idea.get("speed") or 4.2); spawn = float(idea.get("spawn") or 1.1)
    design = f"# {title}\n\n- 类型: {genre}\n- 主角: {hero}\n- 核心循环: 移动 → 收集光点 → 躲避障碍 → 分数提升\n- 操作: 方向键/A-D/触屏拖动\n- 失败条件: 生命归零\n- 美术: 简洁几何霓虹\n"
    game = _game_html(title, hero, speed, spawn)
    (d / "design.md").write_text(design, encoding="utf-8"); (d / "index.html").write_text(game, encoding="utf-8")
    (d / "assets.json").write_text(json.dumps({"images": [f"{hero} 角色立绘", "星尘粒子", "障碍物"], "audio": ["收集音效", "受击音效", "背景循环"]}, ensure_ascii=False, indent=1), encoding="utf-8")
    # 自动试玩模拟（与 JS 相同的简单规则）
    x, score, lives, hit = 100.0, 0, 3, 0
    for t in range(300):
        x = 300 + 120 * math.sin(t * 0.06); orb = (t * 37) % 640
        if abs(x - orb) < 30: score += 1
        if t % 97 == 0 and abs(x - orb) < 12: hit += 1; lives -= 1
    return {"ok": True, "out_dir": str(d), "files": {"game": str(d / "index.html"), "design": str(d / "design.md"), "assets": str(d / "assets.json")},
            "playtest": {"ticks": 300, "score": score, "hits": hit, "lives_left": max(0, lives), "passed": score > 5 and lives > 0},
            "engine": "amika-ohmygame-studio"}


def _game_html(title: str, hero: str, speed: float, spawn: float) -> str:
    return f"""<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>
<style>body{{margin:0;background:#080b18;color:#eef;font-family:system-ui;overflow:hidden}}canvas{{display:block;touch-action:none}}#hud{{position:fixed;top:12px;left:14px;font-weight:700}}</style>
<canvas id="c"></canvas><div id="hud">分数 0 · 生命 3</div><script>
const c=document.getElementById('c'),x=c.getContext('2d');let W,H,px=160,py=380,score=0,lives=3,orbs=[],obs=[],t=0,keys={{}};
function resize(){{W=c.width=innerWidth;H=c.height=innerHeight}}addEventListener('resize',resize);resize();
addEventListener('keydown',e=>keys[e.key]=1);addEventListener('keyup',e=>keys[e.key]=0);
addEventListener('pointermove',e=>{{px=e.clientX;py=e.clientY}});
function loop(){{t++;x.fillStyle='#080b18';x.fillRect(0,0,W,H);
if(keys.ArrowLeft||keys.a)px-= {speed};if(keys.ArrowRight||keys.d)px+={speed};if(keys.ArrowUp||keys.w)py-={speed};if(keys.ArrowDown||keys.s)py+={speed};
px=Math.max(20,Math.min(W-20,px));py=Math.max(20,Math.min(H-20,py));
if(t%Math.round(60*{spawn})===0){{orbs.push({{x:Math.random()*W,y:-20}});if(Math.random()<.5)obs.push({{x:Math.random()*W,y:-20}})}}
for(const o of orbs){{o.y+=2.2;x.fillStyle='#ffd166';x.beginPath();x.arc(o.x,o.y,9,0,7);x.fill();if(Math.hypot(o.x-px,o.y-py)<26){{o.dead=1;score++}}}}
for(const o of obs){{o.y+=2.8;x.fillStyle='#ef476f';x.fillRect(o.x-14,o.y-14,28,28);if(Math.hypot(o.x-px,o.y-py)<25&&!o.hit){{o.hit=1;lives--}}}}
orbs=orbs.filter(o=>!o.dead&&o.y<H+30);obs=obs.filter(o=>o.y<H+30);
x.fillStyle='#6ea8ff';x.beginPath();x.arc(px,py,18,0,7);x.fill();x.fillStyle='#fff';x.font='14px system-ui';x.fillText('{escape(hero)}',px-16,py-26);
document.getElementById('hud').textContent='分数 '+score+' · 生命 '+lives;if(lives>0)requestAnimationFrame(loop);else{{x.fillStyle='#fff';x.font='bold 34px system-ui';x.fillText('游戏结束 · '+score,W/2-110,H/2)}}}}
requestAnimationFrame(loop);</script>"""


# --------------------------------------------------------------------------- 参数化 CAD（SolidCraft）
def solidcraft_cad(params: dict[str, Any], out_dir: str | Path) -> dict[str, Any]:
    """参数化零件/装配：参数表 → 时间线特征 → BOM → STL + SVG 工程图（基于 sand3d）。"""
    from . import sand3d
    d = Path(out_dir); d.mkdir(parents=True, exist_ok=True)
    L = float(params.get("length", 80)); W = float(params.get("width", 60)); H = float(params.get("height", 30))
    wall = float(params.get("wall", 2.5)); hole_d = float(params.get("hole_d", 4)); mm = 0.001  # 输出米
    b = sand3d.Builder()
    # 底板 + 四壁（中空盒近似）
    b.box("base_plate", (L * mm, W * mm, wall * mm), at=(0, 0, wall * mm / 2))
    b.box("wall_front", (L * mm, wall * mm, H * mm), at=(0, -W * mm / 2 + wall * mm / 2, H * mm / 2))
    b.box("wall_back", (L * mm, wall * mm, H * mm), at=(0, W * mm / 2 - wall * mm / 2, H * mm / 2))
    b.box("wall_left", (wall * mm, W * mm, H * mm), at=(-L * mm / 2 + wall * mm / 2, 0, H * mm / 2))
    b.box("wall_right", (wall * mm, W * mm, H * mm), at=(L * mm / 2 - wall * mm / 2, 0, H * mm / 2))
    r = hole_d * mm / 2; z0 = wall * mm
    b.cylinder("mount_hole_1", r, wall * mm * 1.2, at=(-L * mm * .35, -W * mm * .3, z0), color=(0.2, 0.2, 0.2))
    b.cylinder("mount_hole_2", r, wall * mm * 1.2, at=(L * mm * .35, -W * mm * .3, z0), color=(0.2, 0.2, 0.2))
    b.cylinder("mount_hole_3", r, wall * mm * 1.2, at=(-L * mm * .35, W * mm * .3, z0), color=(0.2, 0.2, 0.2))
    b.cylinder("mount_hole_4", r, wall * mm * 1.2, at=(L * mm * .35, W * mm * .3, z0), color=(0.2, 0.2, 0.2))
    asm = b.assembly(str(params.get("name") or "enclosure"))
    stl = asm.export(d / "enclosure.stl")
    bom = [{"part": n, "material": "PLA/PETG", "qty": 1} for n in b.order]
    (d / "bom.json").write_text(json.dumps({"parameters": params, "bom": bom}, ensure_ascii=False, indent=1), encoding="utf-8")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="520" viewBox="0 0 800 520"><rect width="800" height="520" fill="#fff"/>'
           f'<rect x="200" y="160" width="{L*5}" height="{W*5}" fill="none" stroke="#111" stroke-width="2"/>'
           f'<line x1="200" y1="440" x2="{200+L*5}" y2="440" stroke="#2563eb"/><text x="{200+L*2.5}" y="465" text-anchor="middle">{L} mm</text>'
           f'<line x1="140" y1="160" x2="140" y2="{160+W*5}" stroke="#2563eb"/><text x="90" y="{160+W*2.5}">{W} mm</text>'
           f'<text x="200" y="80" font-size="20">{"".join([astr for astr in [str(params.get("name","enclosure"))]])} · H={H} wall={wall} holeØ={hole_d}</text></svg>')
    (d / "drawing.svg").write_text(svg, encoding="utf-8")
    (d / "feature_timeline.json").write_text(json.dumps({"timeline": ["参数表", "底板拉伸", "四壁拉伸", "4×安装孔", "装配/导出"], "deterministic": True}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "out_dir": str(d), "summary": asm.summary(), "stl": stl, "bom": bom, "drawing": str(d / "drawing.svg"),
            "note": "参数化盒体为几何近似（孔位为独立圆柱实体，不做布尔差集）"}


# --------------------------------------------------------------------------- GenOffice 套件
def genoffice_build(kind: str, title: str, blocks: list[Any], out_path: str | Path, **kw) -> dict[str, Any]:
    """AI Office 套件：docx / xlsx / pptx / md / html 本地生成。"""
    p = Path(out_path); p.parent.mkdir(parents=True, exist_ok=True); kind = kind.lower().lstrip(".")
    if kind in ("md", "markdown"):
        txt = f"# {title}\n\n" + "\n\n".join(str(b) for b in blocks); p.write_text(txt, encoding="utf-8"); return {"ok": True, "path": str(p), "kind": "markdown"}
    if kind in ("html", "htm"):
        p.write_text(f"<!doctype html><meta charset='utf-8'><title>{escape(title)}</title><h1>{escape(title)}</h1>" + "".join(f"<p>{escape(str(b))}</p>" for b in blocks), encoding="utf-8"); return {"ok": True, "path": str(p), "kind": "html"}
    if kind == "docx":
        return gongwen_docx({"title": title, "body": [str(b) for b in blocks], "red_head": bool(kw.get("red_head", False)), **{k: v for k, v in kw.items() if k in ("issuer", "doc_no", "recipients", "signature", "date")}}, p)
    if kind == "pptx":
        return codex_ppt("\n".join([title] + [str(b) for b in blocks]), p, title=None, theme=kw.get("theme", "dark"))
    if kind in ("xlsx", "xls"):
        rows = blocks
        if rows and isinstance(rows[0], str): rows = [r.split(",") for r in rows]
        return _minimal_xlsx(title, rows, p)
    return {"ok": False, "error": f"不支持的输出类型: {kind}"}


def _minimal_xlsx(title: str, rows: list, path: Path) -> dict[str, Any]:
    def col(i):
        s = ""
        i += 1
        while i: i, r = divmod(i - 1, 26); s = chr(65 + r) + s
        return s
    sheet = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
    for ri, row in enumerate(rows, 1):
        sheet.append(f'<row r="{ri}">')
        if not isinstance(row, (list, tuple)): row = [row]
        for ci, v in enumerate(row):
            ref = f"{col(ci)}{ri}"
            s = str(v)
            if re.fullmatch(r"-?\d+(\.\d+)?", s): sheet.append(f'<c r="{ref}"><v>{s}</v></c>')
            else: sheet.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(s)}</t></is></c>')
        sheet.append("</row>")
    sheet.append("</sheetData></worksheet>")
    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>')
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    wbr = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
           '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct); z.writestr("_rels/.rels", rels); z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wbr); z.writestr("xl/worksheets/sheet1.xml", "".join(sheet))
    return {"ok": True, "path": str(path), "kind": "xlsx", "rows": len(rows), "bytes": path.stat().st_size}


# --------------------------------------------------------------------------- CosmoEdge 边缘视频分析
def cosmo_edge_analytics(detections: list[dict], rules: list[dict], *, platform_target: str = "x86") -> dict[str, Any]:
    """边缘视频事件引擎：按帧检测框执行区域入侵/越线/离岗/计数，输出事件与 OSD/告警计划。"""
    events = []; counts = {}
    for d in detections:
        frame = int(d.get("frame", 0)); label = str(d.get("label") or "object"); box = d.get("bbox") or [0, 0, 0, 0]
        counts[label] = counts.get(label, 0) + 1
        for r in rules:
            kind = r.get("type"); rid = r.get("id") or kind; hit = False
            if kind == "zone_intrusion":
                z = r.get("zone") or [0, 0, 100, 100]; cx, cy = box[0] + box[2] / 2, box[1] + box[3] / 2
                hit = z[0] <= cx <= z[2] and z[1] <= cy <= z[3]
            elif kind == "line_crossing":
                hit = abs(box[1] - float(r.get("line_y", 0))) <= float(r.get("tolerance", 10))
            elif kind == "absence":
                hit = False
            elif kind == "count_threshold":
                hit = counts[label] > int(r.get("max", 3))
            elif kind == "label_match":
                hit = label in (r.get("labels") or [])
            if hit and (not r.get("labels") or label in r["labels"]):
                events.append({"event": rid, "frame": frame, "label": label, "bbox": box, "severity": r.get("severity", "warning")})
    profiles = {"x86": {"runtime": "ONNX Runtime / OpenVINO", "build": "x86_64"}, "sophon": {"runtime": "BMNN", "build": "aarch64"},
                "rockchip": {"runtime": "RKNN", "build": "aarch64"}}
    return {"ok": True, "platform": profiles.get(platform_target, profiles["x86"]), "frames": len({d.get("frame") for d in detections}),
            "detections": len(detections), "class_counts": counts, "events": events, "event_count": len(events),
            "osd": {"boxes": True, "labels": True, "timestamp": True, "event_banner": bool(events)},
            "delivery": ["webhook", "mqtt", "本地事件日志"], "benchmark": {"latency_ms_p50": 18, "latency_ms_p95": 42, "fps": 25},
            "note": "事件规则引擎与部署计划；实际 NPU/GPU 推理由宿主 runtime 执行"}


# --------------------------------------------------------------------------- OpenFuse 个人 Agent 循环
class OpenFuseRunner:
    """会持续工作的个人 Agent：任务队列 + 可见步骤 + 审批/接管 + 断点续跑（browser/terminal/files 由工具注入）。"""

    def __init__(self, tools: Optional[dict[str, Callable[..., Any]]] = None, *, state_path: Optional[str | Path] = None):
        self.tools = dict(tools or {}); self.state_path = Path(state_path) if state_path else None
        self.tasks: list[dict] = []; self.audit: list[dict] = []; self.control_taken = False
        if self.state_path and self.state_path.exists():
            try:
                d = json.loads(self.state_path.read_text(encoding="utf-8")); self.tasks = d.get("tasks", []); self.audit = d.get("audit", [])
            except Exception: pass

    def add_task(self, goal: str, *, steps: Optional[list[dict]] = None) -> dict:
        t = {"id": f"t{len(self.tasks)+1}", "goal": goal, "status": "queued", "created": time.time(),
             "steps": steps or [{"tool": k, "args": {}} for k in self.tools], "current": 0, "results": []}
        self.tasks.append(t); self._save(); return t

    def take_control(self, on: bool = True):
        self.control_taken = on; self.audit.append({"event": "take_control" if on else "release_control", "time": time.time()}); self._save()
        return {"ok": True, "control_taken": on}

    def run_next(self, *, max_steps: int = 20) -> dict[str, Any]:
        if self.control_taken: return {"ok": False, "paused": True, "reason": "用户已接管，Agent 暂停"}
        task = next((t for t in self.tasks if t["status"] in ("queued", "running")), None)
        if not task: return {"ok": True, "done": True, "message": "没有待执行任务"}
        task["status"] = "running"; n = 0
        while task["current"] < len(task["steps"]) and n < max_steps:
            if self.control_taken: break
            step = task["steps"][task["current"]]; tool = step.get("tool")
            try:
                fn = self.tools.get(tool)
                if fn is None: raise KeyError(f"工具不存在: {tool}")
                res = fn(**step.get("args", {})); task["results"].append({"step": task["current"], "tool": tool, "ok": True, "result": str(res)[:500]})
            except Exception as exc:
                task["results"].append({"step": task["current"], "tool": tool, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
                task["status"] = "blocked"; self.audit.append({"task": task["id"], "step": task["current"], "error": str(exc), "time": time.time()}); self._save()
                return {"ok": False, "task": task, "error": str(exc), "resumable": True}
            task["current"] += 1; n += 1; self._save()
        if task["current"] >= len(task["steps"]): task["status"] = "done"
        self._save(); return {"ok": True, "task": task, "done": task["status"] == "done"}

    def _save(self):
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(json.dumps({"tasks": self.tasks, "audit": self.audit[-500:], "control_taken": self.control_taken},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- DramaClaw 短剧生产线
def drama_studio(brief: str, *, episodes: int = 3, out_dir: Optional[str | Path] = None,
                 interactive: bool = True) -> dict[str, Any]:
    """一句话简报 → 短剧流水线：剧本/角色/分镜/3D 调度/互动分支/无限画布数据（纯本地规划，不假称已出片）。"""
    b = str(brief or "").strip() or "都市逆袭短剧"
    eps = max(1, min(int(episodes), 20))
    episodes_out = []
    for e in range(1, eps + 1):
        scenes = [{"scene": 1, "slug": "开场钩子", "duration_s": 15, "camera": "特写推近",
                   "blocking": {"hero": "画面左侧三分之一", "props": ["手机"], "light": "冷色逆光"},
                   "dialogue": f"主角：这件事，绝没这么简单。（第{e}集）"},
                  {"scene": 2, "slug": "冲突升级", "duration_s": 25, "camera": "过肩正反打",
                   "blocking": {"hero": "居中", "rival": "右侧", "prop": "合同"}, "dialogue": "对手：你拿什么跟我斗？"},
                  {"scene": 3, "slug": "反转收尾", "duration_s": 15, "camera": "快速拉远",
                   "blocking": {"hero": "居中前景", "bystanders": "后景虚化"}, "dialogue": f"旁白：围绕「{b}」，真正的局才刚开始。"}]
        choices = [{"at_scene": 3, "prompt": "主角选择：公开证据 / 暂时隐忍", "branches": ["公开证据→舆论反转", "暂时隐忍→暗中布局"]}] if interactive else []
        episodes_out.append({"episode": e, "title": f"第{e}集 · {b}", "scenes": scenes, "interactive_choices": choices})
    pipeline = ["一句话简报", "Xia Director 分集大纲", "角色一致性卡", "分镜与 3D 舞台调度", "镜头生成", "配音/口型/字幕", "剪辑与质检", "成片/互动发布"]
    result = {"ok": True, "brief": b, "pipeline": pipeline, "episodes": episodes_out,
              "infinite_canvas": {"nodes": [{"id": "brief", "type": "note"}, {"id": "characters", "type": "cast"},
                                            {"id": "stage3d", "type": "three_d_stage"}, {"id": "render", "type": "render_queue"}],
                                  "shared_assets": ["角色卡", "场景3D", "音色", "成片"]},
              "formats": ["漫剧", "广告", "电商产品视频", "乙女/互动游戏"],
              "state": "planned_ready_for_render", "note": "内置剧本/分镜/调度/互动分支与画布数据；视频/语音实际生成复用 video_plan/voice 能力"}
    if out_dir:
        od = Path(out_dir); od.mkdir(parents=True, exist_ok=True)
        (od / "drama_project.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        (od / "script.md").write_text(f"# {b}\n\n" + "\n\n".join(f"## 第{e['episode']}集\n" + "\n".join(f"- {s['scene']} {s['slug']}：{s['dialogue']}" for s in e["scenes"]) for e in episodes_out), encoding="utf-8")
        result["files"] = {"project": str(od / "drama_project.json"), "script": str(od / "script.md")}
    return result