"""腾讯元宝网页版桥接：把 yuanbao.tencent.com 包成 OpenAI 兼容接口。

和千问桥接的差别（都是实测踩出来的）：
  1. 元宝不支持匿名对话（/api/anon/login 返回 20036），必须先在 data/yuanbao-profile
     里登录一次（脚本见 scripts/yuanbao_login.py / yuanbao_qr.py，登录态会存在档案里）；
  2. 输入框不是 textarea，也不是 contenteditable，是自绘编辑器，只能坐标点击后 keyboard.type；
  3. 回答在 `.agent-chat__bubble--ai` 里，正文节点 `.hyc-content-md`，
     流式结束标志是 class 里带 `hyc-content-md-done`。

用法：
    python scripts/yuanbao_bridge.py --port 5901
    curl http://127.0.0.1:5901/v1/models
    POST http://127.0.0.1:5901/v1/chat/completions
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from amika_ng import netguard  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "yuanbao-profile"
LOG = ROOT / "build" / "yuanbao_bridge.log"
MODEL_ID = "yuanbao-web-chat"
HOME = "https://yuanbao.tencent.com/chat/"

_jobs: "queue.Queue[tuple]" = queue.Queue()


def log(msg: str) -> None:
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def flatten(messages: list[dict]) -> str:
    parts: list[str] = []
    sys_msg = [m for m in messages if m.get("role") == "system"]
    if sys_msg:
        parts.append("【角色设定】" + str(sys_msg[-1].get("content") or "")[:1500])
    hist = [m for m in messages if m.get("role") in ("user", "assistant")][-6:]
    for m in hist[:-1]:
        who = "我" if m.get("role") == "user" else "你"
        parts.append(f"【{who}】" + str(m.get("content") or "")[:800])
    last = hist[-1] if hist else {"content": ""}
    parts.append(str(last.get("content") or ""))
    return "\n\n".join(parts)[:8000]


class Worker(threading.Thread):
    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.page = None
        self.ctx = None
        self.pw = None

    def _boot(self) -> None:
        from playwright.sync_api import sync_playwright

        netguard.install()
        PROFILE.mkdir(parents=True, exist_ok=True)
        self.pw = sync_playwright().start()
        self.ctx = self.pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE),
            channel="msedge",
            headless=False,
            args=["--no-first-run", "--no-default-browser-check"] + netguard.browser_args(),
            viewport={"width": 1360, "height": 900},
        )
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(30000)
        self.page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        self.page.wait_for_timeout(8000)
        body = self.page.evaluate("document.body.innerText")
        if "未登录" in body:
            raise RuntimeError("元宝档案未登录：先跑 scripts/yuanbao_login.py 或 yuanbao_qr.py 登录一次")
        log("浏览器就绪（元宝已登录）")

    def _ai_bubble_count(self) -> int:
        try:
            return int(self.page.evaluate(
                "document.querySelectorAll('.agent-chat__bubble--ai').length") or 0)
        except Exception:
            return -1

    def _new_chat(self) -> int:
        """新建会话，返回当前已有的 AI 气泡数（作为基线）。

        以前只点「新建对话」就算完事，点失败时页面还停在上一轮的对话上，
        于是 ask() 立刻把上一轮的气泡当成回答返回（串味事故的根因）。
        现在返回基线，ask() 只接受 index >= 基线的新气泡。
        """
        page = self.page
        before = self._ai_bubble_count()
        clicked = False
        for sel in ["text=新建对话", "text=新对话"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    page.wait_for_timeout(1200)
                    clicked = True
                    break
            except Exception:
                continue
        after = self._ai_bubble_count()
        # 有历史气泡且没被清掉 → 重新打开首页拿一个干净会话
        if before > 0 and after > 0:
            log(f"新建对话未生效（气泡 {before} -> {after}），改为重载首页")
            page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(4000)
            after = self._ai_bubble_count()
        elif before > 0 and after == 0 and clicked:
            log(f"新建对话成功（清掉 {before} 个气泡）")
        return max(after, 0)

    def _focus_input(self) -> None:
        page = self.page
        for sel in [".ql-editor", "[class*=input] .ql-editor", "div[contenteditable='true']"]:
            try:
                loc = page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=3000)
                    return
            except Exception:
                continue
        # 自绘编辑器兜底：点输入容器底部区域
        box = page.evaluate("""() => {
          const el = document.querySelector('.agent-dialogue__content--common__input');
          if (!el) return null;
          const r = el.getBoundingClientRect();
          return {x: Math.round(r.x + r.width * 0.45), y: Math.round(r.y + r.height * 0.35)};
        }""")
        if not box:
            raise RuntimeError("找不到输入区")
        page.mouse.click(box["x"], box["y"])
        page.wait_for_timeout(400)

    def ask(self, prompt: str, timeout_s: float = 180.0) -> str:
        page = self.page
        base = self._new_chat()
        self._focus_input()
        page.keyboard.type(prompt, delay=8)
        page.wait_for_timeout(400)
        page.keyboard.press("Enter")
        log(f"已发送（基线气泡 {base}），等待回答")

        deadline = time.time() + timeout_s
        last, stable, seen_new = "", 0, False
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            try:
                got = page.evaluate(
                    """(base) => {
                    const bubbles = document.querySelectorAll('.agent-chat__bubble--ai');
                    const n = bubbles.length;
                    if (n <= base) return {t: '', done: false, n: n};
                    const b = bubbles[n - 1];
                    const md = b.querySelector('.hyc-content-md') || b;
                    const cls = String(md.className || '');
                    return {t: (md.innerText || '').trim(), done: cls.includes('done'), n: n};
                }""",
                    base,
                )
            except Exception:
                continue
            text = (got or {}).get("t") or ""
            n = (got or {}).get("n")
            if n is not None and n > base:
                seen_new = True
            if not seen_new:
                # 还没出现本轮新气泡，绝不回退到旧气泡
                continue
            if text and text == last:
                stable += 1
            else:
                stable = 0
            last = text or last
            if text and ((got or {}).get("done") or stable >= 2):
                return text
        if last:
            return last
        if not seen_new:
            raise RuntimeError(f"元宝未产生新回答气泡（基线 {base}，可能输入未提交）")
        raise RuntimeError("等待元宝回答超时")

    def run(self) -> None:
        while True:
            job = _jobs.get()
            if job is None:
                return
            prompt, fut, timeout_s = job
            try:
                if self.page is None:
                    self._boot()
                fut["result"] = self.ask(prompt, timeout_s=timeout_s)
            except Exception as exc:  # noqa: BLE001
                fut["error"] = f"{type(exc).__name__}: {exc}"
                try:
                    if self.ctx is not None:
                        self.ctx.close()
                except Exception:
                    pass
                self.page = None
            finally:
                fut["event"].set()


WORKER: Worker | None = None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/").endswith("/debug/dom"):
            w = WORKER
            if w is None:
                self._send(503, {"error": "worker 未启动"})
                return
            try:
                if w.page is None:
                    w._boot()
            except Exception as exc:  # noqa: BLE001
                self._send(500, {"error": f"boot 失败 {type(exc).__name__}: {exc}"})
                return
            try:
                info = w.page.evaluate(
                    """() => {
                    const pick = (el) => {
                        const r = el.getBoundingClientRect();
                        const cs = getComputedStyle(el);
                        return {
                            tag: el.tagName, cls: String(el.className || '').slice(0, 160),
                            ce: el.getAttribute('contenteditable'), ph: el.getAttribute('placeholder') || '',
                            vis: r.width > 4 && r.height > 4 && cs.visibility !== 'hidden' && cs.display !== 'none',
                            x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height)
                        };
                    };
                    const sels = ['.ql-editor', "div[contenteditable='true']", 'textarea', '[contenteditable]'];
                    const counts = {};
                    for (const s of sels) counts[s] = document.querySelectorAll(s).length;
                    const cands = [];
                    for (const s of sels) {
                        document.querySelectorAll(s).forEach(el => cands.push(Object.assign({sel: s}, pick(el))));
                    }
                    const ai = document.querySelectorAll('.agent-chat__bubble--ai').length;
                    return {url: location.href, counts: counts, ai: ai,
                            cands: cands.slice(0, 20), body: (document.body.innerText || '').slice(0, 600)};
                }"""
                )
                self._send(200, info)
            except Exception as exc:  # noqa: BLE001
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
            return
        if self.path.rstrip("/").endswith("/v1/models"):
            self._send(200, {"object": "list", "data": [
                {"id": MODEL_ID, "object": "model", "created": int(time.time()), "owned_by": "yuanbao-web"}]})
            return
        if self.path.rstrip("/").endswith("/health"):
            self._send(200, {"ok": True, "model": MODEL_ID})
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception as exc:  # noqa: BLE001
            self._send(400, {"error": f"bad json: {exc}"})
            return
        prompt = flatten(body.get("messages") or [])
        if not prompt.strip():
            self._send(400, {"error": "empty messages"})
            return
        timeout_s = float(body.get("timeout_s") or 180)
        fut = {"event": threading.Event(), "result": "", "error": ""}
        _jobs.put((prompt, fut, timeout_s))
        if not fut["event"].wait(timeout_s + 30):
            self._send(504, {"error": {"message": "元宝桥接排队超时"}})
            return
        if fut["error"]:
            self._send(502, {"error": {"message": fut["error"]}})
            return
        text = fut["result"]
        self._send(200, {
            "id": "chatcmpl-" + uuid.uuid4().hex[:16],
            "object": "chat.completion",
            "created": int(time.time()),
            "model": MODEL_ID,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": len(prompt), "completion_tokens": len(text),
                      "total_tokens": len(prompt) + len(text)},
        })


def main() -> int:
    global WORKER
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5901)
    a = ap.parse_args()
    WORKER = Worker()
    WORKER.start()
    log(f"元宝桥接启动：http://127.0.0.1:{a.port}/v1  模型 {MODEL_ID}")
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())