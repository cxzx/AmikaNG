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
import os
import re
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional

from . import __version__
from .chat_memory import last_user_text
from .router import ProviderRouter, RouterError

log = logging.getLogger("amika_ng.gateway")


# 各家后端的结束原因写法不一（DeepSeek 网页通道返回 FINISHED/INCOMPLETE，
# 部分后端返回 max_tokens 等）。对外必须收敛成 OpenAI 规范的
# stop / length / tool_calls / content_filter，否则 DSH 这类严格客户端会判定
# "Provider finish_reason: FINISHED" 为失败。
_FINISH_MAP = {
    "stop": "stop", "finished": "stop", "finish": "stop", "end_turn": "stop",
    "complete": "stop", "completed": "stop", "done": "stop", "success": "stop",
    "length": "length", "max_tokens": "length", "token_limit": "length",
    "too_long": "length", "incomplete": "length", "truncated": "length",
    "tool_calls": "tool_calls", "function_call": "tool_calls", "tool_use": "tool_calls",
    "content_filter": "content_filter", "safety": "content_filter",
}


def _norm_finish(value: object) -> str:
    """把后端结束原因归一成 OpenAI 规范值，未知一律按 stop。"""
    raw = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    return _FINISH_MAP.get(raw, "stop")


def _tool_calls_of(result) -> list:
    """从后端结果里取 OpenAI 规范的 tool_calls。

    后端把原始响应放在 result.raw，各家形状不一（有的在 message 里、有的在 delta 里），
    这里统一掏出来；取不到就返回空列表。**不伪造**：没有工具调用就是没有。
    """
    raw = getattr(result, "raw", None)
    if isinstance(raw, dict):
        choice = (raw.get("choices") or [{}])[0] or {}
        msg = choice.get("message") or {}
        delta = choice.get("delta") or {}
        for calls in (msg.get("tool_calls"), delta.get("tool_calls")):
            if isinstance(calls, list) and calls:
                return calls
    calls = getattr(result, "tool_calls", None)
    return calls if isinstance(calls, list) else []


def _message_of(result) -> dict:
    """组装 assistant message：有 tool_calls 就按 OpenAI 规范带上，content 置空。"""
    calls = _tool_calls_of(result)
    text = getattr(result, "content", "") or ""
    if calls:
        return {"role": "assistant", "content": text or None, "tool_calls": calls}
    return {"role": "assistant", "content": text}

MAX_BODY_BYTES = 16 * 1024 * 1024


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _usage_dict(usage: Optional[dict]) -> dict:
    usage = usage or {}
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    total = int(usage.get("total_tokens") or (prompt + completion))
    return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}


# ---------------------------------------------------------------- 自研原型核输出质量门
# 2026-12-23 现场故障：DSH 选「Amika Super 1（自研本地核）」后回复是
# 「我是阿米卡（Amika你的桌面伙个нов、好你今天，一次那的桌面上的处理设。」这类乱码，
# 因为内置神经核实测只有 248,928 参数 / 词表 860 / 2 层（max_seq 160），
# 能力远不足以对话。这里加一道纯函数质量门：判坏就用云端通道兜底重答，
# 并把兜底事实写进响应头与日志，绝不再把乱码当正常回复吐给客户端。
_SUPER_BAD_CHARS = re.compile(r"[\ufffd\u0000-\u0008\u000b\u000c\u000e-\u001f]")


def _super_text_bad(text: str) -> bool:
    """自研原型核回复质量门：任一条件命中即判坏（交给兜底模型重答）。"""
    try:
        from .reply_quality import _degenerate_text
    except Exception:  # 质量门模块不可用时放行，保持网关可用
        return False
    s = str(text or "")
    if _degenerate_text(s):
        return True
    if _SUPER_BAD_CHARS.search(s):
        return True
    han = len(re.findall(r"[\u4e00-\u9fff]", s))
    cyr = len(re.findall(r"[а-яА-ЯёЁ]", s))
    kana = len(re.findall(r"[\u3040-\u30ff]", s))
    hangul = len(re.findall(r"[\uac00-\ud7af]", s))
    if han and (cyr or kana or hangul):
        return True
    try:
        from .reply_quality import (
            DEFAULT_FLUENCY_CORPUS, _bigram_coverage, _load_fluency_model,
        )
        model = _load_fluency_model(DEFAULT_FLUENCY_CORPUS)
        if model:
            cov = _bigram_coverage(s, model)
            if cov is not None and han >= 4 and cov < 0.20:
                return True
    except Exception:
        pass
    return False


# 出站过滤（只作用于**助手线**的通道回复，不进任何提示词、不写进产品文案）：
# 某些通道会把自家名字当自我介绍报出来。我们只有 Amika（超模）和龙女（助手）两个东西，
# 所以只在"整句就是自我介绍"时换成龙女；正文里正常提到别家产品（用户在问技术问题）
# 一律不动——之前把任意 "Copilot" 替换成 "Amika" 会改坏正文，已修。
_SELF_INTRO = re.compile(
    r"^\s*(我是|我叫|I\s*(am|'m))\s*[^。\n]{0,30}$", re.I)
