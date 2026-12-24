"""腾讯元宝网页版登录辅助。

用途：元宝不支持匿名对话（/api/anon/login 返回 20036），必须登录一次。
本脚本用固定档案 data/yuanbao-profile 打开登录弹窗，走「手机号 + 短信验证码」：

  1. python scripts/yuanbao_login.py start --phone 1316xxxxxxx
     → 打开页面、切到「手机」页签、填手机号、点获取验证码，
       然后一直等待 ~/.amika/yuanbao_code.txt 出现验证码（默认等 15 分钟）。
  2. python scripts/yuanbao_login.py code 123456
     → 把验证码写进上面那个文件，start 进程读到后自动填入并提交。

登录成功后台进程会把状态写到 ~/.amika/yuanbao_login.log，并保留档案，
之后桥接后端直接用同一档案即可复用登录态。
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STATE_DIR = pathlib.Path.home() / ".amika"
CODE_FILE = STATE_DIR / "yuanbao_code.txt"
LOG_FILE = STATE_DIR / "yuanbao_login.log"
SHOT_DIR = ROOT / "build" / "yuanbao"
PROFILE = ROOT / "data" / "yuanbao-profile"


def log(msg: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _click_first(page, selectors: list[str], timeout: int = 4000) -> str:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=timeout)
                return sel
        except Exception:
            continue
    return ""


def _fill_first(page, selectors: list[str], value: str) -> str:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=3000)
                loc.fill(value, timeout=3000)
                return sel
        except Exception:
            continue
    return ""


def do_login(phone: str, wait_s: int) -> int:
    from amika_ng import netguard
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    PROFILE.mkdir(parents=True, exist_ok=True)
    CODE_FILE.unlink(missing_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://yuanbao.tencent.com/chat/", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(12000)

        # 页面是骨架屏渐进渲染，必须等正文稳定后再判断登录态，否则会误判成已登录
        def _body() -> str:
            try:
                return page.evaluate("document.body.innerText")
            except Exception:
                return ""

        stable = 0
        for _ in range(40):
            text_now = _body()
            if len(text_now) > 100:
                stable += 1
                if stable >= 3:
                    break
            else:
                stable = 0
            page.wait_for_timeout(1500)
        body_text = _body()
        log(f"页面正文长度={len(body_text)}")

        if "未登录" not in body_text and len(body_text) > 100:
            log("档案已是登录态，无需重新登录")
            page.screenshot(path=str(SHOT_DIR / "login_already.png"))
            ctx.close()
            return 0

        hit = _click_first(page, ["text=登录", "button:has-text('登录')", "div:has-text('未登录')"])
        log(f"点击登录按钮: {hit or '未命中'}")
        page.wait_for_timeout(4000)

        tab = _click_first(page, ["text=手机", "div:has-text('手机')", "[class*=tab]:has-text('手机')"])
        log(f"切换手机页签: {tab or '未命中'}")
        page.wait_for_timeout(1500)

        filled = _fill_first(page, [
            "input[type=tel]", "input[placeholder*='手机']", "input[placeholder*='电话']",
            "input[name*=phone]", "input[type=text]",
        ], phone)
        log(f"填入手机号: {filled or '未命中'}")
        page.wait_for_timeout(600)

        # 必须勾选协议，否则「获取验证码」点了不发短信（按钮也不会进倒计时）
        agreed = ""
        for sel in ["input[type=checkbox]", "[class*=agree] label", "text=我已阅读并同意"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    agreed = sel
                    break
            except Exception:
                continue
        log(f"勾选协议: {agreed or '未命中'}")
        page.wait_for_timeout(1200)

        # 勾选协议会弹出「服务协议及隐私保护 → 同意」二次确认，不点掉会挡住「获取验证码」
        confirmed = _click_first(page, ["button:has-text('同意')", "text=同意"], timeout=3500)
        log(f"协议二次确认: {confirmed or '未出现'}")
        page.wait_for_timeout(1200)

        def _btn_text() -> str:
            for sel in ["text=获取验证码", "text=重新获取", "[class*=code]:has-text('秒')"]:
                try:
                    loc = page.locator(sel).first
                    if loc.count() and loc.is_visible():
                        return loc.inner_text(timeout=1500)
                except Exception:
                    continue
            return ""

        sent = ""
        for attempt in range(1, 4):
            sent = _click_first(page, [
                "text=获取验证码", "text=发送验证码", "button:has-text('验证码')",
            ])
            page.wait_for_timeout(3500)
            label = _btn_text()
            log(f"第 {attempt} 次点击获取验证码: {sent or '未命中'} / 按钮文案: {label!r}")
            if label and ("秒" in label or "重新" in label):
                log("按钮已进入倒计时，短信应已发出")
                break
            _click_first(page, ["input[type=checkbox]", "text=我已阅读并同意"], timeout=2500)
            page.wait_for_timeout(1200)
        page.wait_for_timeout(1000)
        page.screenshot(path=str(SHOT_DIR / "login_phone.png"))

        deadline = time.time() + wait_s
        log(f"等待验证码文件 {CODE_FILE}（最多 {wait_s} 秒）")
        code = ""
        while time.time() < deadline:
            if CODE_FILE.exists():
                code = CODE_FILE.read_text(encoding="utf-8").strip()
                if code:
                    break
            time.sleep(2)
        if not code:
            log("超时未收到验证码")
            page.screenshot(path=str(SHOT_DIR / "login_timeout.png"))
            ctx.close()
            return 3

        log(f"收到验证码（{len(code)} 位），填入")
        boxes = page.locator("input[inputmode=numeric], input[type=tel], input[type=text]")
        filled_code = ""
        for sel in ["input[placeholder*='验证码']", "input[inputmode=numeric]"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    page.keyboard.type(code, delay=80)
                    filled_code = sel
                    break
            except Exception:
                continue
        if not filled_code and boxes.count():
            try:
                boxes.nth(boxes.count() - 1).click(timeout=3000)
                page.keyboard.type(code, delay=80)
                filled_code = "last-input"
            except Exception:
                pass
        log(f"验证码填入: {filled_code or '未命中'}")
        page.screenshot(path=str(SHOT_DIR / "login_code_filled.png"))

        _click_first(page, ["text=登录", "button:has-text('登录')", "text=确定", "text=确认"])
        page.wait_for_timeout(8000)
        page.screenshot(path=str(SHOT_DIR / "login_result.png"))

        body = page.evaluate("document.body.innerText")
        ok = "未登录" not in body
        log(f"登录结果: {'成功' if ok else '未成功'}（页面片段: {body[:120]!r}）")
        ctx.close()
        return 0 if ok else 4


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["start", "code"])
    ap.add_argument("value", nargs="?", default="")
    ap.add_argument("--phone", default="")
    ap.add_argument("--wait", type=int, default=900)
    args = ap.parse_args()

    if args.action == "code":
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        CODE_FILE.write_text(args.value.strip(), encoding="utf-8")
        print(f"验证码已写入 {CODE_FILE}")
        return 0

    if not args.phone:
        print("start 模式需要 --phone")
        return 2
    try:
        return do_login(args.phone, args.wait)
    except Exception:
        log("异常:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())