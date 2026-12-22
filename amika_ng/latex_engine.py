"""Amika 自研 LaTeX 排版引擎（0.21.0）：参考 LaTeX 数学排版思想，纯 Python 标准库原创实现。

不依赖 TeX Live / KaTeX / MathJax / 任何第三方库，提供：
  * render_math_svg(tex)        — 把 LaTeX 数学公式编译成矢量 SVG（分式、上下标、根号、求和/积分、
                                  希腊字母、矩阵/分段函数、文本、常用运算符与关系符）
  * render_document_html(src)   — 编译 LaTeX 子集文档或 Markdown + LaTeX 数学 为独立 HTML
                                  （标题/作者/章节/粗体/斜体/列表/代码块/表格/公式）
  * compile_document(...)       — 编译并落盘（HTML / SVG）
  * demo()                      — 生成演示公式与演示文档

支持范围（自研子集，非 100% TeX 兼容）：\\frac \\sqrt[n]{} _ ^ \\sum \\prod \\int \\lim
\\left...\\right \\text{} \\mathrm{} \\mathbf{} 希腊字母与常用符号；matrix/pmatrix/bmatrix/vmatrix/cases；
文档环境 equation/align/itemize/enumerate/center/quote/tabular 与常用文本命令。
"""
from __future__ import annotations

import html as html_lib
import re
import unicodedata
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------- 符号表
GREEK = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "varpi": "ϖ", "rho": "ρ",
    "varrho": "ϱ", "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ", "phi": "φ",
    "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π",
    "Sigma": "Σ", "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
}
SYMBOLS = {
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "ast": "∗", "star": "⋆",
    "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠", "approx": "≈",
    "equiv": "≡", "sim": "∼", "cong": "≅", "propto": "∝", "ll": "≪", "gg": "≫",
    "infty": "∞", "partial": "∂", "nabla": "∇", "hbar": "ℏ", "ell": "ℓ",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔", "Rightarrow": "⇒",
    "Leftarrow": "⇐", "Leftrightarrow": "⇔", "mapsto": "↦", "uparrow": "↑", "downarrow": "↓",
    "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "supset": "⊃", "supseteq": "⊇",
    "cup": "∪", "cap": "∩", "setminus": "∖", "emptyset": "∅", "varnothing": "∅",
    "forall": "∀", "exists": "∃", "neg": "¬", "land": "∧", "lor": "∨", "oplus": "⊕", "otimes": "⊗",
    "cdots": "⋯", "ldots": "…", "dots": "…", "vdots": "⋮", "ddots": "⋱",
    "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "angle": "∠", "perp": "⊥", "parallel": "∥", "degree": "°", "prime": "′", "triangle": "△",
    "therefore": "∴", "because": "∵", "aleph": "ℵ", "Re": "ℜ", "Im": "ℑ",
}
FUNCTIONS = ("sin", "cos", "tan", "cot", "sec", "csc", "arcsin", "arccos", "arctan", "sinh", "cosh",
             "tanh", "log", "ln", "lg", "exp", "lim", "max", "min", "sup", "inf", "det", "dim",
             "ker", "arg", "deg", "gcd", "Pr", "bmod", "mod")
BIG_OPS = {"sum": "∑", "prod": "∏", "coprod": "∐", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮",
           "bigcup": "⋃", "bigcap": "⋂"}
SPACES = {",": 0.17, ":": 0.22, ";": 0.28, "!": -0.17, " ": 0.25, "quad": 1.0, "qquad": 2.0, "enspace": 0.5}
BINARY_CHARS = set("+-±∓×÷·∗")
REL_CHARS = set("=<>≤≥≠≈≡∼≅∝→←↔⇒⇐⇔↦∈∉⊂⊆⊃⊇∪∩")
OPEN_CHARS = set("([{⟨⌊⌈")
CLOSE_CHARS = set(")]}⟩⌋⌉")


def _esc(s: str) -> str:
    return html_lib.escape(str(s), quote=True)


_RTL_RANGES = ((0x0590, 0x05FF), (0x0600, 0x06FF), (0x0700, 0x074F), (0x0750, 0x077F),
               (0x08A0, 0x08FF), (0xFB1D, 0xFB4F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))


def is_rtl_char(ch: str) -> bool:
    o = ord(ch)
    return any(a <= o <= b for a, b in _RTL_RANGES)


def rtl_ratio(text: str) -> float:
    rtl = ltr = 0
    for ch in str(text or ""):
        if ch.isspace() or ch.isdigit() or ch in ".,;:!?()[]{}<>+-=/*\"'`~@#$%^&_|\\":
            continue
        if is_rtl_char(ch):
            rtl += 1
        elif ch.isalpha():
            ltr += 1
    return rtl / max(1, rtl + ltr)


def detect_text_scripts(text: str) -> list[str]:
    try:
        from .vision_engine import detect_scripts
        return detect_scripts(text)
    except Exception:
        return []


def _char_factor(ch: str) -> float:
    if not ch:
        return 0.0
    # 组合变音符/阿拉伯元音符号/天城文元音符号不占宽度（多语言排版）
    if unicodedata.combining(ch) or ch in "\u200b\u200c\u200d\ufe0e\ufe0f":
        return 0.0
    cat = unicodedata.category(ch)
    if cat.startswith("M"):
        return 0.0
    if ord(ch) > 0x2E7F or unicodedata.east_asian_width(ch) in ("W", "F") or ord(ch) >= 0x1F000:
        return 1.0
    if ch in "ijlI.,;:|!'`":
        return 0.28
    if ch in "ft()[]{}/\\":
        return 0.38
    if 0x0600 <= ord(ch) <= 0x06FF or 0x0590 <= ord(ch) <= 0x05FF or 0x0900 <= ord(ch) <= 0x097F \
            or 0x0E00 <= ord(ch) <= 0x0E7F:
        return 0.5
    if ch.isupper():
        return 0.68
    if ch.isdigit():
        return 0.55
    if ch in "+-<>=~±×÷":
        return 0.66
    if ch == " ":
        return 0.3
    return 0.55


# ---------------------------------------------------------------------------- 词法 / 语法
def _tokenize_math(src: str) -> list[tuple[str, str]]:
    s = str(src or "")
    out: list[tuple[str, str]] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 >= n:
                break
            j = i + 1
            if s[j].isalpha():
                k = j
                while k < n and s[k].isalpha():
                    k += 1
                name = s[j:k]
                while k < n and s[k].isspace():
                    k += 1
                out.append(("cmd", name))
                i = k
            else:
                out.append(("cmd", s[j]))
                i = j + 1
        elif c == "{":
            out.append(("lbrace", c)); i += 1
        elif c == "}":
            out.append(("rbrace", c)); i += 1
        elif c.isspace():
            out.append(("space", " ")); i += 1
        elif c in "^_&":
            out.append((c, c)); i += 1
        else:
            out.append(("char", c)); i += 1
    return out


