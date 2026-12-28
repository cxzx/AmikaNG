"""OpenAI 兼容的远端 / 第三方后端（DeepSeek、OpenAI、Azure OpenAI 兼容层、SiliconFlow 等）。

只用标准库 urllib，不依赖 requests / httpx。作为本地 llama.cpp 的备选 / 升级档：
本地小模型搞不定复杂任务时，Router 可以按顺序切到远端模型。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Iterator, Optional

from .base import BackendError, BackendUnavailable, ChatResult, StreamChunk


class OpenAICompatBackend:
    provider_type = "openai"

    def __init__(self, name: str, cfg: dict, *, opener=None):
        self.name = name or "openai"
        self.cfg = cfg or {}
        base = str(self.cfg.get("base_url") or "").strip().rstrip("/")
        if not base:
            raise ValueError(f"provider {self.name}: 缺少 base_url")
        for suffix in ("/chat/completions", "/v1/chat/completions"):
            if base.endswith(suffix):
                base = base[: -len(suffix)]
                break
        self.base_url = base
        self.model = str(self.cfg.get("model") or "default")
        self.model_id = str(self.cfg.get("model_id") or self.model)
        # 一个中转账号常能出多个模型（如沐晨云栈同时提供 flash / pro）：把 cfg.models
        # 全部登记成独立模型 id，请求哪个就透传哪个给上游，避免"只认第一个"。
        raw_models = self.cfg.get("models")
        models: list[str] = []
        if isinstance(raw_models, list):
            models = [str(m).strip() for m in raw_models if str(m).strip()]
        if self.model not in models:
            models.insert(0, self.model)
        self.models = models
        # 同一上游挂多条通道（稳定档 / 特惠档用不同 key）时，模型 id 会撞车：
        # 这里允许把对外 id 映射到真正的上游模型名，例如 batch-deepseek-v4.1-flash -> deepseek-v4.1-flash
        raw_map = self.cfg.get("model_map")
        self.model_map = {str(k): str(v) for k, v in raw_map.items()} if isinstance(raw_map, dict) else {}
        self.timeout = float(self.cfg.get("timeout_s") or 120)
        self._api_key = self._resolve_api_key()
        self._opener = opener or urllib.request.urlopen
        self._last_error: Optional[str] = None
        self._last_ok_at: Optional[float] = None

    def _resolve_api_key(self) -> str:
        key = str(self.cfg.get("api_key") or "").strip()
        env_name = str(self.cfg.get("api_key_env") or "").strip()
        if not key and env_name:
            key = str(os.environ.get(env_name) or "").strip()
        return key

    @property
    def endpoint(self) -> str:
        return f"{self.base_url}/chat/completions"

    def status(self) -> dict:
        return {
            "name": self.name,
            "type": self.provider_type,
            "model_id": self.model_id,
            "base_url": self.base_url,
            "model": self.model,
            "api_key_configured": bool(self._api_key),
            "loaded": bool(self._api_key),
            "mode": "remote",
            "mode_label": "远端 API",
            "last_error": self._last_error,
        }

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def owns_model(self, model: object) -> bool:
        raw = str(model or "").strip()
        if not raw:
            return False
        return raw in self.models or raw in (self.model_id, self.name)

    def list_models(self) -> list[dict]:
        return [{
            "id": m,
            "provider": self.name,
            "type": self.provider_type,
            "active": m == self.model_id,
            "loaded": bool(self._api_key),
        } for m in self.models]

    def _eff_model(self, model: Optional[str]) -> str:
        raw = str(model or "").strip()
        if raw in self.models:
            return self.model_map.get(raw, raw)
        if raw in self.model_map:
            return self.model_map[raw]
        return self.model_map.get(self.model, self.model)

    def _payload(self, messages, max_tokens, temperature, tools, stream: bool,
                 model: Optional[str] = None) -> dict:
        payload = {
            "model": self._eff_model(model),
            "messages": messages,
            "stream": stream,
        }
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        if temperature is not None:
            payload["temperature"] = float(temperature)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def _request(self, payload: dict, *, timeout_s: Optional[float] = None):
        if not self._api_key and self.cfg.get("require_api_key", True) and not self.cfg.get("api_key_env") is None:
            # 本地兼容服务可能不要求 key：只有显式配置了 api_key_env 但环境变量缺失时才提示
            env_name = str(self.cfg.get("api_key_env") or "")
            if env_name:
                raise BackendUnavailable(f"未配置 API Key（环境变量 {env_name} 为空）")
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        attempts = max(1, int(self.cfg.get("retries", 3) or 1))
        # 调用方（路由器的 auto 总预算）可以收紧单次超时：取两者更小值。
        try:
            timeout = float(timeout_s) if timeout_s else float(self.timeout)
        except (TypeError, ValueError):
            timeout = float(self.timeout)
        timeout = min(timeout, float(self.timeout)) if timeout > 0 else float(self.timeout)
        last_exc: Optional[BaseException] = None
        for i in range(attempts):
            req = urllib.request.Request(self.endpoint, data=data, headers=self._headers(), method="POST")
            try:
                return self._opener(req, timeout=timeout)
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", errors="replace")[:300]
                except Exception:
                    pass
                self._last_error = f"HTTP {exc.code}: {detail}"
                # 4xx 是请求/鉴权问题，重试没用；5xx 和限流值得再试一次
                if exc.code < 500 and exc.code not in (408, 429):
                    raise BackendError(f"{self.name} 返回 HTTP {exc.code}" + (f": {detail}" if detail else "")) from exc
                last_exc = exc
            except Exception as exc:
                # 跨境链路常见 SSL: UNEXPECTED_EOF / 连接重置，属于瞬断，退避重试
                last_exc = exc
                self._last_error = f"{type(exc).__name__}: {exc}"
            if i < attempts - 1:
                time.sleep(0.6 * (i + 1))
        if isinstance(last_exc, urllib.error.HTTPError):
            raise BackendError(f"{self.name} 返回 HTTP {last_exc.code}（已重试 {attempts} 次）") from last_exc
        raise BackendUnavailable(
            f"{self.name} 连接失败（已重试 {attempts} 次）: {self._last_error}") from last_exc

    def chat(
        self,
        messages,
        *,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        tools: Optional[list] = None,
        deadline_s: Optional[float] = None,
        **_: object,
    ) -> ChatResult:
        payload = self._payload(messages, max_tokens, temperature, tools, stream=False, model=model)
        resp = self._request(payload, timeout_s=deadline_s)
        try:
            with resp:
                raw_bytes = resp.read()
            data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        except Exception as exc:
            self._last_error = f"响应解析失败: {exc}"
            raise BackendError(f"{self.name} 响应解析失败: {exc}") from exc
        if not isinstance(data, dict) or "choices" not in data:
            detail = str((data or {}).get("error") if isinstance(data, dict) else data)[:300]
            self._last_error = detail
            raise BackendError(f"{self.name} 返回异常: {detail}")
        choice = (data.get("choices") or [{}])[0] or {}
        message = choice.get("message") or {}
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        self._last_error = None
        self._last_ok_at = time.time()
        return ChatResult(
            content=str(message.get("content") or ""),
            finish_reason=str(choice.get("finish_reason") or "stop"),
            usage={
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
                "total_tokens": int(usage.get("total_tokens") or 0),
            },
            model=str(data.get("model") or self.model),
            raw=data,
        )

    def stream_chat(
        self,
        messages,
        *,
        model: Optional[str] = None,
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        tools: Optional[list] = None,
        deadline_s: Optional[float] = None,
        **_: object,
    ) -> Iterator[StreamChunk]:
        payload = self._payload(messages, max_tokens, temperature, tools, stream=True, model=model)
        resp = self._request(payload, timeout_s=deadline_s)
        finish_reason = None
        usage = None
        model_name = self._eff_model(model)
        with resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip() if isinstance(raw_line, bytes) else str(raw_line).strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except ValueError:
                    continue
                if chunk.get("model"):
                    model_name = str(chunk["model"])
                if isinstance(chunk.get("usage"), dict):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                choice = choices[0] or {}
                delta = choice.get("delta") or {}
                if choice.get("finish_reason"):
                    finish_reason = str(choice["finish_reason"])
                text = delta.get("content")
                calls = delta.get("tool_calls")
                if isinstance(calls, list) and calls:
                    # 工具调用单独成块送出（先给了，客户端才能开始执行工具）
                    yield StreamChunk(delta="", model=model_name, tool_calls=calls)
                if isinstance(text, str) and text:
                    yield StreamChunk(delta=text, model=model_name)
        self._last_error = None
        self._last_ok_at = time.time()
        yield StreamChunk(
            done=True,
            finish_reason=finish_reason or "stop",
            usage={
                "prompt_tokens": int((usage or {}).get("prompt_tokens") or 0),
                "completion_tokens": int((usage or {}).get("completion_tokens") or 0),
                "total_tokens": int((usage or {}).get("total_tokens") or 0),
            },
            model=model_name,
        )