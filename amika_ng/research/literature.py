"""文献检索与引用格式化（独立学术能力：自己找文献、自己排版引用，不依赖 Zotero/EndNote）。

默认使用公开的 arXiv API 与 Semantic Scholar Graph API（stdlib urllib + ElementTree，无第三方依赖）；
离线或接口不可用时返回空结果与错误说明，由上层决定降级方案（如让大模型凭记忆列文献并明确标注“未核实”）。
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Callable, Optional

_ATOM = {"a": "http://www.w3.org/2005/Atom"}
_UA = {"User-Agent": "AmikaNG-Research/0.11 (desktop research assistant; contact: local)"}


def _http_get(url: str, timeout: float = 15.0) -> bytes:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (公开只读 API)
        return resp.read()


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def search_arxiv(query: str, *, max_results: int = 5, timeout: float = 15.0) -> list[dict]:
    """检索 arXiv 预印本。返回 [{title, authors, year, venue, url, abstract, doi, source}]。"""
    q = urllib.parse.quote(_clean(query))
    url = f"https://export.arxiv.org/api/query?search_query=all:{q}&start=0&max_results={int(max_results)}&sortBy=relevance"
    raw = _http_get(url, timeout=timeout)
    root = ET.fromstring(raw)
    out: list[dict] = []
    for entry in root.findall("a:entry", _ATOM):
        title = _clean("".join(entry.findtext("a:title", default="", namespaces=_ATOM)))
        if not title:
            continue
        authors = []
        for au in entry.findall("a:author", _ATOM):
            nm = _clean(au.findtext("a:name", default="", namespaces=_ATOM))
            if nm:
                authors.append(nm)
        published = _clean(entry.findtext("a:published", default="", namespaces=_ATOM))
        year = int(published[:4]) if published[:4].isdigit() else None
        link = _clean(entry.findtext("a:id", default="", namespaces=_ATOM))
        abstract = _clean(entry.findtext("a:summary", default="", namespaces=_ATOM))
        doi = ""
        for lnk in entry.findall("a:link", _ATOM):
            if lnk.attrib.get("title") == "doi":
                doi = str(lnk.attrib.get("href") or "").replace("http://dx.doi.org/", "")
        out.append({"title": title[:300], "authors": authors, "year": year, "venue": "arXiv",
                    "url": link, "abstract": abstract[:4000], "doi": doi, "source": "arxiv"})
    return out


def search_semantic_scholar(query: str, *, max_results: int = 5, timeout: float = 15.0) -> list[dict]:
    """检索 Semantic Scholar 论文（免费 Graph API，可能限流）。"""
    params = urllib.parse.urlencode({
        "query": _clean(query), "limit": int(max_results),
        "fields": "title,abstract,year,authors,venue,externalIds,url,citationCount",
    })
    url = f"https://api.semanticscholar.org/graph/v1/paper/search?{params}"
    raw = _http_get(url, timeout=timeout)
    data = json.loads(raw.decode("utf-8", errors="replace"))
    out: list[dict] = []
    for p in (data.get("data") or [])[:max_results]:
        title = _clean(p.get("title"))
        if not title:
            continue
        ext = p.get("externalIds") or {}
        out.append({
            "title": title[:300], "authors": [str(a.get("name") or "") for a in (p.get("authors") or []) if a.get("name")],
            "year": p.get("year"), "venue": _clean(p.get("venue") or ""), "url": str(p.get("url") or ""),
            "abstract": _clean(p.get("abstract") or "")[:4000], "doi": str(ext.get("DOI") or ""),
            "citations": p.get("citationCount"), "source": "semantic_scholar",
        })
    return out


def search_sciverse(query: str, *, max_results: int = 5, timeout: float = 15.0,
                    token: Optional[str] = None) -> list[dict]:
    """检索 Sciverse 科研证据层（配置了 SCIVERSE_API_TOKEN 时启用；否则抛错由上层记录并降级）。"""
    from .. import sciverse as _sv
    res = _sv.search(query, limit=max(1, int(max_results)), token=token, timeout=timeout)
    out: list[dict] = []
    for it in res.get("items") or []:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        out.append({
            "title": title[:300], "authors": list(it.get("authors") or []),
            "year": it.get("year"), "venue": str(it.get("venue") or ""),
            "url": str(it.get("url") or ""), "abstract": str(it.get("snippet") or it.get("abstract") or "")[:4000],
            "doi": str(it.get("doi") or ""), "doc_id": str(it.get("doc_id") or ""),
            "unique_id": str(it.get("unique_id") or ""), "has_fulltext": bool(it.get("has_fulltext")),
            "source": "sciverse", "citations": it.get("citation_count"),
        })
    return out


def _auto_backends() -> tuple:
    """有 Sciverse token 时优先走可信证据检索，再接 arXiv/Semantic Scholar 公开源。"""
    try:
        from ..sciverse import load_token
        if load_token():
            return ("sciverse", "arxiv", "semantic_scholar")
    except Exception:
        pass
    return ("arxiv", "semantic_scholar")


def search_literature(query: str, *, limit: int = 5, online: bool = True,
                      search_fn: Optional[Callable[[str, int], list]] = None,
                      backends: Optional[tuple] = None, timeout: float = 15.0) -> dict:
    """多来源文献检索：按 backends 顺序尝试，合并去重，返回 {query, results, errors}。

    backends 为 None 时自动选择：配置了 Sciverse token 则 sciverse 优先，否则 arXiv/Semantic Scholar。
    """
    if backends is None:
        backends = _auto_backends()
    result = {"query": str(query), "results": [], "errors": []}
    if search_fn is not None:
        try:
            rows = list(search_fn(query, limit) or [])
            result["results"] = rows[:limit]
        except Exception as exc:
            result["errors"].append(f"{type(exc).__name__}: {exc}")
        return result
    if not online:
        result["errors"].append("离线模式：未执行网络检索")
        return result
    seen: set = set()
    for b in backends:
        fn = {"sciverse": search_sciverse, "arxiv": search_arxiv,
              "semantic_scholar": search_semantic_scholar}.get(b)
        if fn is None:
            continue
        try:
            rows = fn(query, max_results=limit, timeout=timeout)
        except Exception as exc:
            result["errors"].append(f"{b}: {type(exc).__name__}: {exc}")
            continue
        for r in rows:
            key = (r.get("url") or "") or (r.get("doi") or "") or (r.get("title") or "").lower()
            if key and key in seen:
                continue
            seen.add(key)
            result["results"].append(r)
        if len(result["results"]) >= limit:
            result["results"] = result["results"][:limit]
            break
    return result


# ---------------------------------------------------------------------------- 引用格式
def _split_author(name: str) -> tuple[str, str]:
    """把 'Yi-Chia Wang' / '张伟' 拆成 (姓, 名)。"""
    name = _clean(name)
    if not name:
        return "", ""
    if " " in name:
        parts = name.split(" ")
        return parts[-1], " ".join(parts[:-1])
    if len(name) >= 3 and all("\u4e00" <= ch <= "\u9fff" for ch in name):
        return name[0], name[1:]
    return name, ""


def format_citation(src: dict, style: str = "apa") -> str:
    """把来源格式化成参考文献条目（默认 APA 第 7 版风格，中文作者照常）。"""
    authors = src.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    names = []
    for a in authors[:6]:
        sur, given = _split_author(a)
        if not sur:
            continue
        initials = " ".join(f"{p[0]}." for p in re.split(r"[\s\-]+", given) if p) if given and given.isascii() else given
        names.append(f"{sur}, {initials}".strip().rstrip(","))
    if len(authors) > 6:
        names.append("等")
    author_str = ", ".join(names) if names else "佚名"
    year = src.get("year") or "n.d."
    title = _clean(src.get("title") or "")
    venue = _clean(src.get("venue") or "")
    url = str(src.get("url") or "").strip()
    doi = str(src.get("doi") or "").strip()
    tail = ""
    if doi:
        tail = f" https://doi.org/{doi}" if not doi.startswith("http") else f" {doi}"
    elif url:
        tail = f" {url}"
    out = f"{author_str} ({year}). {title}."
    if style == "gb" and venue:
        out = f"{author_str}. {title}[J]. {venue}, {year}." if not url else f"{author_str}. {title}[EB/OL]. {venue}, {year}. {url}"
    elif venue:
        out += f" {venue}."
    return (out + tail).strip()


def citation_key(src: dict) -> str:
    authors = src.get("authors") or []
    first = authors[0] if authors else "anon"
    sur = re.sub(r"[^A-Za-z]", "", _split_author(first)[0]).lower() or "anon"
    words = re.findall(r"[A-Za-z\u4e00-\u9fff]+", str(src.get("title") or ""))
    w = re.sub(r"[^A-Za-z]", "", words[0]).lower() if words else "paper"
    if not w:
        w = "paper"
    return f"{sur}{src.get('year') or 'nd'}{w}"


def bibtex(src: dict) -> str:
    """生成 BibTeX 条目。"""
    authors = src.get("authors") or []
    if isinstance(authors, str):
        authors = [authors]
    au = " and ".join(_split_author(a)[0] + (", " + _split_author(a)[1] if _split_author(a)[1] else "") for a in authors)
    venue = str(src.get("venue") or "").lower()
    kind = "inproceedings" if any(k in venue for k in ("conference", "proceedings", "cvpr", "neurips", "acl", "emnlp", "icml", "iclr")) else "article"
    fields = [
        ("title", _clean(src.get("title") or "")),
        ("author", au),
        ("year", str(src.get("year") or "")),
        ("journal" if kind == "article" else "booktitle", str(src.get("venue") or "")),
        ("doi", str(src.get("doi") or "")),
        ("url", str(src.get("url") or "")),
    ]
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields if v)
    return f"@{kind}{{{citation_key(src)},\n{body}\n}}"


def references_markdown(sources: list[dict], style: str = "apa") -> str:
    lines = []
    for s in sources:
        lines.append(f"- {format_citation(s, style)}")
    return "\n".join(lines) if lines else "（暂无参考文献）"