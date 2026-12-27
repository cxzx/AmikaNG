"""自研模型推理后端：把 Amika 自研小模型接入统一路由器（ProviderRouter）协议。

  * 后端类型：amika_self（配置 providers[].type = "amika_self" / "amika" / "selfmodel"）
  * 模型 id：amika-tiny-1（owns_model 也识别 amika / amika-tiny / self / selfmodel）
  * 模型文件缺失时抛 BackendUnavailable，让路由器平滑落到下一个后端（本地 llama.cpp / 远端）。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Iterator, Optional

from ..backends.base import BackendError, BackendUnavailable, ChatResult, StreamChunk
from . import corpus as corpus_mod
from . import multimodal as mm
from .model import SelfLM
from .tokenizer import END_ID, SelfTokenizer, SPECIALS
from . import train as train_mod

MODEL_ID = "amika-tiny-1"
MODEL_ALIASES = ("amika", "amika-tiny", "amika-tiny-1", "amika-self", "amika_self", "selfmodel", "self", "self-model")


def clean_answer(text: str) -> str:
    """裁掉生成文本中的特殊标记及之后的内容，做基本清理。"""
    s = str(text or "")
    cut = len(s)
    for sp in SPECIALS:
        i = s.find(sp)
        if i != -1:
            cut = min(cut, i)
    s = s[:cut].strip()
    return s


def resolve_sampling(temperature: Optional[float], top_k: Optional[int],
                     top_p: Optional[float], repetition_penalty: Optional[float],
                     config: Optional[dict] = None) -> tuple:
    """决定本次推理实际用的采样参数 (temperature, top_k, top_p, repetition_penalty)。

    规则：
    - 调用方显式传 temperature<=0 → 真贪心（temperature=0.0, top_k=1, top_p=1.0），
      保证评测/回归可复现；重复惩罚仍然生效（它作用在 logits 上，不属于随机性）。
    - 其余情况把参数钳到适合本模型规模的区间（0.41.3 修复"大脑胡言乱语"的安全区间）。
    """
    sc = config or {}

    def _clamp(v, lo, hi):
        return max(lo, min(hi, v))

    t_req = temperature if temperature is not None else sc.get("temperature", 0.35)
    rp_eff = _clamp(float(repetition_penalty if repetition_penalty is not None
                          else sc.get("repetition_penalty", 1.12)), 1.0, 1.3)
    if float(t_req) <= 1e-6:
        return 0.0, 1, 1.0, rp_eff
    t_eff = _clamp(float(t_req), 0.05, 0.45)
    k_eff = int(_clamp(int(top_k if top_k is not None else sc.get("top_k", 12)), 1, 20))
    p_eff = _clamp(float(top_p if top_p is not None else sc.get("top_p", 0.85)), 0.5, 0.9)
    return t_eff, k_eff, p_eff, rp_eff


class SelfModelBackend:
    """Amika 自研模型后端（进程内加载，纯 NumPy 推理）。"""

    provider_type = "amika_self"

    def __init__(self, name: str = "amika", config: Optional[dict] = None, *,
                 store_dir=None, full_config: Optional[dict] = None):
        self.name = name or "amika"
        self.config: dict = dict(config or {})
        self._store_dir = store_dir
        self._full_config = full_config
        self.model_id = str(self.config.get("model_id") or MODEL_ID)
        self._lock = threading.RLock()
        self._model: Optional[SelfLM] = None
        self._tok: Optional[SelfTokenizer] = None
        self._load_error: Optional[str] = None
        self._loaded_at: Optional[float] = None
        self._stats = {"requests": 0, "errors": 0, "generated_tokens": 0, "last_latency_ms": 0.0, "last_logprob": None}
        self._fitted = False

    # ------------------------------------------------------------------ 模型加载
    def _paths(self) -> dict:
        sd = self._store_dir
        if sd is None and self._full_config is None and self.config.get("store_dir"):
            sd = self.config.get("store_dir")   # 单独构造后端时，也尊重 provider 配置里的 store_dir
        return train_mod.model_paths(self._full_config, sd)

    def reload(self) -> bool:
        with self._lock:
            self._model = None
            self._tok = None
            self._load_error = None
            self._loaded_at = None
            return self._load_locked()

    def _load_locked(self) -> bool:
        if self._model is not None:
            return True
        try:
            loaded = train_mod.load_model(self._full_config, store_dir=self._paths()["dir"])
        except Exception as exc:  # 权重损坏 → 视为不可用
            self._load_error = f"{type(exc).__name__}: {exc}"
            return False
        if loaded is None:
            paths = self._paths()
            self._load_error = f"自研模型尚未训练（缺少 {paths['model']}）。运行 `amika-ng selfmodel train` 即可从零训练。"
            return False
        self._model, self._tok = loaded
        self._load_error = None
        self._loaded_at = time.time()
        return True

    def _ensure_loaded(self) -> None:
        with self._lock:
            if not self._load_locked():
                raise BackendUnavailable(self._load_error or "自研模型不可用")

    # ------------------------------------------------------------------ 路由器协议
    def owns_model(self, model: Optional[str]) -> bool:
        if not model:
            return False
        m = str(model).strip().lower()
        return m in MODEL_ALIASES or m == self.model_id.lower() or m == self.name.lower() or m.startswith("amika-tiny") or m.startswith("amika-self")

    def answer(self, user_text: str, *, max_new_tokens: Optional[int] = None, temperature: Optional[float] = None,
               top_k: Optional[int] = None, top_p: Optional[float] = None, repetition_penalty: Optional[float] = None,
               seed: Optional[int] = None) -> dict:
        """直接对一句用户输入生成回答，返回文本 + 置信度（平均对数概率）等。"""
        self._ensure_loaded()
        sc = self.config
        t0 = time.time()
        with self._lock:
            model, tok = self._model, self._tok
            prompt = corpus_mod.format_prompt_ids(tok, str(user_text or "")[:400])
            # 自研小模型（约 25 万参数、字符级）安全采样区间：高温/宽 top-k 会破坏连贯性，
            # 统一把各调用方传入的采样参数钳到适合本模型规模的范围（0.41.3 修复"大脑胡言乱语"）。
            # 但调用方显式要求 temperature=0（评测/回归）时必须走真贪心，否则同一题两次跑数不一样、
            # 评测集不可复现（2026-12-27 实测：同题同参连跑三次判对 9/11/11 条，属采样噪声）。
            t_eff, k_eff, p_eff, rp_eff = resolve_sampling(temperature, top_k, top_p, repetition_penalty, sc)
            try:
                res = model.generate(
                    prompt,
                    max_new_tokens=int(max_new_tokens if max_new_tokens is not None else sc.get("max_new_tokens", 96)),
                    temperature=t_eff,
                    top_k=k_eff,
                    top_p=p_eff,
                    repetition_penalty=rp_eff,
                    seed=seed, stop_ids=[END_ID],
                )
            except Exception as exc:
                self._stats["errors"] += 1
                raise BackendError(f"自研模型推理失败: {type(exc).__name__}: {exc}") from exc
            raw_text = tok.decode(res["new_ids"])
            text = clean_answer(raw_text)
            elapsed = (time.time() - t0) * 1000.0
            self._stats["requests"] += 1
            self._stats["generated_tokens"] += int(res.get("completion_tokens") or 0)
            self._stats["last_latency_ms"] = round(elapsed, 1)
            self._stats["last_logprob"] = float(res["mean_logprob"])
        return {
            "text": text, "raw_text": raw_text, "mean_logprob": float(res["mean_logprob"]),
            "sum_logprob": float(sum(res["logprobs"])) if res.get("logprobs") else 0.0,
            "tokens": int(res.get("completion_tokens") or 0), "prompt_tokens": int(res.get("prompt_tokens") or 0),
            "finish": res.get("finish"), "latency_ms": round(elapsed, 1), "model": self.model_id,
        }

    def chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
             temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> ChatResult:
        del model, tools
        user_text, image_sources = mm.extract_user_text_and_images(messages)
        image_results: list[dict] = []
        if image_sources:
            cfg = self._full_config or {}
            base_dir = None
            try:
                if isinstance(cfg, dict) and cfg.get("_config_path"):
                    base_dir = str(Path(str(cfg["_config_path"])).resolve().parent)
            except Exception:
                base_dir = None
            ocr_langs = None
            if isinstance(cfg, dict) and isinstance(cfg.get("vision"), dict):
                ocr_langs = cfg["vision"].get("ocr_langs")
            image_results = mm.analyze_sources(image_sources, base_dir=base_dir, ocr_langs=ocr_langs)
            fused_text = mm.fuse_prompt(user_text, image_results)
        else:
            fused_text = user_text
        out = self.answer(
            fused_text,
            max_new_tokens=int(kw.get("max_new_tokens") or max_tokens or self.config.get("max_new_tokens", 120)),
            temperature=kw.get("temperature", temperature),
            seed=kw.get("seed"),
        )
        if not out["text"]:
            raise BackendError("自研模型生成了空回答")
        usage = {"prompt_tokens": out["prompt_tokens"], "completion_tokens": out["tokens"],
                 "total_tokens": out["prompt_tokens"] + out["tokens"], "mean_logprob": out["mean_logprob"]}
        raw = {"mean_logprob": out["mean_logprob"], "sum_logprob": out["sum_logprob"], "finish": out["finish"],
               "latency_ms": out["latency_ms"], "source": "amika_self",
               "multimodal": bool(image_results), "vision": image_results,
               "image_condition": mm.build_image_condition(image_results) if image_results else ""}
        return ChatResult(content=out["text"], finish_reason=str(out["finish"] or "stop"), usage=usage,
                          model=self.model_id, raw=raw)

    def stream_chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
                    temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> Iterator[StreamChunk]:
        res = self.chat(messages, model=model, max_tokens=max_tokens, temperature=temperature, tools=tools, **kw)
        text = res.content
        step = max(1, 3)  # 小块吐出，模拟流式
        for i in range(0, len(text), step):
            yield StreamChunk(delta=text[i:i + step], done=False, model=self.model_id)
        yield StreamChunk(delta="", done=True, finish_reason=res.finish_reason, usage=res.usage, model=self.model_id)

    # ------------------------------------------------------------------ 状态 / 列表
    def status(self) -> dict:
        with self._lock:
            loaded = self._model is not None
            if not loaded and self._load_error is None:
                self._load_locked()
                loaded = self._model is not None
            info: dict = {
                "name": self.name, "type": self.provider_type, "model_id": self.model_id, "loaded": loaded,
                "available": loaded, "store_dir": str(self._paths()["dir"]), "stats": dict(self._stats),
                "loaded_from": str(train_mod.resolve_read_dir(self._full_config, self._paths()["dir"]) or self._paths()["dir"]),
            }
            if self._model is not None:
                s = self._model.summary()
                info.update({"params": s["params"], "vocab_size": s["vocab_size"], "d_model": s["d_model"],
                             "n_layers": s["n_layers"], "n_heads": s["n_heads"], "max_seq": s["max_seq"],
                             "steps": s["meta"].get("steps"), "val_loss": s["meta"].get("val_loss"),
                             "trained_at": s["meta"].get("trained_at"), "origin": s["meta"].get("origin"),
                             "modalities": s["meta"].get("modalities") or ["text"],
                             "multimodal": bool(s["meta"].get("multimodal")),
                             "extended_pairs": s["meta"].get("extended_pairs", 0),
                             "corpus_stats": s["meta"].get("corpus_stats") or {}})
            elif self._load_error:
                info["last_error"] = self._load_error
            return info

    def list_models(self) -> list[dict]:
        info = self.status()
        return [{
            "id": self.model_id, "provider": self.name, "type": self.provider_type,
            "active": bool(info.get("loaded")), "loaded": bool(info.get("loaded")),
            "params": info.get("params"), "description": "Amika 自研小模型（原创手写，纯 NumPy）",
        }]

    def model_info(self, model: str) -> Optional[dict]:
        if not self.owns_model(model):
            return None
        st = self.status()
        return {"id": self.model_id, "provider": self.name, "type": self.provider_type, "plan_mode": "self",
                "n_ctx": st.get("max_seq"), "block_count": st.get("n_layers") or 0,
                "context_length": st.get("max_seq"), "status": st}

    def close(self) -> None:
        with self._lock:
            self._model = None
            self._tok = None
