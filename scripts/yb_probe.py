"""元宝页面结构探测（一次性脚本，跑完即退出）。

用途：桥接报「找不到输入区」时，用同一个登录档案开一个页面把真实 DOM 打出来。

    python scripts/yb_probe.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from amika_ng import netguard  # noqa: E402

PROFILE = ROOT / "data" / "yuanbao-profile"
SHOT = ROOT / "build" / "yb_probe.png"
HOME = "https://yuanbao.tencent.com/chat/"

PROBE_JS = """() => {
  const pick = (el) => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {
      tag: el.tagName, cls: String(el.className || '').slice(0, 200),
      ce: el.getAttribute('contenteditable'), ph: el.getAttribute('placeholder') || '',
      vis: r.width > 4 && r.height > 4 && cs.visibility !== 'hidden' && cs.display !== 'none',
      x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)
    };
  };
  const sels = ['.ql-editor', "div[contenteditable='true']", 'textarea', '[contenteditable]',
                '[class*=input]', '[class*=editor]', '[class*=send]', '[class*=chat]'];
  const counts = {};
  const cands = [];
  for (const s of sels) {
    const list = document.querySelectorAll(s);
    counts[s] = list.length;
    list.forEach((el, i) => { if (i < 6) cands.push(Object.assign({sel: s}, pick(el))); });
  }
  return {
    url: location.href,
    title: document.title,
    counts: counts,
    ai: document.querySelectorAll('.agent-chat__bubble--ai').length,
    cands: cands.slice(0, 40),
    body: (document.body.innerText || '').slice(0, 1200)
  };
}"""


def main() -> int:
    from playwright.sync_api import sync_playwright

    netguard.install()
    out: dict = {}
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE),
            channel="msedge",
            headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)
        page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(10000)
        out = page.evaluate(PROBE_JS)
        try:
            SHOT.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT), full_page=False)
            out["screenshot"] = str(SHOT)
        except Exception as exc:  # noqa: BLE001
            out["screenshot_error"] = f"{type(exc).__name__}: {exc}"
        ctx.close()
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())