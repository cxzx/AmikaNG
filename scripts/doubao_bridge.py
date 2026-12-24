"""豆包网页版桥接：把 www.doubao.com 包成 OpenAI 兼容接口（模型 doubao-web-chat）。

实测要点：
  1. 豆包不支持匿名对话：输入框能打字，按回车弹「登录以继续」，所以必须先登录一次
     （scripts/doubao_waitlogin.py 守着窗口让真人登录，档案 data/doubao-profile 留存）；
  2. 输入区是自绘 Tiptap/ProseMirror：点 `.guidance-input-editor-viewport` 让它获得焦点，
     再用 keyboard.insert_text 写字，keyboard.type 也可；
  3. 回答取最后一个 markdown 正文节点（`.flow-markdown-body` 或 class 含 markdown 的最后节点），
     连续两次文本相同即认为流式结束。

用法：
    python scripts/doubao_bridge.py --port 5930
    curl http://127.0.0.1:5930/v1/models
    POST http://127.0.0.1:5930/v1/chat/completions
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
PROFILE = ROOT / "data" / "doubao-profile"
LOG = ROOT / "build" / "doubao_bridge.log"
MODEL_ID = "doubao-web-chat"
HOME = "https://www.doubao.com/chat/"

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


ANSWER_JS = """() => {
  const sels = ['.flow-markdown-body', '[class*=markdown-body]', '[class*=markdown]', '[class*=message-content]'];
  for (const sel of sels) {
    const nodes = document.querySelectorAll(sel);
    if (!nodes.length) continue;
    for (let i = nodes.length - 1; i >= 0; i--) {
      const t = (nodes[i].innerText || '').trim();
      if (t) return t;
    }
  }
  return '';
}"""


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
        self.page.wait_for_timeout(9000)
        if not self._logged_in():
            raise RuntimeError("豆包档案未登录：先跑 scripts/doubao_waitlogin.py 让真人登录一次")
        log("浏览器就绪（豆包已登录）")

    def _logged_in(self) -> bool:
        page = self.page
        try:
            if page.get_by_role("button", name="登录").count():
                return False
            body = page.evaluate("document.body.innerText")
            return "登录以" not in body
        except Exception:
            return False

    def _focus_input(self) -> None:
        page = self.page
        box = page.evaluate("""() => {
          const el = document.querySelector('.guidance-input-editor-viewport')
                  || document.querySelector('.guidance-input-editor-wrapper');
          if (!el) return null;
          const r = el.getBoundingClientRect();
          return {x: Math.round(r.x + r.width * 0.5), y: Math.round(r.y + r.height * 0.5)};
        }""")
        if not box:
            raise RuntimeError("找不到豆包输入区")
        page.mouse.click(box["x"], box["y"])
        page.wait_for_timeout(500)

    def ask(self, prompt: str, timeout_s: float = 200.0) -> str:
        page = self.page
        self._focus_input()
        page.keyboard.insert_text(prompt)
        page.wait_for_timeout(500)
        page.keyboard.press("Enter")

        deadline = time.time() + timeout_s
        last, stable = "", 0
        while time.time() < deadline:
            page.wait_for_timeout(1500)
            try:
                text = (page.evaluate(ANSWER_JS) or "").strip()
            except Exception:
                continue
            if text and text == prompt:      # 还没出回答，抓到的只是自己的提问
                continue
            if text and text == last:
                stable += 1
            else:
                stable = 0
            last = text or last
            if text and stable >= 2:
                return text
        if last and last != prompt:
            return last
        raise RuntimeError("等待豆包回答超时")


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
        if self.path.rstrip("/").endswith("/v1/models"):
            self._send(200, {"object": "list", "data": [
                {"id": MODEL_ID, "object": "model", "created": int(time.time()), "owned_by": "doubao-web"}]})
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
        timeout_s = float(body.get("timeout_s") or 200)
        fut = {"event": threading.Event(), "result": "", "error": ""}
        _jobs.put((prompt, fut, timeout_s))
        if not fut["event"].wait(timeout_s + 30):
            self._send(504, {"error": {"message": "豆包桥接排队超时"}})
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
    ap.add_argument("--port", type=int, default=5930)
    a = ap.parse_args()
    WORKER = Worker()
    WORKER.start()
    log(f"豆包桥接启动：http://127.0.0.1:{a.port}/v1  模型 {MODEL_ID}")
    ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())