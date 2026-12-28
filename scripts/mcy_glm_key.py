"""在沐晨云栈后台建一把「智谱 GLM-特惠版」分组的 API Key，写进 data/mcy_glm_key.json。

    python scripts/mcy_glm_key.py --name amika-glm
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "muchenyun-profile"
OUT = ROOT / "build" / "mcy_glm"
BASE = "https://www.muchenyun.cn"
KEYFILE = ROOT / "data" / "mcy_glm_key.json"


def log(m: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def body(page) -> str:
    for _ in range(3):
        try:
            return page.evaluate("() => (document.body && document.body.innerText) || ''")
        except Exception:  # noqa: BLE001
            page.wait_for_timeout(1500)
    return ""


def snap(page, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        page.screenshot(path=str(OUT / f"{name}.png"))
    except Exception:  # noqa: BLE001
        pass
    txt = body(page)
    if txt:
        (OUT / f"{name}.txt").write_text(txt[:2000], encoding="utf-8")


def click_text(page, *words: str) -> bool:
    for w in words:
        for sel in (f"button:has-text('{w}')", f"[role=button]:has-text('{w}')",
                    f"a:has-text('{w}')", f"span:has-text('{w}')"):
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=4000)
                    page.wait_for_timeout(1500)
                    log(f"点击：{w}")
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default="amika-glm")
    ap.add_argument("--group", default="GLM-特惠版")
    a = ap.parse_args()

    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE), channel="msedge", headless=False,
            args=["--no-first-run", "--no-default-browser-check",
                  "--proxy-server=http://127.0.0.1:7897"],
            viewport={"width": 1280, "height": 900})
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)

        for path in ("/token", "/dashboard"):
            page.goto(BASE + path, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)
            txt = body(page)
            log(f"{page.url} 文本 {len(txt)} 字")
            if "/login" in page.url:
                log("又跳回登录页")
                snap(page, "relogin")
                ctx.close()
                return 11
            if "密钥" in txt or "创建" in txt:
                break
        snap(page, "landing")

        if "创建密钥" not in txt:
            click_text(page, "API 密钥", "密钥", "令牌", "服务")
            page.wait_for_timeout(2500)
            txt = body(page)
            snap(page, "keys-page")

        if not click_text(page, "创建密钥", "新建密钥", "创建 Key", "添加密钥"):
            log("找不到创建按钮")
            ctx.close()
            return 12
        page.wait_for_timeout(2000)
        snap(page, "create-dialog")

        if click_text(page, "智谱", "GLM"):
            page.wait_for_timeout(1500)
            snap(page, "vendor-glm")

        for ph in ("我的 API 密钥", "API 密钥", "名称"):
            try:
                inp = page.locator(f"input[placeholder*='{ph}']").first
                if inp.count() and inp.is_visible():
                    inp.fill(a.name, timeout=4000)
                    log(f"填名称（{ph}）")
                    break
            except Exception:  # noqa: BLE001
                continue

        if a.group not in body(page):
            click_text(page, "分组")
            page.wait_for_timeout(1200)
        if click_text(page, a.group, "GLM-特惠", "特惠版"):
            page.wait_for_timeout(1200)
        snap(page, "before-submit")

        if not click_text(page, "创建", "确定", "保存"):
            log("找不到提交按钮")
            ctx.close()
            return 13
        page.wait_for_timeout(5000)
        snap(page, "created")

        txt = body(page)
        keys = re.findall(r"sk-[A-Za-z0-9]{16,}", txt)
        if not keys:
            click_text(page, "复制", "查看", "显示")
            page.wait_for_timeout(2000)
            snap(page, "after-reveal")
            txt = body(page)
            keys = re.findall(r"sk-[A-Za-z0-9]{16,}", txt)
        if not keys:
            log("没抓到 key")
            ctx.close()
            return 14
        KEYFILE.parent.mkdir(parents=True, exist_ok=True)
        KEYFILE.write_text(json.dumps({"name": a.name, "group": a.group, "key": keys[0],
                                       "at": time.strftime("%Y-%m-%d %H:%M:%S")},
                                      ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"拿到 key：sk-...{keys[0][-6:]}")
        ctx.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())