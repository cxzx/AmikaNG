"""DeepSeek 网页版后端（0.22.0，自研非官方客户端）：把 chat.deepseek.com 网页对话能力
接入 AmikaNG，像普通 API 提供商一样被 ProviderRouter / 蒸馏教师管线调用。

协议（2026-12 交叉验证，参考公开逆向实现自行重写）：
  1. POST /api/v0/chat_session/create      {}                      → chat_session.id
  2. POST /api/v0/chat/create_pow_challenge {target_path}           → challenge（DeepSeekHashV1）
  3. 求解 PoW（Node+官方 WASM 快速，纯 Python 后备）→ x-ds-pow-response（base64 JSON）
  4. POST /api/v0/chat/completion          {chat_session_id, prompt, thinking_enabled, ...}
     → text/event-stream 的 JSON patch 流（response/content、fragments、thinking_content 等）
  5. POST /api/v0/chat_session/delete      {chat_session_id}        → 清理临时会话（默认）

鉴权：网页登录态 ``userToken``（浏览器 LocalStorage 的 chat.deepseek.com → userToken），
通过配置 ``providers[].token``、环境变量 ``DEEPSEEK_WEB_TOKEN`` 或 ``token_file`` 提供。
不需要官方 API Key；这是非官方网页接口，可能随网页改版失效或触发账号限流。
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterator, Optional

from .base import BackendError, BackendUnavailable, ChatResult, StreamChunk
from . import deepseek_pow as pow_mod

DEFAULT_BASE_URL = "https://chat.deepseek.com"
DEFAULT_CLIENT_VERSION = "2.5.0"
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

WEB_MODELS = [
    {"id": "deepseek-web-chat", "label": "DeepSeek 网页 · 快速模式", "thinking": False,
     "aliases": ["deepseek-web-chat", "deepseek-web", "deepseek-chat", "chat", "fast", "快速模式", "网页快速"]},
    {"id": "deepseek-web-reasoner", "label": "DeepSeek 网页 · 深度思考", "thinking": True,
     "aliases": ["deepseek-web-reasoner", "deepseek-reasoner", "reasoner", "deep", "r1", "深度思考", "深度"]},
]
_ALIAS_TO_MODEL: dict[str, dict] = {}
for _m in WEB_MODELS:
    for _a in _m["aliases"]:
        _ALIAS_TO_MODEL.setdefault(_a.lower(), _m)


def normalize_web_model(value: object, default: str = "deepseek-web-chat") -> str:
    raw = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not raw:
        return default
    if raw in _ALIAS_TO_MODEL:
        return _ALIAS_TO_MODEL[raw]["id"]
    if "reason" in raw or "think" in raw:
        return "deepseek-web-reasoner"
    if "chat" in raw or "fast" in raw:
        return "deepseek-web-chat"
    return default


def web_model_info(model: object = None) -> dict:
    mid = normalize_web_model(model)
    for m in WEB_MODELS:
        if m["id"] == mid:
            return dict(m)
    return dict(WEB_MODELS[0])


def deepseek_web_model_list() -> list[dict]:
    return [{"id": m["id"], "label": m["label"], "model": m["id"], "thinking": bool(m["thinking"]),
             "provider": "deepseek-web", "description": m["label"]} for m in WEB_MODELS]


def resolve_token(cfg: Optional[dict] = None, *, base_dir: Optional[Path] = None) -> str:
    cfg = cfg or {}
    raw = str(cfg.get("token") or "").strip()
    if not raw:
        env_name = str(cfg.get("token_env") or "DEEPSEEK_WEB_TOKEN")
        raw = str(os.environ.get(env_name) or "").strip()
    if not raw and cfg.get("token_file"):
        p = Path(str(cfg["token_file"]))
        if not p.is_absolute() and base_dir is not None:
            p = base_dir / p
        try:
            raw = p.read_text(encoding="utf-8").strip()
        except Exception:
            raw = ""
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        raw = raw[1:-1].strip()
    return raw


def _is_auth_problem(text: str) -> bool:
    """判断错误是不是"登录态没了"——这类才值得触发自动重登。"""
    s = str(text or "")
    return any(k in s for k in ("登录态已失效", "INVALID_TOKEN", "40003", "尚未配置 userToken"))


def _role_label(role: str) -> str:
    r = str(role or "").lower()
    if r == "system":
        return "系统"
    if r in ("assistant", "ai", "bot", "model"):
        return "助手"
    if r in ("tool", "function"):
        return "工具"
    return "用户"


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict):
                if str(p.get("type") or "").lower() in ("text", "input_text") or p.get("text"):
                    parts.append(str(p.get("text") or ""))
        return "\n".join(x for x in parts if x)
    if content is None:
        return ""
    return str(content)


def flatten_messages_for_web(messages: list) -> str:
    """把 OpenAI 风格消息转成网页版单条 prompt（保留 system 与多轮上下文）。"""
    msgs = [m for m in (messages or []) if isinstance(m, dict)]
    if len(msgs) == 1 and str(msgs[0].get("role") or "").lower() in ("user", "human"):
        return _content_text(msgs[0].get("content")).strip()
    lines = []
    for m in msgs:
        role = _role_label(str(m.get("role") or "user"))
        text = _content_text(m.get("content")).strip()
        if not text:
            continue
        lines.append(f"[{role}]\n{text}" if role == "系统" else f"{role}：{text}")
    return "\n\n".join(lines).strip()


class _SseCollector:
    """解析 /api/v0/chat/completion 的 JSON patch 流，按到达顺序聚合正文与思考过程。"""

    def __init__(self) -> None:
        self.fragments: list[dict] = []
        self.thinking_parts: list[str] = []
        self.text_parts: list[str] = []
        self.sink = ""
        self.status = ""
        self.finish_reason = ""
        self.error = ""
        self.response_message_id: Optional[int] = None
        self.token_usage: Optional[int] = None

    @staticmethod
    def _is_thinking(typ: object) -> bool:
        t = str(typ or "").upper()
        return ("THINK" in t) or ("REASON" in t) or ("SEARCH" in t)

    def _settle_snapshot(self, response: dict) -> None:
        self.fragments = []
        self.thinking_parts = []
        self.text_parts = []
        frags = response.get("fragments")
        if isinstance(frags, list):
            for f in frags:
                if isinstance(f, dict) and isinstance(f.get("content"), str):
                    frag = {"type": str(f.get("type") or "RESPONSE"), "content": f["content"]}
                    self.fragments.append(frag)
                    (self.thinking_parts if self._is_thinking(frag["type"]) else self.text_parts).append(frag["content"])
        if isinstance(response.get("content"), str) and not self.fragments:
            self.text_parts.append(response["content"])
            self.sink = "content"
        if response.get("finish_reason") is not None:
            self.finish_reason = str(response.get("finish_reason"))

    def _append_fragments(self, incoming: object) -> None:
        items = incoming if isinstance(incoming, list) else [incoming]
        appended = False
        for f in items:
            if not isinstance(f, dict) or not isinstance(f.get("content"), str):
                continue
            frag = {"type": str(f.get("type") or "RESPONSE"), "content": f["content"]}
            self.fragments.append(frag)
            (self.thinking_parts if self._is_thinking(frag["type"]) else self.text_parts).append(frag["content"])
            appended = True
        if appended:
            self.sink = "fragments"

    def _append_last_fragment(self, text: str) -> None:
        if not text:
            return
        if self.fragments:
            frag = self.fragments[-1]
            frag["content"] += text
            (self.thinking_parts if self._is_thinking(frag.get("type")) else self.text_parts).append(text)
            return
        if self.sink == "thinking":
            self.thinking_parts.append(text)
        else:
            self.text_parts.append(text)

    def _append_bare(self, text: str) -> None:
        if not text:
            return
        if self.sink == "fragments" and self.fragments:
            self._append_last_fragment(text)
        elif self.sink == "thinking":
            self.thinking_parts.append(text)
        elif self.sink == "content":
            self.text_parts.append(text)
        else:
            self.text_parts.append(text)

    def _handle_op(self, p: str, v: object) -> None:
        if p == "response/fragments":
            self._append_fragments(v)
        elif p == "response/fragments/-1/content":
            if isinstance(v, str):
                self._append_last_fragment(v)
                if self.fragments:
                    self.sink = "fragments"
        elif p == "response/thinking_content":
            if isinstance(v, str):
                self.thinking_parts.append(v)
                self.sink = "thinking"
        elif p == "response/content":
            if isinstance(v, str):
                self.text_parts.append(v)
                self.sink = "content"
        elif p == "response/status":
            if isinstance(v, str):
                self.status = v
                if v.upper() == "FINISHED" and not self.finish_reason:
                    self.finish_reason = "FINISHED"
        elif p == "response/finish_reason":
            if isinstance(v, str):
                self.finish_reason = v
        elif p == "accumulated_token_usage":
            if isinstance(v, (int, float)):
                self.token_usage = int(v)
        elif p == "fragments":
            self._append_fragments(v)

    def handle(self, obj: dict, event_name: str = "") -> None:
        if not isinstance(obj, dict):
            return
        if isinstance(obj.get("response_message_id"), int):
            self.response_message_id = obj["response_message_id"]
        if event_name == "title":
            return
        if event_name == "toast":
            self.error = f"DeepSeek toast: {obj.get('content') or obj.get('message') or obj}"
            return
        v_root = obj.get("v")
        if isinstance(v_root, dict) and isinstance(v_root.get("response"), dict):
            self._settle_snapshot(v_root["response"])
            return
        if obj.get("type") == "error":
            self.error = str(obj.get("content") or obj.get("message") or "model error")
            return
        if obj.get("finish_reason") is not None:
            self.finish_reason = str(obj.get("finish_reason"))
            return
        p = obj.get("p")
        v = obj.get("v")
        if isinstance(p, str):
            if p == "response" and isinstance(v, list):
                for op in v:
                    if isinstance(op, dict) and isinstance(op.get("p"), str):
                        self._handle_op(op["p"], op.get("v"))
                return
            self._handle_op(p, v)
            return
        if isinstance(v, str):
            self._append_bare(v)

    def text(self) -> str:
        return "".join(self.text_parts)

    def thinking(self) -> str:
        return "".join(self.thinking_parts)


class DeepSeekWebBackend:
    """AmikaNG 后端适配器：调用 DeepSeek 网页版私有接口。"""

    provider_type = "deepseek_web"

    def __init__(self, name: str = "deepseek-web", cfg: Optional[dict] = None, *,
                 full_config: Optional[dict] = None, base_dir: Optional[str | os.PathLike] = None,
                 transport=None):
        self.name = name or "deepseek-web"
        self.cfg = dict(cfg or {})
        self.full_config = full_config or {}
        self.base_dir = Path(base_dir) if base_dir is not None else None
        self.base_url = str(self.cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.model_choice = normalize_web_model(self.cfg.get("model"), default="deepseek-web-chat")
        self.model_id = self.model_choice
        self.timeout = float(self.cfg.get("timeout_s") or self.cfg.get("response_timeout_s") or 180)
        self.auto_delete = bool(self.cfg.get("auto_delete", True))
        self.search_enabled = bool(self.cfg.get("search_enabled", False))
        self._transport = transport  # 测试可注入：callable(method, path, ...)（可选）
        self._last_error: Optional[str] = None
        self._last_ok_at: Optional[float] = None
        self._login_tried_at: float = 0.0
        self._login_error: str = ""
        self._stats = {"requests": 0, "errors": 0, "sessions": 0}

    # ------------------------------------------------------------ 自动续登
    def _ensure_token(self, *, auto: bool = True, force: bool = False) -> bool:
        """确保有可用令牌；没有就用持久化浏览器档案自动续登一次。"""
        if self.token_present() and not force:
            return True
        if not auto or not bool(self.cfg.get("auto_login", True)):
            if not self.token_present():
                raise BackendUnavailable(self._login_error or
                                         "DeepSeek 网页版尚未配置 userToken（自动续登已关闭）")
            return True
        now = time.time()
        if not force and (now - self._login_tried_at) < 60:
            if self.token_present():
                return True
            raise BackendUnavailable(self._login_error or "DeepSeek 网页版登录态不可用（续登冷却中）")
        self._login_tried_at = now
        try:
            from .deepseek_login import NeedManualLogin, fetch_token, persist_token
        except Exception as exc:  # noqa: BLE001
            self._login_error = f"自动续登模块不可用：{exc}"
            raise BackendUnavailable(self._login_error) from exc
        try:
            token = fetch_token(self.cfg, base_dir=self.base_dir)
        except NeedManualLogin as exc:
            self._login_error = str(exc)
            raise BackendUnavailable(f"DeepSeek 网页版自动重登未成功：{exc}") from exc
        except Exception as exc:  # noqa: BLE001
            self._login_error = f"自动重登异常：{exc}"
            raise BackendUnavailable(self._login_error) from exc
        if not token:
            self._login_error = "自动重登没读到 userToken"
            raise BackendUnavailable(self._login_error)
        persist_token(self.cfg, token, base_dir=self.base_dir,
                      config_path=str(self.full_config.get("_config_path") or ""))
        self._login_error = ""
        return True

    # ------------------------------------------------------------ 模型目录
    def owns_model(self, model: object) -> bool:
        raw = str(model or "").strip().lower().replace("_", "-").replace(" ", "-")
        if raw in (self.name.lower(), "deepseek-web", "deepseek_web", "dsweb", "deepseek-web-login",
                   "deepseek网页版", "deepseek-网页版"):
            return True
        return raw in _ALIAS_TO_MODEL

    def list_models(self) -> list[dict]:
        rows = deepseek_web_model_list()
        for r in rows:
            r["active"] = r["id"] == self.model_choice
            r["loaded"] = self.token_present()
        return rows

    def model_info(self, model: str) -> Optional[dict]:
        if not self.owns_model(model):
            return None
        st = self.status()
        info = web_model_info(model or self.model_choice)
        return {"id": info["id"], "provider": self.name, "type": self.provider_type, "plan_mode": "remote",
                "n_ctx": st.get("context_length"), "block_count": 0, "context_length": st.get("context_length"),
                "status": st}

    # ------------------------------------------------------------ 鉴权 / 状态
    def _token(self) -> str:
        return resolve_token(self.cfg, base_dir=self.base_dir)

    def token_present(self) -> bool:
        return bool(self._token())

    def pow_available(self) -> dict:
        node = pow_mod._node_bin(self.cfg.get("node_bin"))
        wasm = Path(str(self.cfg.get("wasm_path") or pow_mod.wasm_path_default()))
        return {"node": bool(node), "node_bin": node or "", "wasm": wasm.is_file(),
                "python_fallback": True, "solver": (self.cfg.get("pow_solver") or "auto")}

    def status(self) -> dict:
        pow_info = self.pow_available()
        return {
            "name": self.name, "type": self.provider_type, "model_id": self.model_id,
            "model": self.model_choice, "model_label": web_model_info(self.model_choice)["label"],
            "thinking": bool(web_model_info(self.model_choice)["thinking"]),
            "base_url": self.base_url, "logged_in": self.token_present(), "available": self.token_present(),
            "loaded": self._last_ok_at is not None,
            "state": "ready" if self._last_ok_at else ("token_set" if self.token_present() else "need_token"),
            "last_error": self._last_error, "last_ok_at": self._last_ok_at,
            "pow": pow_info, "stats": dict(self._stats),
            "models": [m["id"] for m in WEB_MODELS],
            "usage_note": "非官方网页接口，复用网页登录态 userToken；请遵守 DeepSeek 服务条款，避免高频请求。",
        }

    # ------------------------------------------------------------ HTTP
    def _headers(self, *, token: Optional[str] = None, accept: str = "application/json, text/plain, */*",
                 pow_header: Optional[str] = None, extra: Optional[dict] = None) -> dict:
        headers = {
            "User-Agent": str(self.cfg.get("user_agent") or DEFAULT_UA),
            "Accept": accept,
            "Accept-Language": str(self.cfg.get("accept_language") or "zh-CN,zh;q=0.9,en;q=0.8"),
            "Content-Type": "application/json",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/",
            "x-client-platform": "web",
            "x-client-version": str(self.cfg.get("client_version") or DEFAULT_CLIENT_VERSION),
        }
        tok = token if token is not None else self._token()
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        if self.cfg.get("cookie"):
            headers["Cookie"] = str(self.cfg["cookie"])
        for k, v in (self.cfg.get("headers") or {}).items():
            headers[str(k)] = str(v)
        for k, v in (extra or {}).items():
            headers[str(k)] = str(v)
        if pow_header:
            headers["x-ds-pow-response"] = pow_header
        return headers

    def _open(self, method: str, path: str, *, body: Optional[dict] = None,
              headers: Optional[dict] = None, timeout: Optional[float] = None):
        # 出站前过一遍 netguard：代理不可达就拒绝发出，避免从真实 IP 直连把网页通道踢下线
        try:
            from ..netguard import guard as _netguard

            _netguard()
        except RuntimeError as exc:
            raise BackendUnavailable(f"出站网络加固拦截：{exc}") from exc
        url = path if path.startswith("http") else self.base_url + path
        data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        to = self.timeout if timeout is None else timeout
        try:
            if self._transport is not None:
                return self._transport(req, to)
            return urllib.request.urlopen(req, timeout=to)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:200]
            except Exception:
                pass
            if exc.code in (401, 403):
                raise BackendUnavailable(
                    f"DeepSeek 网页版鉴权失败（HTTP {exc.code}）：userToken 可能已过期或无效。"
                    "请重新登录 chat.deepseek.com，在浏览器开发者工具 Application → Local Storage → "
                    "chat.deepseek.com → userToken 复制新值，并运行 amika-ng dsweb token <userToken>") from exc
            if exc.code == 429:
                raise BackendUnavailable(f"DeepSeek 网页版限流（HTTP 429）：{detail}") from exc
            raise BackendUnavailable(f"DeepSeek 网页版请求失败（HTTP {exc.code}）：{detail}") from exc
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError) as exc:
            # 网络抖动/连接被掐（常见 SSL UNEXPECTED_EOF）重试一次，仍失败再上报
            time.sleep(1.2)
            try:
                if self._transport is not None:
                    return self._transport(req, to)
                return urllib.request.urlopen(req, timeout=to)
            except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError) as exc2:
                raise BackendUnavailable(
                    f"DeepSeek 网页版网络错误（已重试）：{type(exc2).__name__}: {exc2}") from exc2
            except urllib.error.HTTPError:
                raise

    @staticmethod
    def _envelope_error(obj: dict) -> Optional[str]:
        if not isinstance(obj, dict):
            return "响应不是 JSON 对象"
        code = obj.get("code", 0)
        if code not in (0, "0", None):
            msg = obj.get("msg") or obj.get("message") or ""
            if str(code) in ("40003",) or "INVALID_TOKEN" in str(msg).upper():
                return ("登录态已失效（code=40003 INVALID_TOKEN）：请在浏览器重新登录 "
                        "chat.deepseek.com，再把新令牌写回 providers['deepseek-web'].token")
            return f"code={code} msg={msg}".strip()
        data = obj.get("data") if isinstance(obj.get("data"), dict) else {}
        biz_code = data.get("biz_code", 0)
        if biz_code not in (0, "0", None):
            return f"biz_code={biz_code} biz_msg={data.get('biz_msg') or ''}".strip()
        return None

    def _api_post_json(self, path: str, body: dict, *, timeout: Optional[float] = None,
                       pow_header: Optional[str] = None) -> dict:
        headers = self._headers(pow_header=pow_header)
        resp = self._open("POST", path, body=body, headers=headers, timeout=timeout)
        try:
            raw = resp.read().decode("utf-8", errors="replace")
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
        try:
            obj = json.loads(raw)
        except ValueError as exc:
            raise BackendUnavailable(f"DeepSeek 网页版返回非 JSON（{path}）：{raw[:160]}") from exc
        err = self._envelope_error(obj)
        if err:
            raise BackendUnavailable(f"DeepSeek 网页版业务错误（{path}）：{err}")
        return obj

    # ------------------------------------------------------------ 接口步骤
    def create_session(self) -> str:
        obj = self._api_post_json("/api/v0/chat_session/create", {})
        biz = ((obj.get("data") or {}).get("biz_data") or {})
        sid = str((biz.get("chat_session") or {}).get("id") or biz.get("id") or biz.get("chat_session_id") or "")
        if not sid:
            raise BackendUnavailable(f"DeepSeek 网页版创建会话失败：{json.dumps(obj, ensure_ascii=False)[:200]}")
        self._stats["sessions"] += 1
        return sid

    def delete_session(self, session_id: str) -> None:
        """删掉本次临时会话。

        原来这里 except: pass —— 删除失败完全无声，结果就是内部任务提示词
        以「T236阶段晋级闸门」这种标题永久留在老板的 DeepSeek 账号里。
        现在失败重试一次，并把失败写进 stats，交给上层（egress_guard）清理。
        """
        if not session_id:
            return
        last = ""
        for attempt in range(2):
            try:
                self._api_post_json("/api/v0/chat_session/delete", {"chat_session_id": session_id}, timeout=20)
                self._stats["deleted"] = int(self._stats.get("deleted", 0)) + 1
                return
            except Exception as exc:  # noqa: BLE001
                last = f"{type(exc).__name__}: {exc}"
                time.sleep(0.8)
        self._stats["delete_failed"] = int(self._stats.get("delete_failed", 0)) + 1
        self._stats["last_delete_error"] = last[:200]
        try:
            log_path = Path(str(self.cfg.get("delete_log") or "data/deepseek_delete.log"))
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\t{session_id}\t{last}\n")
        except Exception:  # noqa: BLE001
            pass

    def fetch_pow_challenge(self, target_path: str = "/api/v0/chat/completion") -> dict:
        obj = self._api_post_json("/api/v0/chat/create_pow_challenge", {"target_path": target_path}, timeout=30)
        biz = ((obj.get("data") or {}).get("biz_data") or {})
        ch = biz.get("challenge")
        if not isinstance(ch, dict) or not ch.get("challenge") or not ch.get("salt"):
            raise BackendUnavailable(f"DeepSeek PoW challenge 缺失：{json.dumps(obj, ensure_ascii=False)[:200]}")
        return ch

    def make_pow_header(self, target_path: str = "/api/v0/chat/completion") -> str:
        ch = self.fetch_pow_challenge(target_path)
        answer = pow_mod.solve_pow(
            ch, solver=str(self.cfg.get("pow_solver") or "auto"),
            node_bin=self.cfg.get("node_bin"), wasm_path=self.cfg.get("wasm_path"),
            python_time_limit=float(self.cfg.get("pow_python_time_limit_s") or 20.0),
        )
        payload = pow_mod.build_pow_payload(ch, answer, target_path)
        return base64.b64encode(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).decode("ascii")

    def _completion(self, session_id: str, prompt: str, *, thinking_enabled: bool,
                    on_text=None, on_thinking=None) -> dict:
        pow_header = self.make_pow_header("/api/v0/chat/completion")
        headers = self._headers(accept="text/event-stream", pow_header=pow_header,
                                extra={"Referer": f"{self.base_url}/a/chat/s/{session_id}"})
        body = {
            "chat_session_id": session_id,
            "parent_message_id": None,
            "prompt": prompt,
            "ref_file_ids": [],
            "thinking_enabled": bool(thinking_enabled),
            "search_enabled": bool(self.search_enabled),
            "model_type": "default",
            "action": None,
            "preempt": False,
        }
        resp = self._open("POST", "/api/v0/chat/completion", body=body, headers=headers, timeout=self.timeout)
        collector = _SseCollector()
        ctype = ""
        try:
            hdrs = getattr(resp, "headers", None)
            if hdrs is not None:
                ctype = str(hdrs.get("Content-Type") or hdrs.get("content-type") or "")
        except Exception:
            ctype = ""
        sent_text = 0
        sent_think = 0
        try:
            event_name = ""
            data_lines: list[str] = []
            raw_bytes = getattr(resp, "read", None)

            def flush(data: str) -> None:
                nonlocal sent_text, sent_think
                if not data:
                    return
                if data.strip() == "[DONE]":
                    return
                try:
                    obj = json.loads(data)
                except ValueError:
                    return
                collector.handle(obj, event_name)
                now_text = collector.text()
                if on_text is not None and len(now_text) > sent_text:
                    on_text(now_text[sent_text:])
                sent_text = len(now_text)
                now_think = collector.thinking()
                if on_thinking is not None and len(now_think) > sent_think:
                    on_thinking(now_think[sent_think:])
                sent_think = len(now_think)

            # 逐行读取（兼容普通 SSE 与测试用 BytesIO）
            if hasattr(resp, "__iter__"):
                for raw in resp:
                    line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
                    line = line.rstrip("\r\n")
                    if line == "":
                        flush("\n".join(data_lines).strip())
                        data_lines = []
                        event_name = ""
                    elif line.startswith(":"):
                        continue
                    elif line.startswith("event:"):
                        flush("\n".join(data_lines).strip())
                        data_lines = []
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].strip())
                flush("\n".join(data_lines).strip())
            elif callable(raw_bytes):
                raw_text = raw_bytes().decode("utf-8", errors="replace")
                if "text/event-stream" not in ctype.lower():
                    # 可能是业务错误 JSON
                    try:
                        obj = json.loads(raw_text)
                    except ValueError:
                        raise BackendUnavailable(f"DeepSeek 网页版返回非 SSE 内容：{raw_text[:200]}")
                    err = self._envelope_error(obj)
                    if err:
                        raise BackendUnavailable(f"DeepSeek 网页版业务错误：{err}")
                    raise BackendUnavailable(f"DeepSeek 网页版返回非流式响应：{raw_text[:200]}")
                for line in raw_text.splitlines():
                    line = line.rstrip("\r")
                    if line == "":
                        flush("\n".join(data_lines).strip())
                        data_lines = []
                        event_name = ""
                    elif line.startswith("event:"):
                        flush("\n".join(data_lines).strip())
                        data_lines = []
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        data_lines.append(line[5:].strip())
                flush("\n".join(data_lines).strip())
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()
        if collector.error:
            self._stats["errors"] += 1
            raise BackendUnavailable(f"DeepSeek 网页版生成出错：{collector.error}")
        text = collector.text().strip()
        if not text:
            self._stats["errors"] += 1
            raise BackendUnavailable("DeepSeek 网页版返回了空回答（可能是风控/限流/协议变更）")
        # 防御：深度思考模式下偶发把对话上下文当正文回显（"用户 assistant 用户 ..."），
        # 这种长度爆炸、角色标签刷屏的文本不能直接交给用户。
        role_noise = text.count("assistant") + text.count("\u7528\u6237") + text.count("\u52a9\u624b")
        if len(text) > 20000 or (len(text) > 600 and role_noise > 20):
            self._stats["errors"] += 1
            raise BackendUnavailable(
                "DeepSeek 网页版返回异常（疑似回显了对话上下文，%d 字符），请重试或改用快速模式" % len(text))
        return {"text": text, "thinking": collector.thinking(),
                "finish_reason": collector.finish_reason or "stop", "status": collector.status,
                "token_usage": collector.token_usage, "response_message_id": collector.response_message_id}

    # ------------------------------------------------------------ 对外统一接口
    def _resolve_thinking(self, model: object) -> tuple[str, bool]:
        if model:
            info = web_model_info(model)
            return info["id"], bool(info["thinking"])
        mid = self.model_choice
        info = web_model_info(mid)
        thinking = bool(info["thinking"])
        if "thinking_enabled" in self.cfg:
            thinking = bool(self.cfg["thinking_enabled"])
        return mid, thinking

    def chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
             temperature: Optional[float] = None, tools: Optional[list] = None, **_: object) -> ChatResult:
        del tools, max_tokens, temperature
        self._ensure_token(auto=True)
        prompt = flatten_messages_for_web(messages)
        if not prompt:
            raise BackendError("DeepSeek 网页版请求内容为空")
        model_id, thinking = self._resolve_thinking(model)
        self._stats["requests"] += 1
        started = time.time()
        sid = ""
        try:
            try:
                sid = self.create_session()
                out = self._completion(sid, prompt, thinking_enabled=thinking)
            except BackendUnavailable as exc:
                # 登录态被踢 → 自动续登一次再重试（只重试一次，避免打转）
                if _is_auth_problem(str(exc)) and self._ensure_token(auto=True, force=True):
                    if sid and self.auto_delete:
                        self.delete_session(sid)
                    sid = self.create_session()
                    out = self._completion(sid, prompt, thinking_enabled=thinking)
                else:
                    raise
        except BackendUnavailable as exc:
            self._last_error = str(exc)
            raise
        finally:
            if sid and self.auto_delete:
                self.delete_session(sid)
        self._last_ok_at = time.time()
        self._last_error = None
        text = out["text"]
        usage = {"prompt_tokens": max(1, len(prompt) // 3), "completion_tokens": max(1, len(text) // 3),
                 "total_tokens": max(1, len(prompt) // 3) + max(1, len(text) // 3)}
        raw = {
            "provider": "deepseek_web", "model": model_id, "thinking_enabled": thinking,
            "thinking": out.get("thinking") or "", "finish_reason": out.get("finish_reason"),
            "status": out.get("status"), "token_usage": out.get("token_usage"),
            "response_message_id": out.get("response_message_id"),
            "latency_ms": (time.time() - started) * 1000.0,
            "official_api": False,
        }
        return ChatResult(content=text, finish_reason=str(out.get("finish_reason") or "stop"),
                          usage=usage, model=model_id, raw=raw)

    def stream_chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
                    temperature: Optional[float] = None, tools: Optional[list] = None, **_: object) -> Iterator[StreamChunk]:
        del tools, max_tokens, temperature
        self._ensure_token(auto=True)
        prompt = flatten_messages_for_web(messages)
        model_id, thinking = self._resolve_thinking(model)
        self._stats["requests"] += 1
        sid = ""
        try:
            try:
                sid = self.create_session()
                out = self._completion(sid, prompt, thinking_enabled=thinking)
            except BackendUnavailable as exc:
                if _is_auth_problem(str(exc)) and self._ensure_token(auto=True, force=True):
                    if sid and self.auto_delete:
                        self.delete_session(sid)
                    sid = self.create_session()
                    out = self._completion(sid, prompt, thinking_enabled=thinking)
                else:
                    raise
            # 为保持接口简单，流式基于完整聚合后分块输出；同时保留 thinking 在 raw/最终块不可见。
            text = out["text"]
            for i in range(0, len(text), 12):
                yield StreamChunk(delta=text[i:i + 12], done=False, model=model_id)
            yield StreamChunk(delta="", done=True, finish_reason=str(out.get("finish_reason") or "stop"),
                              usage={"prompt_tokens": max(1, len(prompt) // 3),
                                     "completion_tokens": max(1, len(text) // 3),
                                     "total_tokens": max(1, len(prompt) // 3) + max(1, len(text) // 3)},
                              model=model_id)
            self._last_ok_at = time.time()
            self._last_error = None
        finally:
            if sid and self.auto_delete:
                self.delete_session(sid)

    def close(self) -> None:
        return None