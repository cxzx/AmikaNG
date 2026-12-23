# -*- coding: utf-8 -*-
"""保持 Google 验证页面在线并持续截图（供用户手机扫码），验证通过后自动退出。"""
import sys
import time
from pathlib import Path

PYDEPS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
sys.path.insert(0, str(PYDEPS))
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
PROFILE = ROOT / "colab_profile"
OUT = ROOT / "kaggle_publish" / "colab_out"


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=True,
            viewport={"width": 1100, "height": 900},
            args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://drive.google.com/drive/my-drive", timeout=60000)
        deadline = time.time() + 1800
        last = ""
        while time.time() < deadline:
            try:
                u = page.url
                if "drive.google.com/drive" in u and "accounts.google.com" not in u:
                    page.wait_for_timeout(3000)
                    print("VERIFY_OK URL:", page.url, flush=True)
                    txt = page.locator("body").inner_text()[:300].replace("\n", " | ")
                    print("DRIVE_TXT:", txt, flush=True)
                    ctx.close()
                    return 0
                t = page.locator("body").inner_text()[:400].replace("\n", " | ")
                if t != last:
                    print("PAGE:", u[:120], "|", t, flush=True)
                    last = t
                # 截取验证卡片区域；整页备用
                page.screenshot(path=str(OUT / "google_verify.png"), full_page=False)
                try:
                    card = page.locator('main, [role="main"], c-wiz').first
                    if card.count():
                        card.screenshot(path=str(OUT / "google_verify_card.png"))
                except Exception:
                    pass
            except Exception as e:
                print("LOOP_ERR:", repr(e), flush=True)
            page.wait_for_timeout(2500)
        print("VERIFY_TIMEOUT", flush=True)
        ctx.close()
        return 1


if __name__ == "__main__":
    sys.exit(main())