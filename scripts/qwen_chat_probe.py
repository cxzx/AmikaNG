"""探针：千问网页版不登录能不能直接问（有额度的话就能当免费通道用）。

用法：python scripts/qwen_chat_probe.py "回一个词：通了"
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "qwen-profile"
SHOTS = ROOT / "build" / "qwen"


def main() -> int:
    prompt = sys.argv[1] if len(sys.argv) > 1 else "回一个词：通了"
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOTS.mkdir(parents=True, exist_ok=True)
    PROFILE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1280, "height": 860},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto("https://www.qianwen.com/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
        box = None
        for sel in ["textarea", "div[contenteditable='true']", "[placeholder*='向千问提问']"]:
            try:
                cand = page.locator(sel).first
                if cand.count() and cand.is_visible():
                    box = cand
                    break
            except Exception:
                continue
        if box is None:
            page.screenshot(path=str(SHOTS / "chat_no_input.png"))
            print("没找到输入框")
            ctx.close()
            return 2
        box.click()
        page.wait_for_timeout(300)
        box.fill(prompt)
        page.wait_for_timeout(400)
        page.keyboard.press("Enter")
        print("已发送，等回复…", flush=True)
        deadline = time.time() + 60
        answer = ""
        while time.time() < deadline:
            page.wait_for_timeout(2500)
            try:
                txt = page.inner_text("body")
            except Exception:
                continue
            if prompt[-6:] in txt:
                tail = txt.split(prompt, 1)[1].strip()
                if len(tail) > 2:
                    answer = tail
                    break
        page.screenshot(path=str(SHOTS / "chat_result.png"))
        keys = page.evaluate("() => { try { return Object.keys(localStorage).join(',') } catch(e) { return '' } }")
        print("URL:", page.url)
        print("localStorage:", keys[:200])
        print("回复片段:", answer[:300].replace("\n", " ") or "（无）")
        (SHOTS / "chat_result.txt").write_text(answer[:3000], encoding="utf-8")
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())