def _tokens_to_text(tokens: list[tuple[str, str]]) -> str:
    parts = []
    for typ, val in tokens:
        if typ == "space":
            parts.append(" ")
        elif typ == "char":
            parts.append(val)
        elif typ == "cmd":
            if val in SYMBOLS:
                parts.append(SYMBOLS[val])
            elif val in GREEK:
                parts.append(GREEK[val])
            elif val in ("{", "}", "%", "_", "&", "#", "$"):
                parts.append(val)
            else:
                parts.append(val)
        elif typ == "lbrace":
            parts.append("{")
        elif typ == "rbrace":
            parts.append("}")
        else:
            parts.append(val)
    return "".join(parts)


# ---------------------------------------------------------------------------- 布局盒
class Box:
    w = 0.0
    a = 0.0
    d = 0.0

    def draw(self, x: float, y: float, out: list, fs: float, color: str) -> None:
        pass


class HBox(Box):
    def __init__(self, children: list, w: float, a: float, d: float):
        self.children = children
        self.w, self.a, self.d = w, a, d

    def draw(self, x, y, out, fs, color):
        for bx, off in self.children:
            bx.draw(x + off, y, out, fs, color)


class SpaceBox(Box):
    def __init__(self, w: float):
        self.w = w
        self.a = 0.0
        self.d = 0.0


class TextBox(Box):
    def __init__(self, text: str, fs: float, *, italic=False, upright=False, bold=False, math=True):
        self.text = text
        self.italic = italic
        self.upright = upright
        self.bold = bold
        self.math = math
        self.w = sum(_char_factor(ch) for ch in text) * fs
        self.a = (0.74 if not upright else 0.78) * fs
        self.d = 0.22 * fs

    def draw(self, x, y, out, fs, color):
        fam = ("'Cambria Math','STIX Two Math','Noto Serif','Noto Sans Math','Noto Sans CJK SC',"
               "'Noto Sans Arabic','Noto Naskh Arabic','Noto Sans Hebrew','Noto Sans Devanagari',"
               "'Noto Sans Thai','Noto Sans','DejaVu Serif',serif" if self.math
               else "'Segoe UI','Noto Sans','Noto Sans CJK SC','Noto Sans Arabic','Noto Sans Hebrew',"
                    "'Noto Sans Devanagari','Noto Sans Thai','PingFang SC','Microsoft YaHei',sans-serif")
        style = "italic" if self.italic else "normal"
        weight = "700" if self.bold else "400"
        rtl = rtl_ratio(self.text) > 0.35
        direction = ' direction="rtl" unicode-bidi="plaintext"' if rtl else ' unicode-bidi="plaintext"'
        out.append(
            f'<text x="{x:.2f}" y="{y:.2f}" font-family="{fam}" font-size="{fs:.2f}" '
            f'font-style="{style}" font-weight="{weight}" fill="{color}"{direction}>{_esc(self.text)}</text>'
        )


class OpTextBox(TextBox):
    """带左右间距的运算符 / 关系符。"""
    def __init__(self, text, fs, kind):
        super().__init__(text, fs, italic=False, upright=True, math=True)
        pad = fs * (0.18 if kind == "bin" else 0.24 if kind == "rel" else 0.05)
        self.pad = pad
        self.w += 2 * pad

    def draw(self, x, y, out, fs, color):
        super().draw(x + self.pad, y, out, fs, color)


class FractionBox(Box):
    def __init__(self, num: Box, den: Box, fs: float):
        self.num, self.den = num, den
        self.fs = fs
        self.pad = fs * 0.16
        self.axis = fs * 0.28
        self.gap = fs * 0.16
        self.w = max(num.w, den.w) + 2 * self.pad
        num_base = -self.axis - self.gap - num.d
        den_base = -self.axis + self.gap + den.a
        self.num_base, self.den_base = num_base, den_base
        self.a = max(0.0, -(num_base - num.a))
        self.d = max(0.0, den_base + den.d)

    def draw(self, x, y, out, fs, color):
        cw = self.w
        nu_x = x + (cw - self.num.w) / 2
        de_x = x + (cw - self.den.w) / 2
        self.num.draw(nu_x, y + self.num_base, out, fs, color)
        self.den.draw(de_x, y + self.den_base, out, fs, color)
        bar_y = y - self.axis
        sw = max(1.1, fs * 0.055)
        out.append(f'<line x1="{x + self.pad * 0.3:.2f}" y1="{bar_y:.2f}" x2="{x + cw - self.pad * 0.3:.2f}" '
                   f'y2="{bar_y:.2f}" stroke="{color}" stroke-width="{sw:.2f}" stroke-linecap="round"/>')


class ScriptBox(Box):
    def __init__(self, base: Box, sup: Optional[Box], sub: Optional[Box], fs: float):
        self.base, self.sup, self.sub = base, sup, sub
        self.fs = fs
        self.script_fs = fs * 0.66
        sup_shift = -fs * 0.42
        sub_shift = fs * 0.22
        if isinstance(base, BigOpBox):
            sup_shift = -base.a * 0.55 - fs * 0.12
            sub_shift = base.d * 0.45 + fs * 0.15
        self.sup_shift, self.sub_shift = sup_shift, sub_shift
        sw = max(sup.w if sup else 0.0, sub.w if sub else 0.0)
        self.sw = sw
        self.w = base.w + (sw + fs * 0.04 if (sup or sub) else 0.0)
        a = base.a
        if sup:
            a = max(a, -(sup_shift - sup.a))
        if sub:
            a = max(a, -(sub_shift - sub.a))
        d = base.d
        if sub:
            d = max(d, sub_shift + sub.d)
        if sup:
            d = max(d, sup_shift + sup.d)
        self.a, self.d = a, d

    def draw(self, x, y, out, fs, color):
        self.base.draw(x, y, out, fs, color)
        sx = x + self.base.w + fs * 0.02
        if self.sup:
            self.sup.draw(sx, y + self.sup_shift, out, self.script_fs, color)
        if self.sub:
            self.sub.draw(sx, y + self.sub_shift, out, self.script_fs, color)


class SqrtBox(Box):
    def __init__(self, body: Box, index: Optional[Box], fs: float):
        self.body, self.index = body, index
        self.fs = fs
        self.rad_w = fs * 0.72
        self.idx_w = (index.w + fs * 0.08) if index else 0.0
        self.top_pad = fs * 0.2
        self.w = self.idx_w + self.rad_w + body.w + fs * 0.16
        self.a = body.a + self.top_pad
        self.d = body.d + fs * 0.08

    def draw(self, x, y, out, fs, color):
        base_y = y + fs * 0.08
        top = base_y - self.body.a - self.top_pad * 0.55
        bottom = base_y + self.body.d + fs * 0.02
        rx = x + self.idx_w
        rw = self.rad_w
        midy = bottom - (bottom - top) * 0.42
        path = (f"M {rx + rw * 0.02:.2f} {midy + (bottom - midy) * 0.15:.2f} "
                f"L {rx + rw * 0.2:.2f} {midy - (midy - top) * 0.12:.2f} "
                f"L {rx + rw * 0.44:.2f} {bottom:.2f} "
                f"L {rx + rw:.2f} {top:.2f} "
                f"L {x + self.w:.2f} {top:.2f}")
        sw = max(1.2, fs * 0.065)
        out.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{sw:.2f}" '
                   f'stroke-linejoin="round" stroke-linecap="round"/>')
        self.body.draw(rx + rw + fs * 0.02, base_y, out, fs, color)
        if self.index:
            self.index.draw(x + fs * 0.05, y - fs * 0.35, out, fs * 0.55, color)


