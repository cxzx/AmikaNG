"""Sciverse 科研证据检索客户端（AmikaNG 外部科研检索工具层）。

Sciverse 是面向 Agent 的科研检索与全文读取平台，不生成答案、不做事实判断。
本模块只做三件事：
1. 统一鉴权（SCIVERSE_API_TOKEN 环境变量 / 本机 ~/.amika/sciverse.json / config.sciverse）；
2. 封装 `/search`、`/agentic-search`、`/content`、`/meta-paper-relations` 等只读端点；
3. 把返回结果归一化为 AmikaNG 文献结构，并保留 doc_id / doi / unique_id / chunk 来源，
   供工具调用与答案引用回写（禁止把检索片段伪装成模型自身记忆）。

凭据安全：token 不写入仓库、日志、错误消息；仅从环境变量或本机 600 权限文件读取。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

DEFAULT_BASE = "https://api.sciverse.space"
DEFAULT_TIMEOUT = 30.0
UA = "AmikaNG-SciverseClient/0.1 (desktop research assistant)"


class SciverseError(RuntimeError):
    """Sciverse 鉴权 / 网络 / 接口错误（message 不含 token）。"""

    def __init__(self, message: str, *, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = int(status or 0)
        self.code = str(code or "")


def config_path() -> Path:
    env = os.environ.get("AMIKA_SCIVERSE_CONFIG", "").strip()
    if env:
        return Path(env).expanduser()
    return Path.home() / ".amika" / "sciverse.json"


def load_token(config: Optional[dict] = None, path=None) -> str:
    """解析 token：环境变量 SCIVERSE_API_TOKEN > 传入 config > 本机凭据文件。"""
    env = os.environ.get("SCIVERSE_API_TOKEN", "").strip()
    if env:
        return env
    node = config if isinstance(config, dict) else {}
    if isinstance(node.get("sciverse"), dict):
        node = node.get("sciverse") or {}
    for key in ("api_token", "token", "api_key"):
        val = str(node.get(key) or "").strip()
        if val:
            return val
    p = Path(path).expanduser() if path else config_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError:
        return ""
    except ValueError as exc:
        raise SciverseError(f"Sciverse 凭据文件格式错误：{p}（{exc}）") from exc
    if isinstance(data, dict):
        for key in ("api_token", "token", "api_key"):
            val = str(data.get(key) or "").strip()
            if val:
                return val
    return ""


def save_token(token: str, path=None) -> Path:
    """把 token 保存到本机凭据文件（权限 600），不写入仓库。"""
    tok = str(token or "").strip()
    if not tok:
        raise SciverseError("token 为空")
    p = Path(path).expanduser() if path else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    old: dict = {}
    try:
        old = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(old, dict):
            old = {}
    except (OSError, ValueError):
        old = {}
    old["api_token"] = tok
    p.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def _default_transport(method: str, url: str, headers: dict, data: Optional[bytes],
                       timeout: float) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (固定/可配置 https 端点)
            return int(getattr(resp, "status", 200)), dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:
            body = b""
        return int(exc.code), dict((exc.headers or {}).items()), body


def _error_text(body: bytes) -> tuple[str, str]:
    """从错误响应提取 (code, message)，避免回显请求头。"""
    try:
        js = json.loads(body.decode("utf-8", errors="replace"))
    except Exception:
        return "", body.decode("utf-8", errors="replace")[:300]
    if isinstance(js, dict):
        code = str(js.get("code") or js.get("biz_code") or "")
        msg = str(js.get("message") or js.get("msg") or js.get("error") or "")
        return code, msg[:300] or json.dumps(js, ensure_ascii=False)[:300]
    return "", str(js)[:300]


def _api(method: str, path: str, *, body: Optional[dict] = None, params: Optional[dict] = None,
         token: Optional[str] = None, timeout: Optional[float] = None, base: Optional[str] = None,
         config: Optional[dict] = None, transport: Optional[Callable] = None,
         retries: int = 1) -> dict:
    """调用 Sciverse JSON 端点；429 / 502 / 503 / 504 做一次短退避重试。"""
    tok = str(token or load_token(config) or "").strip()
    if not tok:
        raise SciverseError(
            "未配置 Sciverse API Token：请设置环境变量 SCIVERSE_API_TOKEN，"
            "或运行 `python -m amika_ng.sciverse save-token sv-...` 写入本机凭据文件"
        )
    root = str(base or os.environ.get("SCIVERSE_API_BASE", "") or DEFAULT_BASE).rstrip("/")
    url = root + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    headers = {"Authorization": f"Bearer {tok}", "Accept": "application/json", "User-Agent": UA}
    data: Optional[bytes] = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    tmo = float(timeout or DEFAULT_TIMEOUT)
    fn = transport or _default_transport
    last: Optional[SciverseError] = None
    for attempt in range(max(1, int(retries) + 1)):
        try:
            status, resp_headers, raw = fn(method, url, headers, data, tmo)
        except Exception as exc:
            raise SciverseError(f"Sciverse 网络请求失败：{type(exc).__name__}: {exc}") from exc
        if status < 400:
            try:
                js = json.loads(raw.decode("utf-8", errors="replace"))
            except Exception as exc:
                raise SciverseError(f"Sciverse 返回非 JSON：{raw[:200]!r}") from exc
            if isinstance(js, dict):
                code = str(js.get("code") or "")
                biz = js.get("biz_code")
                if (biz not in (None, 0)) or (code and code.upper() not in ("SUCCESS", "OK")):
                    _, msg = _error_text(raw)
                    raise SciverseError(f"Sciverse 接口错误：{code or biz} {msg}", status=status, code=code)
            return js if isinstance(js, dict) else {"data": js}
        code, msg = _error_text(raw)
        last = SciverseError(f"Sciverse HTTP {status}：{code} {msg}".strip(), status=status, code=code)
        if status in (429, 502, 503, 504) and attempt < int(retries):
            retry_after = ""
            if isinstance(resp_headers, dict):
                retry_after = str(resp_headers.get("Retry-After") or resp_headers.get("retry-after") or "")
            try:
                delay = float(retry_after) if retry_after else 0.8
            except ValueError:
                delay = 0.8
            time.sleep(max(0.1, min(delay, 2.0)))
            continue
        raise last
    raise last or SciverseError("Sciverse 请求失败")


def _download(path: str, *, params: Optional[dict] = None, token: Optional[str] = None,
              timeout: Optional[float] = None, base: Optional[str] = None,
              config: Optional[dict] = None, transport: Optional[Callable] = None,
              retries: int = 1) -> tuple[int, dict, bytes]:
    """GET 二进制资源（/resource）：与 JSON 接口共用鉴权与瞬时错误重试。"""
    tok = str(token or load_token(config) or "").strip()
    if not tok:
        raise SciverseError(
            "未配置 Sciverse API Token：请设置环境变量 SCIVERSE_API_TOKEN，"
            "或运行 `python -m amika_ng.sciverse save-token sv-...` 写入本机凭据文件"
        )
    root = str(base or os.environ.get("SCIVERSE_API_BASE", "") or DEFAULT_BASE).rstrip("/")
    url = root + path
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url += "?" + urllib.parse.urlencode(clean)
    headers = {"Authorization": f"Bearer {tok}", "Accept": "*/*", "User-Agent": UA}
    tmo = float(timeout or DEFAULT_TIMEOUT)
    fn = transport or _default_transport
    last: Optional[SciverseError] = None
    for attempt in range(max(1, int(retries) + 1)):
        try:
            status, resp_headers, raw = fn("GET", url, headers, None, tmo)
        except Exception as exc:
            raise SciverseError(f"Sciverse 网络请求失败：{type(exc).__name__}: {exc}") from exc
        if status < 400:
            return status, resp_headers or {}, raw
        code, msg = _error_text(raw)
        last = SciverseError(f"Sciverse HTTP {status}：{code} {msg}".strip(), status=status, code=code)
        if status in (429, 502, 503, 504) and attempt < int(retries):
            retry_after = ""
            if isinstance(resp_headers, dict):
                retry_after = str(resp_headers.get("Retry-After") or resp_headers.get("retry-after") or "")
            try:
                delay = float(retry_after) if retry_after else 0.8
            except ValueError:
                delay = 0.8
            time.sleep(max(0.1, min(delay, 2.0)))
            continue
        raise last
    raise last or SciverseError("Sciverse 请求失败")


def _authors(val) -> list[str]:
    if isinstance(val, str):
        return [val[:120]] if val.strip() else []
    out: list[str] = []
    for a in (val or []):
        if isinstance(a, dict):
            nm = a.get("name") or a.get("display_name") or a.get("author") or ""
        else:
            nm = str(a or "")
        nm = str(nm).strip()
        if nm:
            out.append(nm[:120])
    return out[:10]


def _norm_item(it: dict) -> dict:
    """把 Sciverse 条目归一化为 AmikaNG 文献结构（保留可复核引用字段）。"""
    it = it if isinstance(it, dict) else {}
    doi = str(it.get("doi") or "").strip().strip("https://doi.org/").lower()
    doc_id = str(it.get("doc_id") or "").strip()
    unique_id = str(it.get("unique_id") or it.get("id") or "").strip()
    title = str(it.get("title") or "").strip()
    year = it.get("publication_published_year") or it.get("year")
    try:
        year = int(year) if year not in (None, "") else None
    except (TypeError, ValueError):
        year = None
    url = str(it.get("url") or "").strip()
    if not url and doi:
        url = f"https://doi.org/{doi}"
    snippet = str(it.get("snippet") or it.get("chunk") or it.get("abstract") or "").strip()
    citations = it.get("citation_count", it.get("citations"))
    return {
        "title": title[:300],
        "authors": _authors(it.get("authors")),
        "year": year,
        "venue": str(it.get("publication_venue_name_unified") or it.get("venue") or "").strip()[:200],
        "doi": doi,
        "url": url,
        "doc_id": doc_id,
        "unique_id": unique_id,
        "chunk_id": str(it.get("chunk_id") or "").strip(),
        "has_fulltext": bool(it.get("has_fulltext", False)),
        "snippet": snippet[:2000],
        "abstract": snippet[:4000],
        "score": it.get("score"),
        "citation_count": citations,
        "citations": citations,
        "source": "sciverse",
    }


def search(query: str, *, limit: int = 10, collection: str = "papers",
           filters: Optional[list] = None, year_from: Optional[int] = None,
           year_to: Optional[int] = None, mode: str = "auto",
           response_profile: str = "compact", max_snippet_chars: int = 600,
           exclude_ids: Optional[list] = None, page: int = 1,
           token: Optional[str] = None, timeout: Optional[float] = None,
           base: Optional[str] = None, config: Optional[dict] = None,
           transport: Optional[Callable] = None) -> dict:
    """统一学术检索 `POST /search`，返回 {query, items, total_count, route, ...}。"""
    q = str(query or "").strip()
    if not q:
        raise SciverseError("query 为空")
    if len(q) > 2048:
        q = q[:2048]
    coll = str(collection or "papers").strip().lower()
    if coll not in ("papers", "books", "patents", "authors", "sources"):
        raise SciverseError(f"不支持的 collection：{coll}")
    body: dict = {
        "query": q,
        "collection": coll,
        "page_size": max(1, min(int(limit or 10), 50)),
        "page": max(1, int(page or 1)),
        "mode": str(mode or "auto"),
        "response_profile": str(response_profile or "compact"),
        "max_snippet_chars": max(100, min(int(max_snippet_chars or 600), 4000)),
    }
    fl = list(filters or [])
    if coll == "papers":
        if year_from not in (None, ""):
            fl.append({"field": "publication_published_year", "operator": "gte", "value": int(year_from)})
        if year_to not in (None, ""):
            fl.append({"field": "publication_published_year", "operator": "lte", "value": int(year_to)})
    if fl:
        body["filters"] = fl
    if exclude_ids:
        body["exclude_ids"] = [str(x) for x in list(exclude_ids)[:200] if str(x).strip()]
    js = _api("POST", "/search", body=body, token=token, timeout=timeout, base=base,
              config=config, transport=transport)
    raw_items = js.get("items") or js.get("results") or []
    items = [_norm_item(x) for x in raw_items if isinstance(x, dict)]
    return {
        "ok": True,
        "query": q,
        "collection": coll,
        "total_count": js.get("total_count", len(items)),
        "page": js.get("page", body["page"]),
        "page_size": js.get("page_size", body["page_size"]),
        "route": js.get("route") or {},
        "elapsed_ms": js.get("elapsed_ms"),
        "items": items,
    }


def read_content(doc_id: str, *, offset: int = 0, limit: int = 700,
                 token: Optional[str] = None, timeout: Optional[float] = None,
                 base: Optional[str] = None, config: Optional[dict] = None,
                 transport: Optional[Callable] = None) -> dict:
    """按字符切片读取原文 `GET /content`（引用需带 doc_id 与 offset 范围）。"""
    did = str(doc_id or "").strip()
    if not did:
        raise SciverseError("doc_id 为空")
    off = max(0, int(offset or 0))
    lim = max(1, min(int(limit or 700), 8000))
    js = _api("GET", "/content", params={"doc_id": did, "offset": off, "limit": lim},
              token=token, timeout=timeout, base=base, config=config, transport=transport)
    text = str(js.get("text") or "")
    nxt = js.get("next_offset")
    more = bool(js.get("more"))
    return {
        "ok": True,
        "doc_id": did,
        "offset": off,
        "limit": lim,
        "text": text,
        "bytes_returned": js.get("bytes_returned", len(text)),
        "next_offset": nxt if nxt is not None else (off + len(text) if more else None),
        "more": more,
        "citation": f"doc_id={did} offset={off}..{off + len(text)}",
    }


def paper_relations(unique_id: str, relation: str = "REFERENCES", *, limit: int = 20,
                    page: int = 1, token: Optional[str] = None,
                    timeout: Optional[float] = None, base: Optional[str] = None,
                    config: Optional[dict] = None,
                    transport: Optional[Callable] = None) -> dict:
    """论文引用关系 `POST /meta-paper-relations`（CITATIONS/REFERENCES/RELATED_WORKS）。"""
    uid = str(unique_id or "").strip()
    if not uid:
        raise SciverseError("unique_id 为空（不要传 doc_id）")
    rel = str(relation or "REFERENCES").strip().upper()
    if rel not in ("CITATIONS", "REFERENCES", "RELATED_WORKS"):
        raise SciverseError("relation 仅支持 CITATIONS / REFERENCES / RELATED_WORKS")
    body = {"unique_id": uid, "relation": rel, "page": max(1, int(page or 1)),
            "page_size": max(1, min(int(limit or 20), 50))}
    js = _api("POST", "/meta-paper-relations", body=body, token=token, timeout=timeout,
              base=base, config=config, transport=transport)
    raw_items = js.get("items") or js.get("results") or []
    items = [_norm_item(x) for x in raw_items if isinstance(x, dict)]
    return {"ok": True, "unique_id": uid, "relation": rel,
            "total_count": js.get("total_count", len(items)), "page": js.get("page", body["page"]),
            "items": items}


def agentic_search(query: str, *, top_k: int = 10, filters: Optional[dict] = None,
                   sub_queries: int = 0, token: Optional[str] = None,
                   timeout: Optional[float] = None, base: Optional[str] = None,
                   config: Optional[dict] = None,
                   transport: Optional[Callable] = None) -> dict:
    """自然语言语义片段检索 `POST /agentic-search`。"""
    q = str(query or "").strip()
    if not q:
        raise SciverseError("query 为空")
    body = {"query": q[:4096], "top_k": max(1, min(int(top_k or 10), 50)),
            "sub_queries": max(0, min(int(sub_queries or 0), 4))}
    if filters:
        body["filters"] = dict(filters)
    js = _api("POST", "/agentic-search", body=body, token=token, timeout=timeout,
              base=base, config=config, transport=transport)
    raw = js.get("hits") or js.get("items") or []
    items = [_norm_item(x) for x in raw if isinstance(x, dict)]
    return {"ok": True, "query": q, "items": items, "total_count": js.get("total_count", len(items))}


def catalog(*, token: Optional[str] = None, timeout: Optional[float] = None,
            base: Optional[str] = None, config: Optional[dict] = None,
            transport: Optional[Callable] = None) -> dict:
    """字段与算子自描述 `GET /meta-catalog`（动态构造 meta-search 过滤器）。"""
    js = _api("GET", "/meta-catalog", token=token, timeout=timeout, base=base,
              config=config, transport=transport)
    out = {"ok": True, "catalog": js}
    if isinstance(js, dict):
        for key in ("fields", "collections", "operators", "limits", "version"):
            if key in js:
                out[key] = js[key]
    return out


def meta_search(query: Optional[str] = None, *, filters: Optional[list] = None,
                sort: Optional[list] = None, page: int = 1, page_size: int = 10,
                token: Optional[str] = None, timeout: Optional[float] = None,
                base: Optional[str] = None, config: Optional[dict] = None,
                transport: Optional[Callable] = None) -> dict:
    """结构化元数据检索 `POST /meta-search`（复杂过滤、排序、分页）。

    filters 形如 [{"field":"publication_published_year","operator":"FILTER_OP_GTE","value":2023}]；
    sort 形如 [{"field":"citation_count","order":"SORT_ORDER_DESC"}]。字段可用 `catalog()` 查询。
    """
    q = str(query or "").strip()
    if q:
        q = q[:4096]
    body: dict = {
        "filters": list(filters or []),
        "page": max(1, int(page or 1)),
        "page_size": max(1, min(int(page_size or 10), 100)),
    }
    if q:
        body["query"] = q
    if sort:
        body["sort"] = list(sort)
    if not q and not body["filters"] and not body.get("sort"):
        raise SciverseError("meta_search 至少需要 query / filters / sort 之一")
    js = _api("POST", "/meta-search", body=body, token=token, timeout=timeout,
              base=base, config=config, transport=transport)
    raw_items = js.get("results") or js.get("items") or []
    items = [_norm_item(x) for x in raw_items if isinstance(x, dict)]
    out = {
        "ok": True,
        "query": q,
        "total_count": js.get("total_count", len(items)),
        "page": js.get("page", body["page"]),
        "page_size": js.get("page_size", body["page_size"]),
        "items": items,
    }
    for key in ("facets", "elapsed_ms"):
        if key in js:
            out[key] = js[key]
    return out


def _safe_resource_name(file_name: str) -> str:
    fn = str(file_name or "").strip()
    if not fn:
        raise SciverseError("file_name 为空")
    if len(fn) > 1024:
        raise SciverseError("file_name 过长")
    if fn.startswith("/") or fn.startswith("\\") or "\\" in fn:
        raise SciverseError("file_name 必须是不以 / 开头的相对路径")
    parts = fn.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise SciverseError("file_name 不能包含空段、. 或 ..")
    return fn


def resource(file_name: str, *, save_dir=None, token: Optional[str] = None,
             timeout: Optional[float] = 60.0, base: Optional[str] = None,
             config: Optional[dict] = None,
             transport: Optional[Callable] = None) -> dict:
    """下载论文图表/附件 `GET /resource?file_name=...`。

    `save_dir` 不为空时写入该目录（仅使用 basename，避免路径穿越），返回 saved_path；
    未指定 `save_dir` 时在返回值 `content` 中保留原始字节。
    """
    fn = _safe_resource_name(file_name)
    _, headers, raw = _download("/resource", params={"file_name": fn}, token=token,
                                timeout=timeout, base=base, config=config,
                                transport=transport)
    ctype = ""
    if isinstance(headers, dict):
        for k, v in headers.items():
            if str(k).lower() == "content-type":
                ctype = str(v)
                break
    out = {
        "ok": True,
        "file_name": fn,
        "content_type": ctype or "application/octet-stream",
        "bytes_returned": len(raw),
    }
    if save_dir:
        from pathlib import Path
        d = Path(save_dir).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        p = d / Path(fn).name
        p.write_bytes(raw)
        out["saved_path"] = str(p.resolve())
    else:
        out["content"] = raw
    return out


def evidence(query: str, *, limit: int = 5, read_top: bool = False,
             max_content_chars: int = 1800, collection: str = "papers",
             year_from: Optional[int] = None, year_to: Optional[int] = None,
             mode: str = "auto", max_snippet_chars: int = 600,
             token: Optional[str] = None, timeout: Optional[float] = None,
             config: Optional[dict] = None, transport: Optional[Callable] = None) -> dict:
    """检索并可选读取前若干篇全文；返回带引用线索的证据包。"""
    res = search(query, limit=max(1, min(int(limit or 5), 20)), collection=collection,
                 year_from=year_from, year_to=year_to, mode=mode,
                 max_snippet_chars=max_snippet_chars, token=token,
                 timeout=timeout, config=config, transport=transport)
    items = res.get("items") or []
    if read_top:
        for it in items:
            if it.get("doc_id") and it.get("has_fulltext"):
                try:
                    c = read_content(it["doc_id"], offset=0, limit=max_content_chars,
                                     token=token, timeout=timeout, config=config,
                                     transport=transport)
                    it["content"] = c.get("text", "")
                    it["content_offset"] = [0, len(it["content"])]
                    it["content_more"] = bool(c.get("more"))
                except SciverseError as exc:
                    it["content_error"] = str(exc)
                break
    citations = [{"doc_id": it.get("doc_id"), "doi": it.get("doi"), "unique_id": it.get("unique_id"),
                  "title": it.get("title")} for it in items]
    return {**res, "citations": citations}


def _cli(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m amika_ng.sciverse", description="AmikaNG Sciverse 科研检索工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("save-token", help="把 SCIVERSE_API_TOKEN 保存到本机 ~/.amika/sciverse.json（权限600）")
    sp.add_argument("token")
    sp = sub.add_parser("search", help="统一学术检索")
    sp.add_argument("query")
    sp.add_argument("--limit", type=int, default=5)
    sp.add_argument("--collection", default="papers")
    sp.add_argument("--read-top", action="store_true")
    sp = sub.add_parser("read", help="读取全文切片")
    sp.add_argument("doc_id")
    sp.add_argument("--offset", type=int, default=0)
    sp.add_argument("--limit", type=int, default=700)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "save-token":
            p = save_token(args.token)
            print(json.dumps({"ok": True, "saved": str(p)}, ensure_ascii=False))
        elif args.cmd == "search":
            print(json.dumps(evidence(args.query, limit=args.limit, read_top=args.read_top,
                                      max_content_chars=1800), ensure_ascii=False, indent=1))
        elif args.cmd == "read":
            print(json.dumps(read_content(args.doc_id, offset=args.offset, limit=args.limit),
                             ensure_ascii=False, indent=1))
    except SciverseError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
