"""学术资源门户 API（AmikaNG 自研能力：文献检索 / 论文语料采集 / 抗失效兜底）。

对接用户自购的学术资源门户（卡密登录 → 入口 → CNKI 风格检索），把"找论文"变成可编程 API：
    portal = AcademicPortal()            # 凭据来自环境变量或本机配置文件，绝不写进仓库
    data = portal.search("深度学习", page=1, size=20)

抗第三方失效设计（站点是第三方资源，随时可能失效/关站/换域名/改版）：
1. 多线路回退：线路二直连 IP → 线路一域名 → 备用域名，逐条尝试；也可用 AMIKA_PORTAL_BASE / --base 覆盖；
2. 本地缓存：每次成功检索的元数据落盘 ~/.amika/portal_cache/，站点挂了可用 --offline 继续查旧结果；
3. 公共开放源兜底：门户失败（或 --source openalex）时自动切 OpenAlex（api.openalex.org，免卡密）返回同结构结果；
4. 语料永久化：--save-jsonl 把元数据追加进本地 JSONL（去重），不再依赖站点存活；
5. 报错分类：PortalError 明确区分卡密失效 / 入口超时 / 检索失败 / 全部线路不可达。

诚实边界（实测结论）：
- 登录、入口跳转、检索（/kns8s/brief/grid）可纯 HTTP(urllib) 完成，结果含题名/作者/来源/发表时间/库/被引/下载/链接；
- 结果里的链接是 CNKI 摘要页直链（kns.cnki.net/kcms2/article/abstract?v=...）；
- 门户的 /doDownload 需要 ddata（含站点侧 md5 签名）且由 CNKI 风控令牌（TrackRisk auc）触发服务端改写，
  纯 HTTP 无法、也不应绕过风控伪造；PDF 原文请在浏览器中打开链接人工下载，本模块不伪造签名。
- 凭据仅保存在本机（环境变量 AMIKA_PORTAL_CARD/AMIKA_PORTAL_PWD，或 ~/.amika/academic_portal.json）。
"""
from __future__ import annotations

import hashlib
import http.cookiejar
import json
import os
import re
import sys
import time
import datetime as _dt
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
_DEFAULT_BASES = (
    "http://175.27.157.42",          # 线路二：直连 IP（系统代理异常时仍可用）
    "http://www.xueshu789.cc",       # 线路一：域名（站点只有 80 端口，无 HTTPS）
    "http://www.xueshu789.com",      # 备用域名
)


def _bases() -> tuple[str, ...]:
    """门户线路不写死：AMIKA_PORTAL_HOSTS(逗号分隔) > AMIKA_PORTAL_BASE > 默认线路。

    站点会换域名/关停/换 IP，写死三条线路迟早全废，所以把线路交给配置，
    并保留「检索结果落盘 + OpenAlex 公共源兜底」，站点挂了仍能出数据。
    """
    env_hosts = os.environ.get("AMIKA_PORTAL_HOSTS", "").strip()
    if env_hosts:
        return tuple(h.strip().rstrip("/") for h in env_hosts.split(",") if h.strip())
    single = os.environ.get("AMIKA_PORTAL_BASE", "").strip()
    if single:
        return (single.rstrip("/"),)
    return _DEFAULT_BASES


BASE_CANDIDATES = _bases()
SETDOMAIN_HOSTS = ("http://82.157.23.222:5888", "http://120.53.241.46:5888")
ENTRY_ITEM = "1"                     # /dbItem/1：知网 PDF（最好用）
OPENALEX_API = "https://api.openalex.org/works"
KUAKU_CODE = "YSTT4HG0,LSTPFY1C,EMRPGLPA,JUP3MUPD,MPMFIG1A,WQ0UVIAA,BLZOG7CK,PWFIRAGL,NN3FJMUV,NLBO1Z6R"


class PortalError(RuntimeError):
    """学术门户登录/入口/检索失败（message 已含原因分类）。"""


def credentials_path() -> Path:
    env = os.environ.get("AMIKA_PORTAL_CONFIG")
    if env:
        return Path(env)
    return Path.home() / ".amika" / "academic_portal.json"


def cache_dir() -> Path:
    env = os.environ.get("AMIKA_PORTAL_CACHE")
    if env:
        return Path(env)
    return Path.home() / ".amika" / "portal_cache"


def load_credentials(path=None) -> tuple[str, str]:
    """读取卡密：环境变量 AMIKA_PORTAL_CARD/PWD > 本机配置文件。"""
    card = os.environ.get("AMIKA_PORTAL_CARD", "")
    pwd = os.environ.get("AMIKA_PORTAL_PWD", "")
    if card and pwd:
        return card, pwd
    p = Path(path) if path else credentials_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        card = card or str(data.get("card") or data.get("username") or "")
        pwd = pwd or str(data.get("password") or data.get("pwd") or "")
    except OSError:
        pass
    except ValueError as e:
        raise PortalError(f"凭据文件格式错误：{p}（{e}）") from e
    return card, pwd


def save_credentials(card: str, password: str, path=None) -> Path:
    """把卡密写入本机文件（仅本机，权限 600），便于 CLI 重复使用；绝不进仓库。"""
    p = Path(path) if path else credentials_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"card": card, "password": password}, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


class HttpSession:
    """极简 urllib 会话：cookie jar + 直连（默认绕过系统代理）。"""

    def __init__(self, timeout: float = 30.0, use_system_proxy: bool = False):
        self.timeout = timeout
        self.cookies = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(self.cookies)]
        if not use_system_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        self._op = urllib.request.build_opener(*handlers)
        # 直连失败（境外源常见 SSL: UNEXPECTED_EOF）时改走系统代理重试一次，仍然失败才抛
        sys_handlers = [urllib.request.HTTPCookieProcessor(self.cookies)]
        self._op_proxy = urllib.request.build_opener(*sys_handlers)

    def _open(self, req, timeout: float):
        try:
            return self._op.open(req, timeout=timeout)
        except urllib.error.HTTPError:
            raise
        except Exception:
            return self._op_proxy.open(req, timeout=timeout)

    def request(self, url: str, data: bytes | None = None, headers: dict | None = None) -> dict:
        h = {"User-Agent": UA}
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, data=data, headers=h)
        try:
            with self._open(req, self.timeout) as r:
                return {"status": getattr(r, "status", 200), "url": r.geturl(),
                        "headers": dict(r.headers), "body": r.read()}
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            return {"status": e.code, "url": getattr(e, "url", url), "headers": dict(e.headers or {}), "body": body}
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            return {"status": e.code, "url": getattr(e, "url", url), "headers": dict(e.headers or {}), "body": body}


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _split_tds(row_html: str) -> dict[str, str]:
    """把一行 <tr> 拆成 {td class: 内部 HTML}（同 class 取第一个）。"""
    out: dict[str, str] = {}
    for attrs, body in re.findall(r"<td([^>]*)>(.*?)</td>", row_html, flags=re.S):
        m = re.search(r"class\s*=\s*['\"]?([\w\- ]+)", attrs)
        cls = (m.group(1).strip().split()[0] if m else "").lower()
        out.setdefault(cls, body)
    return out


def parse_grid(html: str) -> tuple[int, list[dict]]:
    """解析 /kns8s/brief/grid 的 HTML 片段 → (总数, 结果列表)。"""
    total = 0
    m = re.search(r"<em[^>]*>\s*([\d,]+)\s*</em>", html or "")
    if m:
        try:
            total = int(m.group(1).replace(",", ""))
        except ValueError:
            total = 0
    results: list[dict] = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html or "", flags=re.S):
        tds = _split_tds(row)
        name = tds.get("name", "")
        if not name:
            continue
        a = re.search(r"<a[^>]*href\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", name, flags=re.S)
        link = unescape(a.group(1)).strip() if a else ""
        title = _text(a.group(2)) if a else _text(name)
        authors = [_text(x) for x in re.findall(r"<a[^>]*>(.*?)</a>", tds.get("author", ""), flags=re.S)]
        authors = [x for x in authors if x]
        results.append({
            "rank": _text(tds.get("seq", "")) or str(len(results) + 1),
            "title": title,
            "authors": authors,
            "source": _text(tds.get("source", "")),
            "date": _text(tds.get("date", "")),
            "db": _text(tds.get("data", "")),
            "cited": _text(tds.get("quote", "")),
            "downloads": _text(tds.get("download", "")),
            "link": link,
            "wrapped": "doDownload" in link,
        })
    return total, results


