"""出站网络加固（netguard）：让所有外部通道调用都走代理，避免暴露本机真实 IP。

为什么需要这个：
    团队成员走的是网页通道（DeepSeek 网页版 / Copilot）。这类通道按 IP 判定会话，
    一旦某次调用从真实出口 IP 发出（例如 Clash 规则把国内域名放 DIRECT、或代理挂了
    静默回落直连），对面就会认为"异地登录"，直接把令牌踢下线 —— 表现就是
    503 BackendUnavailable、所有 deepseek 通道的成员一起停摆。所以必须在调用前
    把出口钉死并做自检，而不是指望代理软件不抽风。

设计要点：
    1. 代理地址走配置（~/.amika/netguard.json），不写死在代码里；
    2. fail-closed：代理不可达时抛错拒绝出站，绝不允许"静默直连"；
    3. 出口 IP 钉值：首次运行记录基线，之后每次比对，变了就告警（换节点 = 换 IP = 被踢）；
    4. 关闭非环回 IPv6 解析，避免 IPv6 绕过代理泄露真实地址；
    5. 浏览器（Playwright）也要带 --proxy-server，否则网页通道本身是直连的。
"""
from __future__ import annotations

import json
import os
import socket
import ssl
import time
import urllib.request
from datetime import datetime
from pathlib import Path

CONFIG_NAME = "netguard.json"
LOG_NAME = "netguard.log"
DEFAULT_PROXY = "http://127.0.0.1:7897"
# 本机回环必须直连，否则网关自己都连不上自己的 5800 端口
DEFAULT_NO_PROXY = "127.0.0.1,localhost,::1"
IP_ENDPOINTS = ("https://api.ipify.org?format=json", "https://ifconfig.me/ip")


def home() -> Path:
    return Path(os.environ.get("AMIKA_HOME") or (Path.home() / ".amika"))


def config_path() -> Path:
    return home() / CONFIG_NAME


def log_path() -> Path:
    return home() / LOG_NAME


def default_config() -> dict:
    return {
        "enabled": True,
        "http_proxy": DEFAULT_PROXY,
        "socks_proxy": "socks5h://127.0.0.1:7897",
        "no_proxy": DEFAULT_NO_PROXY,
        # 严格模式：代理不可达就抛出，不允许直连
        "strict": True,
        # 出口 IP 基线，首次自检通过后自动写入
        "expected_exit_ip": "",
        # 禁止非环回 IPv6（IPv6 常常绕过代理，是最典型的泄露口）
        "block_ipv6": True,
        # 浏览器是否带代理参数启动
        "browser_proxy": True,
        "check_before_call": True,
        "check_ttl_s": 300,
    }