class BigOpBox(Box):
    def __init__(self, symbol: str, fs: float, limits: bool = True):
        self.symbol = symbol
        self.limits = limits
        self._glyph = TextBox(symbol, fs * 1.45, upright=True, math=True)
        self.w = self._glyph.w
        self.a = self._glyph.a * 1.02
        self.d = self._glyph.d * 1.7

    def draw(self, x, y, out, fs, color):
        self._glyph.draw(x, y + self.d * 0.18, out, fs, color)


class BigOpLimitsBox(Box):
    """\\sum / \\prod 等带上下限（上方 sup / 下方 sub）。"""
    def __init__(self, op: BigOpBox, sup: Optional[Box], sub: Optional[Box], fs: float):
        self.op, self.sup, self.sub = op, sup, sub
        self.fs = fs
        sf = fs * 0.68
        sw = max(sup.w if sup else 0.0, sub.w if sub else 0.0)
        self.w = max(op.w, sw) + fs * 0.06
        self.sup_off = -(op.a + (sup.d if sup else 0) + fs * 0.12)
        self.sub_off = op.d + (sub.a if sub else 0) + fs * 0.12
        self.a = op.a + ((sup.a + sup.d + fs * 0.12) if sup else 0.0)
        self.d = op.d + ((sub.a + sub.d + fs * 0.12) if sub else 0.0)
        self.sf = sf

    def draw(self, x, y, out, fs, color):
        self.op.draw(x + (self.w - self.op.w) / 2, y, out, fs, color)
        if self.sup:
            self.sup.draw(x + (self.w - self.sup.w) / 2, y - self.op.a - fs * 0.12, out, self.sf, color)
        if self.sub:
            self.sub.draw(x + (self.w - self.sub.w) / 2, y + self.op.d + fs * 0.12 + self.sub.a, out, self.sf, color)


class MatrixBox(Box):
    def __init__(self, rows: list[list[Box]], env: str, fs: float):
        self.rows, self.env, self.fs = rows, env, fs
        ncols = max((len(r) for r in rows), default=0)
        self.ncols = ncols
        colw = [0.0] * ncols
        rowa = [0.0] * len(rows)
        rowd = [0.0] * len(rows)
        for i, r in enumerate(rows):
            for j, b in enumerate(r):
                colw[j] = max(colw[j], b.w)
                rowa[i] = max(rowa[i], b.a)
                rowd[i] = max(rowd[i], b.d)
        self.colw, self.rowa, self.rowd = colw, rowa, rowd
        self.colgap = fs * 0.55
        self.rowgap = fs * 0.35
        self.content_w = sum(colw) + self.colgap * max(0, ncols - 1)
        self.bracket_w = fs * 0.46
        self.w = self.content_w + 2 * self.bracket_w + fs * 0.2
        content_h = sum(rowa[i] + rowd[i] for i in range(len(rows))) + self.rowgap * max(0, len(rows) - 1)
        mid = content_h * 0.5
        self.a = mid + fs * 0.18
        self.d = mid + fs * 0.18
        self.content_h = content_h

    def _xcol(self, j):
        return self.bracket_w + sum(self.colw[:j]) + self.colgap * j

    def draw(self, x, y, out, fs, color):
        top = y - self.a + fs * 0.18
        cur = top
        for i, r in enumerate(self.rows):
            base = cur + self.rowa[i]
            for j, b in enumerate(r):
                cx = x + self._xcol(j) + (self.colw[j] - b.w) / 2
                b.draw(cx, base, out, fs, color)
            cur += self.rowa[i] + self.rowd[i] + self.rowgap
        env = self.env.replace("*", "")
        sw = max(1.2, fs * 0.06)
        bx = x + fs * 0.03
        brx = x + self.w - fs * 0.55
        if env in ("pmatrix", "matrix", "bmatrix", "vmatrix", "Vmatrix", "cases"):
            left, right = {"pmatrix": ("(", ")"), "bmatrix": ("[", "]"), "vmatrix": ("|", "|"),
                           "Vmatrix": ("‖", "‖"), "cases": ("{", ""), "matrix": ("", "")}[env]
            if left:
                out.append(f'<text x="{bx:.2f}" y="{cur - self.fs * 0.05:.2f}" font-size="{self.content_h + self.fs * 0.35:.1f}" '
                           f'font-family="\'Cambria Math\',\'Times New Roman\',serif" fill="{color}">{_esc(left)}</text>')
                # 将大括号/圆括号改为矢量路径，避免字体基线偏移
                out.pop()
                h = self.content_h + fs * 0.12
                top2, bot2 = y - self.a + fs * 0.06, y + self.d - fs * 0.06
                if left == "(":
                    out.append(f'<path d="M {bx + self.bracket_w * 0.75:.2f} {top2:.2f} '
                               f'Q {bx - self.bracket_w * 0.15:.2f} {y:.2f} {bx + self.bracket_w * 0.75:.2f} {bot2:.2f}" '
                               f'fill="none" stroke="{color}" stroke-width="{sw:.2f}"/>')
                elif left == "[":
                    out.append(f'<path d="M {bx + self.bracket_w * 0.8:.2f} {top2:.2f} L {bx + self.bracket_w * 0.15:.2f} {top2:.2f} '
                               f'L {bx + self.bracket_w * 0.15:.2f} {bot2:.2f} L {bx + self.bracket_w * 0.8:.2f} {bot2:.2f}" '
                               f'fill="none" stroke="{color}" stroke-width="{sw:.2f}"/>')
                elif left == "|":
                    out.append(f'<line x1="{bx + self.bracket_w * 0.4:.2f}" y1="{top2:.2f}" x2="{bx + self.bracket_w * 0.4:.2f}" '
                               f'y2="{bot2:.2f}" stroke="{color}" stroke-width="{sw:.2f}"/>')
                elif left == "{":
                    out.append(f'<path d="M {bx + self.bracket_w * 0.75:.2f} {top2:.2f} '
                               f'Q {bx + self.bracket_w * 0.25:.2f} {top2:.2f} {bx + self.bracket_w * 0.45:.2f} {y:.2f} '
                               f'Q {bx + self.bracket_w * 0.25:.2f} {bot2:.2f} {bx + self.bracket_w * 0.75:.2f} {bot2:.2f}" '
                               f'fill="none" stroke="{color}" stroke-width="{sw:.2f}"/>')
            if right:
                if right == ")":
                    out.append(f'<path d="M {brx + self.bracket_w * 0.25:.2f} {top2:.2f} '
                               f'Q {brx + self.bracket_w * 1.15:.2f} {y:.2f} {brx + self.bracket_w * 0.25:.2f} {bot2:.2f}" '
                               f'fill="none" stroke="{color}" stroke-width="{sw:.2f}"/>')
                elif right == "]":
                    out.append(f'<path d="M {brx + self.bracket_w * 0.2:.2f} {top2:.2f} L {brx + self.bracket_w * 0.85:.2f} {top2:.2f} '
                               f'L {brx + self.bracket_w * 0.85:.2f} {bot2:.2f} L {brx + self.bracket_w * 0.2:.2f} {bot2:.2f}" '
                               f'fill="none" stroke="{color}" stroke-width="{sw:.2f}"/>')
                elif right == "|":
                    out.append(f'<line x1="{brx + self.bracket_w * 0.6:.2f}" y1="{top2:.2f}" x2="{brx + self.bracket_w * 0.6:.2f}" '
                               f'y2="{bot2:.2f}" stroke="{color}" stroke-width="{sw:.2f}"/>')
        else:
            out.append(f'<line x1="{bx:.2f}" y1="{top:.2f}" x2="{bx:.2f}" y2="{cur:.2f}" stroke="{color}" stroke-width="{sw:.2f}"/>')
            out.append(f'<line x1="{brx:.2f}" y1="{top:.2f}" x2="{brx:.2f}" y2="{cur:.2f}" stroke="{color}" stroke-width="{sw:.2f}"/>')