def build_query_json(query: str) -> str:
    qj = {
        "Platform": "", "Resource": "CROSSDB", "Classid": "WD0FTY92", "Products": "",
        "QNode": {"QGroup": [{"Key": "Subject", "Title": "", "Logic": 0,
                              "Items": [{"Field": "SU", "Value": query, "Operator": "TOPRANK", "Logic": 0,
                                         "Vector": "", "options": {}, "Title": "主题"}],
                              "ChildItems": []}]},
        "ExScope": 1, "SimpTrad": "0", "SearchType": 2, "Rlang": "CHINESE",
        "KuaKuCode": KUAKU_CODE, "View": "changeDBCh", "SearchFrom": 1,
    }
    return json.dumps(qj, ensure_ascii=False)


# ---------------------------------------------------------------- 公共开放源兜底
def openalex_abstract(inv_index) -> str:
    """把 OpenAlex 的 `abstract_inverted_index`（词→位置列表）还原成正常摘要文本。

    OpenAlex 不直接给摘要字符串，只给倒排索引；按位置回填即可，纯本地算法，不依赖任何库。
    """
    if not isinstance(inv_index, dict) or not inv_index:
        return ""
    slots: dict[int, str] = {}
    for word, positions in inv_index.items():
        for pos in positions or []:
            try:
                slots[int(pos)] = str(word)
            except (TypeError, ValueError):
                continue
    if not slots:
        return ""
    return " ".join(slots[i] for i in sorted(slots))


def openalex_key() -> str:
    """OpenAlex key：环境变量 > 本机凭据文件（%USERPROFILE%\\.amika\\literature_creds.json 的 openalex.api_key）。

    只读本地文件，不打印明文、不进仓库；两处都没有就返回空串，调用方据此如实报 429。
    """
    key = (os.environ.get("AMIKA_OPENALEX_KEY") or "").strip()
    if key:
        return key
    try:
        from .literature_auth import load_creds
        return str(((load_creds().get("openalex") or {}).get("api_key") or "")).strip()
    except Exception:  # 凭据文件坏了不该让检索整体崩
        return ""


def openalex_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                    *, year: int | None = None, country: str = "", open_access: bool = False,
                    sort_by: str = "", date_from: str = "", date_to: str = "") -> dict:
    """OpenAlex 检索（门户失效时的兜底源），返回与门户同结构的结果。

    2026-12-27 实测：**无 key 的请求已被 OpenAlex 拒**（429「Insufficient budget. This request has no
    API key」），所以这里必须支持 `AMIKA_OPENALEX_KEY`；没配 key 时如实报错，让上层落到 Crossref/S2。

    参数照 PaperMCP 那套用法对齐：年份、国家、只看开放获取、按引用量/日期排序，
    摘要走 `abstract_inverted_index` 还原（PaperMCP 也是这么做的，思路一致，代码自写）。
    """
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    http = http or HttpSession(timeout=25.0)
    params = {"search": query, "page": str(max(1, int(page))), "per-page": str(max(1, min(50, int(size)))),
              "mailto": os.environ.get("AMIKA_OPENALEX_MAILTO", "amikang@example.com")}
    filters = []
    if year:
        filters.append(f"publication_year:{int(year)}")
    if date_from:
        filters.append(f"from_publication_date:{str(date_from)[:10]}")
    if date_to:
        filters.append(f"to_publication_date:{str(date_to)[:10]}")
    if country:
        filters.append(f"authorships.institutions.country_code:{str(country).upper()}")
    if open_access:
        filters.append("is_oa:true")
    if filters:
        params["filter"] = ",".join(filters)
    if sort_by in ("cited_by_count", "publication_date"):
        params["sort"] = f"{sort_by}:desc"
    headers = {"Accept": "application/json"}
    key = openalex_key()
    if key:
        params["api_key"] = key
        headers["Authorization"] = f"Bearer {key}"
    r = http.request(OPENALEX_API + "?" + urllib.parse.urlencode(params), headers=headers)
    if r["status"] == 429:
        raise PortalError("OpenAlex 限流/需要 key（429）：配 AMIKA_OPENALEX_KEY（免费申请）后再用")
    if r["status"] != 200:
        raise PortalError(f"OpenAlex 备用源检索失败（status={r['status']}）")
    try:
        js = json.loads(r["body"].decode("utf-8", "replace"))
    except ValueError as e:
        raise PortalError(f"OpenAlex 返回非 JSON：{e}") from e
    results = []
    for i, w in enumerate(js.get("results") or []):
        loc = w.get("primary_location") or {}
        src = (loc.get("source") or {}) or {}
        authors = [(((a.get("author") or {}).get("display_name")) or "") for a in (w.get("authorships") or [])]
        results.append({
            "rank": str(i + 1 + (max(1, int(page)) - 1) * max(1, int(size))),
            "title": w.get("display_name") or w.get("title") or "",
            "authors": [a for a in authors if a],
            "source": src.get("display_name") or "",
            "date": w.get("publication_date") or str(w.get("publication_year") or ""),
            "db": "OpenAlex",
            "cited": str(w.get("cited_by_count") or 0),
            "downloads": "",
            "link": w.get("doi") or loc.get("landing_page_url") or w.get("id") or "",
            "abstract": openalex_abstract(w.get("abstract_inverted_index")),
            "is_oa": (w.get("open_access") or {}).get("is_oa"),
            "wrapped": False,
        })
    return {"query": query, "page": int(page), "size": int(size), "total": int(js.get("meta", {}).get("count") or 0),
            "results": results, "source": "openalex"}


# ---------------------------------------------------------------- 更多公共开放源兜底（Crossref / arXiv）
CROSSREF_API = "https://api.crossref.org/works"
# Semantic Scholar Graph API：免密可用（共享池限流很紧），配 AMIKA_S2_API_KEY 后走个人额度。
# 实测 2026-12-27：keyless 一次 search 返回 200、命中 325,218 条，摘要字段 abstract 可拿。
SEMANTIC_SCHOLAR_API = "https://api.semanticscholar.org/graph/v1/paper/search"
ARXIV_API = "http://export.arxiv.org/api/query"


def crossref_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                    *, date_from: str = "", date_to: str = "", sort_by: str = "") -> dict:
    """Crossref 免卡密检索（DOI 元数据），返回与门户同结构结果。"""
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    http = http or HttpSession(timeout=25.0)
    page, size = max(1, int(page)), max(1, min(50, int(size)))
    params = {"query": query, "rows": str(size), "offset": str((page - 1) * size),
              "mailto": os.environ.get("AMIKA_OPENALEX_MAILTO", "amikang@example.com")}
    filters = []
    if date_from:
        filters.append(f"from-pub-date:{str(date_from)[:10]}")
    if date_to:
        filters.append(f"until-pub-date:{str(date_to)[:10]}")
    if filters:
        params["filter"] = ",".join(filters)
    if sort_by in ("date", "published"):
        params["sort"] = "published"
        params["order"] = "desc"
    r = http.request(CROSSREF_API + "?" + urllib.parse.urlencode(params), headers={"Accept": "application/json"})
    if r["status"] != 200:
        raise PortalError(f"Crossref 备用源检索失败（status={r['status']}）")
    try:
        js = json.loads(r["body"].decode("utf-8", "replace"))
    except ValueError as e:
        raise PortalError(f"Crossref 返回非 JSON：{e}") from e
    msg = js.get("message") or {}
    results = []
    for i, it in enumerate(msg.get("items") or []):
        title = " ".join(it.get("title") or [])
        authors = []
        for a in it.get("author") or []:
            nm = (a.get("given", "") + " " + a.get("family", "")).strip() or a.get("name", "")
            if nm:
                authors.append(nm)
        dp = ((it.get("published") or it.get("issued") or {}).get("date-parts") or [[None]])[0]
        date = "-".join(str(x) for x in dp if x is not None)
        results.append({
            "rank": str(i + 1 + (page - 1) * size),
            "title": unescape(title),
            "authors": authors,
            "source": " ".join(it.get("container-title") or []),
            "date": date,
            "db": "Crossref",
            "cited": str(it.get("is-referenced-by-count") or 0),
            "downloads": "",
            "link": it.get("DOI") and ("https://doi.org/" + it["DOI"]) or (it.get("URL") or ""),
            "abstract": re.sub(r"<[^>]+>", " ", unescape(it.get("abstract") or "")).strip(),
            "wrapped": False,
        })
    return {"query": query, "page": page, "size": size,
            "total": int(msg.get("total-results") or len(results)), "results": results, "source": "crossref"}


