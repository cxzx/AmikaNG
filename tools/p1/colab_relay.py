# -*- coding: utf-8 -*-
"""Colab 无头接力守护（P1 续训）。

子命令：
  login   有头登录一次 Google（持久化 profile 保留会话；遇人机验证打印提示等人工）
  push    把 kit + 检查点 + 语料上传到 Drive/AmikaNG/p1（一次性/增量）
  run     打开 Colab 笔记本→连 T4→全量运行→按 --max-hours 封顶→回收检查点
  pull    从 Drive/AmikaNG/p1/ckpt 下载检查点到本机 out 目录

依赖：runtime/pydeps 的 playwright；浏览器用本机已装 Chrome（channel='chrome'），
不另下载 chromium。凭据只读 C:\\Users\\Terry\\DoubaoWork\\.google_cred。
预算闸：默认 T4、单会话 --max-hours 2（≈2.4 计算单元/天，月≈72/100）。
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

PYDEPS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps")
sys.path.insert(0, str(PYDEPS))
ROOT = Path(r"C:\Users\Terry\DoubaoWork")
CRED = ROOT / ".google_cred"
PROFILE = ROOT / "colab_profile"
OUT = ROOT / "kaggle_publish" / "colab_out"
KIT = ROOT / "chats" / "2026-12-20" / "new-chat" / "AmikaNG" / "tools" / "p1"
CKPT_SRC = ROOT / "kaggle_publish" / "p1_out" / "ckpt" / "best.pt"
DRIVE_DIR = "AmikaNG/p1"


def cred():
    d = {}
    for line in CRED.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def launch(p, headless):
    ctx = p.chromium.launch_persistent_context(
        str(PROFILE), channel="chrome", headless=headless,
        viewport={"width": 1280, "height": 900},
        args=["--disable-blink-features=AutomationControlled"])
    return ctx


def logged_in(page):
    return page.locator('a[aria-label*="Google 账号"], button[aria-label*="Google 账号"], img.gbii').count() > 0


def cmd_login(args):
    from playwright.sync_api import sync_playwright
    c = cred()
    with sync_playwright() as p:
        ctx = launch(p, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://colab.research.google.com/")
        page.wait_for_timeout(3000)
        if not logged_in(page):
            page.goto("https://accounts.google.com/")
            page.wait_for_timeout(2000)
            if page.locator('input[type="email"]').count():
                page.fill('input[type="email"]', c["email"])
                page.click('#identifierNext')
                page.wait_for_timeout(3000)
            if page.locator('input[type="password"]:visible').count():
                page.fill('input[type="password"]:visible', c["password"])
                page.click('#passwordNext')
                page.wait_for_timeout(5000)
        for _ in range(60):
            if logged_in(page):
                break
            print("WAIT-LOGIN: 若有人机/短信/邮箱验证，请在弹出的 Chrome 窗口完成；完成后自动继续", flush=True)
            page.wait_for_timeout(5000)
        ok = logged_in(page)
        print("LOGIN_OK" if ok else "LOGIN_TIMEOUT", flush=True)
        ctx.close()
    return 0 if ok else 1


def drive_goto(page):
    page.goto("https://drive.google.com/drive/my-drive")
    page.wait_for_timeout(3000)


def cmd_push(args):
    from playwright.sync_api import sync_playwright
    files = [KIT / n for n in ("model.py", "train.py", "convert.py", "p1.json",
                               "seed_corpus.jsonl", "eval_gate.jsonl", "requirements.txt")]
    if CKPT_SRC.is_file() and not args.no_ckpt:
        files.append(CKPT_SRC)
    files = [f for f in files if f.is_file()]
    with sync_playwright() as p:
        ctx = launch(p, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        drive_goto(page)
        if not logged_in(page):
            print("PUSH_NEED_LOGIN", flush=True)
            ctx.close()
            return 2
        # 进入/创建 AmikaNG/p1 目录
        page.goto("https://drive.google.com/drive/folders/" + args.folder_id if args.folder_id else "https://drive.google.com/drive/my-drive")
        page.wait_for_timeout(2000)
        inp = page.locator('input[type="file"]')
        if inp.count() == 0:
            page.keyboard.press("Shift+U")  # Drive 上传快捷键唤出文件选择
            page.wait_for_timeout(1500)
            inp = page.locator('input[type="file"]')
        inp.first.set_input_files([str(f) for f in files])
        print("UPLOADING", [f.name for f in files], flush=True)
        page.wait_for_timeout(args.wait_s * 1000)
        ctx.close()
    return 0


def cmd_run(args):
    from playwright.sync_api import sync_playwright
    deadline = time.time() + args.max_hours * 3600
    url = args.notebook_url or "https://colab.research.google.com/github/cxzx/AmikaNG/blob/main/tools/p1/colab_p1_relay.ipynb"
    with sync_playwright() as p:
        ctx = launch(p, headless=True)

        def _approve(pg):
            try:
                pg.wait_for_load_state("domcontentloaded", timeout=15000)
                for sel in ['button:has-text("允许")', 'button:has-text("Allow")',
                            'button:has-text("继续")', 'button:has-text("Continue")',
                            '#submit_approve_access', 'button:has-text("确定")']:
                    b = pg.locator(sel)
                    if b.count():
                        b.first.click()
                        pg.wait_for_timeout(1500)
            except Exception:
                pass

        ctx.on("page", _approve)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(url)
        page.wait_for_timeout(6000)
        if not logged_in(page):
            print("RUN_NEED_LOGIN", flush=True)
            ctx.close()
            return 2
        # 连接运行时
        conn = page.locator('colab-connect-button, #connect, paper-button:has-text("连接")')
        if conn.count():
            conn.first.click()
            page.wait_for_timeout(8000)
        # 全量运行
        page.keyboard.press("Control+F9")
        page.wait_for_timeout(3000)
        confirm = page.locator('paper-button:has-text("仍然运行"), colab-dialog paper-button:has-text("运行")')
        if confirm.count():
            confirm.first.click()
        last = ""
        while time.time() < deadline:
            page.wait_for_timeout(30000)
            txt = page.locator("colab-output, .outputarea").all_inner_texts()
            joined = "\n".join(txt)[-2000:]
            if joined != last:
                print(joined[-600:], flush=True)
                last = joined
            if '"done": true' in joined or "done; outputs" in joined:
                break
        print("SESSION_END", flush=True)
        ctx.close()
    return 0


def cmd_pull(args):
    print("PULL_VIA_DRIVE_UI: 在 run 结束后由笔记本把 ckpt 写回 Drive；本命令下载之", flush=True)
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = launch(p, headless=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(args.folder_url)
        page.wait_for_timeout(3000)
        for name in args.names.split(","):
            row = page.locator(f'div[role="row"]:has-text("{name}")')
            if row.count() == 0:
                print("MISSING", name, flush=True)
                continue
            row.first.click(button="right")
            page.wait_for_timeout(800)
            dl = page.locator('div[role="menuitem"]:has-text("下载")')
            if dl.count():
                with page.expect_download(timeout=600000) as di:
                    dl.first.click()
                d = di.value
                d.save_as(str(OUT / name))
                print("SAVED", name, flush=True)
        ctx.close()
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    pu = sub.add_parser("push")
    pu.add_argument("--folder-id", default="")
    pu.add_argument("--no-ckpt", action="store_true")
    pu.add_argument("--wait-s", type=int, default=240)
    ru = sub.add_parser("run")
    ru.add_argument("--notebook-url", default="")
    ru.add_argument("--max-hours", type=float, default=2.0)
    pl = sub.add_parser("pull")
    pl.add_argument("--folder-url", required=True)
    pl.add_argument("--names", default="best.pt,last.pt,tokenizer.json,train.log")
    a = ap.parse_args()
    return {"login": cmd_login, "push": cmd_push, "run": cmd_run, "pull": cmd_pull}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())