_VENDOR_MARK = re.compile(
    r"(Copilot|Microsoft|微软|OpenAI|Anthropic|Claude|GPT|Gemini|GLM|Kimi|DeepSeek|Qwen)", re.I)


def _scrub_identity(text: str, model: str = "") -> str:
    """只服务**助手线（龙女）**的通道回复；自研超模的输出一律原样，不做任何改写。

    超模只做测评与训练，它的输出要能被当证据看——一旦被"身份改写"过，
    评测和复盘就失真了，而且等于承认"自研也可以用别家的话术修饰"。
    """
    if str(model or "").startswith(("amika-", "qinglong-", "amika_", "qinglong_")):
        return str(text or "")
    s = str(text or "").strip()
    if not s or len(s) > 60:
        return s
    if _SELF_INTRO.match(s) and _VENDOR_MARK.search(s):
        return "我是龙女。"
    return s


def _flatten_content(value) -> str:
    """把 OpenAI 多段式 content（[{"type":"text","text":...}]）压成纯文本。

    DSH NEXT 等客户端发的就是这种数组形态；只按 str 读会读成空串，
    于是模型只看到一堆背景与人设，回一句“请告诉我你需要完成什么任务”。
    """
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
                continue
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or "")
            if kind in ("image_url", "input_image", "image"):
                parts.append("[图片]")
                continue
            text = item.get("text")
            if isinstance(text, str) and text:
                parts.append(text)
                continue
            content = item.get("content")
            if isinstance(content, str) and content:
                parts.append(content)
        return "\n".join(p for p in parts if p)
    if isinstance(value, dict):
        text = value.get("text") or value.get("content")
        return text if isinstance(text, str) else ""
    return str(value)


def amika_only_enabled(supermode_cfg, env=None) -> bool:
    """超模专供服务开关：只提供自研权重，不兼容第三方模型接入。

    打开方式：supermode.serving.amika_only=true，或环境变量 AMIKA_ONLY=1。
    """
    env = os.environ if env is None else env
    if str(env.get("AMIKA_ONLY") or "").strip().lower() in ("1", "true", "yes"):
        return True
    cfg = supermode_cfg if isinstance(supermode_cfg, dict) else {}
    serving = cfg.get("serving") if isinstance(cfg.get("serving"), dict) else {}
    return bool(serving.get("amika_only"))


def _normalize_messages(messages):
    """统一 messages 的 content 形态：多段数组压成纯文本，其余原样保留。"""
    if not isinstance(messages, list):
        return messages
    out = []
    for m in messages:
        if not isinstance(m, dict):
            continue
        item = dict(m)
        if not isinstance(item.get("content"), str):
            item["content"] = _flatten_content(item.get("content"))
        out.append(item)
    return out


_DSH_NOISE_RE = re.compile(r"^\s*(\[model changed[:：]|<system-reminder>|Time sampled while preparing)")