def arxiv_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                  *, date_from: str = "", date_to: str = "", sort_by: str = "") -> dict:
    """arXiv 免卡密检索（Atom XML），返回与门户同结构结果。"""
    import xml.etree.ElementTree as ET
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    http = http or HttpSession(timeout=25.0)
    page, size = max(1, int(page)), max(1, min(50, int(size)))
    sq = "all:" + query
    if date_from or date_to:
        d1 = str(date_from or date_to).replace("-", "")[:8] + "0000"
        d2 = str(date_to or date_from).replace("-", "")[:8] + "2359"
        sq = f"({sq}) AND submittedDate:[{d1} TO {d2}]"
    params = {"search_query": sq, "start": str((page - 1) * size), "max_results": str(size)}
    if sort_by in ("date", "submittedDate"):
        params["sortBy"] = "submittedDate"
        params["sortOrder"] = "descending"
    r = http.request(ARXIV_API + "?" + urllib.parse.urlencode(params), headers={"Accept": "application/atom+xml"})
    if r["status"] != 200:
        raise PortalError(f"arXiv 备用源检索失败（status={r['status']}）")
    try:
        root = ET.fromstring(r["body"])
    except ET.ParseError as e:
        raise PortalError(f"arXiv 返回非 Atom XML：{e}") from e
    ns = {"a": "http://www.w3.org/2005/Atom", "os": "http://a9.com/-/spec/opensearch/1.1/"}
    total_el = root.find("os:totalResults", ns)
    total = int(total_el.text) if total_el is not None and total_el.text else 0
    results = []
    for i, e in enumerate(root.findall("a:entry", ns)):
        authors = [(a.findtext("a:name", default="", namespaces=ns) or "").strip() for a in e.findall("a:author", ns)]
        results.append({
            "rank": str(i + 1 + (page - 1) * size),
            "title": re.sub(r"\s+", " ", e.findtext("a:title", default="", namespaces=ns) or "").strip(),
            "authors": [a for a in authors if a],
            "source": "arXiv",
            "date": (e.findtext("a:published", default="", namespaces=ns) or "")[:10],
            "db": "arXiv",
            "cited": "",
            "downloads": "",
            "link": (e.findtext("a:id", default="", namespaces=ns) or "").strip(),
            "abstract": re.sub(r"\s+", " ", e.findtext("a:summary", default="", namespaces=ns) or "").strip(),
            "wrapped": False,
        })
    return {"query": query, "page": page, "size": size, "total": total, "results": results, "source": "arxiv"}


def s2_key() -> str:
    """Semantic Scholar key：环境变量 > 本机凭据文件（semantic_scholar.api_key）。

    官方口径（2026-12-28 页面原文）：免密是"全员共享 1000 次/秒"，高峰期会被额外限流，所以会吃 429；
    申请到 key 后入门额度 1 次/秒、独占。key 由邮件下发，因此只从本地读，不进仓库。
    """
    key = (os.environ.get("AMIKA_S2_API_KEY") or "").strip()
    if key:
        return key
    try:
        from .literature_auth import load_creds
        return str(((load_creds().get("semantic_scholar") or {}).get("api_key") or "")).strip()
    except Exception:
        return ""


def semantic_scholar_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                            *, date_from: str = "", date_to: str = "") -> dict:
    """Semantic Scholar Graph API 检索（免密共享池极易 429；配 key 后 1 次/秒独占）。

    返回与门户同结构。摘要放 `abstract` 字段：它是英文文献，**不进 860 中文词表的训练语料**，
    只用于检索/元数据/引文补全，别拿它当"中文语料有了"。
    """
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    http = http or HttpSession(timeout=25.0)
    size = max(1, min(100, int(size)))
    offset = (max(1, int(page)) - 1) * size
    params = {"query": query, "limit": str(size), "offset": str(offset),
              "fields": "title,abstract,publicationDate,year,venue,authors,citationCount,externalIds,openAccessPdf"}
    if date_from or date_to:
        params["publicationDateOrYear"] = f"{str(date_from or date_to)[:10]}:{str(date_to or date_from)[:10]}"
    headers = {"Accept": "application/json"}
    key = s2_key()
    if key:
        headers["x-api-key"] = key
    r = http.request(SEMANTIC_SCHOLAR_API + "?" + urllib.parse.urlencode(params), headers=headers)
    if r["status"] == 429:
        why = "key 额度用尽/被限速（入门 1 次/秒）" if key else "免密共享池额度用尽"
        raise PortalError(f"Semantic Scholar 限流（429）：{why}；配 AMIKA_S2_API_KEY 或稍后再试")
    if r["status"] != 200:
        raise PortalError(f"Semantic Scholar 检索失败（status={r['status']}）")
    try:
        js = json.loads(r["body"].decode("utf-8", "replace"))
    except ValueError as e:
        raise PortalError(f"Semantic Scholar 返回非 JSON：{e}") from e
    results = []
    for i, p in enumerate(js.get("data") or []):
        ids = p.get("externalIds") or {}
        pdf = (p.get("openAccessPdf") or {}).get("url") or ""
        link = pdf or (f"https://doi.org/{ids['DOI']}" if ids.get("DOI")
                       else f"https://www.semanticscholar.org/paper/{p.get('paperId', '')}")
        results.append({
            "rank": str(i + 1 + offset),
            "title": p.get("title") or "",
            "authors": [a.get("name") or "" for a in (p.get("authors") or []) if a.get("name")],
            "source": p.get("venue") or "",
            "date": str(p.get("publicationDate") or p.get("year") or ""),
            "db": "Semantic Scholar",
            "cited": str(p.get("citationCount") or 0),
            "downloads": "",
            "link": link,
            "abstract": p.get("abstract") or "",
            "wrapped": False,
        })
    return {"query": query, "page": int(page), "size": size,
            "total": int(js.get("total") or len(results)), "results": results, "source": "semantic_scholar"}


