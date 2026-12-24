"""千问（qianwen.com）登录辅助：起有头浏览器、带代理、截图看界面。

用法：
    python scripts/qwen_login.py probe          # 打开首页并截图，供确认登录入口
    python scripts/qwen_login.py start <手机号>   # 填手机号并请求验证码
    python scripts/qwen_login.py code <验证码>    # 把验证码交给等待中的进程
    python scripts/qwen_login.py state          # 看当前登录态

设计说明：
    - 登录态存 data/qwen-profile（持久化档案），不入仓库；
    - 浏览器必须带 --proxy-server，否则这次登录会把真实 IP 交给对方（netguard 负责）；
    - 验证码只能到用户手机，所以流程拆成 start（发码）/code（交码）两步。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "qwen-profile"
SHOTS = ROOT / "build" / "qwen"
CODE_FILE = Path.home() / ".amika" / "qwen_code.txt"
LOG = ROOT / "build" / "qwen_login.log"


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _ctx_args() -> list[str]:
    return ["--no-first-run", "--no-default-browser-check"] + netguard.browser_args()


def _launch(p, headless: bool = False):
    PROFILE.mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE),
        channel="msedge",
        headless=headless,
        args=_ctx_args(),
        viewport={"width": 1280, "height": 860},
    )


def probe() -> int:
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = _launch(p)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto("https://www.qianwen.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)
        shot = SHOTS / "probe.png"
        page.screenshot(path=str(shot))
        (SHOTS / "probe.txt").write_text(page.inner_text("body")[:3000], encoding="utf-8")
        log(f"probe 完成：{shot}  标题={page.title()!r}")
        ctx.close()
    return 0


def start(phone: str) -> int:
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOTS.mkdir(parents=True, exist_ok=True)
    CODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    if CODE_FILE.exists():
        CODE_FILE.unlink()
    with sync_playwright() as p:
        ctx = _launch(p)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto("https://www.qianwen.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        page.screenshot(path=str(SHOTS / "01_home.png"))
        # 登录入口：站内通常是右上角"登录"按钮，文案可能是 登录/登 录/立即登录
        clicked = False
        for sel in ["text=登录", "text=立即登录", "button:has-text('登录')"]:
            try:
                page.locator(sel).first.click(timeout=4000)
                clicked = True
                log(f"点击登录入口：{sel}")
                break
            except Exception:
                continue
        if not clicked:
            log("没找到登录按钮，直接打开登录页")
            page.goto("https://www.qianwen.com/login", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3500)
        page.screenshot(path=str(SHOTS / "02_login.png"))
        (SHOTS / "02_login.txt").write_text(page.inner_text("body")[:2000], encoding="utf-8")
        log("已打开登录页，等人工/脚本填手机号")
        # 尝试填手机号并请求验证码
        for sel in ["input[type=tel]", "input[placeholder*='手机']", "input[name*=phone]"]:
            try:
                page.locator(sel).first.fill(phone, timeout=4000)
                log(f"已填手机号：{sel}")
                break
            except Exception:
                continue
        page.screenshot(path=str(SHOTS / "03_phone.png"))
        for sel in ["text=获取验证码", "text=发送验证码", "button:has-text('验证码')"]:
            try:
                page.locator(sel).first.click(timeout=4000)
                log(f"已请求验证码：{sel}")
                break
            except Exception:
                continue
        page.screenshot(path=str(SHOTS / "04_code_requested.png"))
        log("等待验证码文件：" + str(CODE_FILE))
        deadline = time.time() + 420
        code = ""
        while time.time() < deadline:
            if CODE_FILE.exists():
                code = CODE_FILE.read_text(encoding="utf-8").strip()
                if code:
                    break
            page.wait_for_timeout(2000)
        if not code:
            log("等待验证码超时，浏览器保持打开")
            page.screenshot(path=str(SHOTS / "05_timeout.png"))
            ctx.close()
            return 2
        log(f"收到验证码 {code}，提交")
        for sel in ["input[placeholder*='验证码']", "input[maxlength='6']", "input[type=text]"]:
            try:
                page.locator(sel).first.fill(code, timeout=4000)
                break
            except Exception:
                continue
        page.wait_for_timeout(800)
        for sel in ["text=登录", "button:has-text('登录')", "text=确定"]:
            try:
                page.locator(sel).last.click(timeout=4000)
                break
            except Exception:
                continue
        page.wait_for_timeout(6000)
        page.screenshot(path=str(SHOTS / "06_after_login.png"))
        state = page.evaluate("() => { try { return Object.keys(localStorage).join(',') } catch (e) { return '' } }")
        log(f"登录后 localStorage keys: {state[:300]}")
        log(f"登录后 URL: {page.url}")
        ctx.storage_state(path=str(PROFILE / "state.json"))
        ctx.close()
    return 0


def code(value: str) -> int:
    CODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CODE_FILE.write_text(value, encoding="utf-8")
    print("已写入验证码，等待中的进程会取走")
    return 0


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "probe"
    if cmd == "probe":
        return probe()
    if cmd == "start":
        return start(sys.argv[2])
    if cmd == "code":
        return code(sys.argv[2])
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())