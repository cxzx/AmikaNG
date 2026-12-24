"""通用网页对话探针：摸某个站点能否免登录对话、输入框与回复节点的选择器。

用法：
    python scripts/web_probe.py https://www.doubao.com/chat/ doubao "只回一个词：通了"
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    url = sys.argv[1]
    tag = sys.argv[2] if len(sys.argv) > 2 else "site"
    prompt = sys.argv[3] if len(sys.argv) > 3 else "只回一个词：通了"
    from playwright.sync_api import sync_playwright

    netguard.install()
    shots = ROOT / "build" / tag
    shots.mkdir(parents=True, exist_ok=True)
    profile = ROOT / "data" / f"{tag}-profile"
    profile.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(6000)
        page.screenshot(path=str(shots / "00_home.png"))
        (shots / "00_text.txt").write_text(page.inner_text("body")[:2500], encoding="utf-8")
        print("标题:", page.title(), "| URL:", page.url)

        box = None
        used = ""
        for sel in ["textarea", "div[contenteditable='true']", "[contenteditable]", "[role=textbox]",
                    "[class*=editor]", "[class*=textarea]", "[class*=input-inner]", "[class*=prompt]"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    box, used = loc, sel
                    break
            except Exception:
                continue
        print("输入框:", used or "未找到（改坐标点击）")
        if box is None:
            # 豆包这类站输入区是自绘 div，选择器不稳，直接点底部中间那块
            vp = page.viewport_size or {"width": 1360, "height": 900}
            page.mouse.click(vp["width"] / 2, vp["height"] - 85)
            page.wait_for_timeout(600)
            used = "coord"
        else:
            box.click()
        page.keyboard.type(prompt, delay=25)
        page.wait_for_timeout(400)
        page.keyboard.press("Enter")
        print("已发送，等 15 秒…", flush=True)
        page.wait_for_timeout(15000)
        page.screenshot(path=str(shots / "01_after.png"))
        (shots / "01_text.txt").write_text(page.inner_text("body")[:3000], encoding="utf-8")
        dump = page.evaluate(
            """() => {
            const out = [];
            document.querySelectorAll('div,section,article').forEach(el => {
                const cls = (el.className && typeof el.className === 'string') ? el.className : '';
                if (!cls) return;
                if (/markdown|message|answer|content|bubble|reply|md-/i.test(cls)) {
                    const t = (el.innerText || '').trim();
                    if (t && t.length < 300) out.push({cls: cls.slice(0, 70), len: t.length, head: t.slice(0, 50)});
                }
            });
            return out.slice(0, 30);
        }"""
        )
        for row in dump:
            print(f"{row['len']:>4} | {row['cls']:<70} | {row['head']}")
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())