EUROPEPMC_API = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
UNPAYWALL_API = "https://api.unpaywall.org/v2"
PMC_EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
OA_LICENSES = ("cc by", "cc-by", "cc0", "creative commons attribution", "open access")
PUBMED_ESEARCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
PUBMED_EFETCH = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def europepmc_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                     *, date_from: str = "", date_to: str = "") -> dict:
    """Europe PMC 免密检索（生物医学，含 PMC 开放获取全文链接）。

    2026-12-28 实测本机直连 200、无需 key、无共享额度限制，是医学语料的稳定题录入口。
    """
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    if date_from or date_to:
        d1 = str(date_from or date_to)[:10]
        d2 = str(date_to or date_from)[:10]
        query = f"({query}) AND (FIRST_PDATE:[{d1} TO {d2}])"
    http = http or HttpSession(timeout=25.0)
    page, size = max(1, int(page)), max(1, min(100, int(size)))
    params = {"query": query, "format": "json", "pageSize": str(size),
              "page": str(page), "resultType": "core", "synonym": "true"}
    r = http.request(EUROPEPMC_API + "?" + urllib.parse.urlencode(params), headers={"Accept": "application/json"})
    if r["status"] != 200:
        raise PortalError(f"Europe PMC 检索失败（status={r['status']}）")
    try:
        js = json.loads(r["body"].decode("utf-8", "replace"))
    except ValueError as e:
        raise PortalError(f"Europe PMC 返回非 JSON：{e}") from e
    results = []
    for i, it in enumerate(((js.get("resultList") or {}).get("result") or [])):
        pmid = it.get("pmid") or it.get("id") or ""
        doi = it.get("doi") or ""
        pmcid = it.get("pmcid") or ""
        link = (f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/" if pmcid
                else f"https://doi.org/{doi}" if doi
                else f"https://europepmc.org/article/{it.get('source', 'MED')}/{pmid}")
        results.append({
            "rank": str(i + 1 + (page - 1) * size),
            "title": re.sub(r"<[^>]+>", "", unescape(it.get("title") or "")).strip(),
            "authors": [a.strip() for a in (it.get("authorString") or "").rstrip(".").split(",") if a.strip()],
            "source": it.get("journalTitle") or it.get("bookOrReportDetails", {}).get("publisher") or "Europe PMC",
            "date": str(it.get("firstPublicationDate") or it.get("electronicPublicationDate")
                        or it.get("pubYear") or ""),
            "db": "Europe PMC",
            "cited": str(it.get("citedByCount") or 0),
            "downloads": "",
            "link": link,
            "abstract": re.sub(r"<[^>]+>", "", unescape(it.get("abstractText") or "")).strip(),
            "open_access": bool(it.get("isOpenAccess") == "Y" or pmcid),
            "wrapped": False,
        })
    total = int(js.get("hitCount") or len(results))
    return {"query": query, "page": page, "size": size, "total": total,
            "results": results, "source": "europepmc"}


def unpaywall_identity() -> str:
    """Unpaywall 只认"真实可联系的邮箱"，占位域名（example.com）会被 422 拒。

    取值顺序：环境变量 `AMIKA_UNPAYWALL_EMAIL` → 本机凭据 `unpaywall.email` → NCBI 身份邮箱。
    项目自建邮箱由团队自己申请维护，写在本地凭据里，不进仓库。
    """
    mail = (os.environ.get("AMIKA_UNPAYWALL_EMAIL") or "").strip()
    if mail:
        return mail
    try:
        from .literature_auth import load_creds
        mail = str(((load_creds().get("unpaywall") or {}).get("email") or "")).strip()
        if mail:
            return mail
    except Exception:
        pass
    return ncbi_identity()["email"]


def unpaywall_oa(doi: str, http: HttpSession | None = None) -> dict:
    """Unpaywall：给 DOI，返回合法开放获取位置（免费，只需 email 标识，不是 key）。

    用来补 PMC 之外的 OA 全文：很多期刊论文不在 PMC，但作者自存档在机构库/预印本里，
    Unpaywall 会指出 best_oa_location。我们只取它给出的 get_url（PDF/HTML）和 license，
    自己判断能不能用；没有 license 的只登记元数据。
    """
    doi = (doi or "").strip()
    if not doi:
        raise PortalError("DOI 为空")
    doi = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi, flags=re.I)
    http = http or HttpSession(timeout=25.0)
    qs = urllib.parse.urlencode({"email": unpaywall_identity()})
    r = http.request(UNPAYWALL_API + "/" + urllib.parse.quote(doi) + "?" + qs,
                     headers={"Accept": "application/json"})
    if r["status"] == 404:
        return {"doi": doi, "is_oa": False, "best_url": "", "license": "", "host": "", "note": "DOI 未收录"}
    if r["status"] != 200:
        detail = r["body"].decode("utf-8", "replace")[:160].replace("\n", " ")
        raise PortalError(f"Unpaywall 查询失败（status={r['status']}）：{detail}")
    try:
        js = json.loads(r["body"].decode("utf-8", "replace"))
    except ValueError as e:
        raise PortalError(f"Unpaywall 返回非 JSON：{e}") from e
    best = js.get("best_oa_location") or {}
    return {"doi": doi, "is_oa": bool(js.get("is_oa")),
            "best_url": best.get("url_for_pdf") or best.get("url") or "",
            "license": (best.get("license") or "").strip(),
            "host": best.get("host_type") or "",
            "title": (js.get("title") or "").strip()}


def pdf_text(raw: bytes, cap: int = 60000) -> str:
    """PDF → 纯文本。用本机已有的 pypdf；没装就返回空串（不硬依赖、不自己写解析器）。"""
    try:
        import io
        from pypdf import PdfReader
    except Exception:
        return ""
    try:
        reader = PdfReader(io.BytesIO(raw))
        out = []
        size = 0
        for page in reader.pages:
            try:
                chunk = page.extract_text() or ""
            except Exception:
                continue
            out.append(chunk)
            size += len(chunk)
            if size >= cap:
                break
        text = "\n".join(out)
        text = re.sub(r"[ \t]+", " ", text)
        text = re.sub(r"\n\s*\n+", "\n", text).strip()
        # PDF 里常有孤立代理字符（\ud83d 之类），json 写盘会炸，先按 utf-8 替换清洗
        text = text.encode("utf-8", "replace").decode("utf-8")
        return text[:cap]
    except Exception:
        return ""


def oa_html_text(url: str, http: HttpSession | None = None, cap: int = 60000) -> dict:
    """抓一个 OA 位置并把正文抽成纯文本：HTML 去标签，PDF 走 pypdf 抽字。

    实测必要性：有 OA 的期刊论文，Unpaywall 给的 best_oa_location 大多直接是 PDF，
    只认 HTML 会漏掉一半以上，所以这里补上 PDF 抽字（本机已有 pypdf）。
    返回 {url, chars, text, kind}；抽不到正文时 text 为空串。
    """
    http = http or HttpSession(timeout=30.0)
    is_pdf_url = url.lower().split("?")[0].endswith(".pdf")
    r = http.request(url, headers={"Accept": "text/html,application/pdf,application/xhtml+xml"})
    if r["status"] != 200:
        raise PortalError(f"抓取失败（status={r['status']}）")
    ctype = ((r.get("headers", {}) or {}).get("content-type", "") or "").lower()
    raw = r["body"]
    if is_pdf_url or "pdf" in ctype or raw[:5] == b"%PDF-":
        text = pdf_text(raw, cap=cap)
        note = "" if text else "PDF 抽字为空（扫描件或缺库）"
        return {"url": url, "chars": len(text), "text": text, "kind": "pdf", "note": note}
    body = raw.decode("utf-8", "replace")
    text = re.sub(r"(?is)<(script|style|nav|header|footer|aside)[^>]*>.*?</\1>", " ", body)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    text = text[:cap]
    return {"url": url, "chars": len(text), "text": text, "kind": "html"}


def ncbi_identity() -> dict:
    """NCBI 调用身份：email + tool 必填，api_key 可选（免费申请，3 次/秒 → 10 次/秒）。

    参考 cnblogs 那篇 PubMed 实战的结论：不写 email 会被拒；有 key 才谈得上批量。
    这里不引 biopython，只用标准库，限流由调用方按 key 有无决定（见 ncbi_batch_size）。
    """
    email = (os.environ.get("AMIKA_PUBMED_EMAIL") or "").strip()
    if not email:
        # 占位邮箱会被 Unpaywall/NCBI 直接拒（422），默认拿我们自己那一个真实可收信邮箱
        try:
            email = str((unpaywall_identity() or {}).get("email") or "").strip()
        except Exception:  # noqa: BLE001
            email = ""
    return {"tool": os.environ.get("AMIKA_PUBMED_TOOL", "AmikaNG"),
            "email": email,
            **({"api_key": os.environ["AMIKA_NCBI_API_KEY"]} if os.environ.get("AMIKA_NCBI_API_KEY") else {})}


