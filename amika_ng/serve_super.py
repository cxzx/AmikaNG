"""Amika 超模独立推理服务——按**开源模型**的部署方式来跑。

和 llama.cpp / vLLM / Ollama 的用法一样：给一个模型目录，指定端口与上下文长度，起来就加载权重，
对外只暴露一个 OpenAI 兼容接口。没有路由、没有兜底、没有第三方通道、没有人格注入。

    python -m amika_ng.serve_super --model-path data/supermodel --port 5801
    curl http://127.0.0.1:5801/v1/models
    curl http://127.0.0.1:5801/v1/chat/completions -H "Content-Type: application/json" \
         -d '{"model":"amika-super-1","messages":[{"role":"user","content":"你好"}]}'

对外接口：
    GET  /health                 存活与已加载模型信息
    GET  /v1/models              只列本目录这一个模型，上下文按真实 max_seq 报
    POST /v1/chat/completions    messages 入参，stream 可选
    POST /v1/completions         prompt 入参
    GET  /metrics                进程级计数（requests/tokens/latency）

只服务自研权重：别的模型名一律 404，不做任何转换或转发。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from .backends.base import BackendUnavailable

try:
    # 旧 SelfLM/SelfModelBackend 已废弃；只为旧测试/旧调用提供明确失败，不再加载旧 Transformer。
    from .selfmodel.backend import SelfModelBackend as _LegacySelfModelBackend
except Exception:  # pragma: no cover - 新布局下旧模块不存在
    _LegacySelfModelBackend = None


def _make_legacy_backend(*args, **kwargs):
    if _LegacySelfModelBackend is None:
        raise BackendUnavailable("旧 SelfModelBackend（amika-tiny-1）已废弃并移除；请改用 LIF 神经元模型入口")
    return _LegacySelfModelBackend(*args, **kwargs)

SERVER_VERSION = "amika-super-serve/1.0"


def build_config(model_path: str, *, model_id: str, ctx_size: int,
                 max_new_tokens: int, temperature: Optional[float] = None) -> tuple:
    """把命令行参数变成后端配置（等价于开源服务的 --model-path/--ctx-size）。"""
    p = Path(model_path).expanduser().resolve()
    sc = {
        "store_dir": str(p),
        "model_id": model_id,
        "max_seq": int(ctx_size),
        "max_new_tokens": int(max_new_tokens),
    }
    if temperature is not None:
        sc["temperature"] = float(temperature)
    cfg = {"selfmodel": sc}
    return cfg, sc


def read_train_meta(model_path: str) -> dict:
    """从模型目录的 meta.json 读训练事实（步数/验证损失/语料），供 /health 与 /v1/models 如实上报。

    只读不推断：文件里没有的字段就不出现，绝不用默认值假装训练过。
    """
    p = Path(model_path).expanduser().resolve() / "meta.json"
    if not p.is_file():
        return {}
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(meta, dict):
        return {}
    out: dict = {}
    for key in ("steps", "steps_total", "val_loss", "train_loss", "corpus_pairs", "pairs",
                "trained_at", "exact_match", "corpus", "arch", "distill"):
        if key in meta and meta[key] is not None:
            out[key] = meta[key]
    return out


def metrics_line(m: dict) -> str:
    """Prometheus 文本格式（够用即可，不引第三方库）。"""
    rows = [
        ("amika_super_requests_total", "counter", m.get("requests", 0)),
        ("amika_super_errors_total", "counter", m.get("errors", 0)),
        ("amika_super_generated_tokens_total", "counter", m.get("tokens", 0)),
        ("amika_super_last_latency_ms", "gauge", m.get("last_latency_ms", 0.0)),
    ]
    out = []
    for name, kind, val in rows:
        out.append(f"# TYPE {name} {kind}")
        out.append(f"{name} {val}")
    return "\n".join(out) + "\n"


class _Handler(BaseHTTPRequestHandler):
    server_version = SERVER_VERSION
    protocol_version = "HTTP/1.1"

    # 由 serve() 注入
    backend: object = None  # type: ignore[assignment]
    model_id: str = "amika-super-1"
    model_info: dict = {}
    ctx_size: int = 1024
    api_key: str = ""
    verbose: bool = True

    # ---------------------------------------------------------------- 基础工具
    def log_message(self, fmt, *args):  # noqa: D102
        if self.verbose:
            sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, code: int, message: str, etype: str = "invalid_request_error") -> None:
        self._send_json(code, {"error": {"message": message, "type": etype}})

    def _auth_ok(self) -> bool:
        if not self.api_key:
            return True
        got = str(self.headers.get("Authorization") or "")
        return got.strip() == f"Bearer {self.api_key}"

    def _read_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception as exc:
            raise ValueError(f"请求体不是合法 JSON：{exc}")
        if not isinstance(body, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return body

    def _model_ok(self, model) -> bool:
        """只认本服务加载的那个模型；空值按默认模型处理（和多数开源服务一致）。"""
        m = str(model or "").strip().lower()
        return m in ("", self.model_id.lower())

    # ---------------------------------------------------------------- 路由
    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/health", "/healthz"):
            st = self.backend.status()
            self._send_json(200, {
                "status": "ok" if st.get("loaded") else "loading",
                "model": self.model_id,
                "params": st.get("params"),
                "ctx_size": self.ctx_size,
                "training": dict(self.model_info.get("training") or {}),
                "uptime_s": round(time.time() - self.model_info.get("started_at", time.time()), 1),
            })
            return
        if path in ("/v1/models", "/models"):
            self._send_json(200, {"object": "list", "data": [{
                "id": self.model_id, "object": "model", "created": int(self.model_info.get("created", 0)),
                "owned_by": "amika", "context_length": int(self.ctx_size),
                "params": self.model_info.get("params"),
                "vocab_size": self.model_info.get("vocab_size"),
                "quantization": "fp32",
                "training": dict(self.model_info.get("training") or {}),
                "description": "Amika 自研超模（单一模型，纯 NumPy 推理）",
            }]})
            return
        if path == "/metrics":
            st = self.backend.status().get("stats") or {}
            body = metrics_line({
                "requests": st.get("requests", 0), "errors": st.get("errors", 0),
                "tokens": st.get("generated_tokens", 0),
                "last_latency_ms": st.get("last_latency_ms", 0.0),
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._error(404, f"没有这个接口：{path}", "not_found")

    def do_POST(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path not in ("/v1/chat/completions", "/chat/completions", "/v1/completions", "/completions"):
            self._error(404, f"没有这个接口：{path}", "not_found")
            return
        if not self._auth_ok():
            self._error(401, "API key 不正确", "authentication_error")
            return
        try:
            body = self._read_body()
        except ValueError as exc:
            self._error(400, str(exc))
            return
        model = body.get("model")
        if not self._model_ok(model):
            self._error(
                404,
                f"本服务只加载了 {self.model_id}（Amika 超模，单一模型）；收到 model={model!r}。"
                "不支持第三方模型接入，也不做模型转换。",
                "model_not_found")
            return
        stream = bool(body.get("stream"))
        max_tokens = body.get("max_tokens") or body.get("max_completion_tokens")
        temperature = body.get("temperature")
        if path.endswith("chat/completions"):
            messages = body.get("messages")
            if not isinstance(messages, list) or not messages:
                self._error(400, "messages 必须是非空数组")
                return
            self._chat(messages, max_tokens, temperature, stream)
            return
        prompt = body.get("prompt")
        if isinstance(prompt, list):
            prompt = prompt[0] if prompt else ""
        if not isinstance(prompt, str):
            self._error(400, "prompt 必须是字符串")
            return
        self._completion(prompt, max_tokens, temperature, stream)

    # ---------------------------------------------------------------- 生成
    def _gen(self, messages_or_prompt, max_tokens, temperature):
        if isinstance(messages_or_prompt, str):
            return self.backend.answer(messages_or_prompt, max_new_tokens=max_tokens,
                                       temperature=temperature)
        res = self.backend.chat(messages_or_prompt, model=self.model_id,
                                max_tokens=max_tokens, temperature=temperature)
        return {"text": res.content, "tokens": (res.usage or {}).get("completion_tokens", 0),
                "prompt_tokens": (res.usage or {}).get("prompt_tokens", 0),
                "finish": res.finish_reason or "stop"}

    def _chat(self, messages, max_tokens, temperature, stream) -> None:
        t0 = time.time()
        try:
            out = self._gen(messages, max_tokens, temperature)
        except BackendUnavailable as exc:
            self._error(503, f"模型不可用：{exc}", "service_unavailable")
            return
        except Exception as exc:  # noqa: BLE001
            self._error(500, f"推理失败：{type(exc).__name__}: {exc}", "server_error")
            return
        text = str(out.get("text") or "")
        usage = {"prompt_tokens": int(out.get("prompt_tokens") or 0),
                 "completion_tokens": int(out.get("tokens") or 0),
                 "total_tokens": int(out.get("prompt_tokens") or 0) + int(out.get("tokens") or 0)}
        cid = "chatcmpl-" + uuid.uuid4().hex[:16]
        if not stream:
            self._send_json(200, {
                "id": cid, "object": "chat.completion", "created": int(time.time()),
                "model": self.model_id,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                             "finish_reason": out.get("finish") or "stop"}],
                "usage": usage,
                "amika": {"self_model": True, "served_by": SERVER_VERSION,
                          "latency_ms": round((time.time() - t0) * 1000, 1)},
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        def emit(obj: dict) -> None:
            self.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()

        step = 8
        for i in range(0, len(text), step):
            emit({"id": cid, "object": "chat.completion.chunk", "created": int(time.time()),
                  "model": self.model_id,
                  "choices": [{"index": 0, "delta": {"content": text[i:i + step]},
                               "finish_reason": None}]})
        emit({"id": cid, "object": "chat.completion.chunk", "created": int(time.time()),
              "model": self.model_id,
              "choices": [{"index": 0, "delta": {}, "finish_reason": out.get("finish") or "stop"}],
              "usage": usage})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()

    def _completion(self, prompt, max_tokens, temperature, stream) -> None:
        try:
            out = self._gen(prompt, max_tokens, temperature)
        except BackendUnavailable as exc:
            self._error(503, f"模型不可用：{exc}", "service_unavailable")
            return
        except Exception as exc:  # noqa: BLE001
            self._error(500, f"推理失败：{type(exc).__name__}: {exc}", "server_error")
            return
        text = str(out.get("text") or "")
        cid = "cmpl-" + uuid.uuid4().hex[:16]
        if not stream:
            self._send_json(200, {
                "id": cid, "object": "text_completion", "created": int(time.time()),
                "model": self.model_id,
                "choices": [{"index": 0, "text": text, "finish_reason": out.get("finish") or "stop"}],
                "usage": {"prompt_tokens": int(out.get("prompt_tokens") or 0),
                          "completion_tokens": int(out.get("tokens") or 0),
                          "total_tokens": int(out.get("prompt_tokens") or 0) + int(out.get("tokens") or 0)},
            })
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "close")
        self.end_headers()
        for i in range(0, len(text), 8):
            chunk = {"id": cid, "object": "text_completion", "created": int(time.time()),
                     "model": self.model_id,
                     "choices": [{"index": 0, "text": text[i:i + 8], "finish_reason": None}]}
            self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def serve(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="amika-ng serve-super",
        description="Amika 超模独立推理服务（OpenAI 兼容，只服务自研权重）")
    ap.add_argument("--model-path", "-m", default="data/supermodel",
                    help="模型目录（含权重与分词器），等价于 llama.cpp 的 -m 目录 / vllm 的模型路径")
    ap.add_argument("--model-id", default="amika-super-1", help="对外模型名（/v1/models 里的 id）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", "-p", type=int, default=5801)
    ap.add_argument("--ctx-size", type=int, default=1024, help="上下文长度（按模型真实 max_seq 报给客户端）")
    ap.add_argument("--max-new-tokens", type=int, default=256)
    ap.add_argument("--temperature", type=float, default=None)
    ap.add_argument("--api-key", default=os.environ.get("AMIKA_API_KEY", ""),
                    help="可选：要求 Bearer 令牌（默认读 AMIKA_API_KEY）")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    cfg, sc = build_config(args.model_path, model_id=args.model_id,
                           ctx_size=args.ctx_size, max_new_tokens=args.max_new_tokens,
                           temperature=args.temperature)
    try:
        backend = _make_legacy_backend(config=sc, store_dir=sc["store_dir"], full_config=cfg)
    except BackendUnavailable as exc:
        sys.stderr.write(f"[amika-super] {exc}\n")
        return 2
    t0 = time.time()
    st = backend.status()
    if not st.get("loaded"):
        sys.stderr.write(
            f"[amika-super] 模型加载失败：{st.get('last_error') or '未知原因'}\n"
            f"[amika-super] 模型目录：{sc['store_dir']}\n")
        return 2
    load_s = time.time() - t0
    info = {"params": st.get("params"), "vocab_size": st.get("vocab_size"),
            "n_layers": st.get("n_layers"), "n_heads": st.get("n_heads"),
            "started_at": time.time(), "created": int(time.time()),
            "training": read_train_meta(sc["store_dir"]),
            "max_seq": st.get("max_seq") or args.ctx_size}
    _Handler.backend = backend
    _Handler.model_id = args.model_id
    _Handler.model_info = info
    _Handler.ctx_size = int(info.get("max_seq") or args.ctx_size)
    _Handler.api_key = str(args.api_key or "")
    _Handler.verbose = not args.quiet

    httpd = ThreadingHTTPServer((args.host, args.port), _Handler)
    httpd.daemon_threads = True
    print(f"[amika-super] 模型已加载：{sc['store_dir']}", flush=True)
    print(f"[amika-super] 参数 {info['params']} | 词表 {info['vocab_size']} | "
          f"层 {info['n_layers']} | 头 {info['n_heads']} | 上下文 {_Handler.ctx_size} | "
          f"加载耗时 {load_s:.2f}s", flush=True)
    print(f"[amika-super] 监听 http://{args.host}:{args.port}  "
          f"(OpenAI 兼容：/v1/models, /v1/chat/completions, /health)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("[amika-super] 收到中断，退出", flush=True)
    finally:
        httpd.server_close()
        backend.close()
    return 0


def main(argv: Optional[list] = None) -> int:
    return serve(argv)


if __name__ == "__main__":
    raise SystemExit(main())