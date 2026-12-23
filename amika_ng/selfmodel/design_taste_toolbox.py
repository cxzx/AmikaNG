"""自研设计审美与反模板化主核（纯 NumPy/ndarray）。

提供“先定审美方向，再做页面；发布前检查模板味与一致性”的本地能力：
- ``aesthetic_brief``：根据界面类型、情绪与品牌词选择设计方向并生成具体约束；
- ``palette_from_seed`` / ``contrast_ratio`` / ``type_scale`` / ``layout_grid``：可计算的配色、字号与栅格；
- ``design_tokens_css``：把方向落成 CSS 变量；
- ``detect_template_smell`` / ``audit_design``：检测紫蓝渐变、三卡排排坐、过度圆角、玻璃拟态、
  空洞大词等流水线页面特征，给出可执行修改建议与审美一致性检查。

不依赖第三方库，不引用外部项目名称或模板文本。
"""
from __future__ import annotations

import colorsys
import re
from collections import Counter
from typing import Any, Optional

import numpy as np

VERSION = "0.41.0-selfmodel-core"

# --------------------------------------------------------------------------- 色彩 / 排版基础
_HEX_RE = re.compile(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})\b")


def _parse_hex(value: str) -> tuple[int, int, int]:
    s = str(value or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", s):
        raise ValueError(f"无效颜色：{value!r}")
    return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)


def _to_hex(r: float, g: float, b: float) -> str:
    vals = [int(round(float(np.clip(v, 0, 1)) * 255)) for v in (r, g, b)]
    return "#" + "".join(f"{v:02x}" for v in vals)


