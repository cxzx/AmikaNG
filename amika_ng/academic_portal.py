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
import urllib.error
import urllib.parse
import urllib.request
from html import unescape
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
BASE_CANDIDATES = (
    "http://175.27.157.42",          # 线路二：直连 IP（系统代理异常时仍可用）
    "https://www.xueshu789.cc",      # 线路一：域名
    "https://www.xueshu789.com",     # 备用域名
)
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

    def request(self, url: str, data: bytes | None = None, headers: dict | None = None) -> dict:
        h = {"User-Agent": UA}
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, data=data, headers=h)
        try:
            with self._op.open(req, timeout=self.timeout) as r:
                return {"status": getattr(r, "status", 200), "url": r.geturl(),
                        "headers": dict(r.headers), "body": r.read()}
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
def openalex_search(query: str, page: int = 1, size: int = 20, http: HttpSession | None = None) -> dict:
    """OpenAlex 免卡密检索（门户失效时的兜底源），返回与门户同结构的结果。"""
    query = (query or "").strip()
    if not query:
        raise PortalError("检索词为空")
    http = http or HttpSession(timeout=25.0)
    params = {"search": query, "page": str(max(1, int(page))), "per-page": str(max(1, min(50, int(size)))),
              "mailto": os.environ.get("AMIKA_OPENALEX_MAILTO", "amikang@example.com")}
    r = http.request(OPENALEX_API + "?" + urllib.parse.urlencode(params), headers={"Accept": "application/json"})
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
            "wrapped": False,
        })
    return {"query": query, "page": int(page), "size": int(size), "total": int(js.get("meta", {}).get("count") or 0),
            "results": results, "source": "openalex"}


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
                    return openalex_search(query, page=page, size=size, http=self.http)
                except Exception as e2:
                    raise PortalError(f"门户失败（{e}），OpenAlex 兜底也失败（{e2}）") from e2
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


def cmd_portal(args) -> int:
    """CLI：amika portal <检索词> [--page N] [--size N] [--source auto|portal|openalex] [--offline] [--json] [--save-jsonl 文件]。"""
    if getattr(args, "save_cred", None):
        p = save_credentials(args.save_cred[0], args.save_cred[1])
        print(f"卡密已写入本机：{p}（不入仓库）")
        return 0
    query = " ".join(getattr(args, "query", None) or []).strip()
    if not query:
        print("用法：amika portal <检索词> [--page N] [--size N] [--source auto|portal|openalex] [--offline] [--json] [--save-jsonl 文件]")
        return 2
    source = (getattr(args, "source", None) or "auto").lower()
    page, size = int(getattr(args, "page", 1) or 1), int(getattr(args, "size", 20) or 20)
    try:
        if source == "openalex":
            data = openalex_search(query, page=page, size=size)
        else:
            with AcademicPortal(base_url=getattr(args, "base", None)) as portal:
                data = portal.search(query, page=page, size=size,
                                     offline=bool(getattr(args, "offline", False)),
                                     allow_fallback=(source == "auto"))
    except PortalError as e:
        print(f"学术门户：{e}", file=sys.stderr)
        return 1
    except Exception as e:  # 网络层异常（连接重置/超时/DNS）
        print(f"学术门户网络异常：{type(e).__name__}: {e}", file=sys.stderr)
        return 1
    out = getattr(args, "save_jsonl", None)
    if out:
        n = to_corpus_jsonl(data["results"], out, query=query, source=data.get("source", "portal"))
        data["saved"] = {"path": str(out), "added": n}
    if getattr(args, "json", False):
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    flag = {"portal": "门户", "cache": "本地缓存(站点不可用)", "openalex": "OpenAlex 备用源"}.get(data.get("source"), "")
    print(f"[{flag}] 检索「{query}」：共 {data['total']} 条，第 {data['page']} 页 {len(data['results'])} 条")
    for it in data["results"]:
        authors = "，".join(it["authors"][:4]) + ("等" if len(it["authors"]) > 4 else "")
        print(f"{it['rank']:>2}. {it['title']}")
        print(f"    {authors} | {it['source']} | {it['date']} | {it['db']}")
        if it.get("link"):
            print(f"    {it['link']}")
    if out:
        print(f"已写入语料 {out}：新增 {data['saved']['added']} 条")
    return 0