# ---------------------------------------------------------------------------- 语法节点
class Node:
    def build(self, fs: float) -> Box:
        raise NotImplementedError


class RowNode(Node):
    def __init__(self, children):
        self.children = children

    def build(self, fs):
        boxes = [c.build(fs) for c in self.children if c is not None]
        boxes = [b for b in boxes if b is not None]
        if not boxes:
            return SpaceBox(0.0)
        w = sum(b.w for b in boxes)
        a = max(b.a for b in boxes)
        d = max(b.d for b in boxes)
        if len(boxes) == 1:
            return boxes[0]
        children, off = [], 0.0
        for b in boxes:
            children.append((b, off))
            off += b.w
        return HBox(children, w, a, d)


class CharNode(Node):
    def __init__(self, ch, kind="ord"):
        self.ch, self.kind = ch, kind

    def build(self, fs):
        if self.kind == "space":
            return SpaceBox(fs * _char_factor(" "))
        if self.kind in ("bin", "rel"):
            return OpTextBox(self.ch, fs, self.kind)
        return TextBox(self.ch, fs, italic=(self.kind == "var"), upright=(self.kind != "var"))


class TextNode(Node):
    def __init__(self, text, *, upright=True, bold=False):
        self.text, self.upright, self.bold = text, upright, bold

    def build(self, fs):
        return TextBox(self.text, fs, italic=False, upright=self.upright, bold=self.bold, math=False)


class SpaceNode(Node):
    def __init__(self, ems: float):
        self.ems = ems

    def build(self, fs):
        return SpaceBox(self.ems * fs)


class FracNode(Node):
    def __init__(self, num, den):
        self.num, self.den = num, den

    def build(self, fs):
        return FractionBox(self.num.build(fs * 0.93), self.den.build(fs * 0.93), fs)


class SqrtNode(Node):
    def __init__(self, body, index=None):
        self.body, self.index = body, index

    def build(self, fs):
        return SqrtBox(self.body.build(fs), self.index.build(fs * 0.6) if self.index else None, fs)


class ScriptNode(Node):
    def __init__(self, base, sup=None, sub=None):
        self.base, self.sup, self.sub = base, sup, sub

    def build(self, fs):
        base_box = self.base.build(fs)
        sup = self.sup.build(fs * 0.66) if self.sup else None
        sub = self.sub.build(fs * 0.66) if self.sub else None
        if isinstance(base_box, BigOpBox):
            if base_box.limits:
                return BigOpLimitsBox(base_box, sup, sub, fs)
        return ScriptBox(base_box, sup, sub, fs)


class BigOpNode(Node):
    def __init__(self, symbol, limits=True):
        self.symbol, self.limits = symbol, limits

    def build(self, fs):
        return BigOpBox(self.symbol, fs, self.limits)


class MatrixNode(Node):
    def __init__(self, rows, env):
        self.rows, self.env = rows, env

    def build(self, fs):
        built = [[c.build(fs) for c in row] for row in self.rows]
        return MatrixBox(built, self.env, fs)


