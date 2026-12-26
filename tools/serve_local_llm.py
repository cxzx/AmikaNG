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
_state: dict = {"llm": None, "model_path": "", "alias": DEFAULT_ALIAS, "load_ms": None, "calls": 0,
                "inflight_since": None, "last_error": "", "requests": 0}

# 单次生成硬上限：1.5B 在 CPU 上正常 10s 级出词，超过这个秒数一定是跑飞了
# （模板不认 stop token / 输出死循环）。跑飞时健康检查还活着，但谁问都不回——
# 这才是"意外时候兜不住"的真形态，所以必须在生成层就掐断。
GEN_DEADLINE_S = 90.0
MAX_OUT_TOKENS = 512


def free_mb() -> int:
    """当前可用物理内存（MB）；探测失败返回一个很大的数，不因探测失败而拒绝服务。"""
    try:
        import ctypes

        class _MEM(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        m = _MEM()
        m.dwLength = ctypes.sizeof(_MEM)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))  # type: ignore[attr-defined]
        return int(m.ullAvailPhys // (1024 * 1024))
    except Exception:  # noqa: BLE001
        return 99999


def tier_of(path: str) -> str:
    """从文件名判断档位（0.5b / 1.5b / 其他），给看守和体检看。"""
    low = (path or "").lower()
    for tag in ("0.5b", "1.5b"):
        if tag in low:
            return tag
    return "unknown"


def _generate(llm, messages, max_tokens: int, temperature: float, deadline_s: float = GEN_DEADLINE_S) -> dict:
    """用流式迭代生成，带硬超时；超时就返回已经拿到的部分（绝不无限占着锁）。"""
    texts: list[str] = []
    usage: dict = {}
    finish = "stop"
    t0 = time.monotonic()
    stream = llm.create_chat_completion(
        messages=messages, max_tokens=int(max_tokens), temperature=float(temperature), stream=True
    )
    for chunk in stream:
        if time.monotonic() - t0 > deadline_s:
            finish = "length"
            _state["last_error"] = f"生成超过 {deadline_s:.0f}s 被掐断（疑似模板不认 stop）"
            break
        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
            usage = chunk["usage"]
        for choice in chunk.get("choices") or []:
            piece = (choice.get("delta") or {}).get("content") or ""
            if piece:
                texts.append(piece)
            if choice.get("finish_reason"):
                finish = str(choice["finish_reason"])
    return {"content": "".join(texts), "usage": usage, "finish_reason": finish,
            "latency_ms": int((time.monotonic() - t0) * 1000)}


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


def _tool_protocol(tools: list) -> str:
    """把 OpenAI function 定义压成一段提示，教 1.5B 用固定 JSON 形状回话。"""
    try:
        spec = json.dumps(tools, ensure_ascii=False)
    except (TypeError, ValueError):
        spec = "[]"
    return (
        "你可以调用下列工具（OpenAI function 定义）：\n" + spec + "\n\n"
        "规则：\n"
        "1. 需要调用工具时，只输出一行 JSON："
        '{"tool_calls":[{"name":"工具名","arguments":{"参数名":"值"}}]}\n'
        "2. 不要输出解释、不要加 ``` 代码块标记、不要输出多余文字。\n"
        "3. 不需要工具时，正常用中文回答。\n"
        "4. 参数必须来自工具定义，缺失的参数用空字符串占位。"
    )


def _extract_tool_call(text: str, tools: list) -> tuple[str, dict] | None:
    """从模型输出里抠出第一个合法的 tool_calls，取不到返回 None。"""
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:]
    known = set()
    for t in tools or []:
        fn = (t or {}).get("function") or {}
        if fn.get("name"):
            known.add(str(fn["name"]))
    # 先整体解析，再退化为"找第一个 { ... } 片段"
    candidates = [raw]
    start, depth = None, 0
    for i, ch in enumerate(raw):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                candidates.append(raw[start:i + 1])
    for chunk in candidates:
        try:
            data = json.loads(chunk)
        except (ValueError, TypeError):
            continue
        calls = data.get("tool_calls") if isinstance(data, dict) else None
        if not calls and isinstance(data, dict) and data.get("name"):
            calls = [data]
        if not isinstance(calls, list) or not calls:
            continue
        first = calls[0] if isinstance(calls[0], dict) else {}
        fn = first.get("function") if isinstance(first.get("function"), dict) else first
        name = str((fn or {}).get("name") or "")
        if not name or (known and name not in known):
            continue
        args = (fn or {}).get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except ValueError:
                args = {"raw": args}
        if not isinstance(args, dict):
            args = {}
        return name, args
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "AmikaLocalLLM/1.0"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ 工具
    def _send(self, code: int, payload: dict | str, *, ctype="application/json") -> None:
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
                "requests": _state["requests"],
                # 正在生成多久了：超过 GEN_DEADLINE_S+60 还没结束 = 卡死，看守会重启我
                "inflight_s": (round(time.time() - _state["inflight_since"], 1)
                               if _state.get("inflight_since") else 0),
                "gen_deadline_s": GEN_DEADLINE_S,
                "tier": tier_of(_state["model_path"]),
                "free_mb": free_mb(),
                "last_error": _state.get("last_error", ""),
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
        tools = body.get("tools") or []
        max_tokens = min(int(body.get("max_tokens") or 512), MAX_OUT_TOKENS)
        temperature = float(body.get("temperature") if body.get("temperature") is not None else 0.3)
        stream = bool(body.get("stream"))
        t0 = time.monotonic()
        _state["requests"] = int(_state.get("requests") or 0) + 1

        if tools:
            # 1.5B 的原生 tools 模板不可靠（实测会不认 stop 一路往下编，把整个服务拖住），
            # 所以只走"提示词协议 + 输出解析"这一条路，行为可预期。
            out = self._tool_completion(llm, messages, tools, max_tokens, temperature, t0)
            if out is None:
                self._send(500, {"error": {"message": "本地模型工具调用失败"}})
                return
            if stream:
                self._stream_result(out)
            else:
                self._send(200, out)
            return

        if stream:
            self._stream_chat(llm, messages, max_tokens, temperature, t0, body.get("model"))
            return
        try:
            with _lock:  # 串行推理，避免上下文被并发踩坏
                _state["inflight_since"] = time.time()
                try:
                    gen = _generate(llm, messages, max_tokens, temperature)
                finally:
                    _state["inflight_since"] = None
        except Exception as exc:  # noqa: BLE001
            _state["last_error"] = f"{type(exc).__name__}: {exc}"
            self._send(500, {"error": {"message": f"{type(exc).__name__}: {exc}"}})
            return
        _state["calls"] += 1
        self._send(200, {
            "id": f"chatcmpl-local-{int(time.time() * 1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": _state["alias"],
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": gen["content"]},
                "finish_reason": gen["finish_reason"] or "stop",
            }],
            "usage": gen["usage"] or {},
            "amika": {"latency_ms": gen["latency_ms"]},
        })

    # ------------------------------------------------------------ 工具调用
    def _tool_completion(self, llm, messages, tools, max_tokens, temperature, t0):
        """返回 OpenAI 形状的 chat.completion（可能带 tool_calls），失败返回 None。"""
        # 工具模式要给足长度：JSON 被 max_tokens 截断 → 解析失败 → 退化成普通文本，
        # 客户端看到的就是"模型没调工具只说了段坏 JSON"。
        max_tokens = max(int(max_tokens or 0), 320)
        prompt_msgs = list(messages) + [{"role": "system", "content": _tool_protocol(tools)}]
        try:
            with _lock:
                _state["inflight_since"] = time.time()
                try:
                    gen = _generate(llm, prompt_msgs, max_tokens, temperature)
                finally:
                    _state["inflight_since"] = None
        except Exception as exc:  # noqa: BLE001
            _state["last_error"] = f"tool {type(exc).__name__}: {exc}"
            return None
        _state["calls"] += 1
        text = gen["content"]
        call = _extract_tool_call(text, tools)
        usage = gen["usage"] or {}
        base = {
            "id": f"chatcmpl-local-{int(time.time() * 1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": _state["alias"],
            "usage": usage,
            "amika": {"latency_ms": int((time.monotonic() - t0) * 1000), "tool_mode": "prompt"},
        }
        if call:
            name, args = call
            base["choices"] = [{
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": f"call_local_{int(time.time() * 1000)}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                    }],
                },
                "finish_reason": "tool_calls",
            }]
        else:
            base["choices"] = [{
                "index": 0,
                "message": {"role": "assistant", "content": text},
                "finish_reason": "stop",
            }]
        return base

    def _stream_result(self, out: dict) -> None:
        """把已经算好的完整结果按 SSE 吐出去（工具模式下不做真流式）。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        choice = (out.get("choices") or [{}])[0] or {}
        msg = choice.get("message") or {}
        chunk = {
            "id": out.get("id"), "object": "chat.completion.chunk", "created": out.get("created"),
            "model": out.get("model"),
            "choices": [{"index": 0, "delta": {
                "role": "assistant",
                "content": msg.get("content"),
                "tool_calls": msg.get("tool_calls"),
            }, "finish_reason": choice.get("finish_reason")}],
            "usage": out.get("usage") or {},
        }
        try:
            self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except Exception:  # noqa: BLE001
            pass

    def _stream_chat(self, llm, messages, max_tokens, temperature, t0, model) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        t0 = time.monotonic()
        try:
            with _lock:
                _state["inflight_since"] = time.time()
                try:
                    t_start = time.monotonic()
                    texts: list[str] = []
                    usage: dict = {}
                    finish = "stop"
                    for chunk in llm.create_chat_completion(
                        messages=messages, max_tokens=max_tokens, temperature=temperature, stream=True
                    ):
                        if time.monotonic() - t_start > GEN_DEADLINE_S:
                            finish = "length"
                            _state["last_error"] = f"流式生成超过 {GEN_DEADLINE_S:.0f}s 被掐断"
                            break
                        if isinstance(chunk.get("usage"), dict) and chunk["usage"]:
                            usage = chunk["usage"]
                        for choice in chunk.get("choices") or []:
                            piece = (choice.get("delta") or {}).get("content") or ""
                            if piece:
                                texts.append(piece)
                            if choice.get("finish_reason"):
                                finish = str(choice["finish_reason"])
                        self.wfile.write((f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n").encode("utf-8"))
                        self.wfile.flush()
                finally:
                    _state["inflight_since"] = None
            final = {
                "id": f"chatcmpl-local-{int(time.time() * 1000)}", "object": "chat.completion.chunk",
                "created": int(time.time()), "model": _state["alias"],
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
                "usage": usage or {},
            }
            self.wfile.write((f"data: {json.dumps(final, ensure_ascii=False)}\n\n").encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            _state["calls"] += 1
        except Exception as exc:  # noqa: BLE001
            _state["last_error"] = f"stream {type(exc).__name__}: {exc}"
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
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--n-ctx", type=int, default=8192)
    ap.add_argument("--n-gpu-layers", type=int, default=-1, help="-1=全部上 GPU，0=纯 CPU")
    ap.add_argument("--n-threads", type=int, default=6)
    ap.add_argument("--warm", action="store_true", help="加载后立刻空跑一次，确认能出词")
    ap.add_argument("--min-free-mb", type=int, default=0,
                    help="可用内存低于该值就直接退出（别把机器拖进雪崩），0=不检查")
    args = ap.parse_args(argv)

    if args.min_free_mb > 0:
        avail = free_mb()
        if avail < args.min_free_mb:
            print(f"可用内存 {avail}MB < 门槛 {args.min_free_mb}MB，放弃启动（避免抢内存雪崩）",
                  flush=True)
            return 3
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