def load_config() -> dict:
    p = config_path()
    cfg = default_config()
    if p.exists():
        try:
            cfg.update(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass  # 配置坏了就用默认值，不能让加固本身把主流程搞崩
    return cfg


def save_config(cfg: dict) -> Path:
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        p.chmod(0o600)
    except Exception:
        pass
    return p


def _log(event: str, **kw) -> None:
    p = log_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    line = {"ts": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"), "event": event, **kw}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")


def proxy_alive(cfg: dict | None = None, timeout: float = 1.5) -> bool:
    cfg = cfg or load_config()
    url = str(cfg.get("http_proxy") or "")
    if "://" not in url:
        return False
    host_port = url.split("://", 1)[1].split("/")[0]
    host, _, port = host_port.partition(":")
    try:
        with socket.create_connection((host or "127.0.0.1", int(port or 80)), timeout=timeout):
            return True
    except OSError:
        return False


_IPV6_PATCHED = False
_LAST_CHECK: tuple[float, dict] = (0.0, {})


def _block_ipv6() -> None:
    """过滤掉非环回 IPv6 解析结果：IPv6 常绕过 HTTP 代理，是最隐蔽的泄露通道。"""
    global _IPV6_PATCHED
    if _IPV6_PATCHED:
        return
    orig = socket.getaddrinfo

    def guarded(host, port, family=0, type_=0, proto=0, flags=0):
        res = orig(host, port, family, type_, proto, flags)
        kept = [r for r in res if r[0] != socket.AF_INET6 or str(r[4][0]).startswith("::1")]
        return kept or res

    socket.getaddrinfo = guarded  # type: ignore[assignment]
    _IPV6_PATCHED = True


def install(cfg: dict | None = None, *, force: bool = False) -> dict:
    """把代理写进进程环境并装好防泄露补丁；返回生效配置。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled", True):
        return cfg
    if not proxy_alive(cfg):
        if cfg.get("strict", True):
            # 宁可整条通道停，也不要静默直连把真实 IP 送出去
            msg = f"代理不可达（{cfg.get('http_proxy')}），已按严格模式拒绝出站；请先启动代理再重试"
            _log("proxy_down", proxy=cfg.get("http_proxy"))
            raise RuntimeError(msg)
        _log("proxy_down_lenient", proxy=cfg.get("http_proxy"))
        return cfg

    http = str(cfg.get("http_proxy"))
    socks = str(cfg.get("socks_proxy") or "")
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        os.environ[k] = http
    # ALL_PROXY 给 requests/httpx 里的 SOCKS 分支兜底
    if socks:
        os.environ["ALL_PROXY"] = socks
        os.environ["all_proxy"] = socks
    os.environ["NO_PROXY"] = str(cfg.get("no_proxy") or DEFAULT_NO_PROXY)
    os.environ["no_proxy"] = os.environ["NO_PROXY"]
    if cfg.get("block_ipv6", True):
        _block_ipv6()
    _log("install", proxy=http, socks=socks, strict=bool(cfg.get("strict", True)))
    return cfg


def _fetch_ip(cfg: dict, timeout: float = 8.0) -> tuple[str, float]:
    proxy = str(cfg.get("http_proxy"))
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
        urllib.request.HTTPSHandler(context=ssl._create_unverified_context()),
    )
    last = ""
    for url in IP_ENDPOINTS:
        t0 = time.time()
        try:
            with opener.open(urllib.request.Request(url, headers={"User-Agent": "AmikaNG-netguard/1.0"}), timeout=timeout) as r:
                body = r.read().decode("utf-8", "replace").strip()
            if body.startswith("{"):
                body = json.loads(body).get("ip", "")
            return body, round((time.time() - t0) * 1000)
        except Exception as e:  # noqa: BLE001
            last = f"{type(e).__name__}: {e}"
    raise RuntimeError(f"出口 IP 自检失败：{last}")


TUNNEL_PROBES = ("http://www.gstatic.com/generate_204", "https://www.gstatic.com/generate_204")


def probe_tunnel(cfg: dict | None = None, timeout: float = 6.0) -> bool:
    """只验证"经代理能出网"，不依赖任何第三方 IP 查询接口。

    为什么要单独有这一层：
        ipify / ifconfig 这类接口本身会抖（被墙、被限流、节点线路对它的路由异常），
        一挂就被误判成"出口不安全"，于是全部通道 fail-closed 停摆几个小时。
        判断"有没有泄露"的真正依据是"请求是不是经代理出去的"，
        所以用 generate_204 这种极稳的探针确认隧道，比拿 IP 查询接口当硬闸门可靠。
    """
    cfg = cfg or load_config()
    proxy = str(cfg.get("http_proxy"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    for url in TUNNEL_PROBES:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG-netguard/1.0"})
            with opener.open(req, timeout=timeout) as r:
                if int(getattr(r, "status", 204) or 204) in (200, 204):
                    return True
        except Exception:  # noqa: BLE001
            continue
    return False


def check_egress(cfg: dict | None = None, *, pin: bool = True, timeout: float = 8.0) -> dict:
    """经代理查一次出口 IP，与基线比对。返回 {ok, exit_ip, latency_ms, changed, note}。"""
    global _LAST_CHECK
    cfg = cfg or load_config()
    now = time.time()
    ttl = float(cfg.get("check_ttl_s") or 0)
    if ttl and _LAST_CHECK[0] and now - _LAST_CHECK[0] < ttl:
        return _LAST_CHECK[1]

    expected = str(cfg.get("expected_exit_ip") or "")
    try:
        ip, ms = _fetch_ip(cfg, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        # IP 查询接口不可达 ≠ 出站泄露：只要代理隧道通，请求依然是经代理出去的
        if probe_tunnel(cfg):
            res = {
                "ok": True,
                "exit_ip": "",
                "latency_ms": 0,
                "changed": False,
                "expected": expected,
                "tunnel_ok": True,
                "note": f"出口 IP 查询接口不可达（{e}），但代理隧道连通，按『查询接口故障』处理，不阻断出站",
            }
            _log("egress_ip_unreachable_tunnel_ok", error=str(e))
            _LAST_CHECK = (now, res)
            return res
        raise
    res = {"ok": True, "exit_ip": ip, "latency_ms": ms, "changed": False, "expected": expected}
    if expected and ip != expected:
        res["changed"] = True
        res["ok"] = False
        res["note"] = f"出口 IP 变了：{expected} → {ip}。通道可能被判异地登录，建议切回原节点"
        _log("exit_ip_changed", old=expected, new=ip)
    elif not expected and pin:
        cfg["expected_exit_ip"] = ip
        save_config(cfg)
        _log("exit_ip_pinned", ip=ip)
        res["expected"] = ip
    else:
        _log("egress_ok", ip=ip, ms=ms)
    _LAST_CHECK = (now, res)
    return res


def guard(cfg: dict | None = None, *, raise_on_change: bool = False) -> dict:
    """调用外部通道前的统一入口：装代理 + 自检出口。"""
    cfg = load_config()
    install(cfg)
    if not cfg.get("check_before_call", True):
        return {"ok": True, "skipped": True}
    try:
        res = check_egress(cfg)
    except Exception as e:  # noqa: BLE001
        _log("egress_error", error=str(e))
        if cfg.get("strict", True):
            raise
        return {"ok": False, "error": str(e)}
    if not res.get("ok") and raise_on_change:
        raise RuntimeError(res.get("note") or "出口 IP 异常")
    return res


def _proxy_endpoint(cfg: dict) -> tuple[str, int]:
    url = str(cfg.get("http_proxy") or DEFAULT_PROXY)
    host_port = url.split("://", 1)[1].split("/")[0]
    host, _, port = host_port.partition(":")
    return host or "127.0.0.1", int(port or 80)


def _bypass(host: str, cfg: dict) -> bool:
    """回环与 NO_PROXY 名单内的主机才允许直连（网关自己、本地服务）。"""
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        return True
    entries = [x.strip().lower() for x in str(cfg.get("no_proxy") or "").split(",") if x.strip()]
    h = host.lower()
    return any(h == e or (e.startswith(".") and h.endswith(e)) or h.endswith("." + e) for e in entries)


def tcp_connect(host: str, port: int, timeout: float = 30.0):
    """建裸 TCP：走 HTTP CONNECT 隧道，不直连。

    urllib/requests 会自己读环境变量走代理，但 WebSocket 这类裸 socket 不吃 env，
    所以 Copilot 的 wss 通道必须显式过这里，否则它就是一条绕过代理的直连。
    """
    cfg = load_config()
    if not cfg.get("enabled", True) or _bypass(host, cfg):
        return socket.create_connection((host, port), timeout=timeout)
    if not proxy_alive(cfg):
        if cfg.get("strict", True):
            _log("proxy_down_blocked", host=host, port=port)
            raise RuntimeError(f"出站加固：代理不可达，拒绝直连 {host}:{port}")
        return socket.create_connection((host, port), timeout=timeout)
    ph, pp = _proxy_endpoint(cfg)
    sock = socket.create_connection((ph, pp), timeout=timeout)
    try:
        sock.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
        buf = b""
        sock.settimeout(timeout)
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("代理 CONNECT 隧道被关闭")
            buf += chunk
            if len(buf) > 65536:
                raise RuntimeError("代理 CONNECT 响应异常")
        head = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1")
        if " 200" not in head.split("\r\n")[0]:
            raise RuntimeError(f"代理 CONNECT 失败：{head.splitlines()[0] if head else '无响应'}")
        _log("tunnel", host=host, port=port, proxy=f"{ph}:{pp}")
        return sock
    except Exception:
        try:
            sock.close()
        except Exception:
            pass
        raise


def browser_args(cfg: dict | None = None) -> list[str]:
    """Playwright / Chromium 启动参数：网页通道必须带代理，否则浏览器自己直连。"""
    cfg = cfg or load_config()
    if not cfg.get("enabled", True) or not cfg.get("browser_proxy", True):
        return []
    proxy = str(cfg.get("http_proxy"))
    bypass = ";".join(x.strip() for x in str(cfg.get("no_proxy") or "").split(",") if x.strip())
    return [f"--proxy-server={proxy}", f"--proxy-bypass-list={bypass}"]


def playwright_proxy(cfg: dict | None = None) -> dict | None:
    cfg = cfg or load_config()
    if not cfg.get("enabled", True) or not cfg.get("browser_proxy", True):
        return None
    url = str(cfg.get("http_proxy"))
    return {"server": url}


def status() -> dict:
    cfg = load_config()
    return {
        "config": str(config_path()),
        "enabled": cfg.get("enabled"),
        "proxy": cfg.get("http_proxy"),
        "proxy_alive": proxy_alive(cfg),
        "strict": cfg.get("strict"),
        "expected_exit_ip": cfg.get("expected_exit_ip"),
        "browser_proxy": cfg.get("browser_proxy"),
    }