"""Amika 上网学习 + 自写代码（0.20.0）—— 纯 Python 标准库自研。

能力：
1. 上网学习：抓取公开网页 / 官方文档，提取正文与代码块，沉淀为本地经验库（JSON 课程）；
2. 自写代码：根据任务关键词 + 从网页学到的参考资料，自行组合/生成 Python 模块；
3. 自校验：AST 语法检查、可选沙箱运行（限定在生成目录内、带超时）；
4. 诚实边界：不执行网页抓取到的陌生代码（只作注释参考），生成代码默认写入独立沙箱目录，不直接改核心源码。
"""
from __future__ import annotations

import ast
import hashlib
import html as _html_mod
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from . import __version__

USER_AGENT = "AmikaNG-SelfCode/0.20 (+stdlib; educational)"
MAX_PAGE_BYTES = 512 * 1024
MAX_CODE_BLOCKS = 8
DOC_FALLBACK = {
    "list": "https://docs.python.org/3/tutorial/datastructures.html",
    "dict": "https://docs.python.org/3/tutorial/datastructures.html",
    "set": "https://docs.python.org/3/tutorial/datastructures.html",
    "json": "https://docs.python.org/3/library/json.html",
    "http.server": "https://docs.python.org/3/library/http.server.html",
    "httpserver": "https://docs.python.org/3/library/http.server.html",
    "urllib": "https://docs.python.org/3/library/urllib.request.html",
    "asyncio": "https://docs.python.org/3/library/asyncio.html",
    "sqlite3": "https://docs.python.org/3/library/sqlite3.html",
    "pathlib": "https://docs.python.org/3/library/pathlib.html",
    "threading": "https://docs.python.org/3/library/threading.html",
    "socket": "https://docs.python.org/3/library/socket.html",
    "argparse": "https://docs.python.org/3/library/argparse.html",
    "unittest": "https://docs.python.org/3/library/unittest.html",
    "hashlib": "https://docs.python.org/3/library/hashlib.html",
    "subprocess": "https://docs.python.org/3/library/subprocess.html",
    "re": "https://docs.python.org/3/library/re.html",
    "csv": "https://docs.python.org/3/library/csv.html",
    "random": "https://docs.python.org/3/library/random.html",
    "secrets": "https://docs.python.org/3/library/secrets.html",
    "datetime": "https://docs.python.org/3/library/datetime.html",
    "shutil": "https://docs.python.org/3/library/shutil.html",
    "os": "https://docs.python.org/3/library/os.html",
    "sys": "https://docs.python.org/3/library/sys.html",
}


class SelfCodeError(RuntimeError):
    pass


# ---------------------------------------------------------------------------- 路径与配置
def _cfg(config: Optional[dict]) -> dict:
    if not isinstance(config, dict):
        return {}
    c = config.get("selfcode") or {}
    return c if isinstance(c, dict) else {}


def state_dir(config: Optional[dict] = None) -> Path:
    custom = _cfg(config).get("state_dir") or os.environ.get("AMIKA_SELFCODE_DIR")
    if custom:
        p = Path(os.path.expanduser(str(custom)))
    else:
        try:
            from . import storage as st
            p = Path(st.resolve_file(config, "data/selfcode", purpose="selfcode"))
        except Exception:
            p = Path(__file__).resolve().parent.parent / "data" / "selfcode"
    for sub in ("", "generated"):
        try:
            (p / sub).mkdir(parents=True, exist_ok=True)
        except OSError:
            p = Path(tempfile.gettempdir()) / "amika-selfcode"
            (p / "generated").mkdir(parents=True, exist_ok=True)
            break
    return p


# ---------------------------------------------------------------------------- 联网抓取（仅公开地址，防 SSRF）
def is_public_url(url: str, *, allow_private: bool = False) -> bool:
    try:
        p = urllib.parse.urlsplit(str(url))
        if p.scheme.lower() not in ("http", "https"):
            return False
        host = p.hostname or ""
        if not host:
            return False
        if allow_private:
            return True
        infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
                return False
        return bool(infos)
    except Exception:
        return False


