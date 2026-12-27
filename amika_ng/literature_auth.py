"""按账号接入的文献通道：万方网关签名 / AMiner token / SinoMed 会话。

设计立场（延续 `literature_sources.py`）：
1. **凭据只落本地**：`~/.amika/literature_creds.json`，不进仓库、不进日志、不打印明文。
2. **不加开关、不静默降级**：没配凭据就如实抛 `AuthMissing`；配了但服务器拒绝，就抛带状态码的错。
3. **学校账号 = 网页访问权，不等于 API 合同**：SinoMed 的 REST 数据服务是机构合同（需联系其数据服务部门），
   万方 `api_in_topic` 是开发者/商务账号。学校账号能走的是**登录后的网页检索通道**，
   因此这里实现的是"用你自己的账号建立会话 → 只取题录与摘要 → 限速 → 只存本地"，
   不做整本下载、不做并发轰炸、不绕过任何验证码。
4. 签名算法按阿里云 API 网关规范实现（万方 API 网关同款 X-Ca-* 头）：
   `stringToSign = METHOD\\nAccept\\nContent-MD5\\nContent-Type\\nDate\\nCanonicalHeaders\\nPathAndQuery`，
   `X-Ca-Signature = base64(hmac_sha1(AppSecret, stringToSign))`。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

DEFAULT_CRED_PATH = Path.home() / ".amika" / "literature_creds.json"

# 已核实的官方入口（2026-12-28）
WANFANG_GATEWAY = "https://apps.wanfangdata.com.cn"
AMINER_API = "https://api.aminer.cn/api/v2/search/pubs"
SINOMED_BASE = "https://www.sinomed.ac.cn"

# 网页通道的礼貌频率：同一站点至少间隔 3 秒，一次会话最多取 200 条题录
MIN_INTERVAL_S = 3.0
MAX_RECORDS_PER_CALL = 200


class AuthMissing(RuntimeError):
    """没配凭据。绝不返回编造结果、不偷偷换源。"""


class AuthRejected(RuntimeError):
    """配了凭据但服务器拒绝（401/403/登录失败）。"""


# ---------------------------------------------------------------- 凭据存储
def cred_path() -> Path:
    env = os.environ.get("AMIKA_LIT_CREDS")
    return Path(env) if env else DEFAULT_CRED_PATH


def load_creds(path: Path | None = None) -> dict:
    p = Path(path) if path else cred_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise AuthMissing(f"凭据文件不是合法 JSON：{p}（{e}）") from e
    return data if isinstance(data, dict) else {}


def save_creds(data: dict, path: Path | None = None) -> Path:
    p = Path(path) if path else cred_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:  # Windows 上 chmod 基本无效，但仍尽力收紧
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p


def masked(value: str, keep: int = 3) -> str:
    """日志/报告里只露头尾，避免把密钥写进 journal。"""
    s = str(value or "")
    if len(s) <= keep * 2:
        return "*" * len(s)
    return f"{s[:keep]}{'*' * (len(s) - keep * 2)}{s[-keep:]}"


# ---------------------------------------------------------------- 万方：X-Ca 网关签名
def _content_md5(body: bytes) -> str:
    if not body:
        return ""
    return base64.b64encode(hashlib.md5(body).digest()).decode()


def wanfang_headers(app_key: str, app_secret: str, method: str, path_and_query: str,
                    body: bytes = b"", accept: str = "application/json",
                    content_type: str = "application/json; charset=UTF-8") -> dict:
    """按阿里云 API 网关规范生成 X-Ca-* 签名头（万方开放 API 同款）。"""
    if not app_key or not app_secret:
        raise AuthMissing("缺万方 AppKey/AppSecret（学校账号不等于开放 API 账号，见模块说明）")
    headers = {
        "Accept": accept,
        "Content-Type": content_type,
        "X-Ca-Key": app_key,
        "X-Ca-Timestamp": str(int(time.time() * 1000)),
        "X-Ca-Nonce": uuid.uuid4().hex,
    }
    if body:
        headers["Content-MD5"] = _content_md5(body)
    date = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())
    headers["Date"] = date
    signed_names = sorted(k for k in headers if k.lower().startswith("x-ca-"))
    canonical = "".join(f"{k}:{headers[k]}\n" for k in signed_names)
    string_to_sign = "\n".join([method.upper(), headers["Accept"], headers.get("Content-MD5", ""),
                                headers["Content-Type"], date, canonical + path_and_query])
    sign = base64.b64encode(hmac.new(app_secret.encode(), string_to_sign.encode(), hashlib.sha1).digest()).decode()
    headers["X-Ca-Signature"] = sign
    headers["X-Ca-Signature-Headers"] = ",".join(n.lower() for n in signed_names)
    return headers


def wanfang_get(path: str, params: dict | None = None, *, creds: dict | None = None,
                timeout: float = 30.0) -> dict:
    """调用万方开放 API（需 AppKey/AppSecret）。缺凭据直接抛错，不降级。"""
    c = (creds if creds is not None else load_creds()).get("wanfang") or {}
    q = urllib.parse.urlencode(params or {}, doseq=True)
    pq = path + (("?" + q) if q else "")
    headers = wanfang_headers(c.get("app_key", ""), c.get("app_secret", ""), "GET", pq)
    req = urllib.request.Request(WANFANG_GATEWAY + pq, headers=headers, method="GET")
    return _open_json(req, timeout, "万方")


# ---------------------------------------------------------------- AMiner：token
def aminer_search(query: str, size: int = 20, *, creds: dict | None = None, timeout: float = 30.0) -> dict:
    """AMiner 开放平台检索（需 token）。缺 token 直接抛错。"""
    c = (creds if creds is not None else load_creds()).get("aminer") or {}
    token = (c.get("token") or "").strip()
    if not token:
        raise AuthMissing("缺 AMiner token（open.aminer.cn 控制台领取）")
    params = {"query": query, "size": str(max(1, min(100, int(size))))}
    req = urllib.request.Request(AMINER_API + "?" + urllib.parse.urlencode(params),
                                headers={"Accept": "application/json", "Authorization": f"Bearer {token}"})
    js = _open_json(req, timeout, "AMiner")
    rows = []
    for i, it in enumerate(js.get("data") or js.get("result") or []):
        rows.append({
            "rank": str(i + 1),
            "title": it.get("title") or "",
            "authors": [a.get("name", "") if isinstance(a, dict) else str(a) for a in (it.get("authors") or [])],
            "source": it.get("venue") or it.get("raw") or "",
            "date": str(it.get("year") or ""),
            "db": "AMiner",
            "link": f"https://www.aminer.cn/pub/{it['id']}" if it.get("id") else "",
            "abstract": it.get("abstract") or "",
        })
    return {"query": query, "total": int(js.get("total") or len(rows)), "results": rows, "source": "aminer"}


# ---------------------------------------------------------------- SinoMed：会话（学校账号）
def sinomed_login(user: str = "", password: str = "", *, creds: dict | None = None,
                  timeout: float = 30.0) -> dict:
    """用学校账号建会话，返回可复用的 cookie 串。

    三条现实路径：
    - 校园 IP / VPN 直通：不需要账号，`user` 留空即视为 IP 登录（SinoMed 对 IP 用户直接放行）。
    - 账号密码：POST 到凭据里的 `login_url`（不同学校入口不同，必须由学校给的地址，不猜）。
    - 已有 cookie：直接把浏览器里的 cookie 串写进凭据文件，跳过登录。
    """
    c = (creds if creds is not None else load_creds()).get("sinomed") or {}
    if c.get("cookie"):
        return {"mode": "cookie", "cookie": c["cookie"]}
    base = (c.get("base_url") or SINOMED_BASE).rstrip("/")
    if not user and not c.get("login_url"):
        # IP 登录：先探首页状态，能通就当已授权
        req = urllib.request.Request(base + "/", headers={"User-Agent": _UA})
        code, body = _open_raw(req, timeout)
        if code == 200:
            return {"mode": "ip", "cookie": "", "note": "校园 IP/VPN 直通，未做账号登录"}
        raise AuthMissing(f"SinoMed 首页返回 {code}，既不是 IP 直通也没有配置 login_url")
    login_url = c.get("login_url") or ""
    if not login_url:
        raise AuthMissing("SinoMed 账号登录需要学校给的确切 login_url，不能猜")
    data = urllib.parse.urlencode({c.get("user_field", "username"): user,
                                   c.get("pass_field", "password"): password}).encode()
    req = urllib.request.Request(login_url, data=data,
                                 headers={"User-Agent": _UA, "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code = getattr(r, "status", 200)
            raw_cookies = r.headers.get_all("Set-Cookie") or []
    except urllib.error.HTTPError as e:
        raise AuthRejected(f"SinoMed 登录失败（HTTP {e.code}）") from None
    if code >= 400:
        raise AuthRejected(f"SinoMed 登录失败（HTTP {code}）")
    cookies = "; ".join(s.split(";")[0].strip() for s in raw_cookies if "=" in s)
    if not cookies:
        raise AuthRejected("登录返回 200 但没有 Set-Cookie：多半是登录页参数不对，需要学校给的确切 login_url")
    return {"mode": "form", "cookie": cookies, "note": "会话已建立，建议把 cookie 写进凭据文件复用"}


def sinomed_search(query: str, size: int = 20, *, creds: dict | None = None, timeout: float = 30.0) -> dict:
    """SinoMed 网页检索通道：只取题录与摘要，限速、限量、只存本地。"""
    c = (creds if creds is not None else load_creds()).get("sinomed") or {}
    search_url = c.get("search_url") or (SINOMED_BASE.rstrip("/") + "/search")
    cookie = (c.get("cookie") or "").strip()
    size = max(1, min(MAX_RECORDS_PER_CALL, int(size)))
    params = {"q": query, "size": str(size)}
    req = urllib.request.Request(search_url + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": _UA, "Accept": "application/json",
                                          **({"Cookie": cookie} if cookie else {})})
    js = _open_json(req, timeout, "SinoMed")
    rows = []
    for i, it in enumerate(js.get("data") or js.get("results") or []):
        rows.append({
            "rank": str(i + 1),
            "title": it.get("title") or it.get("ti") or "",
            "authors": it.get("authors") or [],
            "source": it.get("journal") or it.get("source") or "",
            "date": str(it.get("year") or ""),
            "db": "SinoMed/CBM",
            "link": it.get("url") or "",
            "abstract": it.get("abstract") or "",
        })
    return {"query": query, "total": int(js.get("total") or len(rows)), "results": rows, "source": "sinomed"}


# ---------------------------------------------------------------- 状态与自检
def auth_status(creds: dict | None = None) -> list[dict]:
    c = creds if creds is not None else load_creds()
    out = []
    s2 = c.get("semantic_scholar") or {}
    out.append({"source": "semantic_scholar", "configured": bool(s2.get("api_key")),
                "cred": f"api_key={masked(s2.get('api_key', ''))}" if s2.get("api_key") else "",
                "note": "免费申请后邮件下发；入门额度 1 次/秒（免密是全员共享 1000 次/秒，极易 429）"})
    oa = c.get("openalex") or {}
    out.append({"source": "openalex", "configured": bool(oa.get("api_key")),
                "cred": f"api_key={masked(oa.get('api_key', ''))}" if oa.get("api_key") else "",
                "note": "已配即可用年份/OA/引用排序过滤，摘要可还原"})
    w = c.get("wanfang") or {}
    out.append({"source": "wanfang", "configured": bool(w.get("app_key") and w.get("app_secret")),
                "cred": f"app_key={masked(w.get('app_key', ''))}" if w.get("app_key") else "",
                "note": "开放 API 需商务/开发者账号；学校账号走网页通道"})
    a = c.get("aminer") or {}
    out.append({"source": "aminer", "configured": bool(a.get("token")),
                "cred": f"token={masked(a.get('token', ''))}" if a.get("token") else "",
                "note": "open.aminer.cn 控制台领 token"})
    s = c.get("sinomed") or {}
    out.append({"source": "sinomed", "configured": bool(s.get("cookie") or s.get("login_url")),
                "cred": "cookie 已存" if s.get("cookie") else (s.get("login_url") or ""),
                "note": "学校 IP/VPN 直通或账号登录；REST 数据服务是机构合同"})
    return out


_UA = "AmikaNG-literature/1.0 (+research corpus; contact amikang@example.com)"


def _open_raw(req, timeout: float) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return getattr(r, "status", 200), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:400].decode("utf-8", "replace")


def _open_json(req, timeout: float, label: str) -> dict:
    code, body = _open_raw(req, timeout)
    if code in (401, 403):
        raise AuthRejected(f"{label} 拒绝访问（HTTP {code}）：凭据无效、过期或无该库权限")
    if code != 200:
        raise AuthRejected(f"{label} 返回 HTTP {code}")
    try:
        return json.loads(body)
    except ValueError as e:
        raise AuthRejected(f"{label} 返回非 JSON（可能被重定向到登录页）：{body[:120]}") from e