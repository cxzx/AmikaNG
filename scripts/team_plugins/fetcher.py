"""联网取文（成员此前完全断网，只能靠模型记忆写接口，天然会编）。

只做「取一个已知 URL 的正文」，不做搜索：搜索要第三方 key，等定方案再开。
安全约束：只允许 http/https、拒绝内网/回环地址、限 200KB、1 天缓存。
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlparse

UA = {"User-Agent": "AmikaTeamBot/1.0 (+local research; contact: owner)"}
MAX_BYTES = 200_000
CACHE_TTL = 86_400


def _blocked_host(host: str) -> bool:
    if not host:
        return True
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return True
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return True
    return not host or host.lower() in ("localhost",)


def extract_html(html: str) -> str:
    from lxml import html as LH
    try:
        tree = LH.fromstring(html)
    except Exception:  # noqa: BLE001
        return re.sub(r"<[^>]+>", " ", html)
    for bad in tree.xpath("//script|//style|//nav|//footer|//header|//aside|//form"):
        bad.getparent().remove(bad)
    main = tree.xpath("//main|//article") or [tree]
    text = main[0].text_content()
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()


def fetch(url: str, cache_dir: str | Path, max_chars: int = 8000) -> str:
    u = urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError(f"只允许 http/https：{url}")
    if _blocked_host(u.hostname or ""):
        raise ValueError(f"拒绝内网/不可解析地址：{u.hostname}")
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    cp = cache / f"{key}.txt"
    meta = cache / f"{key}.url"
    if cp.exists() and time.time() - cp.stat().st_mtime < CACHE_TTL:
        body = cp.read_text(encoding="utf-8", errors="ignore")
        return f"[缓存] {url}\n\n{body[:max_chars]}"
    import requests
    r = requests.get(url, headers=UA, timeout=20, stream=True, allow_redirects=True)
    r.raise_for_status()
    ctype = r.headers.get("content-type", "")
    raw = b""
    for chunk in r.iter_content(8192):
        raw += chunk
        if len(raw) >= MAX_BYTES:
            break
    enc = r.encoding or "utf-8"
    text = raw.decode(enc, errors="replace")
    if "html" in ctype or text.lstrip().lower().startswith(("<!doctype", "<html")):
        text = extract_html(text)
    text = text.strip()
    cp.write_text(text, encoding="utf-8")
    meta.write_text(f"{url}\n{time.strftime('%Y-%m-%d %H:%M')}\n", encoding="utf-8")
    tag = f"[{r.status_code} {ctype.split(';')[0]} {len(text)}字]"
    return f"{tag} {url}\n\n{text[:max_chars]}"