def fetch_url(url: str, *, timeout: float = 10.0, max_bytes: int = MAX_PAGE_BYTES,
              allow_private: bool = False) -> dict:
    """抓取网页：限制协议/体积/超时；默认拒绝私有网段与回环地址（防 SSRF）。"""
    if not is_public_url(url, allow_private=allow_private):
        raise SelfCodeError("只允许抓取公开的 http/https 地址（已阻止本地/私有网络地址）")
    req = urllib.request.Request(str(url), headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            final = resp.geturl() or url
            if not allow_private and not is_public_url(final):
                raise SelfCodeError("重定向到非公开地址，已拒绝")
            raw = resp.read(int(max_bytes) + 1)
            if len(raw) > int(max_bytes):
                raw = raw[:int(max_bytes)]
            ctype = resp.headers.get("Content-Type") if resp.headers else ""
            charset = ""
            if ctype:
                m = re.search(r"charset=([\w-]+)", ctype, re.I)
                if m:
                    charset = m.group(1)
            try:
                text = raw.decode(charset or "utf-8", "replace")
            except LookupError:
                text = raw.decode("utf-8", "replace")
            return {"ok": True, "url": final, "status": int(getattr(resp, "status", 200)),
                    "content_type": ctype or "", "bytes": len(raw), "text": text}
    except SelfCodeError:
        raise
    except Exception as exc:
        raise SelfCodeError(f"抓取失败：{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------- HTML → 正文 / 代码块


def html_to_text(html: str, *, max_chars: int = 6000) -> str:
    s = str(html or "")
    s = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|section|article|pre)>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = _html_mod.unescape(s)
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in s.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    return text[:max_chars]


def _title_of(html: str) -> str:
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", str(html or ""))
    return re.sub(r"\s+", " ", _html_mod.unescape(m.group(1))).strip()[:160] if m else ""


_LANG_ALIAS = {"js": "javascript", "py": "python", "python3": "python", "sh": "bash", "shell": "bash", "yml": "yaml"}


def _norm_lang(lang: str) -> str:
    l = (str(lang or "text").strip().lower() or "text")
    return _LANG_ALIAS.get(l, l)


def extract_code_blocks(content: str, *, is_html: bool = True) -> list[dict]:
    """从 HTML(<pre><code>) 或 Markdown(```lang) 中提取代码块。"""
    out: list[dict] = []
    s = str(content or "")
    if is_html or "<pre" in s.lower():
        for m in re.finditer(r"(?is)<pre[^>]*>\s*<code([^>]*)>(.*?)</code>\s*</pre>", s):
            attrs, body = m.group(1), m.group(2)
            lang = ""
            lm = re.search(r'class\s*=\s*["\'][^"\']*(?:language-|lang-)([\w+#.-]+)', attrs or "", re.I)
            if lm:
                lang = lm.group(1).lower()
            else:
                lm2 = re.search(r'class\s*=\s*["\']([\w+#.-]+)', attrs or "", re.I)
                if lm2:
                    lang = lm2.group(1).lower()
            code = _html_mod.unescape(re.sub(r"<[^>]+>", "", body)).strip("\n")
            if code.strip():
                out.append({"language": _norm_lang(lang or "text"), "code": code[:20000], "source": "html"})
                if len(out) >= MAX_CODE_BLOCKS * 2:
                    break
        for m in re.finditer(r"(?is)<pre([^>]*)>(.*?)</pre>", s):
            if "<code" in m.group(2).lower():
                continue
            raw = _html_mod.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip("\n")
            if raw.strip():
                lm = re.search(r'class\s*=\s*["\'][^"\']*(?:language-|lang-)([\w+#.-]+)', m.group(1) or "", re.I)
                out.append({"language": _norm_lang(lm.group(1) if lm else "text"), "code": raw[:20000], "source": "html"})
                if len(out) >= MAX_CODE_BLOCKS * 2:
                    break
    # Markdown fenced blocks（正文里可能包含）
    plain = html_to_text(s, max_chars=200000) if (is_html or "<" in s[:200]) else s
    for m in re.finditer(r"```([\w+#.-]*)\s*\n(.*?)```", plain, re.S):
        out.append({"language": _norm_lang(m.group(1) or "text"), "code": m.group(2)[:20000], "source": "markdown"})
        if len(out) >= MAX_CODE_BLOCKS * 2:
            break
    # 去重 + 截断，优先保留非 text 的代码
    seen = set()
    uniq = []
    for b in out:
        key = b["code"].strip()
        if key and key not in seen:
            seen.add(key)
            uniq.append(b)
    uniq.sort(key=lambda b: (b.get("language") == "text", len(b.get("code") or "")))
    return uniq[:MAX_CODE_BLOCKS]


# ---------------------------------------------------------------------------- 搜索（DuckDuckGo HTML + 官方文档兜底）
def _doc_fallback(query: str, limit: int = 4) -> list[dict]:
    q = str(query or "").lower()
    urls: list[str] = []
    for token in re.findall(r"[a-z_][a-z0-9_.]*", q):
        for k, u in DOC_FALLBACK.items():
            if token == k or (len(k) > 3 and k in token) or (len(token) > 3 and token in k):
                if u not in urls:
                    urls.append(u)
    if "python" in q and not urls:
        urls.append("https://docs.python.org/3/tutorial/index.html")
    return [{"title": "Python 官方文档", "url": u} for u in urls[:limit]]


def search_web(query: str, *, limit: int = 5, timeout: float = 8.0, allow_private: bool = False) -> dict:
    """用 DuckDuckGo HTML 端点检索；失败时返回 Python 官方文档兜底结果。"""
    q = str(query or "").strip()
    if not q:
        return {"ok": False, "query": q, "results": [], "error": "缺少搜索关键词"}
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
    results: list[dict] = []
    err = ""
    try:
        page = fetch_url(url, timeout=timeout, allow_private=allow_private)
        html = page["text"]
        for m in re.finditer(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
            href = _html_mod.unescape(m.group(1))
            title = _html_mod.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
            if "uddg=" in href:
                try:
                    href = urllib.parse.unquote(urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)["uddg"][0])
                except Exception:
                    pass
            if href.startswith("http") and not any(r["url"] == href for r in results):
                results.append({"title": title[:160] or href, "url": href})
            if len(results) >= int(limit):
                break
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
    if not results:
        results = _doc_fallback(q, limit=limit)
    out = {"ok": bool(results), "query": q, "results": results[:int(limit)]}
    if err:
        out["fallback"] = True
        out["note"] = "联网搜索不可用，已使用 Python 官方文档兜底：" + err
    return out


# ---------------------------------------------------------------------------- 学习经验库
def _lessons_path(config: Optional[dict] = None) -> Path:
    return state_dir(config) / "lessons.json"


def load_lessons(config: Optional[dict] = None, *, query: Optional[str] = None, limit: int = 20) -> list[dict]:
    p = _lessons_path(config)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        items = data.get("lessons") if isinstance(data, dict) else []
        if not isinstance(items, list):
            items = []
    except Exception:
        items = []
    if query:
        toks = [t for t in re.findall(r"[\w\u4e00-\u9fff]+", str(query).lower()) if len(t) >= 2]
        def score(it: dict) -> int:
            blob = " ".join([str(it.get("title") or ""), str(it.get("url") or ""), str(it.get("text") or ""),
                             " ".join(str(b.get("code") or "") for b in (it.get("code_blocks") or []))]).lower()
            return sum(1 for t in toks if t in blob)
        items = sorted(items, key=lambda it: (score(it), it.get("fetched_at") or 0), reverse=True)
    else:
        items = sorted(items, key=lambda it: it.get("fetched_at") or 0, reverse=True)
    return items[:int(limit)]


def _save_lessons(config: Optional[dict], lessons: list[dict]) -> Path:
    p = _lessons_path(config)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ok": True, "version": __version__, "updated_at": int(time.time()), "lessons": lessons}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def learn_from_web(urls: Optional[list[str]] = None, query: Optional[str] = None, *,
                   config: Optional[dict] = None, max_pages: int = 5, timeout: float = 10.0,
                   allow_private: bool = False) -> dict:
    """上网学习：抓取 URL（或先搜索 query 再抓取）→ 提取正文与代码块 → 写入本地经验库。"""
    targets: list[dict] = []
    errors: list[str] = []
    search_info: dict = {}
    clean_urls = [str(u).strip() for u in (urls or []) if str(u).strip().startswith(("http://", "https://"))]
    if clean_urls:
        targets = [{"url": u, "title": ""} for u in clean_urls[:int(max_pages)]]
    elif query:
        search_info = search_web(query, limit=int(max_pages), timeout=min(timeout, 8.0), allow_private=allow_private)
        targets = search_info.get("results") or []
        if not targets:
            errors.append(search_info.get("note") or search_info.get("error") or "未找到可学习的网页")
    else:
        return {"ok": False, "error": "需要提供网址（urls）或搜索主题（query）"}
    lessons = load_lessons(config, limit=1000)
    by_key = {(it.get("url") or ""): i for i, it in enumerate(lessons)}
    learned: list[dict] = []
    total_blocks = 0
    for t in targets[:int(max_pages)]:
        url = t.get("url")
        try:
            page = fetch_url(url, timeout=timeout, allow_private=allow_private)
        except Exception as exc:
            errors.append(f"{url}: {exc}")
            continue
        html = page["text"]
        is_html = "<html" in html[:2000].lower() or "<body" in html[:2000].lower() or "<pre" in html.lower() or "<title" in html[:5000].lower()
        title = _title_of(html) if is_html else ""
        blocks = extract_code_blocks(html, is_html=is_html)
        text = html_to_text(html, max_chars=3000) if is_html else html[:3000]
        lesson = {
            "id": "lesson_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:12],
            "url": page.get("url") or url,
            "title": title or t.get("title") or page.get("url") or url,
            "query": query or "",
            "fetched_at": int(time.time()),
            "chars": len(html),
            "text": text,
            "code_blocks": blocks,
            "language": blocks[0]["language"] if blocks else "",
        }
        learned.append(lesson)
        total_blocks += len(blocks)
        key = lesson["url"]
        if key in by_key:
            lessons[by_key[key]] = lesson
        else:
            by_key[key] = len(lessons)
            lessons.append(lesson)
        try:
            with open(state_dir(config) / "lessons.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({k: lesson[k] for k in ("id", "url", "title", "query", "fetched_at", "language")}, ensure_ascii=False) + "\n")
        except OSError:
            pass
    if learned:
        _save_lessons(config, lessons[-500:])
    return {"ok": bool(learned), "query": query or "", "sources": [
        {"url": l["url"], "title": l["title"], "chars": l["chars"], "code_blocks": len(l["code_blocks"])} for l in learned],
        "lessons": [l["id"] for l in learned], "code_blocks": total_blocks,
        "search": search_info if query else {}, "errors": errors, "stored": len(lessons[-500:]) if learned else 0}


# ---------------------------------------------------------------------------- 自写代码模板库
# (关键词列表, 需要的 import, 函数体代码)
_TEMPLATES: list[dict] = [
    {"key": "sort", "keywords": ["排序", "sort"], "imports": [], "code": '''def sort_items(items, key=None, reverse=False):
    """对可迭代对象排序并返回列表。"""
    return sorted(list(items), key=key, reverse=reverse)
'''},
    {"key": "dedupe", "keywords": ["去重", "去重复", "unique", "dedupe"], "imports": [], "code": '''def dedupe_items(items):
    """保序去重（支持不可哈希元素）。"""
    seen = set()
    out = []
    for item in items:
        try:
            marker = ("h", item)
            if marker in seen:
                continue
            seen.add(marker)
        except TypeError:
            marker = ("r", repr(item))
            if marker in seen:
                continue
            seen.add(marker)
        out.append(item)
    return out
'''},
    {"key": "json", "keywords": ["json", "配置读取", "读取配置", "写配置"], "imports": ["import json", "from pathlib import Path"], "code": '''def load_json(path, default=None):
    """读取 JSON 文件；不存在或损坏时返回 default。"""
    p = Path(path)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path, data, indent=2):
    """原子写入 JSON 文件（先写临时文件再替换）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")
    import os
    os.replace(tmp, p)
    return str(p)
'''},
    {"key": "http_server", "keywords": ["http 服务", "http服务", "http服务器", "http server", "web服务", "web 服务", "静态服务器"], "imports": ["from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer", "import json"], "code": '''class SimpleHandler(BaseHTTPRequestHandler):
    """最小 JSON HTTP 服务处理器。"""
    def do_GET(self):
        body = json.dumps({"ok": True, "path": self.path}, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def serve(host="127.0.0.1", port=8000):
    """启动简易 HTTP 服务（默认仅本机回环地址）。"""
    server = ThreadingHTTPServer((host, int(port)), SimpleHandler)
    try:
        server.serve_forever()
    finally:
        server.server_close()
'''},
    {"key": "http_get", "keywords": ["http get", "http请求", "http 请求", "抓取网页", "爬取", "下载网页", "fetch", "urllib"], "imports": ["import urllib.request", "import urllib.error"], "code": '''def fetch_text(url, timeout=10.0, max_bytes=512 * 1024):
    """抓取网页文本（带 User-Agent、超时与体积上限）。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; AmikaNG)"})
    try:
        with urllib.request.urlopen(req, timeout=float(timeout)) as resp:
            raw = resp.read(int(max_bytes) + 1)[:int(max_bytes)]
            charset = resp.headers.get_content_charset() if resp.headers else None
            return raw.decode(charset or "utf-8", "replace")
    except urllib.error.URLError as exc:
        raise RuntimeError(f"抓取失败: {exc}") from exc
'''},
    {"key": "disk", "keywords": ["磁盘", "文件大小", "目录大小", "human size", "human_size"], "imports": ["import os", "from pathlib import Path"], "code": '''def human_size(num_bytes):
    """把字节数格式化为易读字符串。"""
    n = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0
    return f"{n:.1f} TB"


def dir_size(path, max_files=10000):
    """统计目录中文件总大小（字节）。"""
    total = count = 0
    for root, dirs, files in os.walk(Path(path)):
        for fn in files:
            count += 1
            if count > max_files:
                return total
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                pass
    return total
'''},
    {"key": "retry", "keywords": ["重试", "retry"], "imports": ["import time", "import functools"], "code": '''def retry(times=3, delay=0.5, exceptions=(Exception,)):
    """装饰器：失败自动重试，带指数退避。"""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            last = None
            for attempt in range(max(1, int(times))):
                try:
                    return fn(*args, **kwargs)
                except exceptions as exc:
                    last = exc
                    if attempt + 1 < times:
                        time.sleep(float(delay) * (2 ** attempt))
            raise last
        return wrapper
    return deco
'''},
    {"key": "cache", "keywords": ["缓存", "cache", "memo"], "imports": ["import functools"], "code": '''def memoize(fn):
    """带缓存结果的函数装饰器（参数需可哈希）。"""
    cache = {}

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        key = (args, tuple(sorted(kwargs.items())))
        if key not in cache:
            cache[key] = fn(*args, **kwargs)
        return cache[key]

    wrapper.cache = cache
    return wrapper
'''},
    {"key": "cli", "keywords": ["命令行", "参数解析", "argparse", "cli"], "imports": ["import argparse"], "code": '''def build_parser():
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(description="AmikaNG 生成示例 CLI")
    parser.add_argument("--name", default="world", help="要问候的名字")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    print(f"Hello, {args.name}!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''},
    {"key": "csv", "keywords": ["csv", "表格文件"], "imports": ["import csv", "from pathlib import Path"], "code": '''def read_csv_rows(path, encoding="utf-8-sig"):
    """读取 CSV 为字典列表。"""
    with open(Path(path), "r", encoding=encoding, newline="") as fh:
        return list(csv.DictReader(fh))


def write_csv_rows(path, rows, fieldnames=None, encoding="utf-8"):
    """把字典列表写入 CSV。"""
    rows = list(rows)
    if not rows and not fieldnames:
        return 0
    names = list(fieldnames or rows[0].keys())
    with open(Path(path), "w", encoding=encoding, newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=names)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)
'''},
    {"key": "stats", "keywords": ["统计", "词频", "字数", "count words", "词数"], "imports": ["import re", "from collections import Counter"], "code": '''def char_count(text):
    """统计字符数（不含空白）。"""
    return len(re.sub(r"\\s+", "", str(text or "")))


def word_freq(text, limit=20):
    """统计词频（英文按单词、中文按连续汉字切分）。"""
    tokens = re.findall(r"[A-Za-z0-9_]+|[\\u4e00-\\u9fff]", str(text or "").lower())
    return Counter(tokens).most_common(int(limit))
'''},
    {"key": "token", "keywords": ["随机密码", "随机口令", "token", "密钥生成", "密码生成"], "imports": ["import secrets", "import string", "import hashlib"], "code": '''def generate_token(nbytes=24):
    """生成 URL 安全的随机口令。"""
    return secrets.token_urlsafe(int(nbytes))


def generate_password(length=20):
    """生成同时包含大小写字母与数字的强密码。"""
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*-_=+"
    while True:
        pwd = "".join(secrets.choice(alphabet) for _ in range(max(12, int(length))))
        if (any(c.islower() for c in pwd) and any(c.isupper() for c in pwd)
                and any(c.isdigit() for c in pwd) and any(not c.isalnum() for c in pwd)):
            return pwd


def sha256_text(text):
    """计算文本 SHA-256 十六进制摘要。"""
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()
'''},
    {"key": "datetime", "keywords": ["时间戳", "日期", "时间格式化", "datetime", "timestamp"], "imports": ["from datetime import datetime, timezone"], "code": '''def now_iso():
    """返回当前本地时间的 ISO 字符串。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def timestamp_to_iso(ts):
    """Unix 时间戳 → UTC ISO 字符串。"""
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat(timespec="seconds")
'''},
    {"key": "fib", "keywords": ["斐波那契", "fibonacci", "fib"], "imports": [], "code": '''def fibonacci(n, memo=None):
    """返回第 n 个斐波那契数（迭代实现，n 从 0 开始）。"""
    n = int(n)
    if n < 0:
        raise ValueError("n 必须 >= 0")
    if memo is not None:
        if n in memo:
            return memo[n]
        val = n if n < 2 else fibonacci(n - 1, memo) + fibonacci(n - 2, memo)
        memo[n] = val
        return val
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a


def fibonacci_list(count):
    """返回前 count 个斐波那契数。"""
    out, a, b = [], 0, 1
    for _ in range(max(0, int(count))):
        out.append(a)
        a, b = b, a + b
    return out
'''},
    {"key": "bubble", "keywords": ["冒泡", "bubble"], "imports": [], "code": '''def bubble_sort(items):
    """冒泡排序（原地稳定排序，返回列表）。"""
    arr = list(items)
    n = len(arr)
    for i in range(n - 1):
        swapped = False
        for j in range(n - 1 - i):
            if arr[j] > arr[j + 1]:
                arr[j], arr[j + 1] = arr[j + 1], arr[j]
                swapped = True
        if not swapped:
            break
    return arr
'''},
    {"key": "factorial", "keywords": ["阶乘", "factorial"], "imports": [], "code": '''def factorial(n):
    """返回 n 的阶乘（n 为非负整数）。"""
    n = int(n)
    if n < 0:
        raise ValueError("n 必须 >= 0")
    result = 1
    for i in range(2, n + 1):
        result *= i
    return result
'''},
    {"key": "prime", "keywords": ["质数", "素数", "prime"], "imports": [], "code": '''def is_prime(n):
    """判断 n 是否为质数。"""
    n = int(n)
    if n < 2:
        return False
    if n in (2, 3):
        return True
    if n % 2 == 0 or n % 3 == 0:
        return False
    i = 5
    while i * i <= n:
        if n % i == 0 or n % (i + 2) == 0:
            return False
        i += 6
    return True
'''},
    {"key": "binary_search", "keywords": ["二分查找", "二分搜索", "binary search"], "imports": [], "code": '''def binary_search(items, target):
    """在升序序列中二分查找 target，返回下标或 -1。"""
    lo, hi = 0, len(items) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if items[mid] == target:
            return mid
        if items[mid] < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
'''},
    {"key": "reverse", "keywords": ["反转字符串", "字符串反转", "reverse string"], "imports": [], "code": '''def reverse_string(text):
    """返回字符串的反转结果。"""
    return str(text)[::-1]
'''},
]


def _default_template(task: str) -> dict:
    safe = str(task or "未命名任务").replace('"""', "'''").strip()[:200]
    return {"key": "generic", "imports": [], "code": f'''def solve(data=None):
    """任务：{safe}

    通用入口：返回任务描述与输入数据，便于后续扩展为专用实现。
    """
    return {{"task": """{safe}""", "data": data, "handled": data is not None}}
'''}


def _match_templates(task: str) -> list[dict]:
    low = str(task or "").lower()
    matched = []
    for tpl in _TEMPLATES:
        if any(str(k).lower() in low for k in tpl["keywords"]):
            matched.append(tpl)
    # 最多组合 3 个模板，避免生成过大
    return matched[:3]


def _comment_block(text: str, prefix: str = "# ") -> str:
    return "\n".join(prefix + ln for ln in str(text or "").splitlines()[:200])


def compose_code(task: str, *, language: str = "python", lessons: Optional[list[dict]] = None,
                 name: str = "") -> str:
    """根据任务与学习经验合成 Python 源码；其他语言仅返回可继续扩展的骨架。"""
    lang = str(language or "python").lower()
    if lang not in ("py", "python", "python3"):
        safe_task = str(task or "").replace('"', "'")[:200]
        if lang in ("sh", "bash", "shell"):
            return f"#!/usr/bin/env bash\n# 任务：{safe_task}\n# 由 AmikaNG selfcode 生成的 Bash 骨架（请按需补全）\nset -euo pipefail\necho \"{safe_task}\"\n"
        if lang in ("js", "javascript"):
            return f"// 任务：{safe_task}\n// 由 AmikaNG selfcode 生成\nfunction main() {{\n  console.log({json.dumps(safe_task, ensure_ascii=False)});\n}}\nmain();\n"
        raise SelfCodeError(f"暂不支持的语言：{language}（支持 python / bash / javascript）")
    task_safe = str(task or "未命名任务").replace('"""', "'''").strip()[:300]
    tpls = _match_templates(task) or [_default_template(task)]
    imports = []
    for t in tpls:
        for imp in t.get("imports") or []:
            if imp not in imports:
                imports.append(imp)
    bodies = [t["code"].strip() for t in tpls]
    used_lessons = [l for l in (lessons or []) if isinstance(l, dict)]
    ref_urls = [str(l.get("url") or "") for l in used_lessons if l.get("url")][:5]
    header = [f'"""AmikaNG 自写模块：{task_safe}', "", f"由 AmikaNG {__version__} selfcode 生成；请审阅后再用于生产。",
              "生成时间：" + time.strftime("%Y-%m-%d %H:%M:%S"), ""]
    if ref_urls:
        header.append("参考学习来源：")
        for u in ref_urls:
            header.append(f"  - {u}")
    if name:
        header.append(f"模块名：{name}")
    header.append('"""')
    parts = ["\n".join(header) + "\n"]
    if imports:
        parts.append("\n".join(sorted(imports)) + "\n")
    parts.append("\n\n".join(bodies) + "\n")
    # 学到的参考代码只作为注释嵌入，绝不执行陌生来源代码
    ref_blocks = []
    for l in used_lessons[:3]:
        for b in (l.get("code_blocks") or [])[:2]:
            code = str(b.get("code") or "").strip()
            if code:
                ref_blocks.append((l.get("url") or "", b.get("language") or "text", code[:1200]))
    if ref_blocks:
        parts.append("\n# ---- 以下为上网学习到的参考资料（注释，不参与执行）----\n")
        for url, blang, code in ref_blocks:
            parts.append(f"# 来源：{url} ({blang})\n{_comment_block(code)}\n")
    source = "\n".join(parts)
    # 语法自校验（无效则抛错，保证生成物至少可编译）
    try:
        ast.parse(source)
        compile(source, "<amika-selfcode>", "exec")
    except SyntaxError as exc:
        raise SelfCodeError(f"生成代码语法校验失败：{exc}")
    return source


def _safe_name(name: str, fallback: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "").strip()).strip("_").lower()
    if not s or not re.match(r"^[a-z_][a-z0-9_]*$", s):
        s = fallback
    return s[:48]


def _outline(source: str) -> dict:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {"functions": [], "classes": []}
    funcs = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    classes = [n.name for n in tree.body if isinstance(n, ast.ClassDef)]
    return {"functions": funcs, "classes": classes}


def _generated_index(config: Optional[dict]) -> Path:
    return state_dir(config) / "generated_index.json"


def list_generated(config: Optional[dict] = None, limit: int = 50) -> list[dict]:
    p = _generated_index(config)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return (data if isinstance(data, list) else [])[-int(limit):]
    except Exception:
        return []


def _record_generated(config: Optional[dict], item: dict) -> None:
    items = list_generated(config, limit=500)
    items.append(item)
    try:
        _generated_index(config).write_text(json.dumps(items[-500:], ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def write_code(task: str, *, config: Optional[dict] = None, name: Optional[str] = None,
               language: str = "python", lessons: Optional[list[dict]] = None,
               run_test: bool = False, timeout: float = 6.0) -> dict:
    """自写代码并保存到沙箱目录（data/selfcode/generated），可立即沙箱运行验证。"""
    if not str(task or "").strip():
        return {"ok": False, "error": "缺少任务描述"}
    stem = _safe_name(name or "", "amika_" + hashlib.sha1(str(task).encode("utf-8")).hexdigest()[:8])
    ext = ".py" if str(language).lower() in ("python", "py", "python3") else (".sh" if str(language).lower() in ("sh", "bash", "shell") else ".js")
    out_dir = state_dir(config) / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / (stem + ext)
    n = 2
    while path.exists():
        path = out_dir / f"{stem}_{n}{ext}"
        n += 1
    try:
        source = compose_code(task, language=language, lessons=lessons, name=path.stem)
        path.write_text(source, encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    outline = _outline(source) if ext == ".py" else {"functions": [], "classes": []}
    run = None
    if run_test and ext == ".py":
        run = run_sandbox(path, config=config, timeout=timeout)
    item = {"name": path.stem, "path": str(path), "task": str(task)[:300], "language": language,
            "created_at": int(time.time()), "lines": len(source.splitlines()),
            "functions": outline["functions"], "classes": outline["classes"],
            "validated": True, "run_ok": (run.get("ok") if isinstance(run, dict) else None)}
    _record_generated(config, item)
    return {"ok": True, "path": str(path), "name": path.stem, "code": source, "lines": item["lines"],
            "functions": outline["functions"], "classes": outline["classes"], "validated": True,
            "run": run, "lessons_used": len(lessons or []),
            "note": "已写入沙箱目录；核心源码未被自动修改，审阅后可手动集成"}


def run_sandbox(path: str | Path, *, config: Optional[dict] = None, timeout: float = 6.0,
                allow_any: bool = False) -> dict:
    """在隔离子进程中运行生成的 Python 文件（默认仅允许沙箱目录内文件，带超时）。"""
    p = Path(path).resolve()
    gen_dir = (state_dir(config) / "generated").resolve()
    if not allow_any:
        try:
            p.relative_to(gen_dir)
        except ValueError:
            return {"ok": False, "error": "安全限制：只能运行 selfcode 沙箱目录内生成的脚本"}
    if not p.is_file() or p.suffix.lower() != ".py":
        return {"ok": False, "error": f"不是可运行的 Python 文件：{p}"}
    try:
        cp = subprocess.run([sys.executable, "-I", str(p)], capture_output=True, text=True,
                            timeout=float(timeout), cwd=str(p.parent), encoding="utf-8", errors="replace")
        return {"ok": cp.returncode == 0, "returncode": cp.returncode,
                "stdout": (cp.stdout or "")[-4000:], "stderr": (cp.stderr or "")[-4000:], "timeout": False}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"运行超时（>{timeout}s）", "timeout": True}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def self_code(task: str, *, urls: Optional[list[str]] = None, query: Optional[str] = None,
              config: Optional[dict] = None, name: Optional[str] = None, language: str = "python",
              run_test: bool = False, max_pages: int = 4, timeout: float = 10.0,
              allow_private: bool = False) -> dict:
    """上网学习 → 自写代码 → 校验 →（可选）沙箱运行 的一体化闭环。"""
    learned = None
    lessons: list[dict] = []
    if urls or query:
        learned = learn_from_web(urls=urls, query=query or task, config=config, max_pages=max_pages,
                                 timeout=timeout, allow_private=allow_private)
        lessons = [l for l in load_lessons(config, query=task, limit=3) if l.get("url") in
                   {s.get("url") for s in (learned.get("sources") or [])}] or load_lessons(config, query=task, limit=3)
    else:
        lessons = load_lessons(config, query=task, limit=3)
    res = write_code(task, config=config, name=name, language=language, lessons=lessons, run_test=run_test)
    res["learned"] = learned
    res["task"] = task
    return res


# ---------------------------------------------------------------------------- 文本输出
def format_learn(res: dict) -> str:
    if not res.get("ok"):
        errs = res.get("errors") or []
        return "上网学习失败：" + (res.get("error") or "; ".join(errs[:3]) or "未获取到内容")
    lines = [f"上网学习完成：{len(res.get('sources') or [])} 个来源，{res.get('code_blocks', 0)} 个代码块（已存入本地经验库）"]
    for s in res.get("sources") or []:
        lines.append(f"  · {s.get('title')}  <{s.get('url')}>  {s.get('chars')} 字符 / {s.get('code_blocks')} 代码块")
    if res.get("search", {}).get("note"):
        lines.append("  提示：" + res["search"]["note"])
    for e in (res.get("errors") or [])[:5]:
        lines.append("  失败：" + str(e))
    return "\n".join(lines)


def format_write(res: dict) -> str:
    if not res.get("ok"):
        return f"自写代码失败：{res.get('error')}"
    lines = [f"已自写模块：{res.get('path')}（{res.get('lines')} 行，{len(res.get('functions') or [])} 个函数 / {len(res.get('classes') or [])} 个类）"]
    if res.get("learned"):
        lines.append(format_learn(res["learned"]))
    if res.get("run") is not None:
        r = res["run"]
        lines.append(f"沙箱试运行：{'通过' if r.get('ok') else '失败'}" + (f"（stdout: {r.get('stdout', '').strip()[:200]}）" if r.get("ok") else f"（{r.get('stderr') or r.get('error')}）"))
    if res.get("note"):
        lines.append("  " + res["note"])
    return "\n".join(lines)


def format_generated(items: list[dict]) -> str:
    if not items:
        return "还没有自写代码记录。试试：amika-ng selfcode write \"写一个排序和去重工具\" --run"
    lines = [f"自写代码记录（{len(items)} 条）："]
    for it in items:
        lines.append(f"  · {it.get('name')}  ->  {it.get('path')}  [{it.get('lines')} 行]")
        lines.append(f"      任务：{str(it.get('task') or '')[:80]}")
    return "\n".join(lines)


def summary(config: Optional[dict] = None) -> dict:
    lessons = load_lessons(config, limit=1000)
    gens = list_generated(config, limit=500)
    return {"ok": True, "version": __version__, "state_dir": str(state_dir(config)),
            "lessons": len(lessons), "generated": len(gens),
            "lesson_sources": [{"url": l.get("url"), "title": l.get("title")} for l in lessons[:10]]}
