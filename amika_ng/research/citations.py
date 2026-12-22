"""参考文献管理与引用核查（0.12.0）：BibTeX / RIS 解析与导出、文献库、正文引用核查。

独立学术能力的一部分：不依赖 Zotero / EndNote，离线解析与生成引用条目，并能校验论文正文里的
[@citation_key] 是否都能在文献库中找到、是否有未被引用的条目（防止“幽灵引用”）。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

from .literature import citation_key as _auto_key, format_citation as _format_citation


# ---------------------------------------------------------------------------- BibTeX
def _read_balanced(s: str, i: int, open_ch: str = "{", close_ch: str = "}") -> tuple[str, int]:
    """从 s[i] == open_ch 开始读取配对括号内容，返回 (内容, 关闭括号之后的位置)。"""
    if i >= len(s) or s[i] != open_ch:
        return "", i
    depth = 0
    start = i + 1
    while i < len(s):
        ch = s[i]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        elif ch == "\\" and open_ch == "{" and i + 1 < len(s):
            i += 1
        i += 1
    return s[start:], len(s)


def parse_bibtex(text: str) -> list[dict]:
    """解析 BibTeX 文本（支持 @string 忽略、@type{key, field={...} or "..." or number}、嵌套花括号）。"""
    out: list[dict] = []
    s = str(text or "")
    pos = 0
    n = len(s)
    while pos < n:
        at = s.find("@", pos)
        if at < 0:
            break
        j = at + 1
        m = re.match(r"([A-Za-z]+)\s*([{(])", s[j:])
        if not m:
            pos = at + 1
            continue
        etype = m.group(1).lower()
        open_ch = m.group(2)
        close_ch = "}" if open_ch == "{" else ")"
        body_start = j + m.end()
        if open_ch == "{":
            body, pos = _read_balanced(s, body_start - 1)
        else:
            k = s.find(")", body_start)
            body, pos = (s[body_start:k], k + 1) if k >= 0 else (s[body_start:], n)
        if etype in ("comment", "preamble", "string"):
            continue
        key, _, rest = body.partition(",")
        fields: dict[str, str] = {}
        i = 0
        rn = len(rest)
        while i < rn:
            mm = re.match(r"\s*([A-Za-z][\w-]*)\s*=\s*", rest[i:])
            if not mm:
                break
            name = mm.group(1).lower()
            i += mm.end()
            if i >= rn:
                break
            if rest[i] == "{":
                val, i = _read_balanced(rest, i)
            elif rest[i] == '"':
                k = i + 1
                depth = 0
                buf = []
                while k < rn:
                    ch = rest[k]
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth = max(0, depth - 1)
                    elif ch == '"' and depth == 0:
                        break
                    buf.append(ch)
                    k += 1
                val = "".join(buf)
                i = k + 1
            else:
                k = i
                while k < rn and rest[k] not in ",\n":
                    k += 1
                val = rest[i:k].strip()
                i = k
            fields[name] = re.sub(r"\s+", " ", val).strip()
            while i < rn and rest[i] in " \t,":
                i += 1
        year = fields.get("year") or ""
        ym = re.search(r"\d{4}", year)
        authors = [a.strip() for a in re.split(r"\s+and\s+", fields.get("author", "")) if a.strip()]
        authors = [_bib_author_to_display(a) for a in authors]
        out.append({
            "key": key.strip() or _auto_key({"title": fields.get("title", ""), "authors": authors, "year": ym.group(0) if ym else None}),
            "type": etype,
            "title": fields.get("title", ""),
            "authors": authors,
            "year": int(ym.group(0)) if ym else None,
            "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher") or "",
            "doi": fields.get("doi", ""), "url": fields.get("url", ""),
            "abstract": fields.get("abstract", ""),
            "volume": fields.get("volume", ""), "number": fields.get("number", ""),
            "pages": fields.get("pages", ""), "publisher": fields.get("publisher", ""),
            "source": "bibtex",
        })
    return out


def _bib_author_to_display(name: str) -> str:
    # BibTeX 的 "Last, First" → "First Last"
    if "," in name:
        last, _, first = name.partition(",")
        first = first.strip()
        return (first + " " + last.strip()).strip() if first else last.strip()
    return name.strip()


def _bib_author_name(name: str) -> str:
    parts = str(name or "").strip().split()
    if len(parts) <= 1:
        return str(name or "").strip()
    return parts[-1] + ", " + " ".join(parts[:-1])


def _bib_escape(v: str) -> str:
    return str(v or "").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def to_bibtex(sources: list[dict]) -> str:
    """把来源列表导出为 BibTeX 文本（自动生成唯一 citation key）。"""
    used: set = set()
    chunks: list[str] = []
    for s in sources or []:
        key = str(s.get("key") or "").strip() or _auto_key(s)
        base = key
        i = 1
        while key in used:
            i += 1
            key = f"{base}{chr(ord('a') + i - 1)}"
        used.add(key)
        venue = str(s.get("venue") or "")
        kind = "inproceedings" if re.search(r"conference|proceedings|cvpr|neurips|acl|emnlp|icml|iclr|workshop|symposium", venue, re.I) else "article"
        authors = s.get("authors") or []
        if isinstance(authors, str):
            authors = [authors]
        fields = [
            ("title", _bib_escape(s.get("title"))),
            ("author", " and ".join(_bib_author_name(a) for a in authors if str(a).strip())),
        ]
        if s.get("year"):
            fields.append(("year", str(s.get("year"))))
        if venue:
            fields.append(("booktitle" if kind == "inproceedings" else "journal", _bib_escape(venue)))
        if s.get("doi"):
            fields.append(("doi", str(s["doi"])))
        if s.get("url"):
            fields.append(("url", str(s["url"])))
        for k in ("volume", "number", "pages", "publisher"):
            if s.get(k):
                fields.append((k, _bib_escape(s[k])))
        body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields if v)
        chunks.append(f"@{kind}{{{key},\n{body}\n}}")
    return "\n\n".join(chunks) + ("\n" if chunks else "")


# ---------------------------------------------------------------------------- RIS
_RIS_MAP = {"TI": "title", "T1": "title", "AU": "authors", "A1": "authors", "PY": "year", "Y1": "year",
            "DA": "year", "JO": "venue", "JF": "venue", "T2": "venue", "J2": "venue", "DO": "doi",
            "UR": "url", "AB": "abstract", "N2": "abstract", "KW": "tags", "ID": "key", "VL": "volume",
            "IS": "number", "SP": "pages", "PB": "publisher"}


def parse_ris(text: str) -> list[dict]:
    """解析 RIS 文本（TY/AU/TI/PY/JO/DO/UR/AB/KW/ER）。"""
    records: list[dict] = []
    cur: dict = {}
    last_tag = ""
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        m = re.match(r"^([A-Z][A-Z0-9])\s{2}-\s?(.*)$", line)
        if not m:
            if last_tag and cur.get("_last") and line.strip():
                cur[cur["_last"]] += " " + line.strip()
            continue
        tag, val = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"_type": val}
            last_tag = "TY"
            continue
        if tag == "ER":
            if cur:
                records.append(_ris_finish(cur))
            cur = {}
            last_tag = ""
            continue
        if not cur:
            cur = {}
        field = _RIS_MAP.get(tag)
        if not field:
            continue
        if field == "authors":
            cur.setdefault("authors", []).append(val)
        elif field == "tags":
            cur.setdefault("tags", []).append(val)
        elif field == "year":
            ym = re.search(r"\d{4}", val)
            cur["year"] = int(ym.group(0)) if ym else cur.get("year")
        else:
            cur[field] = (str(cur.get(field) or "") + (" " if cur.get(field) else "") + val).strip()
        cur["_last"] = field
        last_tag = tag
    if cur and len(cur) > 1:
        records.append(_ris_finish(cur))
    return records


def _ris_finish(cur: dict) -> dict:
    d = {k: v for k, v in cur.items() if not k.startswith("_")}
    d.setdefault("title", "")
    d.setdefault("authors", [])
    d.setdefault("year", None)
    d.setdefault("venue", "")
    d.setdefault("doi", "")
    d.setdefault("url", "")
    d.setdefault("abstract", "")
    d["key"] = d.get("key") or _auto_key(d)
    d["source"] = "ris"
    return d


def to_ris(sources: list[dict]) -> str:
    """把来源列表导出为 RIS 文本（Zotero / EndNote / Mendeley 均可导入）。"""
    blocks: list[str] = []
    for s in sources or []:
        lines = ["TY  - JOUR"]
        for a in (s.get("authors") or []):
            lines.append(f"AU  - {a}")
        if s.get("title"):
            lines.append(f"TI  - {s['title']}")
        if s.get("year"):
            lines.append(f"PY  - {s['year']}")
        if s.get("venue"):
            lines.append(f"JO  - {s['venue']}")
        if s.get("doi"):
            lines.append(f"DO  - {s['doi']}")
        if s.get("url"):
            lines.append(f"UR  - {s['url']}")
        if s.get("abstract"):
            lines.append(f"AB  - {str(s['abstract']).replace(chr(10), ' ')}")
        for t in (s.get("tags") or []):
            lines.append(f"KW  - {t}")
        lines.append(f"ID  - {s.get('key') or _auto_key(s)}")
        lines.append("ER  - ")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + ("\n" if blocks else "")


# ---------------------------------------------------------------------------- 文献库
def library_path(cfg: Optional[dict] = None, store_dir=None) -> Path:
    from .store import research_dir
    return research_dir(cfg, store_dir) / "library.json"


class CitationLibrary:
    """本地文献库：合并去重（按 doi / title / key），支持 BibTeX/RIS 导入导出与检索。"""

    def __init__(self, items: Optional[list[dict]] = None, path: Optional[Path] = None):
        self.items: list[dict] = []
        self.path = Path(path) if path else None
        for it in items or []:
            self.add(it)

    def add(self, src: dict, key: Optional[str] = None) -> dict:
        if not isinstance(src, dict):
            return {}
        title = str(src.get("title") or "").strip()
        doi = str(src.get("doi") or "").strip().lower()
        for it in self.items:
            if (doi and str(it.get("doi") or "").lower() == doi) or (title and str(it.get("title") or "").strip().lower() == title.lower()):
                for k in ("abstract", "year", "venue", "url", "doi"):
                    if not it.get(k) and src.get(k):
                        it[k] = src[k]
                if not it.get("authors") and src.get("authors"):
                    it["authors"] = list(src.get("authors") or [])
                return it
        item = dict(src)
        item["title"] = title[:300]
        if isinstance(item.get("authors"), str):
            item["authors"] = [item["authors"]]
        item["authors"] = list(item.get("authors") or [])
        used = {it.get("key") for it in self.items}
        k = str(key or item.get("key") or "").strip() or _auto_key(item)
        base, i = k, 0
        while k in used:
            i += 1
            k = f"{base}{i}"
        item["key"] = k
        self.items.append(item)
        return item

    def get(self, key: str) -> Optional[dict]:
        for it in self.items:
            if it.get("key") == key:
                return it
        return None

    def keys(self) -> list[str]:
        return [str(it.get("key") or "") for it in self.items]

    def search(self, query: str, limit: int = 10) -> list[dict]:
        q = str(query or "").strip().lower()
        if not q:
            return self.items[:limit]
        terms = [t for t in re.split(r"\s+", q) if t]
        scored = []
        for it in self.items:
            hay = " ".join(str(it.get(k) or "") for k in ("title", "abstract", "venue")).lower() + " " + " ".join(str(a) for a in (it.get("authors") or [])).lower() + " " + " ".join(str(t) for t in (it.get("tags") or [])).lower()
            score = sum(1 for t in terms if t in hay)
            if score:
                scored.append((score, it))
        scored.sort(key=lambda x: -x[0])
        return [it for _, it in scored[:limit]]

    def merge(self, other: "CitationLibrary") -> int:
        before = len(self.items)
        for it in other.items:
            self.add(it)
        return len(self.items) - before

    def to_bibtex(self) -> str:
        return to_bibtex(self.items)

    def to_ris(self) -> str:
        return to_ris(self.items)

    def from_text(self, text: str) -> int:
        t = str(text or "")
        before = len(self.items)
        if t.lstrip().startswith("@") or re.search(r"@[A-Za-z]+\s*\{", t):
            rows = parse_bibtex(t)
        else:
            rows = parse_ris(t)
        for r in rows:
            self.add(r)
        return len(self.items) - before

    def from_project(self, project) -> int:
        n = 0
        for s in project.sources:
            before = len(self.items)
            self.add({"key": None if not s.get("key") else s.get("key"), "title": s.get("title"), "authors": s.get("authors"),
                      "year": s.get("year"), "venue": s.get("venue"), "doi": s.get("doi"), "url": s.get("url"),
                      "abstract": s.get("abstract"), "tags": s.get("tags"), "id": s.get("id")})
            if len(self.items) > before:
                n += 1
        return n

    @classmethod
    def load(cls, path) -> "CitationLibrary":
        p = Path(path)
        if not p.is_file():
            return cls(path=p)
        data = json.loads(p.read_text(encoding="utf-8"))
        rows = data.get("items") if isinstance(data, dict) else data
        return cls(items=rows or [], path=p)

    def save(self, path=None) -> Path:
        p = Path(path) if path else self.path
        if p is None:
            raise ValueError("文献库未绑定路径")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"version": 1, "updated": time.time(), "items": self.items}, ensure_ascii=False, indent=2), encoding="utf-8")
        return p


# ---------------------------------------------------------------------------- 正文引用核查
_CITE_RE = re.compile(r"\[([^\[\]\n]{1,120})\]")


def extract_cite_keys(text: str) -> list[str]:
    """从正文提取引用 key：支持 [@key]、[@k1; @k2]、[k1, k2]（忽略 [1] 这类纯数字编号）。"""
    keys: list[str] = []
    for m in _CITE_RE.finditer(str(text or "")):
        inner = m.group(1).strip()
        if not inner or inner.isdigit():
            continue
        # 只接受“像引用”的形式：以 @ 开头，或逗号/分号分隔的标识符
        if "@" not in inner and not re.match(r"^[A-Za-z][\w\-.:]*(?:\s*[;,]\s*[A-Za-z][\w\-.:]*)*$", inner):
            continue
        for tok in re.split(r"[;,]", inner):
            t = tok.strip().lstrip("@").strip()
            if t and not t.isdigit() and re.match(r"^[A-Za-z][\w\-.:]*$", t):
                if t not in keys:
                    keys.append(t)
    return keys


def verify_citations(text: str, sources: list[dict]) -> dict:
    """核查正文引用：missing=正文引用了但文献表没有的 key；unused=文献表里有但正文未引用的条目。"""
    aliases: dict[str, str] = {}  # alias -> primary key / id
    order: list[str] = []
    for i, s in enumerate(sources or []):
        primary = str(s.get("key") or "").strip() or _auto_key(s)
        sid = str(s.get("id") or f"S{i + 1}")
        for a in (primary, sid):
            if a:
                aliases[a] = primary
        if primary not in order:
            order.append(primary)
        # 同时登记 title 自动 key 的别名，兼容项目里没有 key 字段的旧来源
        auto = _auto_key(s)
        if auto:
            aliases.setdefault(auto, primary)
    cited_raw = extract_cite_keys(text)
    cited: list[str] = []
    missing: list[str] = []
    for k in cited_raw:
        if k in aliases:
            p = aliases[k]
            if p not in cited:
                cited.append(p)
        else:
            missing.append(k)
    unused = [k for k in order if k not in cited]
    return {"cited": cited, "missing": missing, "unused": unused, "n_cited": len(cited), "n_sources": len(order),
            "ok": not missing, "verdict": "引用与文献表一致" if not missing else f"有 {len(missing)} 个引用在文献表中找不到"}


def format_verification(res: dict) -> str:
    lines = [f"引用核查：{res.get('verdict')}（正文引用 {res.get('n_cited')} 条 / 文献表 {res.get('n_sources')} 条）"]
    if res.get("missing"):
        lines.append("  ✗ 幽灵引用（文献表缺失）: " + ", ".join(res["missing"]))
    if res.get("unused"):
        lines.append("  ○ 未被引用: " + ", ".join(res["unused"]))
    return "\n".join(lines)


def write_bibtex_file(sources: list[dict], path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(to_bibtex(sources), encoding="utf-8")
    return p


def source_key_map(sources: list[dict]) -> dict[str, str]:
    """为来源列表生成唯一 citation key：优先用 s['key']，否则自动生成；重名时追加 a/b/c。"""
    used: set = set()
    mapping: dict[str, str] = {}
    for i, s in enumerate(sources or []):
        key = str(s.get("key") or "").strip() or _auto_key(s)
        base, k = key, key
        n = 0
        while k in used:
            n += 1
            k = f"{base}{chr(ord('a') + n - 1)}"
        used.add(k)
        mapping[str(s.get("id") or f"S{i + 1}")] = k
    return mapping


def references_with_keys(sources: list[dict]) -> str:
    """带 [@key] 前缀的参考文献表，便于与正文引用对应。"""
    km = source_key_map(sources)
    lines = []
    for i, s in enumerate(sources or [], 1):
        sid = str(s.get("id") or f"S{i}")
        key = km.get(sid) or _auto_key(s)
        lines.append(f"{i}. [@{key}] {_format_citation(s)}")
    return "\n".join(lines) if lines else "（暂无参考文献）"