"""探针：摸清千问对话页的 DOM 结构，确定"助手回复"该从哪个节点取。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "qwen-profile"
SHOTS = ROOT / "build" / "qwen"

INPUT_SELECTORS = ["textarea", "div[contenteditable='true']", "[placeholder*='向千问提问']", "[contenteditable]"]


def find_input(page):
    for sel in INPUT_SELECTORS:
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                return loc, sel
        except Exception:
            continue
    return None, ""


def main() -> int:
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1280, "height": 860},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.qianwen.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        for sel in ["text=新对话", "text=新建对话"]:
            try:
                page.locator(sel).first.click(timeout=3000)
                break
            except Exception:
                continue
        page.wait_for_timeout(2500)
        page.screenshot(path=str(SHOTS / "dom_00_home.png"))
        box, used = find_input(page)
        print("输入框选择器:", used or "未找到")
        if box is None:
            ctx.close()
            return 2
        box.click()
        page.keyboard.type("回答两个字：收到", delay=30)
        page.keyboard.press("Enter")
        page.wait_for_timeout(14000)
        page.screenshot(path=str(SHOTS / "dom_01_after.png"))
        dump = page.evaluate(
            """() => {
            const out = [];
            document.querySelectorAll('div').forEach(el => {
                const cls = (el.className && typeof el.className === 'string') ? el.className : '';
                if (!cls) return;
                if (/markdown|message|chat-item|answer|content|bubble/i.test(cls)) {
                    const t = (el.innerText || '').trim();
                    if (t && t.length < 400) out.push({cls: cls.slice(0, 80), len: t.length, head: t.slice(0, 60)});
                }
            });
            return out.slice(0, 40);
        }"""
        )
        for row in dump:
            print(f"{row['len']:>4} | {row['cls']:<80} | {row['head']}")
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())