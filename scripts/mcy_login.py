"""用已保存的沐晨云栈档案登录（邮箱+密码），成功后回到 dashboard。不处理图形验证码。"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "muchenyun-profile"
OUT = ROOT / "build" / "mcy_glm"
BASE = "https://www.muchenyun.cn"
CRED = ROOT / "data" / "mcy_cred.json"

OUT.mkdir(parents=True, exist_ok=True)


def log(m: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def snap(page, name: str) -> None:
    try:
        page.screenshot(path=str(OUT / f"{name}.png"))
        (OUT / f"{name}.txt").write_text(page.evaluate("() => document.body.innerText || ''")[:1500],
                                         encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    if not CRED.exists():
        log(f"缺少凭据文件 {CRED}（字段：account、password）")
        return 2
    cred = json.loads(CRED.read_text(encoding="utf-8"))
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check",
                  "--proxy-server=http://127.0.0.1:7897"],
            viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto(f"{BASE}/login", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(3000)
        snap(page, "login-page")

        inputs = page.locator("input")
        n = inputs.count()
        log(f"输入框 {n} 个")
        filled = 0
        for i in range(n):
            el = inputs.nth(i)
            try:
                if not el.is_visible():
                    continue
                ph = (el.get_attribute("placeholder") or "") + (el.get_attribute("type") or "")
                if filled == 0:
                    el.fill(cred["account"])
                    filled = 1
                    log(f"填账号（{ph}）")
                elif "pass" in ph.lower() or filled == 1:
                    el.fill(cred["password"])
                    filled = 2
                    log(f"填密码（{ph}）")
                    break
            except Exception:  # noqa: BLE001
                continue
        snap(page, "login-filled")

        for sel in ("button:has-text('登录')", "button[type=submit]", "div:has-text('登录')"):
            try:
                b = page.locator(sel).first
                if b.count() and b.is_visible():
                    b.click(timeout=4000)
                    log(f"点登录 {sel}")
                    break
            except Exception:  # noqa: BLE001
                continue
        page.wait_for_timeout(6000)
        snap(page, "after-login")
        txt = page.evaluate("() => document.body.innerText || ''")
        (OUT / "after-login-body.txt").write_text(txt[:2000], encoding="utf-8")
        ok = "/login" not in page.url
        log(f"当前 {page.url} -> {'已登录' if ok else '仍在登录页'}")
        ctx.close()
        return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())