"""Amika 互补大脑：自研小模型 ↔ 本地/远端大模型的调度与升级策略。

三种模式（config.selfmodel.mode）：
  * complement（默认）：短句、寒暄、桌面人设类请求优先由自研模型回答；回答置信度不足或不合逻辑、
    以及复杂任务（写代码、翻译、总结、检索、长文……）自动升级给本地大模型（router）；本地大模型不可用时
    再由自研模型兜底，保证离线也有一句能回。
  * own：自研模型优先（未来去除本地大模型依赖就切这个模式），只有自研回答不合格时才回退到大模型。
  * remote：完全等价于原行为，只走 router（自研模型只作为可被显式指定的后端存在）。

自研模型文件不存在时，通通透明回退到 router，因此旧的调用路径与测试不受影响。
"""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Optional

from ..backends.base import BackendUnavailable, ChatResult
from .backend import SelfModelBackend
from . import train as train_mod

_COMPLEX_RE = re.compile(
    r"```|^\s*(/|#)|写.{0,8}(代码|函数|程序|脚本|论文|文章|报告|邮件|故事|诗)|帮我(写|翻译|总结|查|分析|做|改|算|看|找|设计)|"
    r"翻译|总结一下|搜索|联网|查一下|查查|计算|表格|excel|ppt|pdf|word|sql|html|代码|bug|报错|编译|推导|证明|"
    r"论文|文献|实验设计|计划|规划|大纲|画|生成图片|写个|写一个|写一段|介绍一下.{6,}|什么是.{8,}",
    re.IGNORECASE,
)
_LETTER_WORD_RE = re.compile(r"[A-Za-z]{2,}")


def last_user_text(messages) -> str:
    text = ""
    for m in messages or []:
        if isinstance(m, dict) and str(m.get("role") or "").lower() in ("user", "human"):
            c = m.get("content")
            if isinstance(c, list):
                c = "\n".join(str(s.get("text") or s) for s in c if isinstance(s, (dict, str)))
            text = str(c or "")
    return text.strip()


def looks_coherent(text: str, lexicon: Optional[dict] = None) -> bool:
    """判断生成文本是否像一句正常的话（过滤乱码、复读、生造词、过长英文乱串）。"""
    s = str(text or "").strip()
    if not s or len(s) > 400:
        return False
    if "\ufffd" in s:
        return False
    # 单字符连续重复
    run = 1
    for i in range(1, len(s)):
        if s[i] == s[i - 1] and not s[i].isspace():
            run += 1
            if run >= 7:
                return False
        else:
            run = 1
    # 3-gram 复读
    if len(s) >= 15:
        grams: dict[str, int] = {}
        for i in range(len(s) - 2):
            g = s[i:i + 3]
            if g.strip() == "":
                continue
            grams[g] = grams.get(g, 0) + 1
        if grams and max(grams.values()) >= 4:
            return False
    # 2-gram 多样性（排除空白）
    compact = "".join(ch for ch in s if not ch.isspace())
    if len(compact) >= 16:
        bigrams = [compact[i:i + 2] for i in range(len(compact) - 1)]
        if len(set(bigrams)) / max(1, len(bigrams)) < 0.45:
            return False
    # 英文乱串：超长“单词”或没有空格的成串小写字母
    for w in _LETTER_WORD_RE.findall(s):
        if len(w) > 14:
            return False
    ascii_letters = sum(1 for ch in compact if ch.isascii() and ch.isalpha())
    if len(compact) >= 12 and ascii_letters / len(compact) > 0.5:
        words = [w for w in re.split(r"[\s,.!?;:'\"()\-]+", s) if w]
        if words and sum(len(w) for w in words) / len(words) > 9.5:
            return False
    # 词典校验：生造英文单词 / 生僻汉字比例过高 → 判为乱码
    if lexicon:
        latin_words = [w.lower() for w in _LETTER_WORD_RE.findall(s)]
        known_latin = lexicon.get("latin") or set()
        if len(latin_words) >= 2 and known_latin:
            unknown = sum(1 for w in latin_words if w not in known_latin)
            if unknown / len(latin_words) > 0.25:
                return False
        cjk_chars = [ch for ch in s if "\u4e00" <= ch <= "\u9fff"]
        known_cjk = lexicon.get("cjk") or set()
        if len(cjk_chars) >= 6 and known_cjk:
            unknown = sum(1 for ch in cjk_chars if ch not in known_cjk)
            if unknown / len(cjk_chars) > 0.2:
                return False
    return True


