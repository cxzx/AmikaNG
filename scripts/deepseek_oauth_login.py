"""DeepSeek 网页版：用本机已登录的 Google 账号走一次 OAuth 登录，拿到 userToken。

为什么用 OAuth 而不是账号密码：
    密码在这台机器上没有留存，硬猜或绕验证都不做。Edge 档案里如果是已登录状态的
    Google 账号，DeepSeek 的「使用 Google 账号登录」就能在几秒内完成——这属于正常登录。

流程：sign_in → 点 Google 登录 → 在弹窗里选账号 → 回主窗口读 localStorage.userToken → 校验 → 写回 config。

用法：python scripts/deepseek_oauth_login.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402
from amika_ng.backends.deepseek_login import validate_token  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CP = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp")
PROFILE = CP / "data" / "deepseek-profile"
SHOTS = ROOT / "build" / "dslogin"
CONFIG = CP / "config.json"


def shot(page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(SHOTS / f"{name}.png"))
    except Exception:
        pass


def main() -> int:
    from playwright.sync_api import sync_playwright

    netguard.install()
    PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check",
                  "--disable-blink-features=AutomationControlled"] + netguard.browser_args(),
            viewport={"width": 1280, "height": 860},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto("https://chat.deepseek.com/sign_in", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(4000)
        shot(page, "01_signin")

        clicked = False
        for sel in ["text=使用 Google 账号登录", "text=Google", "button:has-text('Google')"]:
            try:
                page.locator(sel).first.click(timeout=5000)
                clicked = True
                print("已点击 Google 登录入口:", sel, flush=True)
                break
            except Exception:
                continue
        if not clicked:
            print("没找到 Google 登录入口，截图留证", flush=True)
            shot(page, "02_no_google")
            ctx.close()
            return 2

        page.wait_for_timeout(6000)
        # OAuth 常在新窗口打开
        target = page
        if len(ctx.pages) > 1:
            target = ctx.pages[-1]
            try:
                target.wait_for_load_state("domcontentloaded", timeout=20000)
            except Exception:
                pass
        print("弹窗 URL:", target.url, flush=True)
        shot(target, "03_google")

        picked = False
        for sel in ["[data-identifier]", "div[role=link]", "li div[data-identifier]", "text=Terry"]:
            try:
                loc = target.locator(sel).first
                if loc.count():
                    loc.click(timeout=5000)
                    picked = True
                    print("已选 Google 账号:", sel, flush=True)
                    break
            except Exception:
                continue
        if not picked:
            print("没自动选中账号，需要在窗口里手动点一下", flush=True)

        deadline = time.time() + 90
        token = ""
        while time.time() < deadline:
            for pg in ctx.pages:
                try:
                    tok = pg.evaluate("() => { try { return localStorage.getItem('userToken') || '' } catch(e) { return '' } }")
                except Exception:
                    tok = ""
                if tok:
                    token = tok
                    break
            if token:
                break
            time.sleep(2)
        shot(page, "04_after")

        if not token:
            print("仍未拿到 userToken（可能需要密码/二次验证，这一步只能你来）", flush=True)
            ctx.close()
            return 3
        ok = validate_token(token)
        print("令牌校验:", ok, "长度", len(token), flush=True)
        if not ok:
            ctx.close()
            return 4

        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
        for prov in cfg["providers"]:
            if prov["name"] == "deepseek-web":
                prov["token"] = token
        CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print("已写入 config.json 的 providers['deepseek-web'].token", flush=True)
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())