# ---------------------------------------------------------------------------- 解析器
class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]):
        self.tokens = tokens
        self.pos = 0

    def peek(self, skip: bool = True):
        if skip:
            while self.pos < len(self.tokens) and self.tokens[self.pos][0] == "space":
                self.pos += 1
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def next(self):
        tok = self.tokens[self.pos] if self.pos < len(self.tokens) else None
        self.pos += 1
        return tok

    def parse_seq(self, stop_rbrace: bool = False):
        nodes = []
        while self.pos < len(self.tokens):
            tok = self.peek()
            if tok is None:
                break
            if stop_rbrace and tok[0] == "rbrace":
                self.next()
                break
            if tok[0] == "rbrace":
                break
            if tok[0] == "cmd" and tok[1] == "end":
                break
            if tok[0] == "char" and tok[1] == "&":
                break
            if tok[0] == "cmd" and tok[1] == "\\":
                break
            node = self.parse_scripted()
            if node is not None:
                nodes.append(node)
        return RowNode(nodes)

    def parse_scripted(self):
        base = self.parse_atom()
        sup = sub = None
        while True:
            tok = self.peek()
            if tok is None or tok[0] not in ("^", "_"):
                break
            self.next()
            arg = self.parse_arg()
            if tok[0] == "^":
                sup = arg
            else:
                sub = arg
        if sup is not None or sub is not None:
            return ScriptNode(base, sup, sub)
        return base

    def parse_arg(self):
        tok = self.peek()
        if tok is None:
            return CharNode("")
        if tok[0] == "lbrace":
            self.next()
            return self.parse_seq(stop_rbrace=True)
        return self.parse_atom()

    def read_group_tokens(self) -> list[tuple[str, str]]:
        tok = self.peek()
        if tok is None or tok[0] != "lbrace":
            t = self.next()
            return [t] if t else []
        self.next()
        depth = 1
        out = []
        while self.pos < len(self.tokens):
            typ, val = self.tokens[self.pos]
            self.pos += 1
            if typ == "lbrace":
                depth += 1
                out.append((typ, val))
            elif typ == "rbrace":
                depth -= 1
                if depth == 0:
                    break
                out.append((typ, val))
            else:
                out.append((typ, val))
        return out

    def parse_atom(self):
        tok = self.peek()
        if tok is None:
            return CharNode("")
        typ, val = tok
        if typ == "lbrace":
            self.next()
            return self.parse_seq(stop_rbrace=True)
        if typ == "char":
            self.next()
            ch = val
            if ch in BINARY_CHARS:
                return CharNode(ch, "bin")
            if ch in REL_CHARS:
                return CharNode(ch, "rel")
            if ch.isalpha():
                return CharNode(ch, "var")
            if ch.isdigit() or ch == ".":
                return CharNode(ch, "num")
            if ch in ",;:":
                return CharNode(ch, "punct")
            if ch in OPEN_CHARS or ch in CLOSE_CHARS:
                return CharNode(ch, "ord")
            if ch in ("~", " "):
                return SpaceNode(0.25)
            if ch in ("&",):
                return SpaceNode(0.3)
            return CharNode(ch, "ord")
        if typ == "space":
            self.next()
            return SpaceNode(0.25)
        if typ in ("^", "_"):
            self.next()
            return CharNode(val, "ord")
        if typ == "rbrace":
            self.next()
            return None
        if typ != "cmd":
            self.next()
            return CharNode(str(val))
        # command
        self.next()
        name = val
        if name in ("frac", "dfrac", "tfrac", "cfrac"):
            num = self.parse_arg()
            den = self.parse_arg()
            return FracNode(num, den)
        if name == "sqrt":
            idx = None
            t = self.peek()
            if t and t[0] == "char" and t[1] == "[":
                self.next()
                idx_tokens = []
                depth = 0
                while self.pos < len(self.tokens):
                    tt = self.tokens[self.pos]
                    if tt[0] == "char" and tt[1] == "[":
                        depth += 1
                    elif tt[0] == "char" and tt[1] == "]":
                        if depth == 0:
                            self.pos += 1
                            break
                        depth -= 1
                    idx_tokens.append(tt)
                    self.pos += 1
                idx = _Parser(idx_tokens).parse_seq()
            body = self.parse_arg()
            return SqrtNode(body, idx)
        if name in ("text", "textrm", "mbox", "operatorname"):
            raw = _tokens_to_text(self.read_group_tokens())
            return TextNode(raw, upright=True)
        if name in ("mathrm", "mathsf", "mathtt"):
            raw = _tokens_to_text(self.read_group_tokens())
            return TextNode(raw, upright=True)
        if name == "mathbf":
            raw = _tokens_to_text(self.read_group_tokens())
            return TextNode(raw, upright=True, bold=True)
        if name in ("left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr"):
            nxt = self.peek()
            if nxt is None:
                return SpaceNode(0.0)
            if nxt[0] == "char":
                self.next()
                if nxt[1] == ".":
                    return SpaceNode(0.0)
                return CharNode(nxt[1], "ord")
            if nxt[0] == "cmd":
                self.next()
                return CharNode(SYMBOLS.get(nxt[1], nxt[1]), "ord")
            return SpaceNode(0.0)
        if name == "begin":
            env = _tokens_to_text(self.read_group_tokens()).strip()
            body = []
            depth = 1
            while self.pos < len(self.tokens):
                tt = self.tokens[self.pos]
                if tt[0] == "cmd" and tt[1] == "begin":
                    self.pos += 1
                    subenv = _tokens_to_text(self.read_group_tokens())
                    depth += 1
                    body.append(("cmd", "begin")); body.extend(_make_group_tokens(subenv))
                    continue
                if tt[0] == "cmd" and tt[1] == "end":
                    self.pos += 1
                    endenv = _tokens_to_text(self.read_group_tokens()).strip()
                    if endenv == env:
                        depth -= 1
                        if depth == 0:
                            break
                    body.append(("cmd", "end")); body.extend(_make_group_tokens(endenv))
                    continue
                self.pos += 1
                body.append(tt)
            return self._parse_matrix(env, body)
        if name in ("\\", "cr", "newline"):
            return SpaceNode(0.5)
        if name == "|":
            return SpaceNode(0.2)
        if name in SPACES:
            return SpaceNode(SPACES[name])
        if name in GREEK:
            return CharNode(GREEK[name], "var" if name[0].islower() else "ord")
        if name in BIG_OPS:
            return BigOpNode(BIG_OPS[name], limits=(name not in ("int", "iint", "iiint", "oint")))
        if name in FUNCTIONS:
            return TextNode(name, upright=True)
        if name in SYMBOLS:
            ch = SYMBOLS[name]
            kind = "rel" if ch in REL_CHARS else "bin" if ch in BINARY_CHARS else "ord"
            return CharNode(ch, kind)
        if name in ("{", "}", "%", "_", "&", "#", "$"):
            return CharNode(name, "ord")
        # 未知命令：保留可读名称，不抛异常（保证任何公式都能尽量排版）
        return TextNode(name, upright=True)

    @staticmethod
    def _parse_matrix(env, body):
        rows_tokens: list[list[tuple[str, str]]] = [[]]
        cur = rows_tokens[0]
        depth = 0
        for tt in body:
            typ, val = tt
            if typ == "lbrace":
                depth += 1
            elif typ == "rbrace":
                depth = max(0, depth - 1)
            if typ == "cmd" and val == "\\" and depth == 0:
                rows_tokens.append([])
                cur = rows_tokens[-1]
                continue
            cur.append(tt)
        rows = []
        for rt in rows_tokens:
            if not rt or all(t[0] == "space" for t in rt):
                continue
            cells = [[]]
            depth = 0
            for tt in rt:
                typ, val = tt
                if typ == "lbrace":
                    depth += 1
                elif typ == "rbrace":
                    depth = max(0, depth - 1)
                if typ == "char" and val == "&" and depth == 0:
                    cells.append([])
                    continue
                cells[-1].append(tt)
            rows.append([_Parser(c).parse_seq() for c in cells])
        if not rows:
            rows = [[RowNode([])]]
        env_l = env.lower()
        if env_l not in ("matrix", "pmatrix", "bmatrix", "bmatrix*", "vmatrix", "vmatrix*", "vmatrix*",
                         "vmatrix", "Vmatrix", "cases", "array", "aligned", "align*", "align"):
            env_l = "matrix"
        return MatrixNode(rows, env_l)


def _make_group_tokens(text: str) -> list[tuple[str, str]]:
    out = [("lbrace", "{")]
    for ch in text:
        out.append(("char", ch))
    out.append(("rbrace", "}"))
    return out


# ---------------------------------------------------------------------------- 公式渲染
def _parse_math(tex: str) -> Node:
    tokens = _tokenize_math(tex)
    parser = _Parser(tokens)
    return parser.parse_seq()


def math_dimensions(tex: str, font_size: float = 22.0) -> dict:
    box = _parse_math(tex).build(font_size)
    return {"width": round(box.w, 2), "height": round(box.a + box.d, 2), "ascent": round(box.a, 2),
            "descent": round(box.d, 2)}


def render_math_svg(tex: str, font_size: float = 22.0, display: bool = True,
                    color: str = "#111827", background: str = "transparent",
                    padding: Optional[float] = None) -> str:
    """把 LaTeX 数学公式渲染成独立 SVG 字符串（矢量，可缩放）。"""
    fs = max(6.0, float(font_size or 22.0))
    pad = fs * 0.55 if padding is None else max(0.0, float(padding))
    box = _parse_math(tex).build(fs)
    w = max(1.0, box.w) + 2 * pad
    h = max(1.0, box.a + box.d) + 2 * pad
    baseline = pad + box.a
    out: list[str] = []
    box.draw(pad, baseline, out, fs, color)
    bg = (f'<rect x="0" y="0" width="{w:.2f}" height="{h:.2f}" fill="{_esc(background)}"/>'
          if background and background != "transparent" else "")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" '
        f'viewBox="0 0 {w:.2f} {h:.2f}" role="img" aria-label="{_esc(tex)}">'
        f'<title>{_esc(tex)}</title>{bg}<g stroke-linecap="round" stroke-linejoin="round">'
        + "".join(out) + "</g></svg>"
    )


