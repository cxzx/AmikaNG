"""元宝微信扫码登录：截图二维码 + 后台等待扫码结果。

用法（后台跑）：
    python scripts/yuanbao_qr.py --wait 300

输出：
    build/yuanbao/qr.png       二维码截图（可发给用户用微信扫）
    ~/.amika/yuanbao_qr.log    状态日志（扫码成功/过期/超时）
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STATE = pathlib.Path.home() / ".amika"
LOG = STATE / "yuanbao_qr.log"
SHOT = ROOT / "build" / "yuanbao"
PROFILE = ROOT / "data" / "yuanbao-profile"


def log(msg: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wait", type=int, default=300)
    args = ap.parse_args()

    from amika_ng import netguard
    from playwright.sync_api import sync_playwright

    netguard.install()
    SHOT.mkdir(parents=True, exist_ok=True)
    PROFILE.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://yuanbao.tencent.com/chat/", wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(10000)

        # 打开登录弹窗
        for sel in ["text=登录", "button:has-text('登录')"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=4000)
                    break
            except Exception:
                continue
        page.wait_for_timeout(3000)
        # 切到微信页签（默认通常就是微信）
        for sel in ["text=微信", "[class*=tab]:has-text('微信')"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    break
            except Exception:
                continue
        page.wait_for_timeout(5000)

        page.screenshot(path=str(SHOT / "qr_full.png"))
        # 单独截二维码区域：优先找 iframe / img / canvas
        qr_box = page.evaluate("""() => {
          const cands = Array.from(document.querySelectorAll('iframe,img,canvas'));
          let best = null;
          for (const e of cands) {
            const r = e.getBoundingClientRect();
            if (r.width < 100 || r.height < 100) continue;
            if (Math.abs(r.width - r.height) > 40) continue;
            if (!best || r.width > best.w) best = {x:r.x, y:r.y, w:r.width, h:r.height,
                                                   tag:e.tagName.toLowerCase(), src:(e.src||'').slice(0,60)};
          }
          return best;
        }""")
        log(f"二维码候选: {qr_box}")
        if qr_box:
            page.screenshot(path=str(SHOT / "qr.png"), clip={
                "x": qr_box["x"] - 12, "y": qr_box["y"] - 12,
                "width": qr_box["w"] + 24, "height": qr_box["h"] + 24,
            })
            log("二维码已截图 build/yuanbao/qr.png")
        else:
            log("没找到二维码元素，仅有整页截图 qr_full.png")

        deadline = time.time() + args.wait
        ok = False
        while time.time() < deadline:
            try:
                body = page.evaluate("document.body.innerText")
            except Exception:
                body = ""
            if body and "未登录" not in body:
                ok = True
                break
            if "二维码已失效" in body or "已过期" in body:
                log("二维码已过期，需要重开")
                break
            time.sleep(3)

        page.screenshot(path=str(SHOT / "qr_result.png"))
        log("扫码登录成功" if ok else "未在等待期内完成扫码")
        ctx.close()
        return 0 if ok else 4


if __name__ == "__main__":
    raise SystemExit(main())