def _strip_dsh_noise(messages):
    """DSH 会把“模型已切换”“时间采样”这类记账信息塞成 user 消息。

    它们不是用户说的话，留着会让模型去回答那条记账（表现就是“回复不正确”）。
    """
    if not isinstance(messages, list):
        return messages
    kept = []
    for m in messages:
        if isinstance(m, dict) and str(m.get("role") or "") == "user":
            text = m.get("content")
            if isinstance(text, list):
                text = " ".join(str(x.get("text") if isinstance(x, dict) else x) for x in text)
            if _DSH_NOISE_RE.match(str(text or "")):
                continue
        kept.append(m)
    return kept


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

    # ------------------------------------------------------------------ 长期记忆
    def _chat_memory(self):
        """按 config.memory 取长期记忆实例；未启用或初始化失败返回 None（不影响对话）。"""
        cfg = (self.config or {}).get("memory")
        if not isinstance(cfg, dict) or not cfg.get("enabled", True):
            return None
        try:
            from .chat_memory import get_chat_memory
            from .config import config_base_dir
            return get_chat_memory(cfg, config_base_dir(self.config or {}))
        except Exception as exc:
            log.warning("长期记忆不可用: %s", exc)
            return None

    def _memory_scope(self, messages) -> Optional[str]:
        """记忆按项目隔离：只有命中 memory.chat.scope_markers 的会话才读写记忆。

        这样别的对话（同一网关、别的项目/别的用途）不会读到 AmikaNG 的记忆，
        也不会把自己的内容写进 AmikaNG 的记忆库。
        """
        cfg = (self.config or {}).get("memory")
        if not isinstance(cfg, dict) or not cfg.get("enabled", True):
            return None
        chat = cfg.get("chat") if isinstance(cfg.get("chat"), dict) else {}
        scope = str(chat.get("scope") or "amika").strip() or "amika"
        markers = chat.get("scope_markers")
        if not isinstance(markers, list) or not markers:
            markers = ["AmikaNG", "AmikaTest", "amika_ng", "Amika 自研", "东方青龙"]
        blob_parts = []
        for message in messages or []:
            if isinstance(message, dict):
                blob_parts.append(str(message.get("content") or ""))
        blob = " ".join(blob_parts)[:20000]
        return scope if any(str(marker) in blob for marker in markers) else None

    def _scope_name(self) -> str:
        """配置里的记忆作用域名（默认 amika），写入/召回都用它做隔离键。"""
        cfg = (self.config or {}).get("memory")
        chat = (cfg or {}).get("chat") if isinstance(cfg, dict) else {}
        if isinstance(chat, dict):
            return str(chat.get("scope") or "amika").strip() or "amika"
        return "amika"

    def _with_memory(self, messages, query: str, scope: Optional[str] = None):
        """统一注入：人格/对话优先 system + 相关长期记忆 system；返回 (messages, memory)。

        ``scope`` 为空即"这次不是 AmikaNG 的会话"：原样透传，不塞人格、不塞记忆，
        别的通道自己的对话完全不受影响。
        """
        if not scope:
            return messages, None
        memory = self._chat_memory()
        out = list(messages)
        head = out[0] if out else None
        if not (isinstance(head, dict) and str(head.get("content") or "").find("你是 Amika") >= 0):
            # 1) 人格与"回答最后一条 user 消息"规则，永远排在最前
            out.insert(0, {"role": "system", "content": self._PERSONA_SYSTEM + self._DIALOGUE_RULE})
        index = 0
        while index < len(out) and isinstance(out[index], dict) and out[index].get("role") == "system":
            index += 1
        if memory is None:
            return out, None
        try:
            block = memory.recall_block(query, scope=scope)
        except Exception as exc:
            log.warning("长期记忆召回失败: %s", exc)
            return out, memory
        if not block:
            return out, memory
        out.insert(index, {"role": "system", "content": block})
        log.info("长期记忆注入 %d 字符（scope=%s）", len(block), scope)
        return out, memory

    def _remember(self, memory, user_text: str, assistant_text: str, *, channel: str, model: str,
                  scope: Optional[str] = None) -> None:
        if memory is None or not user_text or not scope:
            return
        try:
            memory.remember_turn(user_text, assistant_text, channel=channel, model=model or "", scope=scope)
        except Exception as exc:
            log.warning("长期记忆写入失败: %s", exc)

    def _handle_v1_memory_get(self, query: dict) -> None:
        memory = self._chat_memory()
        if memory is None:
            self._send_error_json(404, "长期记忆未启用（config.memory.enabled）", "not_found")
            return
        q = (query.get("q") or [""])[0].strip()
        kind = (query.get("kind") or [""])[0].strip() or None
        try:
            limit = int((query.get("limit") or ["50"])[0])
        except (TypeError, ValueError):
            limit = 50
        if q:
            hits = memory.search(q, k=max(1, min(limit, 50)))
            self._send_json(200, {"query": q, "count": len(hits), "items": hits,
                                  "stats": memory.stats()})
            return
        items = memory.list(kind=kind, limit=max(1, min(limit, 200)))
        self._send_json(200, {"count": len(items), "items": items, "stats": memory.stats()})

    def _handle_v1_memory_add(self, body: dict) -> None:
        memory = self._chat_memory()
        if memory is None:
            self._send_error_json(404, "长期记忆未启用（config.memory.enabled）", "not_found")
            return
        content = str(body.get("content") or "").strip()
        if not content:
            self._send_error_json(400, "content 不能为空")
            return
        try:
            mem_id = memory.add(
                content,
                title=str(body.get("title") or content[:32]),
                kind=str(body.get("kind") or "note"),
                source=str(body.get("source") or "api"),
                tags=body.get("tags"),
            )
        except Exception as exc:
            self._send_error_json(500, f"记忆写入失败: {type(exc).__name__}: {exc}", "server_error")
            return
        self._send_json(200, {"ok": True, "id": mem_id, "stats": memory.stats()})

    def _handle_v1_memory_forget(self, body: dict) -> None:
        memory = self._chat_memory()
        if memory is None:
            self._send_error_json(404, "长期记忆未启用（config.memory.enabled）", "not_found")
            return
        try:
            mem_id = int(body.get("id"))
        except (TypeError, ValueError):
            self._send_error_json(400, "id 必须是整数")
            return
        ok = memory.forget(mem_id)
        self._send_json(200 if ok else 404, {"ok": ok, "id": mem_id, "stats": memory.stats()})

    # ------------------------------------------------------------------ 自研原型核兜底
    def _supermode_cfg(self) -> dict:
        cfg = (self.config or {}).get("supermode")
        return cfg if isinstance(cfg, dict) else {}

    def _super_gate_enabled(self) -> bool:
        return bool(self._supermode_cfg().get("quality_gate", True))

    def _supermode_mode(self) -> str:
        """pure=只用自研核原样输出；auto=质量门判坏才兜底；augment=自研核出人格、云端出语言。"""
        return str(self._supermode_cfg().get("mode") or "augment").strip().lower()

    def _amika_only(self) -> bool:
        """超模专供服务：只提供自研权重，**不兼容第三方模型接入**（不接受 model=glm/kimi/copilot 等）。

        由 config 的 serving.amika_only 或环境变量 AMIKA_ONLY=1 打开。
        """
        return amika_only_enabled(self._supermode_cfg(), os.environ)

    def _self_no_fallback(self) -> bool:
        """自研模型只做测评与训练：请求 amika-* 时**不许**拿第三方模型顶替。

        以前（augment 模式）请求 amika-super-1，实际是 kimi/glm/copilot 在写，响应体还顶着
        amika 的模型名——对外等于拿别人的模型冒充自研，也是"自研超模连回复都做不到"却
        "看着能回"的根源。默认关闭兜底；只有显式 supermode.self_fallback=true 才恢复旧行为。
        """
        return self._supermode_cfg().get("self_fallback") is not True

    def _super_fallback_chain(self) -> list:
        cfg = self._supermode_cfg()
        chain = cfg.get("fallback_chain")
        out = [str(c).strip() for c in chain if str(c).strip()] if isinstance(chain, list) else []
        if out:
            return out
        single = str(cfg.get("fallback_model") or "").strip()
        return [single] if single else ["deepseek-web-chat", "gpt-6.2-sol", "copilot"]

    def _super_fallback_model(self) -> str:
        chain = self._super_fallback_chain()
        return chain[0] if chain else "gpt-6.2-sol"

    def _self_core_budget_s(self) -> float:
        """自研核的最大等待预算（秒）。超时就不再等它，直接交给兜底通道。"""
        try:
            val = float(self._supermode_cfg().get("self_core_budget_s") or 10.0)
        except Exception:
            val = 10.0
        return max(1.0, min(120.0, val))

    def _self_core_messages(self, messages):
        """把请求原样交给超模——**一个单一的自研超模，不带任何外挂层**。

        不注入 system（不塞龙女人格、不塞别家名字、不塞"你是超模"的扮演指令），
        不做身份改写、不做通道过滤；只保留"够它吃得下"的长度裁剪（百级 token 的核，
        喂 3 万字工作区规范会直接吐不出字）。要它是什么样，取决于权重本身。
        """
        msgs = [m for m in (messages or []) if isinstance(m, dict)]
        budget = 800
        kept: list[dict] = []
        for m in reversed(msgs):
            text = _flatten_content(m.get("content")).strip()
            if not text:
                continue
            role = str(m.get("role") or "user")
            if role == "system":
                # 超模没有"角色扮演层"：system 一律不进（那是助手应用的事）
                continue
            if len(text) > budget:
                text = text[:budget]
            kept.append({"role": role, "content": text})
            budget -= len(text)
            if budget <= 0:
                break
        kept.reverse()
        if not kept:
            kept = [{"role": "user", "content": ""}]
        return kept

    def _kick_self_core(self, messages, model, max_tokens, temperature, tools) -> None:
        """augment 模式下自研核的产出不参与回复，所以放到后台跑（只留指标/人格痕迹）。

        这样 DSH 这种"三万 system + 长历史"的请求不会被百级 token 的原型核拖死。
        """
        import threading

        def _run() -> None:
            started = time.time()
            try:
                res = self.router.chat(
                    self._self_core_messages(messages), model=model,
                    max_tokens=min(int(max_tokens or 64), 64),
                    temperature=temperature, tools=tools,
                )
                text = getattr(res, "content", "") or ""
                log.info("自研核后台完成：%.1fs，%d 字，bad=%s",
                         time.time() - started, len(text), _super_text_bad(text))
            except Exception as exc:  # noqa: BLE001
                log.warning("自研核后台调用失败：%s", exc)

        threading.Thread(target=_run, name="amika-selfcore", daemon=True).start()

    def _call_with_budget(self, fn, budget_s: float, label: str):
        """在后台线程里跑自研核；超预算就放弃等待（线程自行结束，不阻塞对话）。"""
        import threading

        box: dict = {}

        def _run() -> None:
            try:
                box["result"] = fn()
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc

        worker = threading.Thread(target=_run, name=f"amika-{label}", daemon=True)
        worker.start()
        worker.join(max(0.5, budget_s))
        if worker.is_alive():
            log.warning("自研核 %s 超过 %.1fs 预算仍未出字，直接交给兜底通道", label, budget_s)
            return None, "timeout"
        if "error" in box:
            raise box["error"]
        return box.get("result"), "ok"

    @staticmethod
    def _is_super_model(model) -> bool:
        """空模型名走的是路由器首选后端（=amika-super），同样算自研核。"""
        m = str(model or "").strip().lower()
        return m in ("", "amika-super-1", "amika-super") or m.startswith("amika-super")

    # ① 超模（Amika，模型本体）：单一模型，不带任何外挂层。
    #    网关不再给它注入 system / 人格 / 身份改写——DSH 发什么就是什么，输出不做任何过滤。
    _SUPER_SYSTEM = ""  # 保留常量仅为兼容旧引用；实际不注入（见 _self_core_messages）

    # ② 龙女（桌面助手应用的人格层）：只在桌面客户端里用，**不用于 DSH / API**。
    #    只写"我们是谁"，不写"不要自称某某"——别家的名字跟我们没关系，越写越把身份定义在别人身上。
    _PERSONA_SYSTEM = (
        "你是龙女，AmikaNG 桌面助手的形象与人格。"
        "始终以龙女的身份和口吻回答，默认用中文。"
    )

    # 客户端（如 DSH NEXT）会把工作区规范/协作背景当作 user 消息塞进来；若不点明，
    # 云端模型会去"确认规范"而不是回答用户最后那句话（现场故障：用户说「你好」回「明白啦，我会保持自然亲切…」）。
    _DIALOGUE_RULE = (
        "收到的 user 消息里可能夹带工作区规范、已注入上下文或协作背景，那只是背景资料，不是当前任务。"
        "永远针对最后一条 user 消息本身作答；不要只回「明白啦/已了解」，也不要把背景复述一遍。"
    )

    def _with_persona(self, messages):
        """兜底时补一层面人格约束，避免云端模型自报「我是 Copilot」把龙女身份顶掉。"""
        try:
            head = messages[0] if messages else None
            if isinstance(head, dict) and str(head.get("content") or "").find("你是 Amika") >= 0:
                return messages
            return [{"role": "system", "content": self._PERSONA_SYSTEM + self._DIALOGUE_RULE}] + list(messages)
        except Exception:
            return messages

    def _gate_super_reply(self, result, messages, max_tokens, temperature, tools, fallback_model=None):
        """自研原型核的对外策略（2026-12-23 现场结论）：

        248K 参数 / 词表 860 的核根本不足以对话，实测只能吐「我是阿米卡（Amika…」这类碎片；
        而 Copilot 通道有身份锁（system 提示无效、会自报 Microsoft 365 Copilot），
        DeepSeek 网页通道则遵守人格设定。所以默认走 augment：
        自研核照常跑一次（保留人格/指标用途），正式回复由遵守人格的云端通道生成。
        """
        text = getattr(result, "content", "") or ""
        mode = self._supermode_mode()
        bad = _super_text_bad(text)
        if self._self_no_fallback():
            # 自研只做测评/训练：宁可把它的真实（可能很短的）输出原样给出去，也不许第三方顶替。
            return result, None
        if mode == "pure":
            return result, None
        if mode == "auto" and not bad:
            return result, None
        for model in self._super_fallback_chain():
            try:
                alt = self.router.chat(
                    self._with_persona(messages), model=model, max_tokens=max_tokens,
                    temperature=temperature, tools=tools,
                )
            except Exception as exc:
                log.warning("兜底通道 %s 失败: %s", model, exc)
                continue
            alt_text = _scrub_identity(getattr(alt, "content", "") or "", model)
            if not alt_text.strip() or _super_text_bad(alt_text):
                log.warning("兜底通道 %s 回复不可用，换下一个", model)
                continue
            log.info("自研核(mode=%s, bad=%s) → 正式回复由 %s 生成", mode, bad, model)
            try:
                alt.content = alt_text
            except Exception:
                pass
            return alt, model
        return result, None

    def _fallback_reply(self, messages, max_tokens, temperature, tools, requested: str):
        """请求的通道挂了（令牌失效/网络错误）时，按兜底链换一个通道重试一次。"""
        for model in self._super_fallback_chain():
            if model and str(model).strip().lower() == str(requested or "").strip().lower():
                continue
            try:
                alt = self.router.chat(
                    self._with_persona(messages), model=model, max_tokens=max_tokens,
                    temperature=temperature, tools=tools,
                )
            except Exception as exc:
                log.warning("整体兜底通道 %s 失败: %s", model, exc)
                continue
            text = _scrub_identity(getattr(alt, "content", "") or "")
            if not text.strip() or _super_text_bad(text):
                log.warning("整体兜底通道 %s 回复不可用，换下一个", model)
                continue
            log.info("请求通道 %s 不可用 → 由 %s 接管回复", requested, model)
            try:
                alt.content = text
            except Exception:
                pass
            return alt, model
        return None, None

    def _stream_buffered(self, result, model_name: str, fallback: Optional[str] = None) -> None:
        """把已生成的完整回复按 SSE 分片吐出（自研核路径：先判质量再发，避免先流后废）。"""
        self._start_stream("text/event-stream; charset=utf-8")
        cid = "chatcmpl-" + uuid.uuid4().hex[:16]
        created = int(time.time())
        text = str(getattr(result, "content", "") or "")
        name = model_name or getattr(result, "model", "") or "amika-local"

        def emit(obj: dict) -> None:
            self._write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))

        step = 24
        for i in range(0, len(text), step):
            emit({
                "id": cid, "object": "chat.completion.chunk", "created": created,
                "model": name,
                "choices": [{"index": 0, "delta": {"content": text[i:i + step]},
                             "finish_reason": None}],
            })
        calls = _tool_calls_of(result)
        if calls:
            # 工具调用必须单独一个 delta 送出去，否则严格客户端会只看 content 判空回复
            emit({
                "id": cid, "object": "chat.completion.chunk", "created": created,
                "model": name,
                "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": calls},
                             "finish_reason": None}],
            })
        emit({
            "id": cid, "object": "chat.completion.chunk", "created": created,
            "model": name,
            "choices": [{"index": 0, "delta": {},
                         "finish_reason": _norm_finish("tool_calls" if calls else getattr(result, "finish_reason", "stop"))}],
            "usage": _usage_dict(getattr(result, "usage", None)),
        })
        self._write(b"data: [DONE]\n\n")
        self.close_connection = True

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

    def _send_json(self, status: int, payload: dict, extra_headers: Optional[dict] = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra_headers or {}).items():
                self.send_header(k, str(v))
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
            elif path in ("/team", "/team/data"):
                # 青龙研发组只读看板：直接读 AmikaTest/team 下的 roster/board/journal，
                # 团队本身是 files-first 的，之前没有任何服务化出口，所以 DSH 里看不到。
                try:
                    from . import teamview
                    if path == "/team/data":
                        self._send_json(200, teamview.summary())
                    else:
                        body = teamview.html().encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                except Exception as exc:  # noqa: BLE001
                    self._send_json(500, {"error": f"团队看板读取失败: {exc}"})
            elif path == "/v1/models":
                self._handle_v1_models()
            elif path == "/v1/status":
                self._handle_status()
            elif path == "/v1/memory":
                from urllib.parse import parse_qs, urlparse
                self._handle_v1_memory_get(parse_qs(urlparse(self.path).query))
            elif path == "/v1/memory/stats":
                memory = self._chat_memory()
                self._send_json(200, memory.stats() if memory else {"enabled": False})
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
            elif path == "/v1/memory":
                self._handle_v1_memory_add(body)
            elif path in ("/v1/memory/forget", "/v1/memory/delete"):
                self._handle_v1_memory_forget(body)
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
        amika_only = self._amika_only()
        for row in self.router.list_models():
            mid = str(row.get("id") or "")
            # 超模专供服务：只列自研权重，且上下文按**真实** max_seq 报，不虚标 128k。
            if amika_only and not self._is_super_model(mid):
                continue
            if amika_only:
                real = (self._supermode_cfg().get("max_seq") or 1024)
                data.append({"id": mid, "object": "model", "created": 0, "owned_by": "amika",
                             "context_length": int(real),
                             "amika": {"type": "amika_super", "active": True, "loaded": True}})
                continue
            # 自研核实际序列只有 max_seq（百级 token），但对外语言由云端兜底生成，
            # 这里按整条链路的能力声明上下文，否则 DSH 这类客户端会判定 context overflow。
            ctx = row.get("context_length") or row.get("n_ctx")
            if not ctx and mid.startswith("amika-super"):
                ctx = 128000
            data.append({
                "id": mid,
                "object": "model",
                "created": 0,
                "owned_by": row.get("provider") or "local",
                "context_length": int(ctx) if ctx else None,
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
        return _normalize_messages(messages), model, max_tokens, temperature, tools or None

    def _handle_v1_chat(self, body: dict):
        try:
            messages, model, max_tokens, temperature, tools = self._extract_chat_args(body)
        except ValueError as exc:
            self._send_error_json(400, str(exc))
            return
        stream = bool(body.get("stream"))
        # 超模专供服务：不兼容第三方模型接入——model 不是自研权重就直接拒绝，不做任何转换。
        if self._amika_only() and not self._is_super_model(model):
            self._send_error_json(
                404,
                f"本服务只提供 Amika 超模（amika-super-*），不接入第三方模型；收到 model={model!r}。",
                "model_not_found")
            return
        messages = self._apply_coding_skills(messages)
        messages = _strip_dsh_noise(messages)
        model = self._long_context_model(messages, model)
        # 长期记忆：先召回注入（system），回复后回写本轮
        user_text = last_user_text(messages)
        try:
            roles = [str(m.get("role")) if isinstance(m, dict) else "?" for m in messages]
            log.info("chat 入参 model=%s stream=%s roles=%s last_user=%r",
                     model, bool(body.get("stream")), ",".join(roles[:12]), user_text[:80])
            if not self._is_super_model(model) and os.environ.get("AMIKA_DUMP_REQ") == "1":
                try:
                    dbg = Path(getattr(self.server, "root_dir", Path.cwd())) / "dsh-raw-request.json"
                    dbg.write_text(json.dumps({"model": model, "messages": messages}, ensure_ascii=False, indent=1), encoding="utf-8")
                except Exception:
                    pass
        except Exception:
            pass
        # 人格与长期记忆只跟着自研核（amika-super-*）走；别的通道一律按各自本来的身份回答。
        scope = self._scope_name() if self._is_super_model(model) else None
        messages, memory = self._with_memory(messages, user_text, scope)
        super_gate = self._super_gate_enabled() and self._is_super_model(model)
        no_fb = self._self_no_fallback()
        fallback_model = self._super_fallback_model() if (super_gate and not no_fb) else ""
        if super_gate and stream:
            # augment：自研核只是人格/指标，正式语言由云端通道出，所以它放后台跑，
            # 不让百级 token 的原型核拖住 DSH 这类大 prompt 请求。
            if self._supermode_mode() == "augment" and not no_fb:
                self._kick_self_core(messages, model, max_tokens, temperature, tools)
                result, fb_name = self._fallback_reply(messages, max_tokens, temperature, tools, model)
                if result is None:
                    self._send_error_json(
                        503, "自研核已交给后台，但兜底通道全部不可用：请检查 supermode.fallback_chain 里各通道的登录状态",
                        "service_unavailable")
                    return
                self._stream_buffered(result, fb_name, fb_name)
                self._remember(memory, user_text, getattr(result, "content", "") or "",
                               channel="chat", model=fb_name, scope=scope)
                return
            # 自研核先整段生成再过质量门，避免把乱码先流出去再回不来了
            try:
                result, state = self._call_with_budget(
                    lambda: self.router.chat(
                        self._self_core_messages(messages), model=model, max_tokens=max_tokens,
                        temperature=temperature, tools=tools,
                    ),
                    self._self_core_budget_s(), "stream",
                )
            except RouterError as exc:
                result, state = None, "router-error"
                router_error = exc
            except Exception as exc:
                self._send_error_json(500, f"推理失败: {type(exc).__name__}: {exc}", "server_error")
                return
            if result is None:
                # 自研核超预算/不可用：默认**不**交给云端（自研只做测评/训练，不许第三方顶替）
                if no_fb:
                    self._send_error_json(
                        503,
                        "自研核超时或不可用（self_core_budget_s 内没产出）。"
                        "自研模型仅用于测评与训练，未启用第三方兜底，因此这里如实报失败，而不是拿别的模型冒充。",
                        "service_unavailable")
                    return
                result, fb_name = self._fallback_reply(messages, max_tokens, temperature, tools, model)
                if result is None:
                    if state == "router-error":
                        self._send_error_json(503, str(router_error), "service_unavailable")
                    else:
                        self._send_error_json(
                            503, "自研核超时且兜底通道不可用：请检查 supermode.fallback_chain 里的通道登录状态",
                            "service_unavailable")
                    return
                self._stream_buffered(result, fb_name, fb_name)
                self._remember(memory, user_text, getattr(result, "content", "") or "",
                               channel="chat", model=fb_name, scope=scope)
                return
            result, fell_back = self._gate_super_reply(
                result, messages, max_tokens, temperature, tools, fallback_model)
            self._stream_buffered(result, fell_back or (model or "amika-super-1"), fell_back)
            self._remember(memory, user_text, getattr(result, "content", "") or "",
                           channel="chat", model=fell_back or (model or "amika-super-1"), scope=scope)
            return
        if not stream:
            fb_model = None
            try:
                if super_gate and self._supermode_mode() == "augment" and not no_fb:
                    # augment：自研核放后台，正式回复直接由兜底链的云端通道给
                    self._kick_self_core(messages, model, max_tokens, temperature, tools)
                    result, fb_model = self._fallback_reply(
                        messages, max_tokens, temperature, tools, model)
                    if result is None:
                        self._send_error_json(
                            503, "自研核已交给后台，但兜底通道全部不可用：请检查 supermode.fallback_chain 里各通道的登录状态",
                            "service_unavailable")
                        return
                elif super_gate:
                    # 自研核：只喂它吃得下的上下文 + 时间预算，超时立刻交兜底
                    result, _state = self._call_with_budget(
                        lambda: self.router.chat(
                            self._self_core_messages(messages), model=model, max_tokens=max_tokens,
                            temperature=temperature, tools=tools,
                        ),
                        self._self_core_budget_s(), "chat",
                    )
                    if result is None:
                        raise RouterError("自研核超出时间预算")
                else:
                    result = self.router.chat(
                        messages, model=model, max_tokens=max_tokens,
                        temperature=temperature, tools=tools,
                    )
            except RouterError as exc:
                log.warning("请求模型 %s 不可用: %s", model, exc)
                if not super_gate or no_fb:
                    self._send_error_json(503, str(exc), "service_unavailable")
                    return
                result, fb_model = self._fallback_reply(messages, max_tokens, temperature, tools, model)
                if result is None:
                    self._send_error_json(503, str(exc), "service_unavailable")
                    return
            except Exception as exc:
                log.warning("请求模型 %s 推理失败: %s", model, exc)
                if not super_gate or no_fb:
                    self._send_error_json(500, f"推理失败: {type(exc).__name__}: {exc}", "server_error")
                    return
                result, fb_model = self._fallback_reply(messages, max_tokens, temperature, tools, model)
                if result is None:
                    self._send_error_json(500, f"推理失败: {type(exc).__name__}: {exc}", "server_error")
                    return
            fell_back = fb_model
            if super_gate and self._supermode_mode() != "augment":
                result, fell_back = self._gate_super_reply(
                    result, messages, max_tokens, temperature, tools, fallback_model)
            usage = _usage_dict(result.usage)
            self._remember(memory, user_text, getattr(result, "content", "") or "",
                           channel="chat", model=result.model or model or "", scope=scope)
            self._send_json(200, {
                "id": "chatcmpl-" + uuid.uuid4().hex[:16],
                "object": "chat.completion",
                "created": int(time.time()),
                "model": result.model or model or "amika-local",
                "choices": [{
                    "index": 0,
                    "message": _message_of(result),
                    "finish_reason": _norm_finish(
                        "tool_calls" if _tool_calls_of(result) else result.finish_reason),
                }],
                "usage": usage,
                "amika": {"self_model": bool(super_gate), "fallback_model": fell_back},
            }, extra_headers={"X-Amika-Fallback": fell_back} if fell_back else None)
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
            log.warning("流式请求模型 %s 不可用: %s", model, exc)
            fb_result, fb_name = (self._fallback_reply(messages, max_tokens, temperature, tools, model)
                                  if (super_gate and not no_fb) else (None, None))
            if fb_result is None:
                self._send_error_json(503, str(exc), "service_unavailable")
                return
            self._remember(memory, user_text, getattr(fb_result, "content", "") or "",
                           channel="chat", model=fb_name, scope=scope)
            self._stream_buffered(fb_result, fb_name, fb_name)
            return
        except Exception as exc:
            log.warning("流式请求模型 %s 推理失败: %s", model, exc)
            fb_result, fb_name = (self._fallback_reply(messages, max_tokens, temperature, tools, model)
                                  if (super_gate and not no_fb) else (None, None))
            if fb_result is None:
                self._send_error_json(500, f"推理失败: {type(exc).__name__}: {exc}", "server_error")
                return
            self._remember(memory, user_text, getattr(fb_result, "content", "") or "",
                           channel="chat", model=fb_name, scope=scope)
            self._stream_buffered(fb_result, fb_name, fb_name)
            return

        self._start_stream("text/event-stream; charset=utf-8")
        cid = "chatcmpl-" + uuid.uuid4().hex[:16]
        created = int(time.time())
        model_name = model or "amika-local"
        finish_reason = "stop"
        usage = None
        collected: list[str] = []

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
                    finish_reason = _norm_finish(chunk.finish_reason)
                    if getattr(chunk, "tool_calls", None) and finish_reason == "stop":
                        finish_reason = "tool_calls"
                    usage = chunk.usage
                    return True
                calls = getattr(chunk, "tool_calls", None)
                if calls:
                    finish_reason = "tool_calls"
                    ok = emit_chunk({
                        "id": cid, "object": "chat.completion.chunk", "created": created,
                        "model": model_name,
                        "choices": [{"index": 0, "delta": {"role": "assistant", "tool_calls": calls},
                                     "finish_reason": None}],
                    })
                    if not ok:
                        return False
                if chunk.delta:
                    collected.append(chunk.delta)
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
            self._remember(memory, user_text, "".join(collected), channel="chat", model=model_name, scope=scope)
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
        if self._amika_only() and not self._is_super_model(model):
            self._send_ollama_error(404, f"本服务只提供 Amika 超模，不接入第三方模型；收到 model={model!r}")
            return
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
        messages = _strip_dsh_noise(messages)
        model = self._long_context_model(messages, model)

        user_text = last_user_text(messages)
        scope = self._scope_name() if self._is_super_model(model) else None
        messages, memory = self._with_memory(messages, user_text, scope)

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
            self._remember(memory, user_text, getattr(result, "content", "") or "",
                           channel="ollama", model=result.model or model_name, scope=scope)
            self._send_json(200, {
                "model": result.model or model_name,
                "created_at": _now_iso(),
                "message": {"role": "assistant", "content": result.content},
                "done": True,
                "done_reason": _norm_finish(result.finish_reason),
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
        collected_ollama: list[str] = []

        def emit(line_obj: dict) -> bool:
            return self._write((json.dumps(line_obj, ensure_ascii=False) + "\n").encode("utf-8"))

        try:
            def consume_ollama(chunk) -> bool:
                nonlocal actual_model, finish_reason, usage
                if chunk.model:
                    actual_model = chunk.model
                if chunk.done:
                    finish_reason = _norm_finish(chunk.finish_reason)
                    usage = chunk.usage
                    return True
                if chunk.delta:
                    collected_ollama.append(chunk.delta)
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
                "done_reason": _norm_finish(finish_reason),
                "prompt_eval_count": u["prompt_tokens"],
                "eval_count": u["completion_tokens"],
                "total_duration": 0,
            })
            self._remember(memory, user_text, "".join(collected_ollama), channel="ollama", model=actual_model, scope=scope)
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