def render_inline_math(tex: str, font_size: float = 17.0, color: str = "#111827") -> str:
    """行内公式 HTML 片段（内嵌 SVG，垂直对齐基线）。"""
    svg = render_math_svg(tex, font_size=font_size, display=False, color=color, padding=1.0)
    return f'<span class="amika-math-inline" style="vertical-align:-0.25em">{svg}</span>'


# ---------------------------------------------------------------------------- 文档编译
_DOC_CSS = """
:root{--fg:#1f2937;--muted:#6b7280;--line:#e5e7eb;--accent:#2563eb;--bg:#ffffff;--code:#f3f4f6}
*{box-sizing:border-box}
body{margin:0;background:#eef2f7;color:var(--fg);font-family:'Segoe UI','Noto Sans','Noto Sans CJK SC','Noto Sans Arabic','Noto Sans Hebrew','Noto Sans Devanagari','Noto Sans Thai','PingFang SC','Microsoft YaHei',sans-serif;line-height:1.75}
p,li,h1,h2,h3,h4,blockquote{unicode-bidi:plaintext}
[dir="rtl"]{text-align:right}
.amika-page{max-width:860px;margin:32px auto;background:var(--bg);padding:56px 64px;border-radius:10px;box-shadow:0 8px 30px rgba(15,23,42,.10)}
.amika-title{font-size:30px;text-align:center;margin:0 0 8px;letter-spacing:.5px}
.amika-author,.amika-date{text-align:center;color:var(--muted);margin:2px 0}
.amika-date{margin-bottom:28px}
h1,h2,h3,h4{line-height:1.35;margin:1.6em 0 .55em}
h2{border-bottom:1px solid var(--line);padding-bottom:.25em;font-size:23px}
h3{font-size:19px} h4{font-size:17px}
p{margin:.65em 0;text-align:justify}
ul,ol{padding-left:1.8em;margin:.6em 0}
li{margin:.25em 0}
code{background:var(--code);padding:.12em .38em;border-radius:4px;font-family:Consolas,'JetBrains Mono',monospace;font-size:.92em}
pre{background:var(--code);padding:14px 16px;border-radius:8px;overflow:auto}
pre code{background:transparent;padding:0}
.amika-math-block{margin:16px 0;text-align:center;overflow-x:auto}
.amika-math-block svg{max-width:100%;height:auto}
.amika-math-inline svg{vertical-align:middle}
blockquote{margin:1em 0;padding:.4em 1em;border-left:4px solid var(--accent);background:#f8fafc;color:#334155}
table{border-collapse:collapse;margin:1em auto}
th,td{border:1px solid #cbd5e1;padding:6px 12px;text-align:center}
th{background:#f1f5f9}
hr{border:0;border-top:1px solid var(--line);margin:1.4em 0}
@media print{body{background:#fff}.amika-page{box-shadow:none;margin:0;max-width:none;padding:0}}
"""


def _dir_attr(text: str) -> str:
    # 仅 RTL 文本加 dir="rtl"；其它语言由 CSS unicode-bidi:plaintext + 容器 dir="auto" 自动处理，
    # 保持普通标题/段落标签简洁兼容。
    return ' dir="rtl"' if rtl_ratio(text) > 0.35 else ''


def _store_piece(pieces: list, html: str) -> str:
    idx = len(pieces)
    pieces.append(html)
    return f"@@AMIKA_PIECE_{idx}@@"


def _math_block(tex: str, font_size: float, color: str) -> str:
    rows = re.split(r"\\\\", tex)
    if len(rows) > 1:
        rendered = []
        for r in rows:
            r = re.sub(r"&", "", r).strip()
            if r:
                rendered.append('<div class="amika-math-row">' + render_math_svg(r, font_size=font_size, display=True, color=color, padding=6) + "</div>")
        return '<div class="amika-math-block">' + "".join(rendered) + "</div>"
    tex = re.sub(r"&", "", tex)
    return '<div class="amika-math-block">' + render_math_svg(tex, font_size=font_size, display=True, color=color, padding=6) + "</div>"


