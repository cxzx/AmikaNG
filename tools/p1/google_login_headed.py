# -*- coding: utf-8 -*-
"""有头登录 Google 账号：弹出真实 Chrome 窗口，等待人工完成任意验证，持久化 profile。"""
import sys
import time
from pathlib import Path

PYDEPS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
sys.path.insert(0, str(PYDEPS))
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
CRED = ROOT / ".google_cred"
PROFILE = ROOT / "colab_profile"


def cred():
    d = {}
    for line in CRED.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def main():
    from playwright.sync_api import sync_playwright
    c = cred()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled", "--window-position=40,40"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://drive.google.com/drive/my-drive", timeout=60000)
        page.wait_for_timeout(4000)
        print("OPEN_URL:", page.url, flush=True)
        # 已经登录则直接结束
        if "accounts.google.com" not in page.url:
            print("ALREADY_LOGGED_IN", flush=True)
            page.goto("https://colab.research.google.com/", timeout=60000)
            page.wait_for_timeout(3000)
            print("COLAB_URL:", page.url, flush=True)
            ctx.close()
            return 0
        page.goto("https://accounts.google.com/", timeout=60000)
        page.wait_for_timeout(4000)
        try:
            if page.locator("#identifierId").count():
                page.fill("#identifierId", c["email"])
                page.wait_for_timeout(500)
                page.click("#identifierNext")
                page.wait_for_timeout(5000)
            print("AFTER_EMAIL_URL:", page.url, flush=True)
            print("AFTER_EMAIL_TXT:", page.locator("body").inner_text()[:300].replace("\n", " | "), flush=True)
            if page.locator('input[type="password"]:visible').count():
                page.fill('input[type="password"]:visible', c["password"])
                page.wait_for_timeout(500)
                page.click("#passwordNext")
                page.wait_for_timeout(6000)
            print("AFTER_PWD_URL:", page.url, flush=True)
            print("AFTER_PWD_TXT:", page.locator("body").inner_text()[:500].replace("\n", " | "), flush=True)
        except Exception as e:
            print("AUTO_FILL_ERR:", repr(e), flush=True)
        # 自动跳过“确保您始终都能登录”的辅助信息引导页（不添加任何辅助联系方式）
        for _ in range(4):
            page.wait_for_timeout(3000)
            dismissed = False
            for sel in ['button:has-text("取消")', 'button:has-text("Cancel")',
                        'button:has-text("以后再说")', 'button:has-text("跳过")',
                        'button:has-text("Not now")', 'button:has-text("Skip")']:
                try:
                    b = page.locator(sel)
                    if b.count() and b.first.is_visible():
                        b.first.click()
                        print("DISMISSED:", sel, flush=True)
                        dismissed = True
                        page.wait_for_timeout(2500)
                        break
                except Exception:
                    pass
            if not dismissed:
                break
        print("POST_DISMISS_URL:", page.url, flush=True)
        # 等待人工完成验证/同意
        deadline = time.time() + 600
        last = ""
        while time.time() < deadline:
            try:
                u = page.url
                if "accounts.google.com" not in u and "gds.google.com" not in u and (
                        "drive.google.com" in u or "colab.research.google.com" in u or "google.com" in u):
                    print("LOGIN_OK_URL:", u, flush=True)
                    break
            except Exception:
                pass
            if last == "":
                print("NEED_USER_ACTION: 请在 Chrome 窗口完成 Google 验证（完成后自动继续）", flush=True)
            try:
                t = page.locator("body").inner_text()[:260].replace("\n", " | ")
                if t != last:
                    print("NOW:", t, flush=True)
                    last = t
            except Exception:
                pass
            page.wait_for_timeout(4000)
        else:
            print("LOGIN_TIMEOUT", flush=True)
            ctx.close()
            return 1
        # 验证最终状态
        page.goto("https://drive.google.com/drive/my-drive", timeout=60000)
        page.wait_for_timeout(5000)
        ok = "accounts.google.com" not in page.url
        print("FINAL_DRIVE_URL:", page.url, flush=True)
        print("LOGIN_SUCCESS" if ok else "LOGIN_FAILED", flush=True)
        ctx.close()
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())