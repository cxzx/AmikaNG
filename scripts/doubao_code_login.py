"""豆包手机号+验证码 一次性登录：把验证码当参数直接提交。

流程（实测页面结构）：
    右上角「登录」→ 弹窗「使用豆包或飞书账号登录」
    → 填手机号 → 点「下一步」→ 出现验证码输入 → 填码 → 点「登录」

用法：
    python scripts/doubao_code_login.py --phone 1316xxxxxxx --code 123456
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SHOT = ROOT / "build" / "doubao"
PROFILE = ROOT / "data" / "doubao-profile"


def L(*a) -> None:
    print("DIAG|", " | ".join(str(x) for x in a), flush=True)


JS_CLICK_TEXT = """(target) => {
  const exact = ['登录', '下一步', '确定', '手机号登录'];
  const want = target;
  const nodes = Array.from(document.querySelectorAll('button,div,span,a'));
  for (const e of nodes) {
    const t = (e.innerText || '').trim();
    if (t !== want) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 20 || r.height < 10) continue;
    if (exact.indexOf(want) < 0) continue;
    e.click();
    return t;
  }
  return '';
}"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", required=True)
    ap.add_argument("--code", required=True)
    a = ap.parse_args()

    from amika_ng import netguard
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOT.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.doubao.com/chat/", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(12000)

        if page.get_by_role("button", name="登录").count() == 0 and "登录" not in page.evaluate("document.body.innerText")[:200]:
            L("already_logged_in", True)
            ctx.close()
            return 0

        # 1) 打开弹窗：三个策略都试，直到弹窗真的出现
        def modal_state() -> str:
            return page.evaluate("""() => {
              const t = document.body.innerText;
              if (t.includes('使用豆包或飞书账号登录')) return 'phone_pane';
              if (t.includes('手机号登录')) return 'tab_pane';
              return 'none';
            }""")

        opened = ""
        for strategy in ("js", "coord", "role"):
            if strategy == "js":
                opened = page.evaluate(JS_CLICK_TEXT, "登录") or ""
            elif strategy == "coord":
                vp = page.viewport_size
                page.mouse.click(int(vp["width"] * 0.973), int(vp["height"] * 0.027))
                opened = "coord"
            else:
                try:
                    page.get_by_role("button", name="登录").first.click(timeout=5000)
                    opened = "role"
                except Exception:
                    opened = ""
            page.wait_for_timeout(4500)
            state = modal_state()
            L("try_open", strategy, "->", opened or "未命中", "| state", state)
            if state != "none":
                break
        page.screenshot(path=str(SHOT / "code_01_modal.png"))
        modal = modal_state()
        L("modal_state", modal)
        if modal == "none":
            L("abort", "弹窗没开")
            ctx.close()
            return 5

        # 2) 填手机号（先尝试占位符，再退回点击焦点后键盘输入）
        filled = ""
        try:
            loc = page.locator("input[placeholder*='手机']").first
            if loc.count():
                loc.click(timeout=6000)
                loc.fill(a.phone, timeout=5000)
                filled = "placeholder"
        except Exception:
            pass
        if not filled:
            try:
                page.keyboard.type(a.phone, delay=60)
                filled = "keyboard"
            except Exception:
                pass
        L("phone_filled", filled or "失败")
        page.wait_for_timeout(800)

        # 3) 下一步
        nxt = page.evaluate(JS_CLICK_TEXT, "下一步")
        L("next_clicked", nxt or "未命中")
        page.wait_for_timeout(4500)
        page.screenshot(path=str(SHOT / "code_02_code_pane.png"))
        ins = page.evaluate("""() => Array.from(document.querySelectorAll('input')).map(
            e => ({ph: e.placeholder || '', vis: !!e.getBoundingClientRect().width}))""")
        L("inputs", ins)

        # 4) 填验证码
        got = ""
        for sel in ["input[placeholder*='验证码']", "input[inputmode=numeric]", "input[type=text]"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=5000)
                    page.keyboard.type(a.code, delay=90)
                    got = sel
                    break
            except Exception:
                continue
        L("code_filled", got or "未命中")
        page.wait_for_timeout(1000)
        page.screenshot(path=str(SHOT / "code_03_filled.png"))

        # 5) 提交
        for label in ["登录", "确定", "下一步"]:
            hit = page.evaluate(JS_CLICK_TEXT, label)
            if hit:
                L("submit", label)
                break
        page.wait_for_timeout(10000)
        page.screenshot(path=str(SHOT / "code_04_result.png"))
        body = page.evaluate("document.body.innerText")
        ok = page.get_by_role("button", name="登录").count() == 0
        L("logged_in", ok, "|", body[:120].replace("\n", " / "))
        ctx.close()
        return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())