def _convert_latex_to_html(source: str, *, font_size: float = 20.0, color: str = "#111827") -> tuple[str, int, dict]:
    s = re.sub(r"(?<!\\)%.*", "", source)
    meta = {"title": "", "author": "", "date": ""}
    for key in ("title", "author", "date"):
        m = re.search(r"\\" + key + r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}", s)
        if m:
            meta[key] = m.group(1).strip()
            s = s[:m.start()] + s[m.end():]
    s = re.sub(r"\\documentclass(?:\[[^\]]*\])?\{[^}]*\}", "", s)
    s = re.sub(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\}", "", s)
    s = re.sub(r"\\begin\{document\}", "", s)
    s = re.sub(r"\\end\{document\}", "", s)
    s = s.replace("\\maketitle", "")
    pieces: list[str] = []
    math_count = [0]

    def add_inline(tex):
        math_count[0] += 1
        return _store_piece(pieces, render_inline_math(tex.strip(), font_size=font_size * 0.88, color=color))

    def add_block(tex):
        math_count[0] += 1
        return _store_piece(pieces, _math_block(tex.strip(), font_size * 1.04, color))

    # 环境块（从内到外迭代几轮，支持简单嵌套列表）
    env_pat = re.compile(r"\\begin\{(equation\*?|align\*?|gather\*?|multline\*?|itemize|enumerate|center|quote|tabular)\}"
                         r"(?:\{[^}]*\})?(.*?)\\end\{\1\}", re.S)

    def replace_env(m):
        env, body = m.group(1), m.group(2)
        base = env.rstrip("*")
        if base in ("equation", "align", "gather", "multline"):
            return add_block(body)
        if base == "center":
            return _store_piece(pieces, f'<div style="text-align:center">{body}</div>')
        if base == "quote":
            return _store_piece(pieces, f"<blockquote>{body}</blockquote>")
        if env in ("itemize", "enumerate"):
            items = re.split(r"\\item\b", body)
            lis = []
            for it in items:
                it = it.strip()
                if it:
                    lis.append("<li>" + it.replace("\n\n", "</li><li>") + "</li>")
            tag = "ul" if env == "itemize" else "ol"
            return _store_piece(pieces, f"<{tag}>" + "".join(lis) + f"</{tag}>")
        if base == "tabular":
            rows = [r.strip() for r in re.split(r"\\\\", body) if r.strip()]
            trs = []
            for r in rows:
                cells = [c.strip() for c in re.split(r"(?<!\\)&", r)]
                trs.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            return _store_piece(pieces, "<table>" + "".join(trs) + "</table>")
        return body

    for _ in range(4):
        new = env_pat.sub(replace_env, s)
        if new == s:
            break
        s = new

    # 标题 / 章节
    def section(m):
        level = {"section": 2, "subsection": 3, "subsubsection": 4, "chapter": 1}.get(m.group(1), 2)
        return f"<h{level}{_dir_attr(m.group(2))}>{m.group(2)}</h{level}>"
    s = re.sub(r"\\\\(section|subsection|subsubsection|chapter)\*?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", section, s)
    s = re.sub(r"\\hrule\b|\\newpage\b|\\clearpage\b", "<hr>", s)
    s = re.sub(r"\\noindent\b", "", s)

    # 文本格式（可重复嵌套）
    fmt_pats = [
        (r"\\textbf\s*\{((?:[^{}]|\{[^{}]*\})*)\}", r"<strong>\1</strong>"),
        (r"\\textit\s*\{((?:[^{}]|\{[^{}]*\})*)\}", r"<em>\1</em>"),
        (r"\\emph\s*\{((?:[^{}]|\{[^{}]*\})*)\}", r"<em>\1</em>"),
        (r"\\underline\s*\{((?:[^{}]|\{[^{}]*\})*)\}", r"<u>\1</u>"),
        (r"\\texttt\s*\{((?:[^{}]|\{[^{}]*\})*)\}", r"<code>\1</code>"),
    ]
    for _ in range(4):
        for pat, rep in fmt_pats:
            s = re.sub(pat, rep, s)

    # 数学：先块级再行内
    s = re.sub(r"\\\[(.*?)\\\]", lambda m: add_block(m.group(1)), s, flags=re.S)
    s = re.sub(r"\$\$(.*?)\$\$", lambda m: add_block(m.group(1)), s, flags=re.S)
    s = re.sub(r"\\\((.*?)\\\)", lambda m: add_inline(m.group(1)), s, flags=re.S)
    s = re.sub(r"(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)", lambda m: add_inline(m.group(1)), s, flags=re.S)
    s = s.replace("\\%", "%").replace("\\&", "&amp;").replace("\\_", "_").replace("\\#", "#")

    # 段落 / 换行
    parts = re.split(r"\n\s*\n", s)
    html_parts = []
    for part in parts:
        p = part.strip()
        if not p:
            continue
        if re.fullmatch(r"@@AMIKA_PIECE_\d+@@", p) or re.match(r"^<(h[1-4]|ul|ol|table|blockquote|div|hr)\b", p):
            html_parts.append(p)
        else:
            html_parts.append("<p" + _dir_attr(p) + ">" + p.replace("\\\\", "<br>").replace("\n", "<br>") + "</p>")
    s = "\n".join(html_parts)
    # 简单 HTML 转义：仅处理未被占位符保护的裸特殊字符
    s = re.sub(r"<(?!/?(?:p|h[1-4]|strong|em|u|code|ul|ol|li|table|tr|td|th|blockquote|div|hr|br)\b)",
               "&lt;", s)
    s = s.replace(" >", " &gt;")  # 保守处理孤立 > 风险低；不影响标签属性
    # 恢复占位符（可能嵌套，多轮）
    for _ in range(6):
        changed = False
        for i, piece in enumerate(pieces):
            tag = f"@@AMIKA_PIECE_{i}@@"
            if tag in s:
                s = s.replace(tag, piece)
                changed = True
        if not changed:
            break
    return s, math_count[0], meta


def _convert_markdown_to_html(source: str, *, font_size: float = 20.0, color: str = "#111827") -> tuple[str, int, dict]:
    """Markdown + LaTeX 数学 轻量编译（自研，无需第三方 Markdown 库）。"""
    s = source
    meta = {"title": "", "author": "", "date": ""}
    pieces: list[str] = []
    math_count = [0]

    def inline(seg: str) -> str:
        # 数学先占位，避免被 Markdown 转义破坏
        def add_inline(m):
            math_count[0] += 1
            return _store_piece(pieces, render_inline_math(m.group(1).strip(), font_size=font_size * 0.88, color=color))

        def add_block(m):
            math_count[0] += 1
            return _store_piece(pieces, _math_block(m.group(1).strip(), font_size * 1.04, color))

        seg = re.sub(r"\$\$(.+?)\$\$", add_block, seg, flags=re.S)
        seg = re.sub(r"\\\[(.+?)\\\]", add_block, seg, flags=re.S)
        seg = re.sub(r"(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)", add_inline, seg, flags=re.S)
        seg = re.sub(r"\\\((.+?)\\\)", add_inline, seg, flags=re.S)
        seg = html_lib.escape(seg, quote=False)
        seg = re.sub(r"`([^`]+)`", r"<code>\1</code>", seg)
        seg = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", seg)
        seg = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", seg)
        seg = seg.replace("&lt;br&gt;", "<br>")
        return seg

    lines = s.splitlines()
    out = []
    i = 0
    para: list[str] = []

    def flush_para():
        if para:
            txt = " ".join(para).strip()
            if txt:
                out.append("<p" + _dir_attr(txt) + ">" + inline(txt) + "</p>")
            para.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_para()
            lang = stripped[3:].strip()
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i]); i += 1
            cls = f' class="language-{_esc(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>" + html_lib.escape("\n".join(code_lines)) + "</code></pre>")
            i += 1
            continue
        if not stripped:
            flush_para(); i += 1; continue
        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush_para()
            lv = len(m.group(1))
            title_txt = m.group(2).strip()
            if lv == 1 and not meta["title"]:
                meta["title"] = re.sub(r"[*_`$]", "", title_txt).strip()
            out.append(f"<h{lv}{_dir_attr(title_txt)}>" + inline(title_txt) + f"</h{lv}>")
            i += 1; continue
        if re.match(r"^([-*+])\s+", stripped):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^\s*([-*+])\s+", lines[i]):
                items.append("<li>" + inline(re.sub(r"^\s*[-*+]\s+", "", lines[i]).strip()) + "</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        if re.match(r"^\d+[.)]\s+", stripped):
            flush_para()
            items = []
            while i < len(lines) and re.match(r"^\s*\d+[.)]\s+", lines[i]):
                items.append("<li>" + inline(re.sub(r"^\s*\d+[.)]\s+", "", lines[i]).strip()) + "</li>")
                i += 1
            out.append("<ol>" + "".join(items) + "</ol>")
            continue
        if stripped.startswith(">"):
            flush_para()
            quote = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip()); i += 1
            out.append("<blockquote><p>" + inline(" ".join(quote)) + "</p></blockquote>")
            continue
        if stripped in ("---", "***", "___"):
            flush_para(); out.append("<hr>"); i += 1; continue
        if stripped.startswith("$$") and stripped.endswith("$$") and len(stripped) > 4:
            flush_para()
            math_count[0] += 1
            out.append(_math_block(stripped[2:-2].strip(), font_size * 1.04, color))
            i += 1; continue
        if stripped.startswith("\\[") and stripped.endswith("\\]"):
            flush_para()
            math_count[0] += 1
            out.append(_math_block(stripped[2:-2].strip(), font_size * 1.04, color))
            i += 1; continue
        # Markdown 表格
        if "|" in stripped and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$", lines[i + 1]):
            flush_para()
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append("<table><thead><tr>" + "".join(f"<th>{inline(h)}</th>" for h in headers) + "</tr></thead><tbody>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows)
                       + "</tbody></table>")
            continue
        para.append(stripped)
        i += 1
    flush_para()
    s = "\n".join(out)
    for _ in range(8):
        changed = False
        for idx, piece in enumerate(pieces):
            tag = f"@@AMIKA_PIECE_{idx}@@"
            if tag in s:
                s = s.replace(tag, piece)
                changed = True
        if not changed:
            break
    return s, math_count[0], meta


