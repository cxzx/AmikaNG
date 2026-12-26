# -*- coding: utf-8 -*-
"""DeepSeek 网页版自助登录（人只在场一次）。

做的事情：
  1. 用专用持久化档案启动系统已装的 msedge（可见窗口）；
  2. 打开 chat.deepseek.com/sign_in，判定当前是否已登录（用 /api/v0/users/current 复核）；
  3. 未登录则自动填配置里的邮箱/密码并点登录；
  4. 把页面提示、hCaptcha 状态打印出来，让人只需处理图像验证与邮箱验证码；
  5. 登录成功后把 userToken 落盘（data/deepseek.token + config.json 的 provider.token）。

为什么不直接读浏览器里的 userToken 长期使用：实测静态抠出来的令牌几分钟内就会被服务端判
INVALID_TOKEN（详见 docs/deepseek_web_login_playbook.md），必须在活会话里取当下值。

用法：
    python tools/dsweb_self_login.py --runtime <AMIKA_ROOT>
    python tools/dsweb_self_login.py --runtime <AMIKA_ROOT> --check-only
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

_JS_STATE = """async () => {
  const t = JSON.parse(localStorage.getItem('userToken')||'{}');
  const tok = (typeof t.value === 'string') ? t.value : ((t.value||{}).value||'');
  if (!tok) return {logged:false, code:'none', tok:''};
  const r = await fetch('/api/v0/users/current', {headers:{'Authorization':'Bearer '+tok,'x-client-platform':'web'}});
  const j = await r.json().catch(()=>({}));
  return {logged: String(j.code)==='0', code: String(j.code), msg: j.msg||'', tok};
}"""


def _provider(runtime: Path) -> dict:
    cfg = json.loads((runtime / "config.json").read_text(encoding="utf-8"))
    return next(p for p in cfg["providers"] if p["name"] == "deepseek-web")


def _persist(runtime: Path, token: str) -> None:
    """写 data/deepseek.token 并回填 config.json，保留一份带时间戳的备份。"""
    import time as _time

    cfg_path = runtime / "config.json"
    original = cfg_path.read_text(encoding="utf-8")
    cfg = json.loads(original)
    prov = next(p for p in cfg["providers"] if p["name"] == "deepseek-web")
    prov["token"] = token
    (cfg_path.with_suffix(".json.bak-" + _time.strftime("%m%d-%H%M%S"))).write_text(original, encoding="utf-8")
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    (runtime / "data").mkdir(parents=True, exist_ok=True)
    (runtime / "data" / "deepseek.token").write_text(token, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DeepSeek 网页版自助登录")
    ap.add_argument("--runtime", required=True, help="网关运行时目录（含 config.json）")
    ap.add_argument("--check-only", action="store_true", help="只判定当前是否已登录，不开窗口")
    args = ap.parse_args(argv)

    runtime = Path(args.runtime).expanduser().resolve()
    prov = _provider(runtime)
    email = os.environ.get("DEEPSEEK_EMAIL") or str(prov.get("email") or "")
    password = os.environ.get("DEEPSEEK_PASSWORD") or str(prov.get("password") or "")
    profile = runtime / "data" / "deepseek-profile"

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print(f"!! 缺少 playwright：{exc}")
        return 2
    if not email or not password:
        print("!! config.json 里没有 deepseek-web.email/password，也没有 DEEPSEEK_EMAIL/PASSWORD 环境变量")
        return 2

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            channel=str(prov.get("browser_channel") or "msedge"),
            headless=bool(args.check_only),
            args=["--no-first-run", "--no-default-browser-check"],
            viewport={"width": 1280, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://chat.deepseek.com/sign_in", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3500)
        state = page.evaluate(_JS_STATE)
        print("登录态:", {k: v for k, v in state.items() if k != "tok"}, flush=True)
        if state.get("logged"):
            _persist(runtime, state["tok"])
            print("已登录，令牌已写回", flush=True)
            ctx.close()
            return 0
        if args.check_only:
            ctx.close()
            return 1

        try:
            page.fill("input[placeholder*='邮箱']", email, timeout=8000)
            page.fill("input[type=password]", password, timeout=8000)
        except Exception as exc:  # noqa: BLE001
            print("!! 填表失败:", exc)
        for sel in ("button:has-text('登录')", "div[role=button]:has-text('登录')"):
            try:
                page.click(sel, timeout=4000)
                print("已点登录，等待验证…", flush=True)
                break
            except Exception:
                continue
        else:
            page.keyboard.press("Enter")

        for i in range(360):
            page.wait_for_timeout(5000)
            st = page.evaluate(_JS_STATE)
            if st.get("logged"):
                _persist(runtime, st["tok"])
                print("登录成功，令牌已写回（第 %d 轮）" % i, flush=True)
                page.screenshot(path=str(runtime / "_login_ok.png"))
                ctx.close()
                return 0
            if i % 4 == 0:
                try:
                    txt = page.inner_text("body")[:260].replace("\n", " | ")
                except Exception:
                    txt = ""
                print(f"[{i}] {txt}", flush=True)
        print("!! 30 分钟内未完成登录，窗口保持到进程结束")
        ctx.close()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
