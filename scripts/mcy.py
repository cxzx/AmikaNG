"""沐晨云栈（muchenyun.cn）接入助手：探测 / 登录 / 兑换 / 取 Key 的分步脚本。

只做用户已购买服务的正常接入流程，不绕过任何风控；遇到验证码一律停下列出证据。

用法：
    python scripts/mcy.py probe
    python scripts/mcy.py login --phone 13160197232        # 填入手机号并点发送验证码
    python scripts/mcy.py code 123456                       # 用收到的短信码完成登录
    python scripts/mcy.py redeem 6cbe...                    # 兑换卡密
    python scripts/mcy.py keys                              # 列/建 API Key
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PROFILE = ROOT / "data" / "muchenyun-profile"
SHOTS = ROOT / "build" / "mcy"
BASE = "https://www.muchenyun.cn"
STATE = ROOT / "build" / "mcy_state.json"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def dump(page) -> dict:
    return page.evaluate(
        """() => {
        const pick = (el) => {
          const r = el.getBoundingClientRect();
          return {tag: el.tagName, type: el.getAttribute('type') || '',
                  ph: el.getAttribute('placeholder') || '',
                  name: el.getAttribute('name') || '',
                  cls: String(el.className || '').slice(0, 80),
                  text: (el.innerText || '').trim().slice(0, 40),
                  vis: r.width > 2 && r.height > 2,
                  x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
        };
        const inputs = [...document.querySelectorAll('input,textarea')].map(pick);
        const buttons = [...document.querySelectorAll('button,[role=button],a')].map(pick)
          .filter(b => b.vis && (b.text || b.ph));
        return {url: location.href, title: document.title,
                text: (document.body.innerText || '').replace(/\\n{2,}/g, '\\n').slice(0, 1500),
                inputs: inputs.filter(i => i.vis), buttons: buttons.slice(0, 40)};
    }"""
    )


def shot(page, name: str) -> str:
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{name}-{time.strftime('%H%M%S')}.png"
    try:
        page.screenshot(path=str(p), full_page=False)
    except Exception as exc:  # noqa: BLE001
        return f"(截图失败 {exc})"
    return str(p)


def open_page(pw, url: str = f"{BASE}/login"):
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(PROFILE), channel="msedge", headless=False,
        args=["--no-first-run", "--no-default-browser-check",
              "--proxy-server=http://127.0.0.1:7897"],
        viewport={"width": 1280, "height": 900},
    )
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(30000)
    page.goto(url, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(6000)
    return ctx, page


def save_state(**kw) -> None:
    cur = {}
    if STATE.exists():
        try:
            cur = json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cur = {}
    cur.update(kw)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")


def cmd_probe(a) -> int:
    from playwright.sync_api import sync_playwright

    url = (a.url or f"{BASE}/login")
    if url.startswith("/"):
        url = BASE + url
    with sync_playwright() as pw:
        ctx, page = open_page(pw, url)
        info = dump(page)
        info["shot"] = shot(page, "probe")
        print(json.dumps(info, ensure_ascii=False, indent=1)[:4000])
        ctx.close()
    return 0


def cmd_login(a) -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx, page = open_page(pw, f"{BASE}/login")
        info = dump(page)
        # 填手机号：优先 placeholder 含手机号/账号的输入框
        target = None
        for i in info["inputs"]:
            if any(k in (i["ph"] + i["name"] + i["type"]) for k in ("手机", "phone", "账号", "邮箱", "email", "tel")):
                target = i
                break
        if target is None and info["inputs"]:
            target = info["inputs"][0]
        if target is None:
            print(json.dumps(info, ensure_ascii=False, indent=1)[:2500])
            shot(page, "login-noinput")
            ctx.close()
            return 4
        page.mouse.click(target["x"], target["y"])
        page.wait_for_timeout(300)
        page.keyboard.type(a.phone, delay=40)
        page.wait_for_timeout(500)
        # 点“获取验证码/发送验证码”
        clicked = False
        for label in ("获取验证码", "发送验证码", "获取短信", "发送"): 
            try:
                loc = page.get_by_text(label, exact=False).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    clicked = True
                    log(f"点击了「{label}」")
                    break
            except Exception:
                continue
        page.wait_for_timeout(3000)
        info2 = dump(page)
        info2["shot"] = shot(page, "login-sent")
        save_state(phone=a.phone, sent=clicked)
        print(json.dumps(info2, ensure_ascii=False, indent=1)[:4000])
        ctx.close()
    return 0


def cmd_code(a) -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx, page = open_page(pw, f"{BASE}/login")
        info = dump(page)
        # 找验证码输入框（通常第 2 个输入框或 placeholder 含“验证码”）
        code_box = None
        for i in info["inputs"]:
            if "验证码" in (i["ph"] + i["name"]):
                code_box = i
                break
        if code_box is None and len(info["inputs"]) >= 2:
            code_box = info["inputs"][1]
        if code_box is None:
            print(json.dumps(info, ensure_ascii=False, indent=1)[:2500])
            shot(page, "code-noinput")
            ctx.close()
            return 4
        page.mouse.click(code_box["x"], code_box["y"])
        page.keyboard.type(a.code, delay=50)
        page.wait_for_timeout(600)
        for label in ("登录", "登 录", "立即登录", "确认"):
            try:
                loc = page.get_by_text(label, exact=True).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    log(f"点击了「{label}」")
                    break
            except Exception:
                continue
        page.wait_for_timeout(6000)
        info2 = dump(page)
        info2["shot"] = shot(page, "after-login")
        save_state(logged_in=("登录" not in info2["text"][:200] or "退出" in info2["text"]))
        print(json.dumps(info2, ensure_ascii=False, indent=1)[:4000])
        ctx.close()
    return 0


def cmd_redeem(a) -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx, page = open_page(pw, f"{BASE}/redeem")
        info = dump(page)
        box = next((i for i in info["inputs"] if i["vis"]), None)
        if box is None:
            print(json.dumps(info, ensure_ascii=False, indent=1)[:2500])
            shot(page, "redeem-noinput")
            ctx.close()
            return 4
        page.mouse.click(box["x"], box["y"])
        page.keyboard.type(a.card, delay=30)
        for label in ("兑换", "立即兑换", "确认兑换", "提交"):
            try:
                loc = page.get_by_text(label, exact=False).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    log(f"点击了「{label}」")
                    break
            except Exception:
                continue
        page.wait_for_timeout(5000)
        info2 = dump(page)
        info2["shot"] = shot(page, "after-redeem")
        print(json.dumps(info2, ensure_ascii=False, indent=1)[:3000])
        ctx.close()
    return 0


def cmd_register(a) -> int:
    """注册：填邮箱 + 两遍密码，点「继续」，返回页面状态（可能要求邮箱验证）。"""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx, page = open_page(pw, f"{BASE}/register")
        info = dump(page)
        boxes = info["inputs"]
        email_box = next((i for i in boxes if i["type"] == "email"), None)
        pwds = [i for i in boxes if i["type"] == "password"]
        if email_box is None or len(pwds) < 2:
            print(json.dumps(info, ensure_ascii=False, indent=1)[:2500])
            shot(page, "register-noinput")
            ctx.close()
            return 4
        page.mouse.click(email_box["x"], email_box["y"])
        page.keyboard.type(a.email, delay=30)
        for box, val in ((pwds[0], a.password), (pwds[1], a.password)):
            page.mouse.click(box["x"], box["y"])
            page.keyboard.type(val, delay=30)
        page.wait_for_timeout(400)
        try:
            page.get_by_text("继续", exact=True).first.click(timeout=5000)
            log("点击了「继续」")
        except Exception as exc:  # noqa: BLE001
            log(f"点「继续」失败：{exc}")
        page.wait_for_timeout(7000)
        info2 = dump(page)
        info2["shot"] = shot(page, "after-register")
        save_state(email=a.email, password=a.password)
        print(json.dumps(info2, ensure_ascii=False, indent=1)[:3500])
        ctx.close()
    return 0


def cmd_keys(a) -> int:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        ctx, page = open_page(pw, f"{BASE}/dashboard")
        page.wait_for_timeout(4000)
        info = dump(page)
        info["shot"] = shot(page, "dashboard")
        print(json.dumps(info, ensure_ascii=False, indent=1)[:4000])
        ctx.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe"); p.add_argument("--url", default=""); p.set_defaults(fn=cmd_probe)
    p = sub.add_parser("register"); p.add_argument("--email", required=True); p.add_argument("--password", required=True); p.set_defaults(fn=cmd_register)
    p = sub.add_parser("login"); p.add_argument("--phone", required=True); p.set_defaults(fn=cmd_login)
    p = sub.add_parser("code"); p.add_argument("code"); p.set_defaults(fn=cmd_code)
    p = sub.add_parser("redeem"); p.add_argument("card"); p.set_defaults(fn=cmd_redeem)
    sub.add_parser("keys").set_defaults(fn=cmd_keys)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
