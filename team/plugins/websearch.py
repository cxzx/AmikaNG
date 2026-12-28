"""网页搜索与获取：真实联网入口，搜索拿候选链接 + 抓正文抽干净文本。

无 API key 也能用（DuckDuckGo HTML 版 / Bing HTML 版），结果一律带来源 URL，
便于队列里核对。失败就明确报错，不返回编造的条目。
"""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request

from . import cfg, journal

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"


def _fetch(url: str, timeout: int = 20) -> str:
    """走 net 层：按域名自动选直连/代理，失败自动换路。"""
    try:
        from . import net  # type: ignore
    except Exception:  # noqa: BLE001
        from plugins import net  # type: ignore
    raw = net.open_url(url, timeout=timeout,
                       headers={"Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"})
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc, errors="strict")
        except Exception:  # noqa: BLE001
            continue
    return raw.decode("utf-8", errors="replace")


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\u00a0]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def search(query: str, max_results: int | None = None, provider: str | None = None) -> list[dict]:
    """搜索，返回 [{title, url, snippet}]。真实结果，失败抛异常。"""
    c = cfg("websearch")
    n = int(max_results or c.get("max_results") or 5)
    prov = (provider or c.get("provider") or "duckduckgo").lower()
    blocked = set(c.get("blocked_domains") or [])
    timeout = int(c.get("timeout_s") or 20)

    if prov == "bing":
        url = "https://www.bing.com/search?q=" + urllib.parse.quote(query)
    else:
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)

    page = _fetch(url, timeout=timeout)
    out: list[dict] = []
    if prov == "bing":
        for m in re.finditer(r'<li class="b_algo".*?<h2><a href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
            href, title = m.group(1), _strip_html(m.group(2))
            out.append({"title": title, "url": href, "snippet": ""})
    else:
        for m in re.finditer(
            r'<a rel="nofollow" class="result__a" href="([^"]+)"[^>]*>(.*?)</a>.*?'
            r'(?:<a class="result__snippet"[^>]*>(.*?)</a>)?', page, re.S):
            href, title, snip = m.group(1), _strip_html(m.group(2)), _strip_html(m.group(3) or "")
            if "uddg=" in href:
                q = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                href = (q.get("uddg") or [href])[0]
            out.append({"title": title, "url": href, "snippet": snip})
    clean = []
    for item in out:
        host = urllib.parse.urlparse(item["url"]).netloc
        if not host or any(b and b in host for b in blocked):
            continue
        clean.append(item)
        if len(clean) >= n:
            break
    journal("websearch", provider=prov, query=query[:120], results=len(clean))
    if not clean:
        raise RuntimeError(f"{prov} 没有解析到结果（可能被反爬或网络不可达）：{query[:60]}")
    return clean


def fetch(url: str, max_chars: int | None = None) -> dict:
    """抓一页正文，返回 {url, title, text, chars}。"""
    c = cfg("websearch")
    limit = int(max_chars or c.get("max_chars") or 3000)
    page = _fetch(url, timeout=int(c.get("timeout_s") or 20))
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
    title = _strip_html(m.group(1)) if m else ""
    text = _strip_html(page)
    journal("webfetch", url=url[:160], chars=len(text))
    return {"url": url, "title": title, "text": text[:limit], "chars": len(text)}


def search_and_read(query: str, top: int = 2) -> list[dict]:
    """搜完顺手抓前 N 篇正文，给成员直接可用的材料。"""
    hits = search(query, max_results=max(top, 1) + 2)
    out = []
    for h in hits[:top]:
        try:
            page = fetch(h["url"])
            out.append({**h, "text": page["text"]})
        except Exception as exc:  # noqa: BLE001
            out.append({**h, "text": "", "error": f"{type(exc).__name__}: {exc}"[:120]})
    return out


if __name__ == "__main__":
    for row in search("青龙研发组 AmikaNG"):
        print(json.dumps(row, ensure_ascii=False))