def ncbi_rate() -> tuple[int, float]:
    """返回 (单批上限, 请求间隔秒)：有 key 10 次/秒、单批 200；无 key 3 次/秒、单批 100。"""
    if os.environ.get("AMIKA_NCBI_API_KEY"):
        return 200, 0.11
    return 100, 0.34


def pubmed_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                  *, date_from: str = "", date_to: str = "") -> dict:
    """PubMed E-utilities 免密检索（esearch + efetch，XML 轻量解析）。"""
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    if date_from or date_to:
        d1 = str(date_from or date_to)[:10].replace("-", "/")
        d2 = str(date_to or date_from)[:10].replace("-", "/")
        query = f'({query}) AND ("{d1}"[Date - Publication] : "{d2}"[Date - Publication])'
    http = http or HttpSession(timeout=25.0)
    batch, _gap = ncbi_rate()
    page, size = max(1, int(page)), max(1, min(batch, int(size)))
    ident = ncbi_identity()
    common = {"db": "pubmed", "term": query, **ident,
              "retstart": str((page - 1) * size), "retmax": str(size)}
    r = http.request(PUBMED_ESEARCH + "?" + urllib.parse.urlencode({**common, "retmode": "json"}),
                     headers={"Accept": "application/json"})
    if r["status"] != 200:
        raise PortalError(f"PubMed esearch 失败（status={r['status']}）")
    try:
        js = json.loads(r["body"].decode("utf-8", "replace"))
    except ValueError as e:
        raise PortalError(f"PubMed 返回非 JSON：{e}") from e
    es = js.get("esearchresult") or {}
    ids = [i for i in (es.get("idlist") or []) if i]
    total = int(es.get("count") or 0)
    if not ids:
        return {"query": query, "page": page, "size": size, "total": total, "results": [], "source": "pubmed"}
    r2 = http.request(PUBMED_EFETCH + "?" + urllib.parse.urlencode(
        {"db": "pubmed", "id": ",".join(ids), "retmode": "xml", **ident}),
        headers={"Accept": "application/xml"})
    if r2["status"] != 200:
        raise PortalError(f"PubMed efetch 失败（status={r2['status']}）")
    xml = r2["body"].decode("utf-8", "replace")
    results = []
    for i, art in enumerate(re.findall(r"<PubmedArticle>.*?</PubmedArticle>", xml, flags=re.S)):
        def pick(pattern: str) -> str:
            m = re.search(pattern, art, flags=re.S)
            return re.sub(r"<[^>]+>", "", unescape(m.group(1))).strip() if m else ""
        pmid = pick(r"<PMID[^>]*>(\d+)</PMID>")
        doi = pick(r'<ArticleId IdType="doi">([^<]+)</ArticleId>')
        abstract = " ".join(re.sub(r"<[^>]+>", "", unescape(s)).strip()
                            for s in re.findall(r"<AbstractText[^>]*>(.*?)</AbstractText>", art, flags=re.S)).strip()
        pub_date = ""
        for blk in (re.findall(r"<PubDate>.*?</PubDate>", art, flags=re.S)
                    + re.findall(r"<ArticleDate[^>]*>.*?</ArticleDate>", art, flags=re.S)):
            y = re.search(r"<Year>(\d{4})</Year>", blk)
            m = re.search(r"<Month>([^<]+)</Month>", blk)
            d = re.search(r"<Day>(\d{1,2})</Day>", blk)
            if not y:
                continue
            mon = (m.group(1).strip() if m else "1")
            months = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
                      "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
            try:
                mi = months.get(mon.lower(), int(mon)) if mon.isdigit() or mon.lower() in months else 1
            except ValueError:
                mi = 1
            di = int(d.group(1)) if d else 1
            pub_date = f"{y.group(1)}-{mi:02d}-{di:02d}"
            break
        results.append({
            "rank": str(i + 1 + (page - 1) * size),
            "title": pick(r"<ArticleTitle>(.*?)</ArticleTitle>"),
            "authors": [unescape(a).strip() for a in re.findall(r"<LastName>([^<]+)</LastName>", art)],
            "source": pick(r"<Title>(.*?)</Title>") or pick(r"<ISOAbbreviation>(.*?)</ISOAbbreviation>"),
            "date": pub_date or pick(r"<PubDate>.*?<Year>(\d{4})</Year>"),
            "db": "PubMed",
            "cited": "",
            "downloads": "",
            "link": f"https://doi.org/{doi}" if doi else f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            "abstract": abstract,
            "wrapped": False,
        })
    return {"query": query, "page": page, "size": size, "total": total,
            "results": results, "source": "pubmed"}


def pmc_fulltext(pmcid: str, *, allow_non_oa: bool = False, http: HttpSession | None = None) -> dict:
    """PMC 开放获取全文（JATS XML）：只对许可为 CC/开放获取的文章返回正文。

    - `pmcid` 可写 `PMC13885103` 或纯数字。
    - 非 OA（没有 CC 系许可）默认**只返回元数据**，`text` 留空并给出 `blocked` 原因；
      不绕过订阅墙、不把"能抓到"当成"有权用"。
    - 只取正文段落，不取参考文献表；单篇截断到 60,000 字符，避免把整本期刊拖进语料。
    """
    import xml.etree.ElementTree as ET

    pid = re.sub(r"(?i)^pmc", "", str(pmcid or "").strip())
    if not pid.isdigit():
        raise PortalError(f"PMCID 格式不对：{pmcid}")
    http = http or HttpSession(timeout=40.0)
    params = {"db": "pmc", "id": pid, "retmode": "xml", **ncbi_identity()}
    r = http.request(PMC_EFETCH + "?" + urllib.parse.urlencode(params), headers={"Accept": "application/xml"})
    if r["status"] != 200:
        raise PortalError(f"PMC efetch 失败（status={r['status']}）")
    try:
        root = ET.fromstring(r["body"])
    except ET.ParseError as e:
        raise PortalError(f"PMC 返回非 XML：{e}") from e

    def all_text(el) -> str:
        return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""

    art = root.find(".//article") or root
    title = all_text(art.find(".//article-title"))
    license_txt = " ".join(all_text(e) for e in art.findall(".//license")).lower()
    is_oa = any(k in license_txt for k in OA_LICENSES)
    abstract = " ".join(all_text(e) for e in art.findall(".//abstract"))
    body_parts = []
    body = art.find(".//body")
    if body is not None:
        for sec in body.iter():
            if sec.tag in ("p", "title"):
                t = all_text(sec)
                if t:
                    body_parts.append(t)
    body_text = "\n".join(body_parts)[:60000]
    if not is_oa and not allow_non_oa:
        body_text = ""
    return {"pmcid": f"PMC{pid}", "title": title, "abstract": abstract, "text": body_text,
            "license": license_txt[:120] or "unknown", "open_access": is_oa,
            "chars": len(body_text),
            "blocked": "" if (is_oa or allow_non_oa) else "非 CC 许可：只留元数据，不取正文",
            "url": f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{pid}/"}


PUBLIC_SOURCES = (("semantic_scholar", semantic_scholar_search), ("openalex", openalex_search),
                  ("europepmc", europepmc_search), ("pubmed", pubmed_search),
                  ("crossref", crossref_search), ("arxiv", arxiv_search))


def multi_source_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None,
                        sources=None) -> dict:
    """公共开放源链式兜底：按顺序尝试 S2 → OpenAlex → Europe PMC → PubMed → Crossref → arXiv，任一成功即返回。

    2026-12-27 实测：OpenAlex 对无 key 请求返回 429「Insufficient budget」，
    故排在 S2 之后；2026-12-28 实测 Europe PMC / PubMed 免密直连 200，
    把生物医学两源放在 Crossref 之前，让医学检索先拿到带摘要的题录。
    """
    wanted = list(sources or [n for n, _ in PUBLIC_SOURCES])
    table = dict(PUBLIC_SOURCES)
    errs = []
    for name in wanted:
        fn = table.get(name)
        if fn is None:
            continue
        try:
            return fn(query, page=page, size=size, http=http)
        except Exception as e:  # 单个源挂/限流：换下一个
            errs.append(f"{name}: {type(e).__name__}: {e}")
    raise PortalError("公共源全部失败（" + "; ".join(errs) + "）")


