"""P1 权重后端：把云端训练的东方青龙（龙女）P1 检查点接入 ProviderRouter / deploy。

支持 ``amika_p1`` provider 类型，读取目录内 ``model.npz`` 或 ``best.npz`` +
``tokenizer.json`` + ``best.meta.json``/``meta.json``，用纯 NumPy 内核推理。
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Iterator, Optional

import numpy as np

from .base import BackendError, BackendUnavailable, ChatResult, StreamChunk
from ..selfmodel.p1_runtime import P1RuntimeLM

MODEL_ID = "amika-p1-qinglong"
MODEL_ALIASES = ("amika-p1", "amika_p1", "p1", "qinglong-p1", "longnv-p1", "amika-p1-qinglong")


def _bytes_to_unicode() -> dict[int, str]:
    """GPT-2 风格 ByteLevel 字节到可见 Unicode 字符映射（用于无第三方库时兜底）。"""
    bs = list(range(ord("!"), ord("~") + 1)) + list(range(ord("¡"), ord("¬") + 1)) + list(range(ord("®"), ord("ÿ") + 1))
    cs = bs[:]
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return dict(zip(bs, [chr(c) for c in cs]))


_BYTE_TO_CHAR = _bytes_to_unicode()
_CHAR_TO_BYTE = {v: k for k, v in _BYTE_TO_CHAR.items()}


class P1Tokenizer:
    """P1 tokenizer.json 适配器：优先用 tokenizers 库，缺失时用标准化字节级兜底。"""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._hf = None
        self._vocab: dict[str, int] = {}
        self._id_to_token: dict[int, str] = {}
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
        model = doc.get("model") or {}
        vocab = model.get("vocab") or {}
        self._vocab = {str(k): int(v) for k, v in vocab.items()}
        self._id_to_token = {v: k for k, v in self._vocab.items()}
        added = doc.get("added_tokens") or []
        for item in added:
            if isinstance(item, dict) and "id" in item and "content" in item:
                self._vocab[str(item["content"])] = int(item["id"])
                self._id_to_token[int(item["id"])] = str(item["content"])
        try:
            from tokenizers import Tokenizer, decoders
            tok = Tokenizer.from_file(str(path))
            if getattr(tok, "decoder", None) is None:
                tok.decoder = decoders.ByteLevel()
            self._hf = tok
        except Exception:
            self._hf = None
        self.start_id = self._token_id("<s>", 0)
        self.end_id = self._token_id("</s>", 1)
        self.pad_id = self._token_id("<pad>", 2)
        self.unk_id = self._token_id("<unk>", 3)
        self.specials = ["<s>", "</s>", "<pad>", "<unk>"]
        self.special_ids = {"<s>": self.start_id, "</s>": self.end_id,
                            "<pad>": self.pad_id, "<unk>": self.unk_id}
        self.vocab_size = len(self._id_to_token)

    def _token_id(self, token: str, default: int) -> int:
        if token in self._vocab:
            return int(self._vocab[token])
        return int(default)

    def encode(self, text: str) -> list[int]:
        text = str(text or "")
        if self._hf is not None:
            return [int(x) for x in self._hf.encode(text).ids]
        ids: list[int] = []
        for b in text.encode("utf-8", errors="replace"):
            ch = _BYTE_TO_CHAR[b]
            ids.append(int(self._vocab.get(ch, self.unk_id)))
        return ids

    def decode(self, ids, *, skip_special_tokens: bool = True) -> str:
        ids = [int(x) for x in ids]
        if self._hf is not None:
            return self._hf.decode(ids, skip_special_tokens=skip_special_tokens)
        raw = bytearray()
        for i in ids:
            tok = self._id_to_token.get(i, "")
            if tok in self.specials:
                if skip_special_tokens:
                    continue
                raw.extend(tok.encode("utf-8"))
                continue
            for ch in tok:
                b = _CHAR_TO_BYTE.get(ch)
                if b is not None:
                    raw.append(b)
                else:
                    raw.extend(ch.encode("utf-8", errors="replace"))
        return raw.decode("utf-8", errors="replace")


class P1Backend:
    """ProviderRouter 后端：加载本机 P1 v3 权重做推理。"""

    provider_type = "amika_p1"

    def __init__(self, name: str = "qinglong-p1", config: Optional[dict] = None, *,
                 store_dir=None, full_config: Optional[dict] = None):
        self.name = name or "qinglong-p1"
        self.config = dict(config or {})
        self._store_dir = Path(str(store_dir or self.config.get("store_dir") or ".")).expanduser()
        self._full_config = full_config
        self.model_id = str(self.config.get("model_id") or MODEL_ID)
        self._lock = threading.RLock()
        self._model: Optional[P1RuntimeLM] = None
        self._tok: Optional[P1Tokenizer] = None
        self._load_error: Optional[str] = None
        self._loaded_at: Optional[float] = None
        self._stats = {"requests": 0, "errors": 0, "generated_tokens": 0,
                       "last_latency_ms": 0.0, "last_logprob": None}

    def _paths(self) -> dict:
        d = self._store_dir
        model = d / "model.npz"
        if not model.is_file():
            model = d / "best.npz"
        meta = d / "best.meta.json"
        if not meta.is_file():
            meta = d / "meta.json"
        return {"dir": d, "model": model, "meta": meta, "tokenizer": d / "tokenizer.json"}

    def reload(self) -> bool:
        with self._lock:
            self._model = None
            self._tok = None
            self._load_error = None
            self._loaded_at = None
            return self._ensure_loaded_locked()

    def _ensure_loaded_locked(self) -> bool:
        if self._model is not None:
            return True
        paths = self._paths()
        try:
            if not paths["model"].is_file():
                raise FileNotFoundError(f"缺少 P1 权重: {paths['model']}")
            if not paths["tokenizer"].is_file():
                raise FileNotFoundError(f"缺少 P1 tokenizer: {paths['tokenizer']}")
            model = P1RuntimeLM.load(paths["model"])
            tok = P1Tokenizer(paths["tokenizer"])
            model.attach_tokenizer_vocab(tok.vocab_size)
            self._model, self._tok = model, tok
            self._load_error = None
            self._loaded_at = time.time()
            return True
        except Exception as exc:
            self._load_error = f"{type(exc).__name__}: {exc}"
            return False

    def _ensure_loaded(self) -> None:
        with self._lock:
            if self._model is None and not self._ensure_loaded_locked():
                raise BackendUnavailable(self._load_error or "P1 模型不可用")

    def owns_model(self, model: Optional[str]) -> bool:
        if not model:
            return False
        m = str(model).strip().lower()
        return m in MODEL_ALIASES or m == self.model_id.lower() or m == self.name.lower() or m.startswith("amika-p1")

    def answer(self, user_text: str, *, max_new_tokens: Optional[int] = None,
               temperature: Optional[float] = None, top_k: Optional[int] = None,
               top_p: Optional[float] = None, repetition_penalty: Optional[float] = None,
               seed: Optional[int] = None) -> dict:
        self._ensure_loaded()
        t0 = time.time()
        with self._lock:
            model, tok = self._model, self._tok
            prompt_text = str(user_text or "")[:800] + "\n"
            ids = [tok.start_id] + tok.encode(prompt_text)
            if not ids:
                ids = [tok.start_id]
            prompt = np.asarray([ids[-model.max_seq:]], dtype=np.int64)
            n_new = int(max_new_tokens if max_new_tokens is not None else self.config.get("max_new_tokens", 24))
            temp = float(temperature if temperature is not None else self.config.get("temperature", 0.0))
            k = int(top_k if top_k is not None else self.config.get("top_k", 0) or 0)
            try:
                res = model.generate(prompt, max_new_tokens=n_new, temperature=temp,
                                     top_k=k or None, seed=seed, stop_ids=[tok.end_id])
            except Exception as exc:
                self._stats["errors"] += 1
                raise BackendError(f"P1 推理失败: {type(exc).__name__}: {exc}") from exc
            raw_text = tok.decode(res["new_ids"], skip_special_tokens=True)
            text = raw_text.strip()
            elapsed = (time.time() - t0) * 1000.0
            self._stats["requests"] += 1
            self._stats["generated_tokens"] += int(res.get("completion_tokens") or 0)
            self._stats["last_latency_ms"] = round(elapsed, 1)
            self._stats["last_logprob"] = float(res.get("mean_logprob") or 0.0)
        return {"text": text, "raw_text": raw_text, "mean_logprob": float(res.get("mean_logprob") or 0.0),
                "sum_logprob": float(sum(res.get("logprobs") or [])),
                "tokens": int(res.get("completion_tokens") or 0), "prompt_tokens": int(prompt.size),
                "finish": res.get("finish"), "latency_ms": round(elapsed, 1), "model": self.model_id}

    def chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
             temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> ChatResult:
        del model, tools
        user_text = ""
        for msg in reversed(messages or []):
            if isinstance(msg, dict) and str(msg.get("role") or "user") == "user":
                content = msg.get("content")
                if isinstance(content, list):
                    parts = [str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
                    user_text = "\n".join(parts)
                else:
                    user_text = str(content or "")
                break
        out = self.answer(user_text,
                          max_new_tokens=int(kw.get("max_new_tokens") or max_tokens or self.config.get("max_new_tokens", 24)),
                          temperature=kw.get("temperature", temperature), seed=kw.get("seed"))
        if not out["text"]:
            raise BackendError("P1 模型生成了空回答")
        usage = {"prompt_tokens": out["prompt_tokens"], "completion_tokens": out["tokens"],
                 "total_tokens": out["prompt_tokens"] + out["tokens"], "mean_logprob": out["mean_logprob"]}
        raw = {"mean_logprob": out["mean_logprob"], "sum_logprob": out["sum_logprob"],
               "finish": out["finish"], "latency_ms": out["latency_ms"], "source": "amika_p1"}
        return ChatResult(content=out["text"], finish_reason=str(out["finish"] or "stop"), usage=usage,
                          model=self.model_id, raw=raw)

    def stream_chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
                    temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> Iterator[StreamChunk]:
        res = self.chat(messages, model=model, max_tokens=max_tokens, temperature=temperature, tools=tools, **kw)
        text = res.content
        for i in range(0, len(text), 3):
            yield StreamChunk(delta=text[i:i + 3], done=False, model=self.model_id)
        yield StreamChunk(delta="", done=True, finish_reason=res.finish_reason, usage=res.usage, model=self.model_id)

    def status(self) -> dict:
        with self._lock:
            loaded = self._model is not None
            if not loaded and self._load_error is None:
                self._ensure_loaded_locked()
                loaded = self._model is not None
            paths = self._paths()
            info = {"name": self.name, "type": self.provider_type, "model_id": self.model_id,
                    "loaded": loaded, "available": loaded, "store_dir": str(paths["dir"]),
                    "stats": dict(self._stats),
                    "loaded_from": str(paths["model"]) if loaded else None}
            if self._model is not None:
                s = self._model.summary()
                info.update({"arch": "p1", "params": s["params"], "vocab_size": s["vocab_size"],
                             "model_vocab_size": s.get("model_vocab_size"),
                             "effective_vocab_size": s.get("effective_vocab_size"),
                             "vocab_unified": s.get("vocab_unified"),
                             "d_model": s["d_model"], "n_layers": s["n_layers"], "n_heads": s["n_heads"],
                             "max_seq": s["max_seq"], "step": (s["meta"] or {}).get("step"),
                             "val_loss": (s["meta"] or {}).get("val_loss"),
                             "gate_loss": (s["meta"] or {}).get("gate_loss"),
                             "tokenizer_vocab": self._tok.vocab_size if self._tok else None})
            elif self._load_error:
                info["last_error"] = self._load_error
            return info

    def list_models(self) -> list[dict]:
        info = self.status()
        return [{"id": self.model_id, "provider": self.name, "type": self.provider_type,
                 "active": bool(info.get("loaded")), "loaded": bool(info.get("loaded")),
                 "params": info.get("params"), "description": "东方青龙（龙女）P1 自研云端检查点（纯 NumPy 推理）"}]

    def model_info(self, model: str) -> Optional[dict]:
        if not self.owns_model(model):
            return None
        st = self.status()
        return {"id": self.model_id, "provider": self.name, "type": self.provider_type,
                "n_ctx": st.get("max_seq"), "context_length": st.get("max_seq"), "status": st}

    def close(self) -> None:
        with self._lock:
            self._model = None
            self._tok = None


__all__ = ["P1Backend", "P1Tokenizer", "MODEL_ID"]

