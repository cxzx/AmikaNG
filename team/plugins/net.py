"""团队网络层（青龙研发组插件层 · net）。

解决的问题：本机在俄罗斯，GitHub / Copilot / OpenAI 这类站点**直连会 SSL 失败或被墙**，
而飞书、沐晨云栈、百度这些走代理反而更慢。所以给团队一层统一的网络策略：

1. 自动发现本机代理（Clash / Verge 常见端口 7897、7890、7891、10808、1080、2080…），
   用 `https://www.gstatic.com/generate_204` 验证代理真能用，不是只看端口开着；
2. 按域名分流：`PROXY_HOSTS` 里的走代理，`DIRECT_HOSTS` 里的直连，其余先直连再回退代理；
3. 一次失败自动换路重试（直连失败 → 代理，代理失败 → 直连），成功的那条路会记住；
4. `probe()` 给一份连通性体检表，落盘 `team\\data\\net_status.json` 并写 journal，
   供值班简报/告警直接引用。

调用方：websearch（抓页面）、browser（开页面）、hostagent（探活）都用 `open_url`，
不要在各自模块里再拼 urllib。
"""

from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

TEAM_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = TEAM_DIR / "data"
STATUS_JSON = DATA_DIR / "net_status.json"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120 Safari/537.36")

# 本机代理候选端口（Clash Verge 默认 7897，Clash for Windows 7890，v2rayN 10808/10809）
PROXY_PORTS = (7897, 7890, 7891, 10808, 10809, 2080, 1080, 8080)
PROXY_SCHEME = "http"

# 必须走代理的站点（直连会 SSL 失败 / 被墙）
PROXY_HOSTS = (
    "github.com", "api.github.com", "raw.githubusercontent.com", "objects.githubusercontent.com",
    "codeload.github.com", "gist.github.com",
    "copilot.com", "copilot.microsoft.com",
    "openai.com", "api.openai.com", "chatgpt.com",
    "anthropic.com", "api.anthropic.com", "claude.ai",
    "google.com", "www.google.com", "googleapis.com", "gstatic.com", "fonts.gstatic.com",
    "youtube.com", "www.youtube.com", "ytimg.com",
    "huggingface.co", "hf.co", "cdn-lfs.huggingface.co",
    "kaggle.com", "www.kaggle.com", "colab.research.google.com",
    "telegram.org", "api.telegram.org", "t.me",
    "x.com", "twitter.com", "discord.com", "discordapp.com",
    "npmjs.com", "registry.npmjs.org", "pypi.org", "files.pythonhosted.org",
    "docker.com", "docker.io", "registry-1.docker.io",
    "deepseek.com", "chat.deepseek.com", "platform.deepseek.com",
)

# 必须直连的站点（代理反而慢或会被判风控）
DIRECT_HOSTS = (
    "open.feishu.cn", "applink.feishu.cn", "feishu.cn", "larksuite.com",
    "muchenyun.cn", "127.0.0.1", "localhost",
    "baidu.com", "www.baidu.com", "aliyun.com", "aliyuncs.com",
    "qq.com", "tencent.com", "weixin.qq.com",
    "bilibili.com", "zhihu.com", "csdn.net", "gitee.com",
    "astral.sh", "pypi.tuna.tsinghua.edu.cn", "mirrors.ustc.edu.cn", "mirrors.aliyun.com",
    "msftconnecttest.com", "windowsupdate.com",
)

# 一次探测失败后，多久内不再尝试这个端口（秒）
_PROXY_TTL = 120
_proxy_cache: dict[str, float | str | None] = {"value": None, "at": 0.0}
_route_memo: dict[str, str] = {}   # host -> "proxy" / "direct"


def _now() -> float:
    return time.time()


def _cfg() -> dict:
    try:
        from . import registry as reg  # type: ignore
        return (reg.load().get("plugins", {}).get("net", {}) or {}).get("config", {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def _journal(event: str, **kw) -> None:
    try:
        from . import journal  # type: ignore
        journal(event, **kw)
    except Exception:  # noqa: BLE001
        pass


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.35) -> bool:
    with socket.socket() as s:
        s.settimeout(timeout)
        return s.connect_ex((host, port)) == 0


def _proxy_url(port: int) -> str:
    return f"{PROXY_SCHEME}://127.0.0.1:{port}"


def _try_url(url: str, proxy: str | None, timeout: int) -> tuple[bool, int, str]:
    """返回 (ok, 耗时ms, 错误)。"""
    t0 = _now()
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))  # 显式直连，不吃系统代理
    ctx = ssl.create_default_context()
    handlers.append(urllib.request.HTTPSHandler(context=ctx))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with opener.open(req, timeout=timeout) as r:
            r.read(64)
        return True, int((_now() - t0) * 1000), ""
    except Exception as exc:  # noqa: BLE001
        return False, int((_now() - t0) * 1000), f"{type(exc).__name__}: {exc}"[:160]