def _looks_like_latex(source: str) -> bool:
    if re.search(r"\\documentclass|\\begin\{document\}|\\section\*?\{|\\begin\{(equation|align|itemize|enumerate)", source):
        return True
    return bool(re.search(r"\\[a-zA-Z]+", source)) and not re.search(r"^#{1,6}\s", source, re.M)


def render_document_html(source: str, *, title: Optional[str] = None, font_size: float = 20.0,
                         color: str = "#111827", full_html: bool = True) -> dict:
    """编译 LaTeX 子集或 Markdown+数学 为 HTML。返回 {html, title, math_count, format}。"""
    raw = str(source or "")
    if _looks_like_latex(raw):
        body, math_count, meta = _convert_latex_to_html(raw, font_size=font_size, color=color)
        fmt = "latex"
    else:
        body, math_count, meta = _convert_markdown_to_html(raw, font_size=font_size, color=color)
        fmt = "markdown"
    doc_title = title or meta.get("title") or "Amika 文档"
    header = ""
    if meta.get("title"):
        header += f'<h1 class="amika-title">{_esc(meta["title"])}</h1>'
    if meta.get("author"):
        header += f'<div class="amika-author">{_esc(meta["author"])}</div>'
    if meta.get("date"):
        header += f'<div class="amika-date">{_esc(meta["date"])}</div>'
    if not full_html:
        html_out = header + body
    else:
        html_out = (
            "<!DOCTYPE html><html lang=\"zh-CN\" dir=\"auto\"><head><meta charset=\"utf-8\"/>"
            f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"/>"
            f"<title>{_esc(doc_title)}</title><style>{_DOC_CSS}</style></head><body>"
            f'<main class="amika-page" dir="auto">{header}{body}</main></body></html>'
        )
    return {"html": html_out, "title": doc_title, "math_count": math_count, "format": fmt,
            "chars": len(html_out), "source_chars": len(raw), "scripts": detect_text_scripts(raw)}


def compile_document(source_or_path: str, out_path=None, *, title: Optional[str] = None,
                     font_size: float = 20.0, color: str = "#111827") -> dict:
    """编译文档并可选落盘：按 out_path 后缀决定写 HTML 还是 SVG（纯公式）。"""
    src = str(source_or_path or "")
    p = Path(src).expanduser()
    is_file = False
    try:
        is_file = p.is_file() and len(src) < 4096
    except Exception:
        is_file = False
    if is_file:
        text = p.read_text(encoding="utf-8", errors="replace")
    else:
        text = src
    if out_path and str(out_path).lower().endswith(".svg"):
        # 文档编译到 SVG：将整页 HTML 之外另提供纯公式模式更自然；这里输出正文摘要 SVG 不适合，直接渲染源为公式
        svg = render_math_svg(text, font_size=font_size, color=color)
        op = Path(str(out_path)).expanduser()
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(svg, encoding="utf-8")
        return {"ok": True, "out_path": str(op), "format": "svg", "chars": len(svg), "math_count": 1}
    res = render_document_html(text, title=title or (p.stem if is_file else None), font_size=font_size, color=color)
    written = None
    if out_path:
        op = Path(str(out_path)).expanduser()
        if op.suffix.lower() not in (".html", ".htm"):
            op = op.with_suffix(".html")
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(res["html"], encoding="utf-8")
        written = str(op)
    res.update({"ok": True, "out_path": written, "source_is_file": is_file})
    return res


def format_compile_result(res: dict) -> str:
    if not res.get("ok"):
        return "❌ LaTeX 编译失败"
    if res.get("format") == "svg":
        return f"✅ 公式已渲染为 SVG：{res.get('out_path')}（{res.get('chars')} 字符）"
    return (f"✅ 文档已编译：{res.get('out_path') or '（仅返回 HTML，未落盘）'}\n"
            f"  格式: {res.get('format')}  标题: {res.get('title')}  公式数: {res.get('math_count')}  "
            f"HTML 大小: {res.get('chars')} 字符")


_DEMO_TEX = r"""
\documentclass{article}
\title{Amika 自研 LaTeX 排版引擎演示}
\author{AmikaNG 0.21.0 · 纯 Python 标准库}
\date{自动生成}
\begin{document}
\maketitle
\section{数学公式}
行内公式示例：质能方程 $E = mc^2$，以及二次求根公式 $x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$。
\subsection{求和与积分}
\[ \sum_{i=1}^{n} i = \frac{n(n+1)}{2}, \qquad \int_{0}^{\infty} e^{-x^2}\,dx = \frac{\sqrt{\pi}}{2} \]
\subsection{矩阵与分段函数}
\[ A = \begin{pmatrix} a & b \\ c & d \end{pmatrix}, \qquad |x| = \begin{cases} x & x \geq 0 \\ -x & x < 0 \end{cases} \]
\section{多语言文本排版}
中文：排版引擎支持多语言混排。English: multilingual typesetting. Русский: многозычная вёрстка. 日本語：多言語組版。한국어: 다국어 조판。العربية: تنسيق متعدد اللغات. हिन्दी: बहुभाषी अक्षर संयोजन।

\section{排版能力}
\begin{itemize}
\item \textbf{粗体}、\textit{斜体}、\emph{强调}、\texttt{等宽代码}
\item 无需安装 TeX Live / KaTeX / MathJax，纯标准库输出 HTML + 矢量 SVG
\item 分式、上下标、根号、求和、积分、希腊字母、矩阵均可组合嵌套
\end{itemize}
\end{document}
"""


def demo(out_dir=None) -> dict:
    """生成演示公式 SVG 与演示文档 HTML。"""
    d = Path(out_dir).expanduser() if out_dir else Path.cwd() / "data" / "latex"
    d.mkdir(parents=True, exist_ok=True)
    formula = r"\int_{-\infty}^{\infty} e^{-x^2}\,dx = \sqrt{\pi}, \qquad \sum_{k=1}^{n} k^2 = \frac{n(n+1)(2n+1)}{6}"
    svg = render_math_svg(formula, font_size=24, background="#ffffff")
    svg_path = d / "demo_formula.svg"
    svg_path.write_text(svg, encoding="utf-8")
    html_path = d / "demo_document.html"
    res = compile_document(_DEMO_TEX, out_path=str(html_path))
    return {"ok": True, "formula_svg": str(svg_path), "document_html": str(html_path),
            "math_count": res.get("math_count"), "html_chars": res.get("chars")}