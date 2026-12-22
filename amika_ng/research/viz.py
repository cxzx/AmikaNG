"""研究可视化（0.12.0）：零依赖纯 Python SVG 图表 —— 柱状图、散点图、箱线图、直方图、元分析森林图。

输出为独立 SVG 字符串，可直接嵌入 HTML/Markdown 报告或在浏览器中打开，不依赖 matplotlib/网络。
"""
from __future__ import annotations

import math
from xml.sax.saxutils import escape as _xml_esc


def _esc(x) -> str:
    return _xml_esc(str(x), {'"': "&quot;"})


def _svg_doc(width: int, height: int, inner: str, bg: str = "#ffffff") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">\n'
            f'<rect width="{width}" height="{height}" fill="{bg}"/>\n' + inner + "\n</svg>")


def _title(text: str, width: int, y: int = 26) -> str:
    return f'<text x="{width / 2:.1f}" y="{y}" text-anchor="middle" font-family="sans-serif" font-size="16" font-weight="bold" fill="#1f2937">{_esc(text)}</text>' if text else ""


def _axis(ox: float, oy: float, w: float, h: float, ymin: float, ymax: float, yticks: int = 5) -> str:
    parts = [f'<line x1="{ox:.1f}" y1="{oy:.1f}" x2="{ox:.1f}" y2="{oy + h:.1f}" stroke="#6b7280" stroke-width="1"/>',
             f'<line x1="{ox:.1f}" y1="{oy + h:.1f}" x2="{ox + w:.1f}" y2="{oy + h:.1f}" stroke="#6b7280" stroke-width="1"/>']
    span = (ymax - ymin) or 1.0
    for i in range(yticks + 1):
        v = ymin + span * i / yticks
        y = oy + h - h * (v - ymin) / span
        parts.append(f'<line x1="{ox - 4:.1f}" y1="{y:.1f}" x2="{ox:.1f}" y2="{y:.1f}" stroke="#6b7280"/>')
        parts.append(f'<text x="{ox - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" font-family="sans-serif" font-size="11" fill="#4b5563">{v:.3g}</text>')
        parts.append(f'<line x1="{ox:.1f}" y1="{y:.1f}" x2="{ox + w:.1f}" y2="{y:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
    return "\n".join(parts)


def svg_bar(labels, values, *, title: str = "", width: int = 680, height: int = 380,
            color: str = "#3b82f6", ylabel: str = "") -> str:
    labs = [str(x) for x in labels]
    vals = [float(v) for v in values]
    if not vals:
        vals, labs = [0.0], [""]
    left, right, top, bottom = 64, 24, 46, 62
    pw, ph = width - left - right, height - top - bottom
    ymin = min(0.0, min(vals))
    ymax = max(vals + [0.0])
    if ymax == ymin:
        ymax = ymin + 1.0
    pad = (ymax - ymin) * 0.08
    ymax += pad
    parts = [_title(title, width), _axis(left, top, pw, ph, ymin, ymax)]
    n = len(vals)
    slot = pw / max(n, 1)
    bw = min(64.0, slot * 0.62)
    zero_y = top + ph - ph * (0.0 - ymin) / (ymax - ymin)
    for i, (lab, v) in enumerate(zip(labs, vals)):
        cx = left + slot * (i + 0.5)
        vy = top + ph - ph * (v - ymin) / (ymax - ymin)
        y0, y1 = min(vy, zero_y), max(vy, zero_y)
        parts.append(f'<rect x="{cx - bw / 2:.1f}" y="{y0:.1f}" width="{bw:.1f}" height="{max(1.0, y1 - y0):.1f}" fill="{color}" rx="4"/>')
        parts.append(f'<text x="{cx:.1f}" y="{y0 - 6:.1f}" text-anchor="middle" font-family="sans-serif" font-size="11" fill="#111827">{v:.3g}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{top + ph + 18:.1f}" text-anchor="middle" font-family="sans-serif" font-size="11" fill="#374151">{_esc(lab[:14])}</text>')
    if ylabel:
        parts.append(f'<text x="16" y="{top + ph / 2:.1f}" transform="rotate(-90 16 {top + ph / 2:.1f})" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#374151">{_esc(ylabel)}</text>')
    return _svg_doc(width, height, "\n".join(parts))


def svg_scatter(x, y, *, title: str = "", xlabel: str = "", ylabel: str = "", width: int = 680, height: int = 420,
                color: str = "#2563eb") -> str:
    xs = [float(v) for v in x]
    ys = [float(v) for v in y]
    n = max(len(xs), len(ys))
    xs, ys = xs[:n], ys[:n]
    if not xs:
        return svg_bar([], [], title=title, width=width, height=height)
    left, right, top, bottom = 64, 28, 46, 56
    pw, ph = width - left - right, height - top - bottom
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmax == xmin:
        xmax = xmin + 1.0
    if ymax == ymin:
        ymax = ymin + 1.0
    xpad, ypad = (xmax - xmin) * 0.05, (ymax - ymin) * 0.05
    xmin, xmax, ymin, ymax = xmin - xpad, xmax + xpad, ymin - ypad, ymax + ypad
    parts = [_title(title, width), _axis(left, top, pw, ph, ymin, ymax)]
    for i in range(5):
        xv = xmin + (xmax - xmin) * i / 4
        px = left + pw * (xv - xmin) / (xmax - xmin)
        parts.append(f'<line x1="{px:.1f}" y1="{top:.1f}" x2="{px:.1f}" y2="{top + ph:.1f}" stroke="#f3f4f6"/>')
        parts.append(f'<text x="{px:.1f}" y="{top + ph + 18:.1f}" text-anchor="middle" font-family="sans-serif" font-size="11" fill="#4b5563">{xv:.3g}</text>')
    for xv, yv in zip(xs, ys):
        px = left + pw * (xv - xmin) / (xmax - xmin)
        py = top + ph - ph * (yv - ymin) / (ymax - ymin)
        parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.5" fill="{color}" fill-opacity="0.72"/>')
    if xlabel:
        parts.append(f'<text x="{left + pw / 2:.1f}" y="{height - 16}" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#374151">{_esc(xlabel)}</text>')
    if ylabel:
        parts.append(f'<text x="16" y="{top + ph / 2:.1f}" transform="rotate(-90 16 {top + ph / 2:.1f})" text-anchor="middle" font-family="sans-serif" font-size="12" fill="#374151">{_esc(ylabel)}</text>')
    return _svg_doc(width, height, "\n".join(parts))


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def svg_box(groups: dict, *, title: str = "", width: int = 680, height: int = 400, color: str = "#10b981") -> str:
    """箱线图：groups = {组名: [数值...]}（绘制最小值/下四分位/中位数/上四分位/最大值/离群点）。"""
    items = [(str(k), sorted(float(v) for v in vals)) for k, vals in (groups or {}).items() if len(list(vals)) > 0]
    if not items:
        return svg_bar([], [], title=title, width=width, height=height)
    left, right, top, bottom = 64, 24, 46, 58
    pw, ph = width - left - right, height - top - bottom
    allv = [v for _, vals in items for v in vals]
    ymin, ymax = min(allv), max(allv)
    if ymax == ymin:
        ymax = ymin + 1.0
    pad = (ymax - ymin) * 0.08
    ymin, ymax = ymin - pad, ymax + pad
    y = lambda v: top + ph - ph * (v - ymin) / (ymax - ymin)
    parts = [_title(title, width), _axis(left, top, pw, ph, ymin, ymax)]
    slot = pw / len(items)
    bw = min(70.0, slot * 0.5)
    for i, (name, vals) in enumerate(items):
        cx = left + slot * (i + 0.5)
        q1, med, q3 = _quantile(vals, 0.25), _quantile(vals, 0.5), _quantile(vals, 0.75)
        lo, hi = vals[0], vals[-1]
        parts.append(f'<line x1="{cx:.1f}" y1="{y(lo):.1f}" x2="{cx:.1f}" y2="{y(hi):.1f}" stroke="#374151" stroke-width="1.5"/>')
        parts.append(f'<line x1="{cx - bw / 4:.1f}" y1="{y(lo):.1f}" x2="{cx + bw / 4:.1f}" y2="{y(lo):.1f}" stroke="#374151" stroke-width="1.5"/>')
        parts.append(f'<line x1="{cx - bw / 4:.1f}" y1="{y(hi):.1f}" x2="{cx + bw / 4:.1f}" y2="{y(hi):.1f}" stroke="#374151" stroke-width="1.5"/>')
        parts.append(f'<rect x="{cx - bw / 2:.1f}" y="{y(q3):.1f}" width="{bw:.1f}" height="{max(1.0, y(q1) - y(q3)):.1f}" fill="{color}" fill-opacity="0.35" stroke="{color}" stroke-width="1.8"/>')
        parts.append(f'<line x1="{cx - bw / 2:.1f}" y1="{y(med):.1f}" x2="{cx + bw / 2:.1f}" y2="{y(med):.1f}" stroke="#065f46" stroke-width="2.5"/>')
        parts.append(f'<text x="{cx:.1f}" y="{top + ph + 18:.1f}" text-anchor="middle" font-family="sans-serif" font-size="11" fill="#374151">{_esc(name[:14])}</text>')
    return _svg_doc(width, height, "\n".join(parts))


def svg_hist(values, *, bins: int = 10, title: str = "", width: int = 680, height: int = 380, color: str = "#8b5cf6") -> str:
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return svg_bar([], [], title=title, width=width, height=height)
    k = max(1, int(bins))
    lo, hi = min(vals), max(vals)
    if hi == lo:
        hi = lo + 1e-9
    counts = [0] * k
    for v in vals:
        idx = min(k - 1, int((v - lo) / (hi - lo) * k))
        counts[idx] += 1
    centers = [lo + (hi - lo) * (i + 0.5) / k for i in range(k)]
    return svg_bar([f"{c:.3g}" for c in centers], counts, title=title, width=width, height=height, color=color, ylabel="频数")


def svg_forest(meta_res: dict, *, title: str = "Meta-analysis forest plot", width: int = 760, height: int = None, color: str = "#dc2626") -> str:
    """元分析森林图：各研究效应值与 95% CI 方块 + 合并效应菱形/虚线（数据来自 meta.pool_effects）。"""
    studies = (meta_res or {}).get("studies") or []
    if not studies:
        return svg_bar([], [], title=title, width=width)
    main = meta_res["random"] if meta_res.get("model") == "random" else meta_res["fixed"]
    rows = len(studies) + 1
    height = height or (90 + rows * 30)
    left, right, top = 190, 150, 52
    pw = width - left - right
    ymin = min(min(s["ci"][0] for s in studies), main["ci"][0])
    ymax = max(max(s["ci"][1] for s in studies), main["ci"][1])
    if ymax == ymin:
        ymax = ymin + 1.0
    pad = (ymax - ymin) * 0.05
    xmin, xmax = ymin - pad, ymax + pad
    x = lambda v: left + pw * (v - xmin) / (xmax - xmin)
    parts = [_title(title, width)]
    parts.append(f'<rect x="{left}" y="{top}" width="{pw}" height="{rows * 30}" fill="#f9fafb" stroke="#e5e7eb"/>')
    for i in range(5):
        v = xmin + (xmax - xmin) * i / 4
        parts.append(f'<line x1="{x(v):.1f}" y1="{top}" x2="{x(v):.1f}" y2="{top + rows * 30}" stroke="#e5e7eb" stroke-dasharray="3,3"/>')
        parts.append(f'<text x="{x(v):.1f}" y="{top + rows * 30 + 16}" text-anchor="middle" font-family="sans-serif" font-size="10" fill="#4b5563">{v:.3g}</text>')
    mean_clip = max(xmin, min(xmax, main["estimate"]))
    parts.append(f'<line x1="{x(mean_clip):.1f}" y1="{top}" x2="{x(mean_clip):.1f}" y2="{top + rows * 30}" stroke="{color}" stroke-width="1.2" stroke-dasharray="6,4"/>')
    for r_i, s in enumerate(studies):
        cy = top + 15 + r_i * 30
        parts.append(f'<text x="{left - 10}" y="{cy + 4:.1f}" text-anchor="end" font-family="sans-serif" font-size="12" fill="#111827">{_esc(s["label"][:22])}</text>')
        x1, x2, xc = x(s["ci"][0]), x(s["ci"][1]), x(s["effect"])
        parts.append(f'<line x1="{x1:.1f}" y1="{cy:.1f}" x2="{x2:.1f}" y2="{cy:.1f}" stroke="#374151" stroke-width="1.5"/>')
        size = 4 + 10 * float(s.get("weight_random") or 0.0)
        parts.append(f'<rect x="{xc - size:.1f}" y="{cy - size:.1f}" width="{2 * size:.1f}" height="{2 * size:.1f}" fill="#2563eb" fill-opacity="0.7" stroke="#1d4ed8"/>')
        parts.append(f'<text x="{left + pw + 10}" y="{cy + 4:.1f}" font-family="sans-serif" font-size="11" fill="#374151">{s["effect"]:.3g} [{s["ci"][0]:.3g}, {s["ci"][1]:.3g}]</text>')
    cy = top + 15 + len(studies) * 30
    a, b, c = x(main["ci"][0]), x(main["estimate"]), x(main["ci"][1])
    parts.append(f'<text x="{left - 10}" y="{cy + 4:.1f}" text-anchor="end" font-family="sans-serif" font-size="12" font-weight="bold" fill="#111827">合并效应（{_esc(meta_res.get("model", ""))}）</text>')
    parts.append(f'<polygon points="{a:.1f},{cy:.1f} {b:.1f},{cy - 8:.1f} {c:.1f},{cy:.1f} {b:.1f},{cy + 8:.1f}" fill="{color}" fill-opacity="0.85" stroke="#991b1b"/>')
    parts.append(f'<text x="{left + pw + 10}" y="{cy + 4:.1f}" font-family="sans-serif" font-size="11" font-weight="bold" fill="#111827">{main["estimate"]:.3g} [{main["ci"][0]:.3g}, {main["ci"][1]:.3g}]</text>')
    parts.append(f'<text x="{left}" y="{height - 8}" font-family="sans-serif" font-size="10" fill="#6b7280">I²={meta_res.get("i2", 0):.1f}%  τ²={meta_res.get("tau2", 0):.4g}  Q({meta_res.get("df", 0)})={meta_res.get("Q", 0):.3g}</text>')
    return _svg_doc(width, height, "\n".join(parts))


def save_svg(svg_text: str, path) -> str:
    from pathlib import Path
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(svg_text, encoding="utf-8")
    return str(p)