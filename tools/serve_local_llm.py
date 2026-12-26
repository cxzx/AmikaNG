# -*- coding: utf-8 -*-
"""本地大模型托底服务（OpenAI 兼容，纯标准库 HTTP + llama_cpp 进程内推理）。

为什么自己写而不用 `python -m llama_cpp.server`：那套要 fastapi/uvicorn/anyio，
本机没装、也不该为一个托底通道去拉一堆 Web 框架。这里只用标准库 http.server，
把 llama_cpp 包一层，暴露最小可用的三个端点：

    GET  /health                  {"ok": true, "model": ..., "loaded": true}
    GET  /v1/models               模型清单（DSH / Amika 网关按 OpenAI 协议读）
    POST /v1/chat/completions     chat 补全（stream=false 全量；stream=true 走 SSE）

设计约束：
  * 单进程串行推理（llama_cpp 上下文非线程安全），并发请求排队而不是崩；
  * 不进 AmikaNG 主核（amika_ng 只允许 NumPy 自研），本服务是**外部进程**，
    由网关以 openai provider 形式接入，架构审计不受影响；
  * 不打印 prompt 正文到日志（只记 tokens/耗时），避免把团队任务内容落成明文日志。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULT_MODEL = r"D:\AmikaNG\models\qwen2.5-1.5b-instruct-q4_k_m.gguf"
DEFAULT_ALIAS = "qwen2.5-1.5b-instruct"

_lock = threading.Lock()
_state: dict = {"llm": None, "model_path": "", "alias": DEFAULT_ALIAS, "load_ms": None, "calls": 0}


def load_model(path: str, alias: str, n_ctx: int, n_gpu_layers: int, n_threads: int) -> None:
    from llama_cpp import Llama  # 延迟导入：--help 时不触发 GPU 初始化

    t0 = time.monotonic()
    _state["llm"] = Llama(
        model_path=path,
        n_ctx=int(n_ctx),
        n_gpu_layers=int(n_gpu_layers),
        n_threads=int(n_threads),
        verbose=False,
        chat_format=None,  # 交给 gguf 自带的 chat template
    )
    _state["model_path"] = path
    _state["alias"] = alias
    _state["load_ms"] = int((time.monotonic() - t0) * 1000)


class Handler(BaseHTTPRequestHandler):
    server_version = "AmikaLocalLLM/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ 工具
    def _send(self, code: int, payload, *, ctype="application/json") -> None:
        body = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):  # noqa: A003  静音默认访问日志
        return

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ------------------------------------------------------------ GET
    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/") in ("", "/health"):
            self._send(200, {
                "ok": _state["llm"] is not None,
                "model": _state["alias"],
                "path": _state["model_path"],
                "loaded": _state["llm"] is not None,
                "load_ms": _state["load_ms"],
                "calls": _state["calls"],
            })
            return
        if self.path.rstrip("/").endswith("/v1/models") or self.path.rstrip("/").endswith("/models"):
            self._send(200, {"object": "list", "data": [{
                "id": _state["alias"], "object": "model", "owned_by": "local-llama",
                "amika": {"type": "local_llama", "loaded": _state["llm"] is not None},
            }]})
            return
        self._send(404, {"error": {"message": f"unknown path {self.path}"}})

    # ------------------------------------------------------------ POST
    def do_POST(self):  # noqa: N802
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._send(404, {"error": {"message": f"unknown path {self.path}"}})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception as exc:  # noqa: BLE001
            self._send(400, {"error": {"message": f"bad json: {exc}"}})
            return

        llm = _state["llm"]
        if llm is None:
            self._send(503, {"error": {"message": "本地模型尚未加载完成"}})
            return

        messages = body.get("messages") or []
        max_tokens = int(body.get("max_tokens") or 512)
        temperature = float(body.get("temperature") if body.get("temperature") is not None else 0.3)
        stream = bool(body.get("stream"))
        t0 = time.monotonic()

        if stream:
            self._stream_chat(llm, messages, max_tokens, temperature, t0, body.get("model"))
            return
        try:
            with _lock:  # 串行推理，避免上下文被并发踩坏
                out = llm.create_chat_completion(
                    messages=messages, max_tokens=max_tokens, temperature=temperature, stream=False
                )
        except Exception as exc:  # noqa: BLE001
            self._send(500, {"error": {"message": f"{type(exc).__name__}: {exc}"}})
            return
        _state["calls"] += 1
        out["model"] = _state["alias"]
        out.setdefault("amika", {})["latency_ms"] = int((time.monotonic() - t0) * 1000)
        self._send(200, out)

    def _stream_chat(self, llm, messages, max_tokens, temperature, t0, model) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            with _lock:
                for chunk in llm.create_chat_completion(
                    messages=messages, max_tokens=max_tokens, temperature=temperature, stream=True
                ):
                    piece = json.dumps(chunk, ensure_ascii=False)
                    self.wfile.write(f"data: {piece}\n\n".encode("utf-8"))
                    self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            _state["calls"] += 1
        except Exception as exc:  # noqa: BLE001
            try:
                err = json.dumps({"error": {"message": f"{type(exc).__name__}: {exc}"}}, ensure_ascii=False)
                self.wfile.write(f"data: {err}\n\n".encode("utf-8"))
                self.wfile.flush()
            except Exception:  # noqa: BLE001
                pass


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="本地大模型托底服务（OpenAI 兼容）")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--alias", default=DEFAULT_ALIAS)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8081)
    ap.add_argument("--n-ctx", type=int, default=8192)
    ap.add_argument("--n-gpu-layers", type=int, default=-1, help="-1=全部上 GPU，0=纯 CPU")
    ap.add_argument("--n-threads", type=int, default=6)
    ap.add_argument("--warm", action="store_true", help="加载后立刻空跑一次，确认能出词")
    args = ap.parse_args(argv)

    load_model(args.model, args.alias, args.n_ctx, args.n_gpu_layers, args.n_threads)
    print(f"本地模型已加载：{args.alias}（{_state['load_ms']}ms）", flush=True)
    if args.warm:
        with _lock:
            out = _state["llm"].create_chat_completion(
                messages=[{"role": "user", "content": "回复两个字：就绪"}],
                max_tokens=16, temperature=0.1, stream=False,
            )
        print("预热输出：" + repr((out["choices"][0]["message"].get("content") or "")[:40]), flush=True)

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    print(f"监听 http://{args.host}:{args.port}/v1 （模型 id={args.alias}）", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
