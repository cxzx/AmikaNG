"""本地大脑 HTTP 网关（标准库实现，无 WebUI）。

同时提供两套接口，任意本地客户端共用同一个自研 Amika-Super 模型：
  * OpenAI 兼容：GET /v1/models、POST /v1/chat/completions（支持流式 SSE）、GET /v1/status
  * Ollama 兼容：GET /api/version、GET /api/tags、POST /api/show、POST /api/chat（NDJSON 流）
  * 管理接口：POST /admin/select、POST /admin/unload
只监听 127.0.0.1，不提供任何网页界面。
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from . import __version__
from .router import ProviderRouter, RouterError

log = logging.getLogger("amika_ng.gateway")

MAX_BODY_BYTES = 16 * 1024 * 1024


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _usage_dict(usage: Optional[dict]) -> dict:
    usage = usage or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AmikaNG/" + __version__

    # ------------------------------------------------------------------ 基础工具
    def log_message(self, fmt, *args):  # 安静一点：只保留错误级
        return

    @property
    def router(self) -> ProviderRouter:
        return self.server.router  # type: ignore[attr-defined]

    @property
    def config(self) -> dict:
        return self.server.config  # type: ignore[attr-defined]

    def _long_context_model(self, messages, model):
        """长文本自动切换：估算 token 超过 longdoc.context_switch_tokens 时切到长上下文模型。"""
        try:
            from .longdoc import choose_model_for_messages
            plan = choose_model_for_messages(messages, self.config or {}, current_model=model)
            if plan.get("switched"):
                return plan.get("model")
        except Exception:
            pass
        return model

    def _apply_coding_skills(self, messages):
        """编程技能注入：识别 /技能 斜杠命令或编程任务，把 Matt Pocock 技能流程并入系统提示词。"""
        try:
            from .coding_skills import prepare_messages
            return prepare_messages(messages, self.config or {})
        except Exception:
            return messages

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(data, dict):
            raise ValueError("请求体应为 JSON 对象")
        return data

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            self.close_connection = True

    def _send_error_json(self, status: int, message: str, err_type: str = "invalid_request_error") -> None:
        self._send_json(status, {"error": {"message": message, "type": err_type}})

    def _send_ollama_error(self, status: int, message: str) -> None:
        self._send_json(status, {"error": message})

    def _send_bytes(self, status: int, data: bytes, content_type: str, extra_headers: Optional[dict] = None) -> None:
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, str(v))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.close_connection = True

    def _start_stream(self, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

    def _write(self, data: bytes) -> bool:
        """写入流数据；连接断开返回 False。"""
        try:
            self.wfile.write(data)
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
            return False

    # ------------------------------------------------------------------ 路由
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        try:
            if path == "/":
                self._send_json(200, {
                    "name": "AmikaNG", "version": __version__,
                    "endpoints": [
                        "GET /v1/models", "POST /v1/chat/completions (OpenAI 兼容，支持 stream)",
                        "GET /v1/status", "POST /admin/select", "POST /admin/unload",
                        "GET /api/version", "GET /api/tags", "POST /api/show", "POST /api/chat (Ollama 兼容)",
                        "GET /v1/audio/voices", "POST /v1/audio/speech", "POST /v1/audio/transcriptions",
                        "POST /v1/images/generations", "POST /v1/images/edits", "GET /v1/creative/status",
                        "GET /v1/cad/status", "POST /v1/cad/summary", "POST /v1/cad/measure",
                        "POST /v1/cad/compare", "POST /v1/cad/export", "POST /v1/cad/open",
                    ],
                    "webui": False,
                })
            elif path == "/health":
                self._send_json(200, {"ok": True, "version": __version__})
            elif path == "/v1/models":
                self._handle_v1_models()
            elif path == "/v1/status":
                self._handle_status()
            elif path == "/v1/audio/voices":
                self._handle_v1_voices()
            elif path == "/v1/creative/status":
                self._handle_creative_status()
            elif path == "/v1/cad/status":
                self._handle_cad_status()
            elif path == "/api/version":
                self._send_json(200, {"version": "0.0.0-amikang"})
            elif path == "/api/tags":
                self._handle_ollama_tags()
            elif path == "/api/ps":
                self._send_json(200, {"models": []})
            else:
                self._send_error_json(404, f"未找到路径: {path}", "not_found")
        except Exception as exc:
            log.exception("GET %s 失败", path)
            self._send_error_json(500, f"内部错误: {type(exc).__name__}: {exc}", "server_error")

    def do_POST(self):  # noqa: N802
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        ctype = (self.headers.get("Content-Type") or "").lower()
        if path == "/v1/audio/transcriptions" and ctype.startswith("multipart/form-data"):
            try:
                self._handle_v1_transcription_upload()
            except ValueError as exc:
                self._send_error_json(400, str(exc))
            except Exception as exc:
                log.warning("POST %s multipart 失败: %s", path, exc)
                self._send_error_json(502, f"语音转写失败: {exc}", "upstream_error")
            return
        try:
            body = self._read_json()
        except Exception as exc:
            self._send_error_json(400, f"请求体解析失败: {exc}")
            return
        try:
            if path == "/v1/chat/completions":
                self._handle_v1_chat(body)
            elif path == "/api/chat":
                self._handle_ollama_chat(body)
            elif path == "/api/show":
                self._handle_ollama_show(body)
            elif path in ("/admin/select", "/v1/admin/select"):
                self._handle_admin_select(body)
            elif path in ("/admin/unload", "/v1/admin/unload"):
                self._handle_admin_unload()
            elif path == "/admin/refresh":
                for b in self.router.backends:
                    fn = getattr(b, "refresh", None)
                    if callable(fn):
                        fn()
                self._send_json(200, {"ok": True, "models": self.router.list_models()})
            elif path == "/v1/audio/speech":
                self._handle_v1_speech(body)
            elif path == "/v1/audio/transcriptions":
                self._handle_v1_transcription_json(body)
            elif path in ("/v1/images/generations", "/v1/images/generate"):
                self._handle_v1_image_generate(body)
            elif path == "/v1/images/edits":
                self._handle_v1_image_edit(body)
            elif path == "/v1/design/scaffold":
                self._handle_v1_design_scaffold(body)
            elif path == "/v1/design/lint":
                self._handle_v1_design_lint(body)
            elif path == "/v1/cad/summary":
                self._handle_v1_cad_summary(body)
            elif path == "/v1/cad/measure":
                self._handle_v1_cad_measure(body)
            elif path == "/v1/cad/compare":
                self._handle_v1_cad_compare(body)
            elif path == "/v1/cad/export":
                self._handle_v1_cad_export(body)
            elif path == "/v1/cad/open":
                self._handle_v1_cad_open(body)
            else:
                self._send_error_json(404, f"未找到路径: {path}", "not_found")
        except BrokenPipeError:
            pass
        except Exception as exc:
            log.exception("POST %s 失败", path)
            self._send_error_json(500, f"内部错误: {type(exc).__name__}: {exc}", "server_error")

    # ------------------------------------------------------------------ OpenAI 兼容
    def _handle_v1_models(self):
        data = []
        for row in self.router.list_models():
            data.append({
                "id": row["id"],
                "object": "model",
                "created": 0,
                "owned_by": row.get("provider") or "local",
                "amika": {
                    "type": row.get("type"),
                    "active": bool(row.get("active")),
                    "loaded": bool(row.get("loaded")),
                    "size_mb": row.get("size_mb"),
                    "quantization": row.get("quantization"),
                    "plan_mode": row.get("plan_mode"),
                    "n_gpu_layers": row.get("n_gpu_layers"),
                    "n_ctx": row.get("n_ctx"),
                },
            })
        self._send_json(200, {"object": "list", "data": data})

    def _extract_chat_args(self, body: dict):
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages 必须是非空数组")
        model = body.get("model")
        max_tokens = body.get("max_tokens")
        if max_tokens is None:
            max_tokens = body.get("max_completion_tokens")
        if max_tokens is not None:
            try:
                max_tokens = int(max_tokens)
            except (TypeError, ValueError):
                raise ValueError("max_tokens 必须是整数")
            if max_tokens <= 0:
                raise ValueError("max_tokens 必须大于 0")
        temperature = body.get("temperature")
        if temperature is not None:
            try:
                temperature = float(temperature)
            except (TypeError, ValueError):
                raise ValueError("temperature 必须是数字")
        tools = body.get("tools")
        if tools is not None and not isinstance(tools, list):
            raise ValueError("tools 必须是数组")
        return messages, model, max_tokens, temperature, tools or None

    def _handle_v1_chat(self, body: dict):
        try:
            messages, model, max_tokens, temperature, tools = self._extract_chat_args(body)
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        stream = bool(body.get("stream"))
        messages = self._apply_coding_skills(messages)
        model = self._long_context_model(messages, model)
        if not stream:
            try:
                result = self.router.chat(
                    messages, model=model, max_tokens=max_tokens,
                    temperature=temperature, tools=tools,
                )
            except RouterError as exc:
                self._send_error_json(503, str(exc), "service_unavailable")
                return
            except Exception as exc:
                self._send_error_json(500, f"推理失败: {type(exc).__name__}: {exc}", "server_error")
                return
            usage = _usage_dict(result.usage)
            self._send_json(200, {
                "id": "chatcmpl-" + uuid.uuid4().hex[:16],
                "object": "chat.completion",
                "created": int(time.time()),
                "model": result.model or model or "amika-local",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": result.content},
                    "finish_reason": result.finish_reason or "stop",
                }],
                "usage": usage,
            })
            return

        # 流式（SSE）
        stream_iter = None
        try:
            stream_iter = self.router.stream_chat(
                messages, model=model, max_tokens=max_tokens,
                temperature=temperature, tools=tools,
            )
            # 先取第一个块：确保后端能启动，再发送响应头（失败还能返回 JSON 错误）
            first = next(stream_iter)
        except StopIteration:
            first = None
        except RouterError as exc:
            self._send_error_json(503, str(exc), "service_unavailable")
            return
        except Exception as exc:
            self._send_error_json(500, f"推理失败: {type(exc).__name__}: {exc}", "server_error")
            return

        self._start_stream("text/event-stream; charset=utf-8")
        cid = "chatcmpl-" + uuid.uuid4().hex[:16]
        created = int(time.time())
        model_name = model or "amika-local"
        finish_reason = "stop"
        usage = None

        def emit_chunk(chunk_obj: dict) -> bool:
            return self._write(("data: " + json.dumps(chunk_obj, ensure_ascii=False) + "\n\n").encode("utf-8"))

        def emit_delta(text: str) -> bool:
            payload = {
                "id": cid, "object": "chat.completion.chunk", "created": created,
                "model": model_name,
                "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
            }
            return emit_chunk(payload)

        try:
            def consume(chunk) -> bool:
                nonlocal model_name, finish_reason, usage
                if chunk.model:
                    model_name = chunk.model
                if chunk.done:
                    finish_reason = chunk.finish_reason or "stop"
                    usage = chunk.usage
                    return True
                if chunk.delta:
                    return emit_delta(chunk.delta)
                return True

            if first is not None and not consume(first):
                return
            if first is not None and not first.done:
                for extra in stream_iter:
                    if not consume(extra):
                        return
            final = {
                "id": cid, "object": "chat.completion.chunk", "created": created,
                "model": model_name,
                "choices": [{"index": 0, "delta": {}, "finish_reason": finish_reason}],
                "usage": _usage_dict(usage),
            }
            emit_chunk(final)
            self._write(b"data: [DONE]\n\n")
        except Exception as exc:
            log.warning("流式输出中断: %s", exc)
            emit_chunk({"error": {"message": f"流式输出中断: {type(exc).__name__}: {exc}", "type": "server_error"}})
            self._write(b"data: [DONE]\n\n")
        finally:
            self.close_connection = True

    # ------------------------------------------------------------------ Ollama 兼容
    def _handle_ollama_tags(self):
        rows = []
        for row in self.router.list_models():
            rows.append({
                "name": row["id"],
                "model": row["id"],
                "modified_at": "2024-01-01T00:00:00Z",
                "size": int((row.get("size_mb") or 0) * 1024 * 1024),
                "digest": "",
                "details": {
                    "parent_model": "",
                    "format": "gguf",
                    "family": "llama",
                    "families": ["llama"],
                    "parameter_size": "",
                    "quantization_level": row.get("quantization") or "",
                },
            })
        self._send_json(200, {"models": rows})

    def _handle_ollama_show(self, body: dict):
        model = str(body.get("model") or "").strip()
        if not model:
            self._send_ollama_error(400, "missing model")
            return
        info = self.router.get_model_info(model)
        if not info:
            self._send_ollama_error(404, f"model '{model}' not found")
            return
        arch = str(info.get("architecture") or "llama")
        n_ctx = info.get("n_ctx") or info.get("context_length") or 4096
        block_count = info.get("block_count") or 0
        model_info = {
            "general.architecture": arch,
            f"{arch}.context_length": int(n_ctx),
            f"{arch}.block_count": int(block_count),
        }
        self._send_json(200, {
            "modelfile": "",
            "parameters": "",
            "template": "",
            "details": {
                "parent_model": "", "format": "gguf", "family": arch, "families": [arch],
                "parameter_size": "", "quantization_level": info.get("quantization") or "",
            },
            "model_info": model_info,
            "capabilities": ["completion"],
        })

    def _handle_ollama_chat(self, body: dict):
        try:
            messages, model, max_tokens, temperature, tools = self._extract_chat_args(body)
        except ValueError as exc:
            self._send_ollama_error(400, str(exc))
            return
        options = body.get("options") if isinstance(body.get("options"), dict) else {}
        if max_tokens is None and options.get("num_predict") is not None:
            try:
                max_tokens = int(options["num_predict"])
            except (TypeError, ValueError):
                max_tokens = None
        if temperature is None and options.get("temperature") is not None:
            try:
                temperature = float(options["temperature"])
            except (TypeError, ValueError):
                temperature = None
        stream = body.get("stream", True)
        if not isinstance(stream, bool):
            stream = bool(stream)
        model_name = str(model or "amika-local")
        messages = self._apply_coding_skills(messages)
        model = self._long_context_model(messages, model)

        if not stream:
            try:
                result = self.router.chat(messages, model=model, max_tokens=max_tokens,
                                          temperature=temperature, tools=tools)
            except RouterError as exc:
                self._send_ollama_error(503, str(exc))
                return
            except Exception as exc:
                self._send_ollama_error(500, f"推理失败: {type(exc).__name__}: {exc}")
                return
            usage = _usage_dict(result.usage)
            self._send_json(200, {
                "model": result.model or model_name,
                "created_at": _now_iso(),
                "message": {"role": "assistant", "content": result.content},
                "done": True,
                "done_reason": result.finish_reason or "stop",
                "prompt_eval_count": usage["prompt_tokens"],
                "eval_count": usage["completion_tokens"],
                "total_duration": 0,
            })
            return

        # NDJSON 流
        try:
            stream_iter = self.router.stream_chat(messages, model=model, max_tokens=max_tokens,
                                                  temperature=temperature, tools=tools)
            first = next(stream_iter)
        except StopIteration:
            first = None
        except RouterError as exc:
            self._send_ollama_error(503, str(exc))
            return
        except Exception as exc:
            self._send_ollama_error(500, f"推理失败: {type(exc).__name__}: {exc}")
            return

        self._start_stream("application/x-ndjson; charset=utf-8")
        actual_model = model_name
        finish_reason = "stop"
        usage = None

        def emit(line_obj: dict) -> bool:
            return self._write((json.dumps(line_obj, ensure_ascii=False) + "\n").encode("utf-8"))

        try:
            def consume_ollama(chunk) -> bool:
                nonlocal actual_model, finish_reason, usage
                if chunk.model:
                    actual_model = chunk.model
                if chunk.done:
                    finish_reason = chunk.finish_reason or "stop"
                    usage = chunk.usage
                    return True
                if chunk.delta:
                    return emit({
                        "model": actual_model, "created_at": _now_iso(),
                        "message": {"role": "assistant", "content": chunk.delta},
                        "done": False,
                    })
                return True

            if first is not None and not consume_ollama(first):
                return
            if first is not None and not first.done:
                for extra in stream_iter:
                    if not consume_ollama(extra):
                        return
            u = _usage_dict(usage)
            emit({
                "model": actual_model, "created_at": _now_iso(),
                "message": {"role": "assistant", "content": ""},
                "done": True,
                "done_reason": finish_reason,
                "prompt_eval_count": u["prompt_tokens"],
                "eval_count": u["completion_tokens"],
                "total_duration": 0,
            })
        except Exception as exc:
            log.warning("Ollama 流式输出中断: %s", exc)
            emit({"error": f"流式输出中断: {type(exc).__name__}: {exc}"})
        finally:
            self.close_connection = True

    # ------------------------------------------------------------------ 语音 / 图像 / 设计（0.9.0 创作能力包）
    def _handle_v1_voices(self):
        from . import voice_studio
        data = []
        seen = set()
        backend = {"reachable": False, "error": ""}
        try:
            client = voice_studio.VoiceStudioClient(self.config)
            obj = client.voices()
            rows = obj.get("voices") if isinstance(obj, dict) else obj
            if isinstance(rows, dict):
                rows = list(rows.values())
            for r in (rows or []):
                if isinstance(r, dict):
                    vid = str(r.get("id") or r.get("voice_id") or r.get("name") or "").strip()
                    name = str(r.get("name") or vid)
                    desc = str(r.get("description") or "")
                else:
                    vid = str(r).strip()
                    name, desc = vid, ""
                if not vid or vid in seen:
                    continue
                seen.add(vid)
                data.append({"id": vid, "object": "voice", "name": name, "description": desc, "source": "voicestudio"})
            backend["reachable"] = True
        except Exception as exc:
            backend["error"] = str(exc)
        for prof in voice_studio.list_profiles(self.config):
            vid = f"profile:{prof.get('name')}"
            if vid in seen:
                continue
            seen.add(vid)
            data.append({"id": vid, "object": "voice", "name": prof.get("name"), "source": "profile",
                         "voice_id": prof.get("voice_id"), "model": prof.get("model"),
                         "description": prof.get("description") or ""})
        try:
            from .interpret.tts_native import native_status
            ns = native_status()
            for code, vname in (ns.get("voices") or {}).items():
                vid = f"local:{code}"
                if vid in seen:
                    continue
                seen.add(vid)
                data.append({"id": vid, "object": "voice", "name": f"{vname} ({code})", "source": "local",
                             "language": code})
        except Exception as exc:
            backend["local_error"] = str(exc)
        self._send_json(200, {"object": "list", "data": data, "voices": data, "backend": backend})

    def _handle_creative_status(self):
        from . import cad_viewer, design_studio, image_gen, inkos_story, voice_studio
        out = {"ok": True, "version": __version__, "modules": {}}
        for name, fn in (("voice_studio", voice_studio.status), ("image_gen", image_gen.status),
                         ("design_studio", design_studio.status), ("story", inkos_story.status),
                         ("cad_viewer", cad_viewer.status)):
            try:
                out["modules"][name] = fn(self.config)
            except Exception as exc:
                out["modules"][name] = {"error": f"{type(exc).__name__}: {exc}"}
        self._send_json(200, out)

    def _handle_v1_speech(self, body: dict):
        from . import voice_studio
        text = str(body.get("input") or body.get("text") or "").strip()
        if not text:
            self._send_error_json(400, "缺少 input（要合成的文本）")
            return
        fmt = str(body.get("response_format") or "wav")
        out_path = body.get("out_path")
        try:
            info = voice_studio.synthesize(
                text, voice=body.get("voice") or None, model=body.get("model") or None,
                lang=str(body.get("lang") or "zh-CN"), response_format=fmt,
                speed=float(body["speed"]) if body.get("speed") is not None else None,
                backend=str(body.get("backend") or "auto"), out_path=out_path, config=self.config)
        except Exception as exc:
            self._send_error_json(502, f"语音合成失败: {exc}", "upstream_error")
            return
        from pathlib import Path
        raw = Path(info["audio"]).read_bytes()
        ctype_map = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".flac": "audio/flac",
                     ".m4a": "audio/mp4", ".pcm": "application/octet-stream"}
        ctype = ctype_map.get(Path(info["audio"]).suffix.lower(), "application/octet-stream")
        headers = {"X-Amika-Backend": str(info.get("backend") or ""), "X-Amika-Audio-Path": str(info.get("audio") or "")}
        # 非 ASCII 路径不能直接进 HTTP 头部，仅保留 ASCII 字符
        headers["X-Amika-Audio-Path"] = headers["X-Amika-Audio-Path"].encode("ascii", "ignore").decode("ascii")
        self._send_bytes(200, raw, ctype, headers)

    def _v1_transcribe_and_reply(self, audio_path: str, fields: dict):
        from . import voice_studio
        try:
            info = voice_studio.transcribe(
                audio_path, model=str(fields.get("model") or "whisper-1"),
                response_format=str(fields.get("response_format") or "verbose_json"),
                language=(fields.get("language") or None), backend=str(fields.get("backend") or "auto"),
                config=self.config)
        except Exception as exc:
            self._send_error_json(502, f"语音转写失败: {exc}", "upstream_error")
            return
        info.pop("raw", None)
        self._send_json(200, info)

    def _handle_v1_transcription_json(self, body: dict):
        audio_path = str(body.get("audio_path") or body.get("path") or "").strip()
        if audio_path:
            self._v1_transcribe_and_reply(audio_path, body)
            return
        self._send_error_json(400, "需要 audio_path，或用 multipart/form-data 上传 file")

    def _handle_v1_transcription_upload(self):
        import re as _re
        import tempfile
        from pathlib import Path
        ctype = self.headers.get("Content-Type") or ""
        m = _re.search(r"boundary=([^;]+)", ctype, re.I)
        if not m:
            raise ValueError("multipart 请求缺少 boundary")
        boundary = m.group(1).strip().strip('"').encode("utf-8")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            raise ValueError("缺少音频数据")
        if length > 96 * 1024 * 1024:
            raise ValueError("音频文件过大（上限 96MB）")
        raw = self.rfile.read(length)
        fields: dict = {}
        file_info = None
        for part in raw.split(b"--" + boundary)[1:]:
            if part.startswith(b"--"):
                continue
            if part.startswith(b"\r\n"):
                part = part[2:]
            head, sep, content = part.partition(b"\r\n\r\n")
            if not sep:
                continue
            if content.endswith(b"\r\n"):
                content = content[:-2]
            htxt = head.decode("utf-8", errors="replace")
            nm = _re.search(r'name="([^"]*)"', htxt)
            fn = _re.search(r'filename="([^"]*)"', htxt)
            if not nm:
                continue
            if fn:
                file_info = (fn.group(1) or "audio.wav", content)
            else:
                fields[nm.group(1)] = content.decode("utf-8", errors="replace")
        if not file_info or not file_info[1]:
            raise ValueError("multipart 请求中缺少 file 字段")
        filename, content = file_info
        suffix = Path(filename).suffix.lower()
        if suffix not in (".wav", ".mp3", ".m4a", ".mp4", ".ogg", ".flac", ".webm"):
            suffix = ".wav"
        tmp = Path(tempfile.gettempdir()) / f"amika_upload_{uuid.uuid4().hex}{suffix}"
        try:
            tmp.write_bytes(content)
            self._v1_transcribe_and_reply(str(tmp), fields)
        finally:
            try:
                tmp.unlink()
            except Exception:
                pass

    def _image_response(self, images: list[dict], *, provider: str, model: str, prompt: str,
                        with_b64: bool = True, extra: Optional[dict] = None) -> dict:
        import base64
        from pathlib import Path
        data = []
        for im in images:
            item = {"revised_prompt": im.get("revised_prompt") or ""}
            if with_b64:
                try:
                    item["b64_json"] = base64.b64encode(Path(im["path"]).read_bytes()).decode("ascii")
                except Exception:
                    item["b64_json"] = ""
            else:
                item["path"] = im.get("path")
            data.append(item)
        out = {"created": int(time.time()), "data": data,
               "amika": {"provider": provider, "model": model, "prompt": prompt, "images": images}}
        if extra:
            out["amika"].update(extra)
        return out

    def _handle_v1_image_generate(self, body: dict):
        from . import image_gen
        with_b64 = str(body.get("response_format") or "b64_json").lower() != "path"
        prompts = body.get("prompts")
        provider = body.get("provider") or None
        size = body.get("size") or None
        model = body.get("model") or None
        try:
            if isinstance(prompts, list) and prompts:
                res = image_gen.generate_batch([str(p) for p in prompts], config=self.config,
                                               provider=provider, size=size, model=model,
                                               output_dir=body.get("output_dir") or None)
                images = []
                batches = []
                for it in res["items"]:
                    batches.append({"prompt": it.get("prompt"), "ok": bool(it.get("ok")),
                                    "error": it.get("error") or "", "provider": it.get("provider") or ""})
                    if it.get("ok"):
                        images.extend(it.get("images") or [])
                if not images:
                    self._send_error_json(502, "图像生成失败：" + "；".join(b.get("error", "") for b in batches)[:400],
                                          "upstream_error")
                    return
                first = next((it for it in res["items"] if it.get("ok")), {})
                self._send_json(200, self._image_response(
                    images, provider=first.get("provider") or "", model=first.get("model") or "",
                    prompt="; ".join(str(it.get("prompt") or "") for it in res["items"]),
                    with_b64=with_b64, extra={"batch": batches}))
                return
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                self._send_error_json(400, "缺少 prompt")
                return
            res = image_gen.generate_images(prompt, count=int(body.get("n") or 1), size=size, provider=provider,
                                            model=model, config=self.config, output_dir=body.get("output_dir") or None)
            self._send_json(200, self._image_response(res["images"], provider=res["provider"], model=res["model"],
                                                      prompt=prompt, with_b64=with_b64,
                                                      extra={"size": res.get("size"), "count": res.get("count")}))
        except ValueError as exc:
            self._send_error_json(400, str(exc))
        except Exception as exc:
            log.warning("图像生成失败: %s", exc)
            self._send_error_json(502, f"图像生成失败: {exc}", "upstream_error")

    def _handle_v1_image_edit(self, body: dict):
        import base64
        import tempfile
        from pathlib import Path
        from . import image_gen
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            self._send_error_json(400, "缺少 prompt")
            return
        tmp = None
        try:
            image_path = body.get("image_path") or body.get("path")
            if not image_path:
                b64 = body.get("image") or body.get("image_base64") or ""
                if isinstance(b64, str) and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[-1]
                if not b64:
                    self._send_error_json(400, "缺少 image_path 或 image（base64）")
                    return
                raw = base64.b64decode(b64)
                fn = str(body.get("filename") or "input.png")
                suffix = Path(fn).suffix or ".png"
                tmp = Path(tempfile.gettempdir()) / f"amika_edit_{uuid.uuid4().hex}{suffix}"
                tmp.write_bytes(raw)
                image_path = str(tmp)
            res = image_gen.edit_image(prompt, image_path, count=int(body.get("n") or 1),
                                       size=body.get("size") or None, provider=body.get("provider") or None,
                                       model=body.get("model") or None, config=self.config,
                                       output_dir=body.get("output_dir") or None)
            with_b64 = str(body.get("response_format") or "b64_json").lower() != "path"
            self._send_json(200, self._image_response(res["images"], provider=res["provider"], model=res["model"],
                                                      prompt=prompt, with_b64=with_b64,
                                                      extra={"source": res.get("source"), "size": res.get("size")}))
        except ValueError as exc:
            self._send_error_json(400, str(exc))
        except Exception as exc:
            log.warning("图像编辑失败: %s", exc)
            self._send_error_json(502, f"图像编辑失败: {exc}", "upstream_error")
        finally:
            if tmp is not None:
                try:
                    tmp.unlink()
                except Exception:
                    pass

    def _handle_v1_design_scaffold(self, body: dict):
        from . import design_studio
        name = str(body.get("name") or body.get("title") or "").strip()
        if not name:
            self._send_error_json(400, "缺少 name")
            return
        try:
            res = design_studio.scaffold_project(
                name, kind=body.get("kind") or None,
                width=int(body["width"]) if body.get("width") else None,
                height=int(body["height"]) if body.get("height") else None,
                title=body.get("title") or None, config=self.config, force=bool(body.get("force")))
            self._send_json(200, res)
        except Exception as exc:
            self._send_error_json(400, f"创建设计工程失败: {exc}")

    def _handle_v1_design_lint(self, body: dict):
        from . import design_studio
        html = body.get("html")
        path = body.get("path")
        if not html and not path:
            self._send_error_json(400, "需要 html 或 path")
            return
        try:
            if path and not html:
                if body.get("project"):
                    res = design_studio.lint_project(str(path), config=self.config)
                else:
                    res = design_studio.lint_html(Path(path), kind=body.get("kind"))
            else:
                res = design_studio.lint_html(str(html), kind=body.get("kind"))
            self._send_json(200, res)
        except Exception as exc:
            self._send_error_json(400, f"设计检查失败: {exc}")

    def _handle_cad_status(self):
        from . import cad_viewer
        try:
            self._send_json(200, cad_viewer.status(self.config))
        except Exception as exc:
            self._send_error_json(500, f"CAD 状态读取失败: {exc}", "server_error")

    def _handle_v1_cad_summary(self, body: dict):
        from . import cad_viewer
        path = str(body.get("path") or body.get("file") or "").strip()
        if not path:
            self._send_error_json(400, "缺少 path（DWG/DXF 文件路径）")
            return
        action = str(body.get("action") or "summary").lower()
        if not Path(path).expanduser().is_file():
            self._send_error_json(400, f"图纸文件不存在：{path}")
            return
        try:
            if action == "summary":
                res = cad_viewer.summary(path, self.config)
            elif action == "readout":
                res = cad_viewer.readout(path, limit=int(body.get("limit") or 500), config=self.config)
            elif action == "layers":
                res = cad_viewer.layers(path, include_all=bool(body.get("all")), config=self.config)
            elif action == "blocks":
                res = cad_viewer.blocks(path, min_ref=int(body.get("min_ref") or 0),
                                        limit=int(body.get("limit") or 200), config=self.config)
            elif action == "text":
                res = cad_viewer.text_info(path, find=str(body.get("find") or ""), layer=str(body.get("layer") or ""),
                                           limit=int(body.get("limit") or 100), config=self.config)
            elif action == "stats":
                res = cad_viewer.get_stats(path, self.config)
            else:
                self._send_error_json(400, f"未知 action：{action}")
                return
            self._send_json(200, res)
        except Exception as exc:
            log.warning("CAD 读图失败: %s", exc)
            self._send_error_json(502, f"CAD 读图失败: {exc}", "upstream_error")

    def _handle_v1_cad_measure(self, body: dict):
        from . import cad_viewer
        try:
            res = cad_viewer.measure(str(body.get("kind") or ""), body.get("points"))
            self._send_json(200, res)
        except Exception as exc:
            self._send_error_json(400, f"测量失败: {exc}")

    def _handle_v1_cad_compare(self, body: dict):
        from . import cad_viewer
        base = str(body.get("base") or body.get("base_path") or "").strip()
        target = str(body.get("target") or body.get("target_path") or "").strip()
        if not base or not target:
            self._send_error_json(400, "缺少 base 与 target（两份图纸路径）")
            return
        try:
            res = cad_viewer.compare(base, target, self.config,
                                     tolerance=float(body.get("tolerance") if body.get("tolerance") is not None else 0.001),
                                     max_changes=int(body.get("max_changes") or 5000))
            self._send_json(200, res)
        except Exception as exc:
            log.warning("CAD 对比失败: %s", exc)
            self._send_error_json(502, f"图纸对比失败: {exc}", "upstream_error")

    def _handle_v1_cad_export(self, body: dict):
        from . import cad_viewer
        path = str(body.get("path") or body.get("file") or "").strip()
        if not path:
            self._send_error_json(400, "缺少 path")
            return
        try:
            res = cad_viewer.export_drawing(path, fmt=str(body.get("format") or body.get("to") or "json"),
                                            out=body.get("out") or None, config=self.config)
            self._send_json(200, res)
        except Exception as exc:
            log.warning("CAD 导出失败: %s", exc)
            self._send_error_json(502, f"CAD 导出失败: {exc}", "upstream_error")

    def _handle_v1_cad_open(self, body: dict):
        from . import cad_viewer
        path = str(body.get("path") or body.get("file") or "").strip()
        if not path:
            self._send_error_json(400, "缺少 path")
            return
        try:
            res = cad_viewer.open_drawing(path, self.config)
            self._send_json(200, res)
        except Exception as exc:
            log.warning("CAD 打开失败: %s", exc)
            self._send_error_json(502, f"CAD 打开失败: {exc}", "upstream_error")

    # ------------------------------------------------------------------ 管理
    def _handle_status(self):
        hw = getattr(self.router, "hardware", None)
        self._send_json(200, {
            "ok": True,
            "version": __version__,
            "webui": False,
            "hardware": hw.to_dict() if hw is not None else None,
            "router": self.router.status(),
            "server": {
                "host": self.config.get("server", {}).get("host", "127.0.0.1"),
                "port": self.config.get("server", {}).get("port", 5800),
            },
        })

    def _handle_admin_select(self, body: dict):
        model = str(body.get("model") or "").strip()
        if not model:
            self._send_error_json(400, "缺少 model 字段")
            return
        preload = body.get("preload", True)
        try:
            result = self.router.select_local_model(model, preload=bool(preload))
        except ValueError as exc:
            self._send_error_json(404, str(exc), "model_not_found")
            return
        except Exception as exc:
            self._send_error_json(503, f"模型加载失败: {type(exc).__name__}: {exc}", "service_unavailable")
            return
        self._send_json(200, result)

    def _handle_admin_unload(self):
        try:
            result = self.router.unload_local()
        except Exception as exc:
            self._send_error_json(500, f"卸载失败: {exc}", "server_error")
            return
        self._send_json(200, result)


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, router: ProviderRouter, config: dict):
        self.router = router
        self.config = config or {}
        super().__init__(server_address, GatewayHandler)


def create_server(router: ProviderRouter, host: str = "127.0.0.1", port: int = 5800,
                  config: Optional[dict] = None) -> GatewayServer:
    config = config or {}
    return GatewayServer((host, int(port)), router, config)