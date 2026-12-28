"""豆包网页版登录辅助（手机号 + 短信验证码）。

豆包不支持匿名对话：输入框能打字，但按回车就弹「登录以继续」。
本脚本用固定档案 data/doubao-profile 打开登录弹窗，走手机号登录：

  1. python scripts/doubao_login.py start --phone 1316xxxxxxx
     → 打开 https://www.doubao.com/chat/ → 点右上角「登录」→「手机号登录」
       → 填手机号 → 点获取验证码 → 一直等 ~/.amika/doubao_code.txt（默认 15 分钟）
  2. python scripts/doubao_login.py code 123456
     → 把验证码写进该文件，start 进程读到后自动填并提交

状态日志：~/.amika/doubao_login.log；截图：build/doubao/login_*.png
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
CODE_FILE = STATE_DIR / "doubao_code.txt"
LOG_FILE = STATE_DIR / "doubao_login.log"
SHOT_DIR = ROOT / "build" / "doubao"
PROFILE = ROOT / "data" / "doubao-profile"
HOME = "https://www.doubao.com/chat/"


def log(msg: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _click(page, selectors: list[str], timeout: int = 4000) -> str:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=timeout)
                return sel
        except Exception:
            continue
    return ""


def _fill(page, selectors: list[str], value: str) -> str:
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
        page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(10000)

        # 已登录判断：右上角没有「登录」按钮基本就是登录态
        body = page.evaluate("document.body.innerText")
        if "登录以" not in body and "登录" not in body[:400]:
            log("档案可能已是登录态，先验证一次")
        # 右上角「登录」按钮用坐标更稳：按文本匹配容易点到正文里的提示语
        vp = page.viewport_size or {"width": 1360, "height": 900}
        page.mouse.click(int(vp["width"] * 0.973), int(vp["height"] * 0.027))
        page.wait_for_timeout(4500)
        opened = "coord"
        if not page.locator("text=手机号登录").count():
            alt = _click(page, ["button:has-text('登录')", "div[role=button]:has-text('登录')"])
            page.wait_for_timeout(3000)
            opened = alt or "coord(重试)"
        log(f"打开登录弹窗: {opened} / 手机号登录可见={page.locator('text=手机号登录').count()}")
        page.wait_for_timeout(1500)

        phone_tab = _click(page, ["text=手机号登录", "div:has-text('手机号登录')", "button:has-text('手机号')"])
        log(f"切手机号登录: {phone_tab or '未命中'}")
        page.wait_for_timeout(2000)
        page.screenshot(path=str(SHOT_DIR / "login_step1.png"))

        filled = _fill(page, [
            "input[placeholder*='手机']", "input[type=tel]", "input[placeholder*='电话']", "input",
        ], phone)
        log(f"填入手机号: {filled or '未命中'}")
        page.wait_for_timeout(600)
        agreed = _click(page, ["input[type=checkbox]", "[class*=agree]", "text=我已阅读并同意"])
        log(f"勾选协议: {agreed or '未命中'}")
        page.wait_for_timeout(800)
        # 豆包弹窗是「手机号 → 下一步 → 验证码」两段式，不是一步到位
        nxt = _click(page, ["button:has-text('下一步')", "text=下一步", "div:has-text('下一步')"])
        log(f"点下一步: {nxt or '未命中'}")
        page.wait_for_timeout(3000)
        page.screenshot(path=str(SHOT_DIR / "login_step_after_next.png"))

        def btn_label() -> str:
            for sel in ["text=获取验证码", "text=重新获取", "text=发送验证码"]:
                try:
                    loc = page.locator(sel).first
                    if loc.count() and loc.is_visible():
                        return loc.inner_text(timeout=1500)
                except Exception:
                    continue
            return ""

        for attempt in range(1, 4):
            labels = page.evaluate("""() => Array.from(document.querySelectorAll('button,div,span'))
                .map(e => (e.innerText || '').trim())
                .filter(t => t && t.length <= 12 && /验证码|获取|发送|重新/.test(t))
                .slice(0, 8)""")
            log(f"第 {attempt} 次前，候选按钮文案: {labels}")
            hit = page.evaluate("""() => {
                const el = Array.from(document.querySelectorAll('button,div,span'))
                  .find(e => {
                    const t = (e.innerText || '').trim();
                    if (!/^(获取验证码|发送验证码|重新获取|获取短信验证码)$/.test(t)) return false;
                    const r = e.getBoundingClientRect();
                    return r.width > 20 && r.height > 10;
                  });
                if (!el) return '';
                el.click();
                return (el.innerText || '').trim();
            }""")
            page.wait_for_timeout(3500)
            label = btn_label()
            toast = page.evaluate("""() => {
                const t = document.body.innerText;
                for (const k of ['请稍后重试','验证码已发送','发送成功','操作频繁','验证码错误']) if (t.includes(k)) return k;
                return '';
            }""")
            log(f"第 {attempt} 次获取验证码: jsClick={hit or '未命中'} / 按钮={label!r} / 提示={toast or '无'}")
            if label and ("秒" in label or "重新" in label):
                log("已进入倒计时，短信应已发出")
                break
            if toast == "请稍后重试":
                log("服务端回「请稍后重试」，多半是风控拦了短信")
                break
            _click(page, ["input[type=checkbox]", "text=我已阅读并同意"], timeout=2500)
            _click(page, ["button:has-text('同意')", "text=同意"], timeout=2000)
            page.wait_for_timeout(1000)
        page.screenshot(path=str(SHOT_DIR / "login_step2.png"))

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
            log("超时没收到验证码")
            page.screenshot(path=str(SHOT_DIR / "login_timeout.png"))
            ctx.close()
            return 3

        log(f"收到验证码（{len(code)} 位），填入")
        got = _fill(page, ["input[placeholder*='验证码']", "input[inputmode=numeric]"], code)
        if not got:
            try:
                page.keyboard.type(code, delay=80)
                got = "keyboard"
            except Exception:
                pass
        log(f"验证码填入: {got}")
        page.wait_for_timeout(800)
        _click(page, ["button:has-text('登录')", "text=登录", "text=确定"])
        page.wait_for_timeout(9000)
        page.screenshot(path=str(SHOT_DIR / "login_result.png"))
        body = page.evaluate("document.body.innerText")
        ok = "登录以" not in body
        log(f"登录结果: {'成功' if ok else '未成功'} | 片段: {body[:100]!r}")
        ctx.close()
        return 0 if ok else 4


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["start", "code"])
    ap.add_argument("value", nargs="?", default="")
    ap.add_argument("--phone", default="")
    ap.add_argument("--wait", type=int, default=900)
    a = ap.parse_args()
    if a.action == "code":
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        CODE_FILE.write_text(a.value.strip(), encoding="utf-8")
        print(f"验证码已写入 {CODE_FILE}")
        return 0
    if not a.phone:
        print("start 模式需要 --phone")
        return 2
    try:
        return do_login(a.phone, a.wait)
    except Exception:
        log("异常:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())