# ---------------------------------------------------------------- 本地语料固化：默认路径 + 离线检索
def default_corpus_path() -> Path:
    env = os.environ.get("AMIKA_PORTAL_CORPUS_FILE")
    if env:
        return Path(env)
    return Path.home() / ".amika" / "portal_corpus" / "papers.jsonl"


def corpus_files(paths=None) -> list[Path]:
    """收集语料文件：显式路径 > 环境变量 AMIKA_PORTAL_CORPUS(pathsep) > 默认目录 *.jsonl + 仓库 data/paper_corpus.jsonl。"""
    out: list[Path] = []
    cands: list[Path] = []
    if paths:
        cands.extend(Path(p) for p in (paths if isinstance(paths, (list, tuple)) else [paths]))
    env = os.environ.get("AMIKA_PORTAL_CORPUS")
    if env:
        cands.extend(Path(p) for p in env.split(os.pathsep) if p.strip())
    default = default_corpus_path()
    if default.parent.exists():
        cands.extend(sorted(default.parent.glob("*.jsonl")))
    cands.append(default)
    cands.append(Path("data") / "paper_corpus.jsonl")
    seen = set()
    for p in cands:
        if p.is_dir():
            for q in sorted(p.glob("*.jsonl")):
                rp = str(q.resolve())
                if rp not in seen and q.exists():
                    seen.add(rp); out.append(q)
            continue
        if p.exists() and p.is_file():
            rp = str(p.resolve())
            if rp not in seen:
                seen.add(rp); out.append(p)
    return out


def search_corpus(query: str, paths=None, limit: int = 20) -> dict:
    """在本地已固化的 JSONL 语料里离线检索（站点全挂、断网时仍可用），返回同结构结果。"""
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    terms = [t.lower() for t in re.split(r"\s+", query) if t]
    scored = []
    for p in corpus_files(paths):
        try:
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            title = str(rec.get("title") or "")
            authors = rec.get("authors") or []
            venue = str(rec.get("venue") or "") + " " + str(rec.get("db") or "")
            blob = (title + " " + " ".join(authors) + " " + venue).lower()
            score = sum(3 * title.lower().count(t) + blob.count(t) for t in terms)
            if score <= 0:
                continue
            scored.append((score, rec))
    scored.sort(key=lambda x: -x[0])
    res = []
    for i, (score, rec) in enumerate(scored[:max(1, int(limit))]):
        res.append({"rank": str(i + 1), "title": rec.get("title", ""), "authors": rec.get("authors") or [],
                    "source": rec.get("venue", ""), "date": rec.get("date", ""), "db": rec.get("db", "") or "corpus",
                    "cited": "", "downloads": "", "link": rec.get("link", ""), "wrapped": False, "score": score})
    return {"query": query, "page": 1, "size": max(1, int(limit)), "total": len(scored), "results": res,
            "source": "corpus"}


def harvest(query: str, pages: int = 3, size: int = 20, corpus_path=None, portal: "AcademicPortal | None" = None,
            http: HttpSession | None = None, sleep: float = 1.0, allow_fallback: bool = True,
            use_cache: bool = True) -> dict:
    """批量采集：逐页检索并追加进本地 JSONL（训练语料固化）；门户失效时自动走公共源兜底。"""
    corpus_path = Path(corpus_path) if corpus_path else default_corpus_path()
    stats = {"query": query, "pages": 0, "fetched": 0, "added": 0, "source": "", "sources": [], "errors": []}
    own = portal is None
    if own:
        portal = AcademicPortal(http=http)
    try:
        for p in range(1, max(1, int(pages)) + 1):
            try:
                data = portal.search(query, page=p, size=size, allow_fallback=allow_fallback, use_cache=use_cache)
            except Exception as e:
                stats["errors"].append(f"page {p}: {type(e).__name__}: {e}")
                break
            rows = data.get("results") or []
            if not rows:
                break
            stats["pages"] = p
            stats["fetched"] += len(rows)
            stats["added"] += to_corpus_jsonl(rows, corpus_path, query=query, source=data.get("source", "portal"))
            stats["source"] = data.get("source", stats["source"])
            stats["sources"].append(data.get("source", "portal"))  # 逐页记录来源（门户中途失效→兜底源可追溯）
            if len(rows) < int(size):
                break
            if sleep and p < int(pages):
                time.sleep(sleep)
    finally:
        if own:
            portal.close()
    stats["corpus"] = str(corpus_path)
    return stats