def _relative_luminance(rgb: tuple[int, int, int] | np.ndarray) -> float:
    arr = np.asarray(rgb, dtype=np.float64) / 255.0
    lin = np.where(arr <= 0.03928, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
    return float(0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2])


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 对比度（1-21）。"""
    l1 = _relative_luminance(_parse_hex(fg))
    l2 = _relative_luminance(_parse_hex(bg))
    hi, lo = max(l1, l2), min(l1, l2)
    return round((hi + 0.05) / (lo + 0.05), 2)


def _adjust_lightness(hex_color: str, target_ratio: float, bg: str) -> str:
    """沿明度调整前景色，直到相对背景达到目标对比度或到端点。"""
    r, g, b = [v / 255.0 for v in _parse_hex(hex_color)]
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    bg_lum = _relative_luminance(_parse_hex(bg))
    direction = 1 if bg_lum < 0.5 else -1
    cur = l
    best = colorsys.hls_to_rgb(h, cur, s)
    for _ in range(40):
        cand = _to_hex(*colorsys.hls_to_rgb(h, float(np.clip(cur, 0, 1)), s))
        ratio = contrast_ratio(cand, bg)
        best = colorsys.hls_to_rgb(h, float(np.clip(cur, 0, 1)), s)
        if ratio >= target_ratio:
            break
        cur += direction * 0.025
    return _to_hex(*best)


def palette_from_seed(seed: str = "#0f766e", *, mode: str = "light") -> dict[str, Any]:
    """从单个种子色推导克制的配色系统，并校验正文/强调色对比度。"""
    r, g, b = [v / 255.0 for v in _parse_hex(seed)]
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    dark = str(mode).lower() == "dark"
    bg = "#0f1115" if dark else "#f7f5ef"
    surface = "#171a21" if dark else "#ffffff"
    text = "#f5f2ea" if dark else "#191b1f"
    muted = "#b6b3aa" if dark else "#5f625f"
    if contrast_ratio(text, bg) < 4.5:
        text = _adjust_lightness(text, 4.5, bg)
    if contrast_ratio(muted, bg) < 4.5:
        muted = _adjust_lightness(muted, 4.5, bg)
    accent_l = min(max(l, 0.42), 0.68)
    accent = _to_hex(*colorsys.hls_to_rgb(h, accent_l, max(0.45, min(s, 0.75))))
    if contrast_ratio(accent, bg) < 4.5:
        accent = _adjust_lightness(accent, 4.5, bg)
    comp_h = (h + 0.08) % 1.0  # 邻近色，避免紫蓝渐变套路
    accent2 = _to_hex(*colorsys.hls_to_rgb(comp_h, min(0.72, accent_l + 0.1), max(0.35, s * 0.8)))
    border = _to_hex(*colorsys.hls_to_rgb(h, 0.82 if not dark else 0.24, 0.12))
    return {
        "mode": "dark" if dark else "light", "seed": seed, "bg": bg, "surface": surface,
        "text": text, "muted": muted, "accent": accent, "accent2": accent2, "border": border,
        "success": "#2f7d57", "warn": "#9a6a1f", "danger": "#b3473f",
        "contrast": {"text_on_bg": contrast_ratio(text, bg), "muted_on_bg": contrast_ratio(muted, bg),
                     "accent_on_bg": contrast_ratio(accent, bg)},
        "rule": "正文与强调色对背景 >= 4.5:1；主色不超过 2 个，不用默认紫蓝渐变。",
    }


def type_scale(base: float = 16.0, ratio: float = 1.25, steps: int = 6) -> list[dict[str, Any]]:
    """几何字号阶梯（px / rem），用于控制层级而非乱用字号。"""
    steps = int(np.clip(int(steps), 3, 10))
    sizes = np.asarray([float(base) * (float(ratio) ** i) for i in range(-1, steps)], dtype=np.float32)
    out = []
    for i, px in enumerate(sizes):
        name = ["caption", "body", "h5", "h4", "h3", "h2", "h1", "display", "display-lg", "display-xl", "display-2xl"][i]
        out.append({"name": name, "px": round(float(px), 2), "rem": round(float(px) / 16.0, 3),
                    "line_height": round(float(np.clip(1.65 - i * 0.06, 1.05, 1.65)), 2)})
    return out


def layout_grid(width: int = 1440, columns: int = 12, gutter: int = 24, margin: int = 96) -> dict[str, Any]:
    """计算栅格列宽与内容宽度，便于不同断点一致缩放。"""
    cols = max(1, int(columns))
    usable = max(1.0, float(width) - 2 * float(margin) - (cols - 1) * float(gutter))
    col = usable / cols
    return {
        "width": int(width), "columns": cols, "gutter": int(gutter), "margin": int(margin),
        "column_width": round(col, 2), "content_width": round(float(width) - 2 * float(margin), 2),
        "formula": "width = 2*margin + columns*column_width + (columns-1)*gutter",
        "css": f"display:grid;grid-template-columns:repeat({cols},minmax(0,1fr));gap:{int(gutter)}px;"
               f"padding-inline:{int(margin)}px;max-width:{int(width)}px;margin-inline:auto;",
    }


# --------------------------------------------------------------------------- 审美方向
DESIGN_DIRECTIONS: dict[str, dict[str, Any]] = {
    "editorial_swiss": {
        "label": "克制编排",
        "keywords": ["编辑", "杂志", "克制", "冷静", "理性", "清晰", "专业", "研究", "报告", "editorial", "swiss", "calm", "clear", "research"],
        "description": "强标题层级、清楚网格、留白和细线；靠版式而不是装饰制造气质。",
        "display": "'Songti SC', 'Noto Serif SC', Georgia, serif",
        "body": "'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
        "mono": "'JetBrains Mono', 'SFMono-Regular', Consolas, monospace",
        "seed": "#1f4d46", "radius": 2, "density": "roomy", "max_colors": 5,
        "texture": "纸感底色 + 细分隔线，不使用光斑和发光",
        "motion": "120-180ms 淡入与位移 4-8px，不做弹跳",
        "avoid": ["紫蓝渐变", "三张等宽圆角卡片", "每个标题都加胶囊标签", "大面积玻璃拟态"],
    },
    "warm_organic": {
        "label": "温和自然",
        "keywords": ["温暖", "自然", "生活", "治愈", "手作", "食物", "家居", "亲子", "温和", "warm", "organic", "natural", "lifestyle"],
        "description": "暖白底、陶土/草木色、宽圆角但不夸张，照片与文字比例克制。",
        "display": "'Noto Serif SC', 'Songti SC', Georgia, serif",
        "body": "'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
        "mono": "Consolas, monospace",
        "seed": "#a4552f", "radius": 14, "density": "balanced", "max_colors": 6,
        "texture": "细腻纸纹或实拍质感，避免塑料高光",
        "motion": "180-240ms 缓动，轻微缩放不超过 1.02",
        "avoid": ["高饱和撞色", "冷紫科技渐变", "发光描边", "满屏悬浮胶囊"],
    },
    "technical_mono": {
        "label": "技术单色",
        "keywords": ["技术", "开发", "工具", "终端", "工程", "文档", "数据", "极客", "technical", "developer", "terminal", "docs", "data", "engineering"],
        "description": "单色为主 + 一个信号色，等宽字体做标签，网格和对齐优先。",
        "display": "'JetBrains Mono', Consolas, 'PingFang SC', monospace",
        "body": "'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
        "mono": "'JetBrains Mono', Consolas, monospace",
        "seed": "#1d5b8f", "radius": 4, "density": "compact", "max_colors": 4,
        "texture": "纯色面、1px 边框、代码块对比底色，不加光斑",
        "motion": "100-150ms，线性或标准缓动，避免漂浮动画",
        "avoid": ["彩虹渐变", "装饰性插图堆满首屏", "圆角 24px+", "半透明玻璃卡片"],
    },
    "luxury_minimal": {
        "label": "克制高级",
        "keywords": ["高级", "奢华", "精品", "时尚", "品牌", "极简", "黑金", "优雅", "luxury", "premium", "fashion", "minimal", "elegant"],
        "description": "大留白、细节比例、单一金属/深色强调；靠字体和裁切，不靠特效。",
        "display": "'Times New Roman', 'Noto Serif SC', serif",
        "body": "'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
        "mono": "Consolas, monospace",
        "seed": "#7a5c2e", "radius": 0, "density": "airy", "max_colors": 3,
        "texture": "纯色或低对比纹理，克制使用细金线",
        "motion": "200-280ms 慢淡入，不做弹跳与缩放",
        "avoid": ["霓虹渐变", "过多图标", "阴影堆叠", "所有卡片都悬浮"],
    },
    "playful_geometric": {
        "label": "几何趣味",
        "keywords": ["趣味", "年轻", "儿童", "活动", "游戏", "活泼", "创意", "彩色", "playful", "fun", "kids", "game", "creative"],
        "description": "一个高识别主色 + 黑白骨架，几何图形与错位排版，控制彩度数量。",
        "display": "'Arial Black', 'PingFang SC', sans-serif",
        "body": "'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif",
        "mono": "Consolas, monospace",
        "seed": "#c2412d", "radius": 10, "density": "balanced", "max_colors": 5,
        "texture": "粗颗粒、几何块面、错位标题，避免同时使用三种插画风",
        "motion": "160-220ms 带一点回弹但不超过 1 次",
        "avoid": ["所有元素都圆角", "无意义旋转", "彩色渐变文字", "五颜六色按钮"],
    },
    "brutalist_grid": {
        "label": "直白粗野",
        "keywords": ["直白", "粗野", "实验", "先锋", "硬朗", "海报", "态度", "brutalist", "bold", "raw", "poster", "experimental"],
        "description": "裸露网格、强对比黑白色块、巨大字号与硬边；信息结构一眼可见。",
        "display": "'Arial Black', Impact, 'PingFang SC', sans-serif",
        "body": "'PingFang SC', 'Microsoft YaHei', sans-serif",
        "mono": "Consolas, monospace",
        "seed": "#111111", "radius": 0, "density": "compact", "max_colors": 4,
        "texture": "纯色硬边、明显分隔线，拒绝柔光和拟物",
        "motion": "0-120ms 直接切换，不做装饰动画",
        "avoid": ["柔和投影", "胶囊按钮", "玻璃拟态", "紫蓝渐变"],
    },
}

_DIRECTION_KEYS = list(DESIGN_DIRECTIONS.keys())
_KIND_DEFAULTS = {"web": "editorial_swiss", "app": "technical_mono", "tablet": "warm_organic",
                  "poster": "brutalist_grid", "bigscreen": "technical_mono", "diagram": "technical_mono",
                  "slides": "editorial_swiss", "email": "warm_organic"}


def _tokenize(text: str) -> list[str]:
    low = (text or "").lower()
    words = re.findall(r"[a-z]+|[\u4e00-\u9fff]{1,2}", low)
    return [w for w in words if w.strip()]


def match_directions(mood: str = "", brand_words: str = "", kind: str = "web") -> list[dict[str, Any]]:
    """用 ndarray 关键词重合度对设计方向排序。"""
    query = set(_tokenize(f"{mood} {brand_words}")) | {str(kind).lower()}
    scores = np.zeros((len(_DIRECTION_KEYS),), dtype=np.float32)
    for i, key in enumerate(_DIRECTION_KEYS):
        d = DESIGN_DIRECTIONS[key]
        kws = set(_tokenize(" ".join(d["keywords"])))
        overlap = len(query & kws)
        scores[i] = overlap + (0.4 if key == _KIND_DEFAULTS.get(str(kind).lower()) else 0.0)
    order = np.argsort(-scores)
    return [{"direction": _DIRECTION_KEYS[int(i)], "score": round(float(scores[int(i)]), 3),
             "label": DESIGN_DIRECTIONS[_DIRECTION_KEYS[int(i)]]["label"]} for i in order]


def aesthetic_brief(kind: str = "web", *, mood: str = "", brand_words: str = "", audience: str = "",
                    seed_color: Optional[str] = None) -> dict[str, Any]:
    """生成可直接指导页面制作与验收的审美任务书。"""
    kind = str(kind or "web").lower()
    ranked = match_directions(mood, brand_words, kind)
    pick = ranked[0]["direction"] if ranked and ranked[0]["score"] > 0.4 else _KIND_DEFAULTS.get(kind, "editorial_swiss")
    d = DESIGN_DIRECTIONS[pick]
    pal = palette_from_seed(seed_color or d["seed"], mode="light")
    scale = type_scale()
    grid = layout_grid()
    principles = [
        f"视觉方向：{d['label']}（{pick}）。{d['description']}",
        "先排版式层级与留白，再决定装饰；每屏只保留一个视觉重点。",
        f"颜色：主色不超过 {d['max_colors']} 个；{pal['rule']}",
        f"字体：标题 {d['display']}；正文 {d['body']}；等宽 {d['mono']}。",
        f"圆角基线 {d['radius']}px，同组件一致；不要每个容器都用大圆角。",
        f"布局：12 列栅格，栏距 {grid['gutter']}px，页边距 {grid['margin']}px；窄屏改单列并保留呼吸感。",
        f"质感：{d['texture']}。",
        f"动效：{d['motion']}；尊重 prefers-reduced-motion。",
        "正文对比度至少 4.5:1；交互元素有 hover/focus/disabled 三态。",
        "空状态、加载态、错误态写具体信息与下一步，不用插画糊弄。",
    ]
    if audience:
        principles.append(f"读者/用户：{audience}；信息顺序按他们的任务路径排列。")
    checklist = [
        "首屏是否直接回答“这是什么/能做什么”？",
        "是否有紫蓝渐变、三张等大圆角卡片、满屏胶囊或玻璃拟态？",
        "字体是否 <=2 个家族、颜色是否 <= 预设数量？",
        "标题字号/正文字号/间距是否按比例阶梯？",
        "按钮与链接是否有清楚的主次和焦点态？",
        "小屏/窄屏是否仍然可读、可点？",
        "是否删除所有无信息量的装饰与空泛大词？",
    ]
    return {
        "ok": True, "version": VERSION, "kind": kind, "direction": pick, "label": d["label"],
        "description": d["description"], "ranked": ranked, "palette": pal, "type_scale": scale,
        "grid": grid, "radius": d["radius"], "density": d["density"], "max_colors": d["max_colors"],
        "typography": {"display": d["display"], "body": d["body"], "mono": d["mono"]},
        "texture": d["texture"], "motion": d["motion"], "avoid": list(d["avoid"]),
        "principles": principles, "checklist": checklist,
    }


def design_tokens_css(brief_or_direction: Any = "editorial_swiss") -> str:
    """把审美任务书或方向名转成 CSS 变量（可被模板直接引用）。"""
    if isinstance(brief_or_direction, dict):
        brief = brief_or_direction
    else:
        key = str(brief_or_direction or "editorial_swiss")
        if key not in DESIGN_DIRECTIONS:
            key = "editorial_swiss"
        brief = aesthetic_brief("web", mood=DESIGN_DIRECTIONS[key]["label"])
        brief["direction"] = key
        brief["label"] = DESIGN_DIRECTIONS[key]["label"]
        brief["palette"] = palette_from_seed(DESIGN_DIRECTIONS[key]["seed"])
        brief["radius"] = DESIGN_DIRECTIONS[key]["radius"]
        brief["typography"] = {"display": DESIGN_DIRECTIONS[key]["display"],
                               "body": DESIGN_DIRECTIONS[key]["body"],
                               "mono": DESIGN_DIRECTIONS[key]["mono"]}
    p = brief["palette"]
    ts = brief.get("type_scale") or type_scale()
    sizes = {x["name"]: x for x in ts}
    body = sizes.get("body", {"px": 16, "rem": 1.0, "line_height": 1.6})
    h1 = sizes.get("h1", {"px": 39, "rem": 2.44, "line_height": 1.1})
    lines = [
        f"/* Amika design tokens · direction={brief.get('direction', 'custom')} */",
        ":root {",
        f"  --color-bg: {p['bg']};", f"  --color-surface: {p['surface']};",
        f"  --color-text: {p['text']};", f"  --color-muted: {p['muted']};",
        f"  --color-accent: {p['accent']};", f"  --color-accent-2: {p['accent2']};",
        f"  --color-border: {p['border']};",
        f"  --font-display: {brief['typography']['display']};",
        f"  --font-body: {brief['typography']['body']};",
        f"  --font-mono: {brief['typography']['mono']};",
        f"  --font-size-body: {body['px']}px;", f"  --font-size-h1: {h1['px']}px;",
        f"  --line-height-body: {body['line_height']};", f"  --line-height-h1: {h1['line_height']};",
        f"  --radius: {int(brief.get('radius', 2))}px;",
        "  --space-1: 4px; --space-2: 8px; --space-3: 12px; --space-4: 16px;",
        "  --space-6: 24px; --space-8: 32px; --space-12: 48px; --space-16: 64px;",
        "  --content-max: 1180px;",
        "}",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- 模板味审计
_PURPLE_BLUE_RE = re.compile(r"(?:linear|radial|conic)-gradient\([^)]*"
                              r"(?:#(?:6d28d9|7c3aed|8b5cf6|a855f7|6366f1|4f46e5|3b82f6|2563eb|7dd3fc|a78bfa|818cf8|c084fc)"
                              r"|rgb\(\s*(?:99|79|124|139|168|59|37)\s*,[^)]*\))", re.I)
_BUZZ_RE = re.compile(r"(深度赋能|全方位赋能|赋能未来|一键解锁|解锁无限|革新体验|颠覆想象|极致体验|无缝连接|"
                      r"unlock the (?:full )?potential|revolutionize|seamless(?:ly)? experience|"
                      r"elevate your|next[- ]level|game[- ]changer|future of work)", re.I)


def _hex_hue(hex_color: str) -> tuple[float, float, float]:
    r, g, b = [v / 255.0 for v in _parse_hex(hex_color)]
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    return h * 360.0, s, l


def detect_template_smell(html_or_css: str) -> dict[str, Any]:
    """检测常见流水线页面特征，返回 0-100 模板味分数与逐项标记。"""
    src = str(html_or_css or "")
    low = src.lower()
    flags: list[dict[str, Any]] = []
    hexes = ["#" + h.lower() for h in _HEX_RE.findall(src)]
    hex_counts = Counter(hexes)
    unique_colors = len(hex_counts)

    grad_count = len(re.findall(r"(?:linear|radial|conic)-gradient\(", low))
    purple_grad = len(_PURPLE_BLUE_RE.findall(src))
    purple_blue_colors = 0
    for h, _ in hex_counts.most_common():
        try:
            hue, sat, lum = _hex_hue(h)
        except ValueError:
            continue
        if sat >= 0.35 and 225 <= hue <= 290:
            purple_blue_colors += 1
    if purple_grad or (purple_blue_colors >= 2 and grad_count):
        flags.append({"id": "purple_blue_gradient", "severity": 3, "count": max(purple_grad, 1),
                      "message": "检测到紫蓝渐变/紫蓝主色组合，属于典型模板感来源；改用单一种子色与中性底色。",
                      "fix": "保留一个主色，背景用暖白/中性深色，层次靠排版与边框。"})

    card_count = len(re.findall(r"class\s*=\s*[\"'][^\"']*\bcard\b", low))
    grid3 = len(re.findall(r"grid-template-columns\s*:\s*repeat\(\s*3\s*,", low))
    if (grid3 and card_count >= 3) or card_count >= 4:
        flags.append({"id": "card_grid", "severity": 2, "count": max(card_count, grid3),
                      "message": "多张等大同构卡片平铺，信息主次被抹平。",
                      "fix": "改成主次布局（一大两小/列表/对比表），或合并为连续内容块。"})

    radii = [float(x) for x in re.findall(r"border-radius\s*:\s*(\d+(?:\.\d+)?)px", low)]
    big_radii = sum(1 for r in radii if r >= 22)
    pill_count = len(re.findall(r"border-radius\s*:\s*(?:999|9999|50)(?:px|%)", low))
    if big_radii >= 4 or pill_count >= 4:
        flags.append({"id": "excessive_radius", "severity": 2, "count": big_radii + pill_count,
                      "message": "大圆角/胶囊过多，界面显得像通用组件库拼接。",
                      "fix": "统一一个克制圆角基线（0/2/4/8/14px），按钮与卡片不要都用胶囊。"})

    emoji_in_ui = len(re.findall(r">\s*[\U0001F300-\U0001FAFF\u2600-\u27BF]", src))
    if emoji_in_ui >= 3:
        flags.append({"id": "emoji_icons", "severity": 2, "count": emoji_in_ui,
                      "message": "表情符号被当成功能图标使用，风格不统一。",
                      "fix": "用一套线性图标的 SVG，或直接删除无信息量图标。"})

    buzz = _BUZZ_RE.findall(src)
    if len(buzz) >= 2:
        flags.append({"id": "hype_copy", "severity": 2, "count": len(buzz),
                      "message": "出现多处空洞大词/口号式文案。", "fix": "改成具体对象、动作与可验证结果。"})

    blur = len(re.findall(r"backdrop-filter\s*:\s*[^;\"']*blur\(", low))
    if blur >= 2 or ("backdrop-filter" in low and "rgba(255" in low and card_count >= 3):
        flags.append({"id": "glassmorphism", "severity": 2, "count": max(1, blur),
                      "message": "玻璃拟态/毛玻璃叠卡片过多，容易落入通用模板感。",
                      "fix": "改用实色面与 1px 边框；最多保留一处半透明层级。"})

    centered_hero = bool(re.search(r"text-align\s*:\s*center", low) and
                         re.search(r"min-height\s*:\s*(?:100vh|100dvh|80vh)", low) and grad_count)
    if centered_hero:
        flags.append({"id": "generic_centered_hero", "severity": 2, "count": 1,
                      "message": "居中大渐变首屏 + 口号标题，是典型模板首屏。",
                      "fix": "改成左对齐信息首屏：明确标题 + 一句价值 + 具体证据/操作。"})

    # 字号种类过多或过少
    font_sizes = {round(float(x), 1) for x in re.findall(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", low)}
    if len(font_sizes) >= 8:
        flags.append({"id": "font_size_chaos", "severity": 1, "count": len(font_sizes),
                      "message": "字号种类超过 7 个，层级失控。", "fix": "收敛到 4-6 个字号，按几何阶梯设置。"})

    # 阴影过多
    shadows = len(re.findall(r"box-shadow\s*:", low))
    if shadows >= 4:
        flags.append({"id": "shadow_noise", "severity": 1, "count": shadows,
                      "message": "阴影层数过多，视觉噪声大。", "fix": "最多保留两级阴影；静态层级优先用边框与底色。"})

    # 颜色过多
    if unique_colors >= 10:
        flags.append({"id": "color_sprawl", "severity": 1, "count": unique_colors,
                      "message": f"页面出现 {unique_colors} 种颜色，主色不明确。",
                      "fix": "收敛到一个种子色 + 中性色阶；状态色只用于状态。"})

    # ndarray 加权评分
    weights = np.asarray([0.0, 18.0, 16.0, 13.0, 10.0, 12.0, 12.0, 11.0, 8.0, 6.0, 6.0], dtype=np.float32)
    feats = np.asarray([0.0,
                        1.0 if any(f["id"] == "purple_blue_gradient" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "card_grid" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "excessive_radius" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "emoji_icons" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "hype_copy" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "glassmorphism" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "generic_centered_hero" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "font_size_chaos" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "shadow_noise" for f in flags) else 0.0,
                        1.0 if any(f["id"] == "color_sprawl" for f in flags) else 0.0], dtype=np.float32)
    score = float(np.clip(float(np.dot(weights, feats)), 0.0, 100.0))
    level = "distinct" if score < 25 else ("borderline" if score < 50 else "template")
    metrics = {
        "gradients": grad_count, "purple_blue_gradients": purple_grad,
        "purple_blue_colors": purple_blue_colors, "unique_colors": unique_colors,
        "cards": card_count, "three_col_grids": grid3, "pill_radii": pill_count,
        "big_radii": big_radii, "emoji": emoji_in_ui, "buzzwords": len(buzz),
        "blur_layers": blur, "font_sizes": len(font_sizes), "box_shadows": shadows,
    }
    return {"ok": True, "version": VERSION, "score": round(score, 1), "level": level,
            "flags": flags, "metrics": metrics,
            "suggestions": [f["fix"] for f in flags] or ["未发现明显模板化特征；继续检查对齐、对比度与状态设计。"]}


def audit_design(html: str, brief: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """综合模板味检测 + 与审美任务书的一致性检查。"""
    smell = detect_template_smell(html)
    passes = []
    fails = list(smell["flags"])
    if brief:
        p = brief.get("palette") or {}
        max_colors = int(brief.get("max_colors") or 5)
        if smell["metrics"]["unique_colors"] > max_colors + 2:
            fails.append({"id": "palette_drift", "severity": 1,
                          "message": f"颜色数 {smell['metrics']['unique_colors']} 超过任务书上界（约 {max_colors}）。",
                          "fix": "回到任务书的主色与中性色阶，状态色单独定义。"})
        else:
            passes.append("颜色数量符合任务书范围")
        low = str(html).lower()
        display_font = str((brief.get("typography") or {}).get("display") or "").split(",")[0].strip("'\" ").lower()
        if display_font and display_font in low:
            passes.append("标题字体与任务书一致")
        if str(brief.get("direction") or "") in ("editorial_swiss", "technical_mono", "luxury_minimal", "brutalist_grid"):
            if smell["metrics"]["big_radii"] > 2:
                fails.append({"id": "radius_mismatch", "severity": 1,
                              "message": "任务书要求克制圆角，但页面存在多个大圆角容器。",
                              "fix": f"把圆角收回到 {brief.get('radius', 2)}px 基线。"})
            else:
                passes.append("圆角使用符合方向约束")
    # 重算分数
    if fails:
        extra = np.asarray([8.0 if f.get("severity", 1) >= 2 else 4.0 for f in fails if f["id"] in ("palette_drift", "radius_mismatch")],
                           dtype=np.float32)
        score = float(np.clip(smell["score"] + float(extra.sum()), 0.0, 100.0))
    else:
        score = smell["score"]
    return {"ok": True, "version": VERSION, "score": round(score, 1),
            "level": "distinct" if score < 25 else ("borderline" if score < 50 else "template"),
            "flags": fails, "metrics": smell["metrics"], "passes": passes,
            "suggestions": [f["fix"] for f in fails] or smell["suggestions"]}


def status() -> dict[str, Any]:
    return {
        "ok": True, "version": VERSION, "module": "amika_ng.selfmodel.design_taste_toolbox",
        "directions": list(DESIGN_DIRECTIONS.keys()),
        "capabilities": ["aesthetic_brief", "palette_from_seed", "type_scale", "layout_grid",
                         "design_tokens_css", "detect_template_smell", "audit_design"],
    }