def should_try_self(text: str) -> bool:
    """complement 模式下：判断这句话是否适合先让自研小模型回答。"""
    s = str(text or "").strip()
    if not s or len(s) > 160 or "\n" in s:
        return False
    if _COMPLEX_RE.search(s):
        return False
    digits = sum(1 for ch in s if ch.isdigit())
    if digits >= 3:
        return False
    return True


class AmikaBrain:
    def __init__(self, config: Optional[dict] = None, *, router=None, backend: Optional[SelfModelBackend] = None,
                 store_dir=None):
        self.config = config or {}
        self.sc: dict = dict(self.config.get("selfmodel") or {})
        self.router = router
        self._store_dir = store_dir
        self.backend = backend or SelfModelBackend(
            str(self.sc.get("provider_name") or "amika"), self.sc, store_dir=store_dir, full_config=self.config)
        self._lock = threading.RLock()
        self.stats = {"calls": 0, "self": 0, "escalated": 0, "remote": 0, "self_fallback": 0, "router_fail": 0}
        self._lexicon: Optional[dict] = None
        try:
            from .corpus import build_lexicon
            self._lexicon = build_lexicon()
        except Exception:
            self._lexicon = None

    # ------------------------------------------------------------------ 属性
    @property
    def mode(self) -> str:
        return str(self.sc.get("mode") or "complement").strip().lower()

    @property
    def enabled(self) -> bool:
        return self.sc.get("enabled", True) is not False

    def _paths(self) -> dict:
        return train_mod.model_paths(self.config, self._store_dir)

    def self_ready(self) -> bool:
        """自研模型文件是否存在且能加载。"""
        if not self.enabled:
            return False
        try:
            st = self.backend.status()
            return bool(st.get("loaded") or st.get("available"))
        except Exception:
            return False

    # ------------------------------------------------------------------ 核心调度
    def chat(self, messages, *, max_tokens: Optional[int] = None, temperature: Optional[float] = None, **kw) -> ChatResult:
        with self._lock:
            self.stats["calls"] += 1
        text = last_user_text(messages)
        mode = self.mode
        # 自研只做测评与训练：strict 模式下**不许**用本地大模型或云端模型替它作答。
        # 以前 complement/own 遇到"低置信度"会 escalated 到 router，然后把第三方文本当自研输出返回——
        # 这是"遮丑"，也是老板在 DSH 上看着像能回、实际不是自研的原因。默认 strict。
        strict = self.sc.get("self_strict", True) is not False
        if (not self.enabled) or (mode == "remote" and not strict):
            return self._router_chat(messages, max_tokens=max_tokens, temperature=temperature, **kw)
        if not self.self_ready():
            with self._lock:
                self.stats["self_fallback"] += 1
            if strict:
                raise BackendUnavailable(
                    "自研模型未就绪（权重没加载/文件缺失）。自研仅做测评与训练，不会用第三方模型代替它作答。")
            return self._router_chat(messages, max_tokens=max_tokens, temperature=temperature, **kw)

        if strict:
            # 严格模式：只跑自研核，输出好坏都原样返回，并标 degraded 供评测/汇报区分。
            out = self._gen_self(text, max_tokens=max_tokens, temperature=temperature)
            ok = self._acceptable(out)
            with self._lock:
                self.stats["self"] += 1
                if not ok:
                    self.stats["self_degraded"] = self.stats.get("self_degraded", 0) + 1
            if not out.get("text"):
                raise BackendUnavailable("自研模型本次没有产出文本（真实能力缺口，未用第三方顶替）")
            res = self._to_result(out)
            try:
                res.raw["degraded"] = not ok
                res.raw["strict"] = True
            except Exception:
                pass
            if not ok:
                self._log_escalation(text, out, "degraded_strict_no_fallback")
            return res

        if mode == "own" or should_try_self(text):
            out = self._gen_self(text, max_tokens=max_tokens, temperature=temperature)
            if self._acceptable(out):
                with self._lock:
                    self.stats["self"] += 1
                return self._to_result(out)
            self._log_escalation(text, out, "low_confidence")
            if self.router is None:
                if out.get("text"):
                    with self._lock:
                        self.stats["self"] += 1
                    return self._to_result(out)
                raise BackendUnavailable("自研模型回答未通过质量校验，且未配置本地大模型")
            try:
                res = self._router_chat(messages, max_tokens=max_tokens, temperature=temperature, **kw)
                with self._lock:
                    self.stats["escalated"] += 1
                return res
            except Exception:
                with self._lock:
                    self.stats["router_fail"] += 1
                if out.get("text"):
                    with self._lock:
                        self.stats["self"] += 1
                    return self._to_result(out)
                raise

        # complement 模式下复杂请求 → 大模型优先，大模型挂了用自研兜底
        try:
            res = self._router_chat(messages, max_tokens=max_tokens, temperature=temperature, **kw)
            with self._lock:
                self.stats["remote"] += 1
            return res
        except Exception:
            with self._lock:
                self.stats["router_fail"] += 1
            if self.router is None:
                raise BackendUnavailable("复杂请求需要本地大模型，但当前未配置可用的推理后端")
            out = self._gen_self(text, max_tokens=max_tokens, temperature=temperature)
            if out.get("text"):
                with self._lock:
                    self.stats["self_fallback"] += 1
                return self._to_result(out)
            raise

    def _gen_self(self, text: str, *, max_tokens=None, temperature=None) -> dict:
        sc = self.sc
        return self.backend.answer(
            text,
            max_new_tokens=max_tokens if max_tokens else sc.get("max_new_tokens", 96),
            temperature=temperature if temperature is not None else sc.get("temperature", 0.75),
            top_k=sc.get("top_k", 40), top_p=sc.get("top_p", 0.92),
            repetition_penalty=sc.get("repetition_penalty", 1.08),
        )

    def _acceptable(self, out: dict) -> bool:
        if not out.get("text"):
            return False
        threshold = float(self.sc.get("upgrade_logprob", -0.55))
        if float(out.get("mean_logprob", -99.0)) < threshold:
            return False
        return looks_coherent(out["text"], self._lexicon)

    def _router_chat(self, messages, *, max_tokens=None, temperature=None, **kw) -> ChatResult:
        if self.router is None:
            raise BackendUnavailable("没有可用的推理后端（router 未配置）")
        kw2 = dict(kw)
        if max_tokens is not None:
            kw2["max_tokens"] = max_tokens
        if temperature is not None:
            kw2["temperature"] = temperature
        return self.router.chat(messages, **kw2)

    def _to_result(self, out: dict) -> ChatResult:
        usage = {"prompt_tokens": out.get("prompt_tokens", 0), "completion_tokens": out.get("tokens", 0),
                 "total_tokens": int(out.get("prompt_tokens", 0)) + int(out.get("tokens", 0)),
                 "mean_logprob": out.get("mean_logprob")}
        return ChatResult(content=out["text"], finish_reason=str(out.get("finish") or "stop"), usage=usage,
                          model=str(out.get("model") or "amika-tiny-1"),
                          raw={"source": "amika_self", "mean_logprob": out.get("mean_logprob"),
                               "latency_ms": out.get("latency_ms")})

    # ------------------------------------------------------------------ 记录（供自进化/自科研使用）
    def _log_escalation(self, user_text: str, out: dict, reason: str) -> None:
        if self.sc.get("log_escalations", True) is False:
            return
        try:
            paths = self._paths()
            paths["dir"].mkdir(parents=True, exist_ok=True)
            rec = {"ts": time.time(), "user": str(user_text)[:300], "self_text": str(out.get("text") or "")[:300],
                   "mean_logprob": out.get("mean_logprob"), "reason": reason}
            with open(paths["dir"] / "research_log.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def status(self) -> dict:
        st = self.backend.status()
        return {"enabled": self.enabled, "mode": self.mode, "self_ready": bool(st.get("loaded")),
                "upgrade_logprob": self.sc.get("upgrade_logprob", -0.55), "stats": dict(self.stats),
                "backend": st, "store_dir": str(self._paths()["dir"])}

    def reload(self) -> bool:
        return self.backend.reload()