# ---------------------------------------------------------------- 门户客户端
class AcademicPortal:
    """学术资源门户客户端（卡密登录 → CNKI 入口 → 检索；带多线路回退 + 缓存 + 兜底源）。"""

    def __init__(self, card: str | None = None, password: str | None = None,
                 base_url: str | None = None, http: HttpSession | None = None, timeout: float = 30.0):
        if card and password:
            self.card, self.password = card, password
        else:
            self.card, self.password = load_credentials()
        env_base = os.environ.get("AMIKA_PORTAL_BASE")
        if base_url:
            self.candidates = [base_url.rstrip("/")]
        elif env_base:
            self.candidates = [env_base.rstrip("/")]
        else:
            self.candidates = list(BASE_CANDIDATES)
        self.base_url = self.candidates[0]
        self.http = http or HttpSession(timeout=timeout)
        self.search_base = ""
        self.logged_in = False
        self.entered = False
        self.retries = 2
        self.last_error = ""

    # ---------------- 登录 / 入口 ----------------
    def login(self) -> bool:
        if not self.card or not self.password:
            raise PortalError("缺少门户卡密：设置环境变量 AMIKA_PORTAL_CARD/AMIKA_PORTAL_PWD 或运行 portal --save-cred")
        data = urllib.parse.urlencode({"enews": "login", "ecmsfrom": "9",
                                       "username": self.card, "password": self.password}).encode()
        errs = []
        for cand in self.candidates:
            base = cand.rstrip("/")
            try:
                r = self.http.request(base + "/login", data=data, headers={"Referer": base + "/"})
            except Exception as e:  # 连不上 / 被重置 / TLS 失败：换线路
                errs.append(f"{base}: {type(e).__name__}")
                continue
            body = r["body"].decode("utf-8", "replace")
            if r["status"] == 200 and "登录成功" in body:
                self.base_url = base
                self.logged_in = True
                self.last_error = ""
                return True
            errs.append(f"{base}: status={r['status']}{'(卡密失效或被拒)' if r['status'] == 200 else ''}")
        self.last_error = "; ".join(errs)
        raise PortalError(f"门户登录失败（全部线路不可用或卡密失效）：{self.last_error}")

    def _setdomain_hosts(self) -> list[str]:
        hosts = list(SETDOMAIN_HOSTS)
        if self.search_base and self.search_base not in hosts:
            hosts.append(self.search_base)
        return hosts

    def enter(self) -> str:
        """走真实入口：/dbItem/1 页面 → /dbItem/5 弹窗 → GO_URL(setdomain) → 检索首页。"""
        r = self.http.request(f"{self.base_url}/dbItem/{ENTRY_ITEM}", headers={"Referer": self.base_url + "/dbList/1"})
        page = r["body"].decode("utf-8", "replace")
        go = re.findall(r"GO_URL\s*=\s*['\"]([^'\"]+)", page)
        try:  # 弹窗 /dbItem/5（CNKI 登出脚本），不阻塞入口
            self.http.request(self.base_url + "/dbItem/5", headers={"Referer": self.base_url + f"/dbItem/{ENTRY_ITEM}"})
        except Exception:
            pass
        candidates = [unescape(go[0])] if go else []
        for h in self._setdomain_hosts():
            candidates.append(h + "/setdomain?do=175&t=" + str(int(time.time() * 1000)))
        last = ""
        for _ in range(self.retries):
            for url in candidates:
                try:
                    r = self.http.request(url, headers={"Referer": self.base_url + f"/dbItem/{ENTRY_ITEM}"})
                except Exception as e:  # 连接被重置 / 超时：换下一个候选
                    last = f"{type(e).__name__}: {e}"
                    continue
                final = r["url"]
                if r["status"] == 200 and "/kns8s/" in final:
                    self.search_base = final.split("/kns8s/")[0].rstrip("/")
                    self.entered = True
                    return self.search_base
                last = f"status={r['status']} url={final}"
            time.sleep(1.0)
        raise PortalError(f"门户入口跳转失败/入口超时（{last}）")

    def _ensure(self) -> None:
        if not self.logged_in:
            self.login()
        if not self.entered or not self.search_base:
            self.enter()

    # ---------------- 检索 ----------------
    def _search_online(self, query: str, page: int, size: int, sort_field: str, sort_type: str) -> dict:
        self._ensure()
        # 站点 2026-12 起对 pageSize 做白名单校验：只认 10/20/50，其它值直接返回
        # 「参数校验;字段【pageSize】校验失败」。这里统一夹到白名单，避免上层传 5 就全站报错。
        pagesize_allowed = (10, 20, 50)
        size = size if size in pagesize_allowed else 20
        form = {
            "boolSearch": "true", "QueryJson": build_query_json(query),
            "pageNum": str(page), "pageSize": str(size),
            "sortField": sort_field or "", "sortType": sort_type or "", "dstyle": "listmode",
            "productStr": "", "aside": f"(主题：{query})", "searchFrom": "资源范围：总库",
            "subject": "", "language": "", "uniplatform": "", "CurPage": str(page),
        }
        r = self.http.request(self.search_base + "/kns8s/brief/grid", data=urllib.parse.urlencode(form).encode(),
                              headers={"Referer": self.search_base + "/kns8s/defaultresult/index",
                                       "X-Requested-With": "XMLHttpRequest",
                                       "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"})
        html = r["body"].decode("utf-8", "replace")
        if r["status"] != 200 or "result-table-list" not in html:
            raise PortalError(f"门户检索失败（status={r['status']}，可能入口会话过期或站点改版）")
        total, results = parse_grid(html)
        return {"query": query, "page": page, "size": size, "total": total, "results": results, "source": "portal"}

    @staticmethod
    def _cache_path(query: str, page: int, size: int) -> Path:
        key = hashlib.sha1(f"{query}|{page}|{size}".encode("utf-8")).hexdigest()[:16]
        return cache_dir() / f"grid_{key}.json"

    def _cache_read(self, query: str, page: int, size: int) -> dict | None:
        p = self._cache_path(query, page, size)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(data, dict) and data.get("results"):
            return data
        return None

    def _cache_write(self, data: dict) -> None:
        try:
            p = self._cache_path(data["query"], int(data["page"]), int(data["size"]))
            p.parent.mkdir(parents=True, exist_ok=True)
            data2 = dict(data, cached_at=time.strftime("%Y-%m-%d %H:%M:%S"))
            p.write_text(json.dumps(data2, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass

    def search(self, query: str, page: int = 1, size: int = 20, sort_field: str = "", sort_type: str = "",
               offline: bool = False, allow_fallback: bool = False, use_cache: bool = True) -> dict:
        """主题检索；返回 {"query","page","size","total","results":[...],"source": portal|cache|openalex}。

        - offline=True：只读本地缓存（站点挂了也能查旧结果）；
        - 在线检索失败：有缓存返回缓存（source=cache, stale=True）；否则 allow_fallback=True 时切 OpenAlex。
        """
        query = (query or "").strip()
        if not query:
            raise PortalError("检索词为空")
        page, size = max(1, int(page)), max(1, min(50, int(size)))
        if offline:
            cached = self._cache_read(query, page, size)
            if cached:
                cached["source"] = "cache"
                cached["stale"] = True
                return cached
            raise PortalError("离线模式且本地无此检索的缓存（先在线检索一次即可落盘缓存）")
        try:
            data = self._search_online(query, page, size, sort_field, sort_type)
            if use_cache:
                self._cache_write(data)
            return data
        except Exception as e:  # 站点失效/超时/改版
            cached = self._cache_read(query, page, size) if use_cache else None
            if cached:
                cached["source"] = "cache"
                cached["stale"] = True
                cached["error"] = f"{type(e).__name__}: {e}"
                return cached
            if allow_fallback:
                try:
                    return multi_source_search(query, page=page, size=size, http=self.http)
                except Exception as e2:
                    raise PortalError(f"门户失败（{e}），公共源兜底也失败（{e2}）") from e2
            raise

    def close(self) -> None:  # urllib 无需显式关闭；保留接口方便 with 使用
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def to_corpus_jsonl(results: list[dict], path, query: str = "", source: str = "academic_portal") -> int:
    """把检索结果（元数据）追加进 JSONL 语料，按 link/title 去重；返回新增条数（本地永久保存，不依赖站点存活）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            for k in ("link", "title"):
                if row.get(k):
                    seen.add((k, row[k]))
    added = 0
    with p.open("a", encoding="utf-8", newline="\n") as f:
        for it in results or []:
            keys = [("link", it.get("link")), ("title", it.get("title"))]
            if any(k in seen for k in keys if k[1]):
                continue
            rec = {"source": source, "query": query, "title": it.get("title", ""),
                   "authors": it.get("authors", []), "venue": it.get("source", ""),
                   "date": it.get("date", ""), "db": it.get("db", ""), "link": it.get("link", "")}
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            added += 1
            seen.update(k for k in keys if k[1])
    return added


# ---------------------------------------------------------------- 语料 → 自研模型训练问答对
def default_qa_out() -> Path:
    """自研模型训练对默认落点：<data_root>/supermodel/paper_corpus/paper_pairs.jsonl。"""
    env_root = os.environ.get("AMIKA_DATA_ROOT", "").strip()
    data_root = Path(env_root).expanduser() if env_root else Path(__file__).resolve().parents[1] / "data"
    store = os.environ.get("AMIKA_SELFMODEL_STORE", "").strip()
    store_dir = Path(store).expanduser() if store else data_root / "supermodel"
    return store_dir / "paper_corpus" / "paper_pairs.jsonl"


def portal_to_qa(records: list[dict]) -> list[dict]:
    """把论文元数据记录转成 (user, assistant) 问答对：单篇事实对 + 按 query 聚合的推荐对。"""
    qa: list[dict] = []
    by_query: dict[str, list[dict]] = {}
    for r in records or []:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or "").strip()
        if not title:
            continue
        authors = [str(a) for a in (r.get("authors") or []) if str(a).strip()]
        venue = str(r.get("venue") or r.get("source") or "").strip()
        date = str(r.get("date") or "").strip()
        db = str(r.get("db") or "").strip()
        link = str(r.get("link") or r.get("url") or "").strip()
        a_txt = "、".join(authors[:6]) + ("等" if len(authors) > 6 else "")
        parts = [a_txt or "作者不详", f"《{venue}》" if venue else "来源不详", date or "日期不详"]
        if db:
            parts.append(db)
        if link:
            parts.append("链接：" + link)
        qa.append({"user": f"论文《{title}》的作者、期刊和发表时间是什么？",
                   "assistant": "；".join(parts), "source": "academic_portal", "title": title, "link": link})
        abstract = str(r.get("abstract") or "").strip()
        if not abstract and str(r.get("text") or "").strip().startswith(title):
            tail = str(r.get("text") or "").strip()[len(title):].lstrip("。. ")
            abstract = tail if len(tail) >= 80 else ""
        if len(abstract) >= 80:
            qa.append({"user": f"论文《{title}》主要研究了什么？",
                       "assistant": f"该论文摘要指出：{abstract[:1600]}",
                       "source": "academic_portal", "title": title, "link": link})
        q = str(r.get("query") or "").strip()
        if q:
            by_query.setdefault(q, []).append(r)
    for q, rows in by_query.items():
        if len(rows) < 2:
            continue
        lines = []
        for i, r in enumerate(rows[:5], 1):
            au = "、".join((r.get("authors") or [])[:3])
            lines.append(f"{i}. 《{r.get('title', '')}》" + (f"（{au}）" if au else "")
                         + (f"，《{r.get('venue') or r.get('source')}》" if (r.get('venue') or r.get('source')) else ""))
        qa.append({"user": f"与“{q}”相关的论文有哪些？", "assistant": "；".join(lines) + "。",
                   "source": "academic_portal", "title": "", "link": ""})
    return qa


def export_training_jsonl(corpus_path=None, out_path=None, *, extra_paths=None) -> dict:
    """读取本地论文语料 JSONL（含 title/authors/venue/date/link）→ 去重写出训练问答 JSONL。"""
    paths = [Path(p) for p in (corpus_path if isinstance(corpus_path, (list, tuple)) else [corpus_path]
                               if corpus_path else []) if p]
    files = corpus_files(paths + list(extra_paths or []))
    if not files:
        files = [default_corpus_path()]
    records: list[dict] = []
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                rec = json.loads(ln)
            except ValueError:
                continue
            if isinstance(rec, dict) and rec.get("title"):
                if "venue" not in rec and rec.get("source") and rec.get("db") is None:
                    rec["venue"] = rec.get("source")
                records.append(rec)
    qa = portal_to_qa(records)
    out = Path(out_path) if out_path else default_qa_out()
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    added = 0
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for item in qa:
            key = (item["user"], item["assistant"])
            if key in seen:
                continue
            seen.add(key)
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            added += 1
    return {"files": [str(f) for f in files], "records": len(records), "pairs": added, "out": str(out)}


def cmd_portal(args) -> int:
    """CLI：amika portal <检索词> [--page N] [--size N] [--pages N(批量采集)]
    [--source auto|portal|openalex|crossref|arxiv|corpus] [--offline] [--corpus 文件] [--json] [--save-jsonl 文件]。"""
    if getattr(args, "save_cred", None):
        p = save_credentials(args.save_cred[0], args.save_cred[1])
        print(f"卡密已写入本机：{p}（不入仓库）")
        return 0
    if getattr(args, "fulltext", False):
        from .paper_fulltext import run_fulltext_cli
        return run_fulltext_cli(args)
    if getattr(args, "export_qa", False):
        try:
            st = export_training_jsonl(getattr(args, "corpus", None), getattr(args, "qa_out", None))
        except Exception as e:
            print(f"导出训练问答失败：{type(e).__name__}: {e}", file=sys.stderr)
            return 1
        if getattr(args, "json", False):
            print(json.dumps(st, ensure_ascii=False, indent=2))
        else:
            print(f"已把 {st['records']} 条论文语料转为 {st['pairs']} 条训练问答 → {st['out']}")
        return 0
    query = " ".join(getattr(args, "query", None) or []).strip()
    if not query:
        print("用法：amika portal <检索词> [--page N] [--size N] [--pages N] [--source auto|portal|openalex|crossref|arxiv|corpus] [--offline] [--corpus 文件] [--json] [--save-jsonl 文件] [--qa-out 文件]；或 amika portal --export-qa [--corpus 文件] [--qa-out 文件]")
        return 2
    source = (getattr(args, "source", None) or "auto").lower()
    page, size = int(getattr(args, "page", 1) or 1), int(getattr(args, "size", 20) or 20)
    pages = int(getattr(args, "pages", 1) or 1)
    corpus_arg = getattr(args, "corpus", None)
    out = getattr(args, "save_jsonl", None) or (corpus_arg if pages > 1 else None)

    # 只查本地语料（离线）
    if source == "corpus":
        try:
            data = search_corpus(query, paths=[corpus_arg] if corpus_arg else None, limit=size)
        except PortalError as e:
            print(f"学术门户：{e}", file=sys.stderr); return 1
        return _print_portal(data, bool(getattr(args, "json", False)), None)

    # 批量采集模式
    if pages > 1:
        try:
            stats = harvest(query, pages=pages, size=size, corpus_path=out or default_corpus_path(),
                            portal=AcademicPortal(base_url=getattr(args, "base", None)),
                            allow_fallback=(source == "auto"), use_cache=True)
        except Exception as e:
            print(f"学术门户采集异常：{type(e).__name__}: {e}", file=sys.stderr); return 1
        if getattr(args, "json", False):
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        else:
            print(f"采集「{query}」：{stats['pages']} 页 / {stats['fetched']} 条，新增入语料 {stats['added']} 条（来源 {stats['source'] or '-'}）→ {stats['corpus']}")
            for err in stats.get("errors") or []:
                print("  错误:", err)
        qa_out = getattr(args, "qa_out", None)
        if qa_out:
            st = export_training_jsonl(stats["corpus"], qa_out)
            print(f"已导出训练问答 {st['pairs']} 条 → {st['out']}")
        return 0 if stats["fetched"] > 0 else 1

    try:
        if source == "portal":
            with AcademicPortal(base_url=getattr(args, "base", None)) as portal:
                data = portal.search(query, page=page, size=size, offline=bool(getattr(args, "offline", False)))
        elif source == "auto":
            with AcademicPortal(base_url=getattr(args, "base", None)) as portal:
                data = portal.search(query, page=page, size=size, offline=bool(getattr(args, "offline", False)),
                                     allow_fallback=True)
        elif source == "openalex":
            data = openalex_search(query, page=page, size=size)
        elif source == "crossref":
            data = crossref_search(query, page=page, size=size)
        elif source == "arxiv":
            data = arxiv_search(query, page=page, size=size)
        else:
            print(f"未知来源：{source}", file=sys.stderr); return 2
    except PortalError as e:
        print(f"学术门户：{e}", file=sys.stderr)
        return 1
    except Exception as e:  # 网络层异常（连接重置/超时/DNS）
        print(f"学术门户网络异常：{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    qa_out = getattr(args, "qa_out", None)
    if qa_out:
        rows = [dict(r, query=query) for r in (data.get("results") or [])]
        qa_items = portal_to_qa(rows)
        p = Path(qa_out)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("w", encoding="utf-8", newline="\n") as fh:
            for it in qa_items:
                fh.write(json.dumps(it, ensure_ascii=False) + "\n")
        data["qa"] = {"path": str(p), "pairs": len(qa_items)}
    return _print_portal(data, bool(getattr(args, "json", False)), out, query)


def _print_portal(data: dict, as_json: bool, out: str | None, query: str | None = None) -> int:
    if out and (out and query is not None):
        n = to_corpus_jsonl(data.get("results") or [], out, query=query, source=data.get("source", "portal"))
        data["saved"] = {"path": str(out), "added": n}
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    flag = {"portal": "门户", "cache": "本地缓存(站点不可用)", "openalex": "OpenAlex 备用源",
            "crossref": "Crossref 备用源", "arxiv": "arXiv 备用源", "corpus": "本地语料(离线)"}.get(data.get("source"), "")
    print(f"[{flag}] 检索「{data.get('query', '')}」：共 {data.get('total', 0)} 条，第 {data.get('page', 1)} 页 {len(data.get('results') or [])} 条")
    for it in data.get("results") or []:
        authors = "，".join((it.get("authors") or [])[:4]) + ("等" if len(it.get("authors") or []) > 4 else "")
        print(f"{it.get('rank', '?'):>2}. {it.get('title', '')}")
        print(f"    {authors} | {it.get('source', '')} | {it.get('date', '')} | {it.get('db', '')}")
        if it.get("link"):
            print(f"    {it['link']}")
    if out and data.get("saved"):
        print(f"已写入语料 {out}：新增 {data['saved']['added']} 条")
    return 0