def discover_proxy(force: bool = False) -> str | None:
    """找一个真能上网的本地代理，返回 'http://127.0.0.1:PORT' 或 None。"""
    c = _cfg()
    if c.get("proxy_url"):
        return str(c["proxy_url"])
    if not force and _proxy_cache["value"] and _now() - float(_proxy_cache["at"] or 0) < _PROXY_TTL:
        return str(_proxy_cache["value"])
    cand = [int(p) for p in (c.get("proxy_ports") or PROXY_PORTS)]
    canaries = [c.get("canary") or "https://www.gstatic.com/generate_204",
                "https://cp.cloudflare.com/generate_204",
                "https://www.google.com/generate_204"]
    found = None
    for port in cand:
        if not _port_open(port):
            continue
        for canary in canaries:
            ok, ms, err = _try_url(canary, _proxy_url(port), timeout=8)
            if ok:
                found = _proxy_url(port)
                _journal("net_proxy_found", port=port, ms=ms, canary=canary)
                break
        if found:
            break
    _proxy_cache["value"] = found
    _proxy_cache["at"] = _now()
    if not found:
        _journal("net_proxy_missing", tried=list(cand))
    return found


def route_for(url_or_host: str) -> str:
    """'proxy' / 'direct'：按域名规则决定首选路。"""
    host = url_or_host
    if "://" in host:
        host = urllib.parse.urlparse(url_or_host).netloc or host
    host = host.split(":")[0].lower()
    if host in _route_memo:
        return _route_memo[host]
    for d in DIRECT_HOSTS:
        if host == d or host.endswith("." + d):
            return "direct"
    for d in PROXY_HOSTS:
        if host == d or host.endswith("." + d):
            return "proxy"
    return "direct"


def proxy_for(url_or_host: str) -> str | None:
    if route_for(url_or_host) != "proxy":
        return None
    return discover_proxy()


def open_url(url: str, timeout: int = 20, headers: dict | None = None,
             data: bytes | None = None) -> bytes:
    """带分流的 GET/POST。先走规则指定的路，失败再换另一条路，成功后记住。"""
    host = urllib.parse.urlparse(url).netloc.split(":")[0].lower()
    chosen = route_for(url)
    order = ["proxy", "direct"] if chosen == "proxy" else ["direct", "proxy"]
    last_err = ""
    for route in order:
        proxy = discover_proxy() if route == "proxy" else None
        if route == "proxy" and not proxy:
            last_err = "没有可用代理"
            continue
        handlers = [urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})]
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        opener = urllib.request.build_opener(*handlers)
        hd = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
        hd.update(headers or {})
        req = urllib.request.Request(url, data=data, headers=hd)
        try:
            with opener.open(req, timeout=timeout) as r:
                body = r.read()
            _route_memo[host] = route
            return body
        except Exception as exc:  # noqa: BLE001
            last_err = f"{route}: {type(exc).__name__}: {exc}"[:200]
            continue
    _journal("net_fail", url=url[:160], err=last_err)
    raise RuntimeError(f"取不到 {url[:80]}（{last_err}）")


def probe(hosts: list[str] | None = None, timeout: int = 10, save: bool = True) -> dict:
    """连通性体检：每条给出 ok / ms / 实际走的路。"""
    c = _cfg()
    targets = hosts or c.get("probe_targets") or [
        "https://open.feishu.cn/open-apis/authen/v1/index",
        "https://muchenyun.cn",
        "https://github.com",
        "https://copilot.com",
        "https://www.google.com",
        "https://html.duckduckgo.com/html/?q=test",
    ]
    proxy = discover_proxy(force=True)
    rows = []
    for url in targets:
        host = urllib.parse.urlparse(url).netloc
        want = route_for(url)
        use_proxy = proxy if want == "proxy" else None
        ok, ms, err = _try_url(url, use_proxy, timeout)
        route = "proxy" if use_proxy else "direct"
        if not ok:  # 换另一条路再试一次
            alt = None if use_proxy else proxy
            if alt:
                ok2, ms2, err2 = _try_url(url, alt, timeout)
                if ok2:
                    ok, ms, route, err = True, ms2, "proxy", ""
                else:
                    err = f"{err} | {err2}"[:200]
        rows.append({"url": url, "host": host, "ok": ok, "ms": ms, "route": route, "err": err})
    result = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "proxy": proxy,
        "ok_count": sum(1 for r in rows if r["ok"]),
        "total": len(rows),
        "rows": rows,
    }
    if save:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        STATUS_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        _journal("net_probe", ok=result["ok_count"], total=result["total"], proxy=proxy)
    return result


def table(result: dict | None = None) -> str:
    r = result or probe(save=False)
    lines = [f"代理：{r['proxy'] or '未发现（全部直连）'}　连通 {r['ok_count']}/{r['total']}"]
    for row in r["rows"]:
        mark = "OK  " if row["ok"] else "FAIL"
        lines.append(f"  [{mark}] {row['host']:<28} {row['route']:<6} {row['ms']:>5}ms"
                     + ("" if row["ok"] else f"  {row['err'][:80]}"))
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())