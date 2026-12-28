"""本机浏览器接入（青龙研发组插件层 · browser）。

给团队一个可以真实开页面、点按钮、填表单、截图的浏览器，用本机已装的
Edge / Chrome（Playwright channel），不用下载 Chromium。

三种用法：
1) 只读抓页面（headless，最快）：
       browser.text("https://example.com")
2) 常驻浏览器窗口（带独立档案，登录态能留住，团队自己用）：
       browser.launch(port=9222, url="https://...")   # 起一个可被 attach 的 Edge
       browser.attach(9222)                            # 之后任何进程都能接管它
3) 一次动作脚本：goto → click/type → 截图 → 取文本，最后由调用方关掉。

档案目录：team\\browser\\profile（与用户自己日常用的 Edge 档案隔离，互不影响）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

TEAM_DIR = Path(__file__).resolve().parent.parent
STATE_DIR = TEAM_DIR / "browser"
PROFILE_DIR = STATE_DIR / "profile"
SHOT_DIR = STATE_DIR / "shots"

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def _cfg() -> dict:
    try:
        from . import registry as reg  # type: ignore
    except Exception:  # noqa: BLE001
        try:
            from plugins import registry as reg  # type: ignore
        except Exception:  # noqa: BLE001
            return {}
    return (reg.load().get("plugins", {}).get("browser", {}) or {}).get("config", {}) or {}


def _engine() -> str:
    cfg = _cfg()
    want = str(cfg.get("channel") or "msedge").lower()
    if want == "chrome" and Path(CHROME).exists():
        return "chrome"
    if Path(EDGE).exists():
        return "msedge"
    if Path(CHROME).exists():
        return "chrome"
    raise RuntimeError("本机没找到 Edge/Chrome，无法开浏览器")


def _clean(text: str) -> str:
    text = re.sub(r"[ \t\u00a0]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pw():
    from playwright.sync_api import sync_playwright  # 延迟导入，别的插件不依赖它
    return sync_playwright()


def _net_proxy(url: str) -> str | None:
    """按 net 层规则给这个 URL 选代理（GitHub/Copilot 等走代理，飞书/国内直连）。"""
    try:
        try:
            from . import net  # type: ignore
        except Exception:  # noqa: BLE001
            from plugins import net  # type: ignore
        return net.proxy_for(url)
    except Exception:  # noqa: BLE001
        return None


def browse(url: str, *, wait_ms: int = 1200, max_chars: int = 4000, shot: bool = False,
           headless: bool = True, timeout_ms: int = 30000) -> dict:
    """开一个页面，回来文本 / 标题 / 链接；需要时顺手截图。"""
    cfg = _cfg()
    if not headless:
        headless = bool(cfg.get("headless", True))
    engine = _engine()
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    out: dict = {"ok": False, "url": url}
    px = _net_proxy(url)
    kw: dict = {}
    if px:
        kw["proxy"] = {"server": px}
    with _pw() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(PROFILE_DIR), channel=engine, headless=headless,
            args=["--disable-blink-features=AutomationControlled"],
            viewport={"width": 1440, "height": 900},
            **kw,
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(timeout_ms)
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.wait_for_timeout(wait_ms)
            text = _clean(page.inner_text("body"))
            out.update({
                "ok": True,
                "title": page.title(),
                "final_url": page.url,
                "text": text[:max_chars],
                "chars": len(text),
            })
            try:
                out["links"] = [
                    {"text": (a.inner_text() or "").strip()[:60], "href": a.get_attribute("href")}
                    for a in page.query_selector_all("a[href]")[:30]
                ]
            except Exception:  # noqa: BLE001
                out["links"] = []
            if shot:
                SHOT_DIR.mkdir(parents=True, exist_ok=True)
                name = re.sub(r"[^a-zA-Z0-9]+", "-", re.sub(r"^https?://", "", url))[:40] or "page"
                path = SHOT_DIR / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.png"
                page.screenshot(path=str(path), full_page=True)
                out["screenshot"] = str(path)
        finally:
            ctx.close()
    out["seconds"] = round(time.time() - t0, 1)
    out["engine"] = engine
    return out


def launch(port: int = 9222, url: str = "about:blank", headed: bool = True) -> dict:
    """起一个常驻、可远程接管的浏览器（团队自己的档案，登录一次之后一直可用）。"""
    port = int(port)
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            return {"ok": True, "reused": True, "port": port,
                    "cdp": f"http://127.0.0.1:{port}"}
    engine = _engine()
    exe = EDGE if engine == "msedge" else CHROME
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    args = [
        exe,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    px = _net_proxy(url)
    if px:
        args.append(f"--proxy-server={px}")
    args.append(url)
    proc = subprocess.Popen(args, close_fds=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if not headed else 0)
    for _ in range(40):
        time.sleep(0.25)
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return {"ok": True, "pid": proc.pid, "port": port,
                        "cdp": f"http://127.0.0.1:{port}", "engine": engine}
    return {"ok": False, "error": f"{engine} 没在 {port} 上开出来", "pid": proc.pid}


def attach(port: int = 9222, url: str = "", *, action: str = "text",
           selector: str = "", value: str = "", max_chars: int = 4000) -> dict:
    """接管 launch() 起的浏览器：取文本 / 截图 / 点击 / 填表 / 执行 JS。"""
    port = int(port)
    t0 = time.time()
    out: dict = {"ok": False, "port": port, "action": action}
    with _pw() as pw:
        browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        pages = ctx.pages
        page = pages[-1] if pages else ctx.new_page()
        if url:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1000)
        if action == "text":
            text = _clean(page.inner_text("body"))
            out.update(ok=True, title=page.title(), url=page.url, text=text[:max_chars], chars=len(text))
        elif action == "shot":
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            path = SHOT_DIR / f"attach-{time.strftime('%Y%m%d-%H%M%S')}.png"
            page.screenshot(path=str(path), full_page=True)
            out.update(ok=True, screenshot=str(path), url=page.url)
        elif action == "click":
            page.click(selector, timeout=15000)
            page.wait_for_timeout(800)
            out.update(ok=True, url=page.url, title=page.title())
        elif action == "type":
            page.fill(selector, value, timeout=15000)
            out.update(ok=True, url=page.url)
        elif action == "js":
            out.update(ok=True, result=page.evaluate(value))
        else:
            out["error"] = f"未知 action: {action}"
    out["seconds"] = round(time.time() - t0, 1)
    return out


def kill(port: int = 9222) -> dict:
    """关掉用本插件档案起的浏览器（不动用户自己开的）。"""
    try:
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' or Name='chrome.exe'\" | "
             f"Where-Object {{ $_.CommandLine -like '*{PROFILE_DIR}*' }} | ForEach-Object {{ $_.ProcessId }}"],
            capture_output=True, text=True, timeout=30)
        pids = [p for p in ps.stdout.split() if p.strip().isdigit()]
        for pid in pids:
            subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, timeout=15)
        return {"ok": True, "killed": len(pids)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def selftest() -> str:
    """本地就能验（不走公网）：抓网关状态页。"""
    try:
        r = browse("http://127.0.0.1:5800/v1/status", shot=True, max_chars=300)
        return (f"browser: ok={r['ok']} engine={r.get('engine')} {r.get('seconds')}s "
                f"chars={r.get('chars')} shot={Path(r.get('screenshot','')).name}")
    except Exception as exc:  # noqa: BLE001
        return f"browser 失败: {exc}"


if __name__ == "__main__":
    print(json.dumps(browse("http://127.0.0.1:5800/v1/status", shot=True, max_chars=400),
                     ensure_ascii=False, indent=1))