# -*- coding: utf-8 -*-
"""Google 验证交互控制：读取 action.txt 执行点击/填码，持续截图；验证通过后写 verify_ok.flag 退出。"""
import sys
import time
from pathlib import Path

PYDEPS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
sys.path.insert(0, str(PYDEPS))
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
PROFILE = ROOT / "colab_profile"
OUT = ROOT / "kaggle_publish" / "colab_out"


def snap(page, tag="verify"):
    try:
        page.screenshot(path=str(OUT / f"google_{tag}.png"), full_page=False, timeout=20000)
    except Exception as e:
        print("SNAP_ERR:", repr(e), flush=True)


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    act_file = OUT / "action.txt"
    act_file.write_text("", encoding="utf-8")
    flag = OUT / "verify_ok.flag"
    if flag.exists():
        flag.unlink()
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=True,
            viewport={"width": 1100, "height": 900},
            args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://drive.google.com/drive/my-drive", timeout=60000)
        deadline = time.time() + 3000
        last_act = ""
        last_print = ""
        while time.time() < deadline:
            try:
                u = page.url
                if "drive.google.com/drive" in u and "accounts.google.com" not in u:
                    page.wait_for_timeout(2000)
                    print("VERIFY_OK URL:", u, flush=True)
                    flag.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
                    ctx.close()
                    return 0
                if act_file.exists():
                    a = act_file.read_text(encoding="utf-8").strip()
                    if a and a != last_act:
                        last_act = a
                        print("ACTION:", a, flush=True)
                        if a == "qr":
                            page.get_by_text("扫描二维码", exact=False).first.click()
                        elif a == "phone":
                            page.get_by_text("验证您的电话号码", exact=False).first.click()
                        elif a.startswith("code:"):
                            code = a.split(":", 1)[1].strip()
                            inp = page.locator('input[type="tel"], input[type="text"]')
                            for i in range(inp.count()):
                                if inp.nth(i).is_visible():
                                    inp.nth(i).fill(code)
                                    break
                            for sel in ['button:has-text("下一步")', 'button:has-text("Next")',
                                        'button:has-text("提交")', 'input[type="submit"]']:
                                b = page.locator(sel)
                                if b.count() and b.first.is_visible():
                                    b.first.click()
                                    break
                        elif a == "reload":
                            page.reload()
                        act_file.write_text("", encoding="utf-8")
                        page.wait_for_timeout(3500)
                t = page.locator("body").inner_text()[:500].replace("\n", " | ")
                print("PAGE:", t, flush=True)
                snap(page)
            except Exception as e:
                print("LOOP_ERR:", repr(e), flush=True)
            page.wait_for_timeout(2500)
        print("VERIFY_TIMEOUT", flush=True)
        ctx.close()
        return 1


if __name__ == "__main__":
    sys.exit(main())