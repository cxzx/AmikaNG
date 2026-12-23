# -*- coding: utf-8 -*-
"""把 P1 kit + 检查点 + 笔记本上传到 Google Drive /AmikaNG/p1（headless Playwright，持久 profile）。"""
import sys
import time
from pathlib import Path

PYDEPS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
sys.path.insert(0, str(PYDEPS))
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
PROFILE = ROOT / "colab_profile"
KIT = ROOT / "chats" / "2026-12-20" / "new-chat" / "AmikaNG" / "tools" / "p1"
CKPT = ROOT / "kaggle_publish" / "p1_out" / "ckpt"
KIT_FILES = ["model.py", "train.py", "convert.py", "p1.json", "seed_corpus.jsonl",
             "eval_gate.jsonl", "requirements.txt", "colab_p1_relay.ipynb"]
P1_URL = "https://drive.google.com/drive/folders/17_ek-poTtTktYxBWuV1xite2MyoasThf"


def log(*a):
    print(*a, flush=True)


def body(page):
    try:
        return page.locator("body").inner_text()
    except Exception:
        return ""


def ensure_folder(page, name):
    page.wait_for_timeout(1500)
    loc = page.get_by_text(name, exact=True)
    if loc.count() > 0:
        loc.first.dblclick()
        page.wait_for_timeout(3500)
        log("ENTERED existing folder:", name, "->", page.url[:90])
        return
    page.get_by_text("新建", exact=True).first.click()
    page.wait_for_timeout(1200)
    page.locator('[role="menuitem"]:has-text("新建文件夹")').first.click()
    page.wait_for_timeout(1500)
    inp = page.locator('input[aria-label="新文件夹"]')
    inp.first.fill(name)
    page.wait_for_timeout(300)
    page.get_by_role("button", name="创建").first.click()
    page.wait_for_timeout(3500)
    log("CREATED folder:", name, "->", page.url[:90])
    loc = page.get_by_text(name, exact=True)
    if loc.count() > 0:
        loc.first.dblclick()
        page.wait_for_timeout(3000)
        log("ENTERED new folder:", name, "->", page.url[:90])


def upload(page, files, expect_name, max_wait=1500):
    files = [str(f) for f in files if Path(f).is_file()]
    log("UPLOAD:", [Path(f).name for f in files])
    page.get_by_text("新建", exact=True).first.click()
    page.wait_for_timeout(1200)
    with page.expect_file_chooser(timeout=15000) as fc:
        page.locator('[role="menuitem"]:has-text("上传文件")').first.click()
    chooser = fc.value
    chooser.set_files(files)
    t0 = time.time()
    seen = False
    while time.time() - t0 < max_wait:
        page.wait_for_timeout(5000)
        txt = body(page)
        if expect_name in txt:
            seen = True
        busy = any(k in txt for k in ["正在上传", "上传中", "剩余时间", "准备上传"])
        log("WAIT_UPLOAD", int(time.time() - t0), "seen=", seen, "busy=", busy)
        if seen and not busy:
            page.wait_for_timeout(4000)
            log("UPLOAD_DONE:", expect_name, int(time.time() - t0), "s")
            return True
    log("UPLOAD_TIMEOUT:", expect_name)
    return seen


def main():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE), channel="chrome", headless=True,
            viewport={"width": 1400, "height": 950},
            args=["--disable-blink-features=AutomationControlled"])
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(P1_URL, timeout=60000)
        page.wait_for_timeout(5000)
        log("P1_OPEN:", page.url[:90], "|", body(page)[:160].replace("\n", " "))
        upload(page, [KIT / n for n in KIT_FILES], "train.py", max_wait=240)
        ensure_folder(page, "ckpt")
        upload(page, [CKPT / "best.pt", CKPT / "tokenizer.json"], "best.pt", max_wait=1800)
        log("FINAL_URL:", page.url)
        log("FINAL_TXT_TAIL:", body(page)[-600:].replace("\n", " | "))
        ctx.close()


if __name__ == "__main__":
    main()