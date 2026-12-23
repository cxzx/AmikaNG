# -*- coding: utf-8 -*-
"""有头 Chrome 打开 Google 验证页，交由用户完成验证；检测到进入 Drive 后写 verify_ok.flag。"""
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
    flag = OUT / "verify_ok.flag"
    if flag.exists():
        flag.unlink()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=False,
            viewport={"width": 1180, "height": 900},
            args=["--disable-blink-features=AutomationControlled", "--window-position=40,40"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://drive.google.com/drive/my-drive", timeout=60000)
        page.wait_for_timeout(4000)
        print("HEADED_OPEN:", page.url[:120], flush=True)
        try:
            if "uplevelingstep" in page.url:
                page.get_by_text("扫描二维码", exact=False).first.click()
                page.wait_for_timeout(2500)
                print("HEADED_QR_SHOWN:", page.url[:120], flush=True)
        except Exception as e:
            print("QR_CLICK_ERR:", repr(e), flush=True)
        deadline = time.time() + 2400
        last = ""
        while time.time() < deadline:
            try:
                u = page.url
                if "drive.google.com/drive" in u and "accounts.google.com" not in u:
                    page.wait_for_timeout(2500)
                    print("VERIFY_OK URL:", u[:140], flush=True)
                    flag.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
                    page.wait_for_timeout(4000)
                    ctx.close()
                    return 0
                if "accounts.google.com" not in u and "gds.google.com" not in u:
                    print("OTHER_URL:", u[:140], flush=True)
                t = page.locator("body").inner_text()[:260].replace("\n", " | ")
                if t != last:
                    print("NOW:", t, flush=True)
                    last = t
            except Exception as e:
                print("LOOP_ERR:", repr(e), flush=True)
            page.wait_for_timeout(3000)
        print("HEADED_TIMEOUT", flush=True)
        ctx.close()
        return 1


if __name__ == "__main__":
    sys.exit(main())