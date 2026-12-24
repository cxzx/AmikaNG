"""豆包登录等待器：打开登录弹窗后一直守着，等用户在里面自己完成登录。

为什么要单独一个脚本：
    豆包的手机号短信在境外出口被风控（点了不发）或需要图形验证，扫码类登录又必须真人操作。
    所以这里只负责把窗口摆好并盯着，登录成功后立刻退出，档案里就留下登录态，
    桥接（scripts/doubao_bridge.py）直接复用同一档案。

用法：
    python scripts/doubao_waitlogin.py --wait 900
日志：~/.amika/doubao_waitlogin.log
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STATE = pathlib.Path.home() / ".amika"
LOG = STATE / "doubao_waitlogin.log"
SHOT = ROOT / "build" / "doubao"
PROFILE = ROOT / "data" / "doubao-profile"


def log(msg: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=900)
    a = ap.parse_args()

    from amika_ng import netguard
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOT.mkdir(parents=True, exist_ok=True)
    PROFILE.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.doubao.com/chat/", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(9000)

        def logged_in() -> bool:
            try:
                return page.get_by_role("button", name="登录").count() == 0 and \
                    "登录" not in page.evaluate("document.body.innerText")[:200]
            except Exception:
                return False

        if not logged_in():
            try:
                page.get_by_role("button", name="登录").first.click(timeout=5000)
                log("已点开登录弹窗（手机号登录 / 飞书一键登录）")
            except Exception:
                page.mouse.click(1323, 24)
                log("坐标点开登录弹窗")
        else:
            log("已经是登录态")
            ctx.close()
            return 0

        deadline = time.time() + a.wait
        last_note = 0.0
        while time.time() < deadline:
            if logged_in():
                log("检测到登录成功")
                page.screenshot(path=str(SHOT / "login_ok.png"))
                ctx.close()
                return 0
            if time.time() - last_note > 60:
                last_note = time.time()
                log("仍在等待登录…")
            time.sleep(3)

        log("等待超时，仍未登录")
        page.screenshot(path=str(SHOT / "login_wait_timeout.png"))
        ctx.close()
        return 4


if __name__ == "__main__":
    raise SystemExit(main())