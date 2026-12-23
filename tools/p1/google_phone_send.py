# -*- coding: utf-8 -*-
"""Google 短信验证：选择 +86、提交手机号、截图结果。"""
import sys
import time
from pathlib import Path

PYDEPS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
sys.path.insert(0, str(PYDEPS))
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
PROFILE = ROOT / "colab_profile"
OUT = ROOT / "kaggle_publish" / "colab_out"
PHONE = "13160197232"


def main():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=True,
            viewport={"width": 1100, "height": 900},
            args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://drive.google.com/drive/my-drive", timeout=60000)
        page.wait_for_timeout(5000)
        print("URL:", page.url[:100], flush=True)
        if "uplevelingstep" in page.url:
            page.get_by_text("验证您的电话号码", exact=False).first.click()
            page.wait_for_timeout(4000)
        if page.locator("select#countryList").count():
            opts = page.locator("select#countryList option").all()
            target = None
            for o in opts:
                t = (o.inner_text() or "")
                if "China" in t or "中国" in t:
                    target = o.get_attribute("value")
                    print("PICK:", t, target, flush=True)
                    break
            if target:
                page.select_option("select#countryList", target)
            page.fill("#phoneNumberId", PHONE)
            page.wait_for_timeout(800)
            page.screenshot(path=str(OUT / "google_phone.png"))
            page.click("#idvanyphonecollectNext")
            page.wait_for_timeout(6000)
        print("AFTER_URL:", page.url[:140], flush=True)
        txt = page.locator("body").inner_text()[:900].replace("\n", " | ")
        print("AFTER_TXT:", txt, flush=True)
        page.screenshot(path=str(OUT / "google_phone.png"))
        # 保持在线等待（用户给验证码后由另一脚本继续不可行，故留在此进程用 action 文件收码）
        act = OUT / "action.txt"
        act.write_text("", encoding="utf-8")
        deadline = time.time() + 1500
        last = ""
        while time.time() < deadline:
            try:
                if "drive.google.com/drive" in page.url and "accounts.google.com" not in page.url:
                    print("VERIFY_OK", flush=True)
                    (OUT / "verify_ok.flag").write_text("ok", encoding="utf-8")
                    break
                a = act.read_text(encoding="utf-8").strip() if act.exists() else ""
                if a and a != last:
                    last = a
                    print("ACTION:", a, flush=True)
                    if a.startswith("code:"):
                        code = a.split(":", 1)[1].strip()
                        inp = page.locator('input[type="tel"], input[type="text"]')
                        for i in range(inp.count()):
                            if inp.nth(i).is_visible():
                                inp.nth(i).fill(code)
                                break
                        for sel in ['button:has-text("下一步")', 'button:has-text("Next")',
                                    'button:has-text("验证")', 'button:has-text("提交")']:
                            b = page.locator(sel)
                            if b.count() and b.first.is_visible():
                                b.first.click()
                                break
                    act.write_text("", encoding="utf-8")
                    page.wait_for_timeout(5000)
                t = page.locator("body").inner_text()[:700].replace("\n", " | ")
                page.screenshot(path=str(OUT / "google_phone.png"))
            except Exception as e:
                print("LOOP_ERR:", repr(e), flush=True)
            page.wait_for_timeout(2500)
        ctx.close()
        return 0


if __name__ == "__main__":
    sys.exit(main())