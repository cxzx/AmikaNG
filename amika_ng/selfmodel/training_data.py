"""Amika 自研主核统一训练数据层：把工程内所有文本/语音训练语料收拢为 NumPy 批次。

数据来源（全部只读，不复制、不联网）：
- 内置原创文本语料：``corpus.SEED_DIALOGUES`` 与 ``corpus_ext.extended_pairs()``
  （多语言 + 图文条件 + 领域问答）；
- 运行时对话：``<store_dir>/conversations.jsonl``；
- 网络采集问答：``<store_dir>/web_corpus/web_pairs.jsonl``；
- 评测基准（单独暴露，默认不混入训练）：``<store_dir>/eval_benchmark.json``；
- 语音语料：递归扫描 ``<data_root>`` 下所有 ``manifest.jsonl`` / ``*.wav + *.txt``，
  由 ``speech_corpus.scan_corpus`` 读取并做跨目录去重。

对外提供纯 NumPy 训练数组、批次迭代器与数据统计，供 ``NumpyBackend`` /
``HybridEngine`` / ``train_from_config`` 直接消费。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable, Iterator, Optional

import numpy as np

from . import corpus as corpus_mod
from . import corpus_ext as corpus_ext_mod
from . import speech_corpus as speech_corpus_mod
from .model import IGNORE_INDEX
from .tokenizer import END_ID, SelfTokenizer

TRAINING_DATA_SCHEMA = "amika-training-data-v1"


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def default_data_root() -> Path:
    env = os.environ.get("AMIKA_DATA_ROOT", "").strip()
    return Path(env).expanduser() if env else project_root() / "data"


def default_store_dir() -> Path:
    env = os.environ.get("AMIKA_SELFMODEL_STORE", "").strip()
    return Path(env).expanduser() if env else default_data_root() / "supermodel"


def _resolve_store(store_dir=None) -> Path:
    return Path(store_dir).expanduser() if store_dir else default_store_dir()


def _resolve_data_root(data_root=None) -> Path:
    return Path(data_root).expanduser() if data_root else default_data_root()


def load_pair_records(path) -> list[dict]:
    """读取 JSONL 问答文件，兼容 user/assistant、question/answer、prompt/response。"""
    p = Path(path)
    if not p.is_file():
        return []
    rows: list[dict] = []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if not isinstance(rec, dict):
            continue
        user = rec.get("user", rec.get("question", rec.get("prompt", rec.get("instruction", ""))))
        assistant = rec.get("assistant", rec.get("answer", rec.get("response", rec.get("output", ""))))
        user, assistant = str(user or "").strip(), str(assistant or "").strip()
        if user and assistant:
            rows.append({"user": user, "assistant": assistant,
                         "source": str(rec.get("source") or ""), "raw": rec})
    return rows


def load_text_jsonl_pairs(path) -> list[tuple[str, str]]:
    return [(r["user"], r["assistant"]) for r in load_pair_records(path)]


def load_eval_pairs(store_dir=None) -> list[tuple[str, str]]:
    p = _resolve_store(store_dir) / "eval_benchmark.json"
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return []
    out: list[tuple[str, str]] = []
    if isinstance(data, list):
        for rec in data:
            if isinstance(rec, dict):
                u = str(rec.get("user", rec.get("question", "")) or "").strip()
                a = str(rec.get("assistant", rec.get("answer", "")) or "").strip()
                if u and a:
                    out.append((u, a))
    return out


def builtin_text_pairs() -> list[tuple[str, str]]:
    """内置种子对话 + 扩展多语言/图文/领域语料（去重保序）。"""
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for group in (corpus_mod.SEED_DIALOGUES, corpus_ext_mod.extended_pairs()):
        for u, a in group:
            key = (str(u).strip(), str(a).strip())
            if key[0] and key[1] and key not in seen:
                seen.add(key)
                pairs.append(key)
    return pairs


def collect_text_pairs(store_dir=None, *, include_builtin: bool = True,
                       include_conversations: bool = True, include_web: bool = True,
                       include_benchmark: bool = False, include_papers: bool = True) -> list[tuple[str, str]]:
    """汇总所有文本问答训练对，按 (user, assistant) 去重保序。

    include_papers：并入学术门户语料生成的研究问答（<store>/paper_corpus/paper_pairs.jsonl，
    由 `amika portal --export-qa` 产出；文件不存在时自然为空，不影响既有语料）。
    """
    store = _resolve_store(store_dir)
    groups: list[Iterable[tuple[str, str]]] = []
    if include_builtin:
        groups.append(builtin_text_pairs())
    if include_conversations:
        groups.append(load_text_jsonl_pairs(store / "conversations.jsonl"))
    if include_web:
        groups.append(load_text_jsonl_pairs(store / "web_corpus" / "web_pairs.jsonl"))
    if include_papers:
        groups.append(load_text_jsonl_pairs(store / "paper_corpus" / "paper_pairs.jsonl"))
        groups.append(load_text_jsonl_pairs(store / "paper_corpus" / "fulltext_pairs.jsonl"))
    if include_benchmark:
        groups.append(load_eval_pairs(store))
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for group in groups:
        for u, a in group:
            key = (str(u).strip(), str(a).strip())
            if key[0] and key[1] and key not in seen:
                seen.add(key)
                out.append(key)
    return out


def text_data_summary(store_dir=None) -> dict:
    store = _resolve_store(store_dir)
    conv = len(load_text_jsonl_pairs(store / "conversations.jsonl"))
    web = len(load_text_jsonl_pairs(store / "web_corpus" / "web_pairs.jsonl"))
    papers = len(load_text_jsonl_pairs(store / "paper_corpus" / "paper_pairs.jsonl"))
    fulltext = len(load_text_jsonl_pairs(store / "paper_corpus" / "fulltext_pairs.jsonl"))
    bench = len(load_eval_pairs(store))
    builtin = len(builtin_text_pairs())
    merged = len(collect_text_pairs(store))
    return {
        "builtin_pairs": builtin,
        "conversations_pairs": conv,
        "web_pairs": web,
        "paper_pairs": papers,
        "fulltext_pairs": fulltext,
        "benchmark_pairs": bench,
        "merged_text_pairs": merged,
        "store_dir": str(store),
        "conversations_file": str(store / "conversations.jsonl"),
        "web_file": str(store / "web_corpus" / "web_pairs.jsonl"),
        "paper_file": str(store / "paper_corpus" / "paper_pairs.jsonl"),
        "fulltext_file": str(store / "paper_corpus" / "fulltext_pairs.jsonl"),
        "benchmark_file": str(store / "eval_benchmark.json"),
    }


def encode_text_pairs(pairs: Optional[Iterable[tuple[str, str]]] = None, *,
                      tokenizer: Optional[SelfTokenizer] = None,
                      max_seq: int = 160,
                      store_dir=None) -> dict:
    """把文本问答对编码为填充后的 NumPy 训练数组。

    返回 ``input_ids``/``targets`` (B,T) int64 与 ``lengths`` (B,) int64；
    prompt 部分 target 为 ``IGNORE_INDEX``，只在回答 token 上计算损失。
    """
    if int(max_seq) < 1:
        raise ValueError("max_seq must be >= 1")
    pair_list = list(pairs) if pairs is not None else collect_text_pairs(store_dir)
    tok = tokenizer if tokenizer is not None else SelfTokenizer()
    rows_ids: list[list[int]] = []
    rows_tg: list[list[int]] = []
    for u, a in pair_list:
        ids, tg = corpus_mod.encode_sample(tok, str(u), str(a), int(max_seq))
        if ids:
            rows_ids.append(ids)
            rows_tg.append(tg)
    if not rows_ids:
        return {"input_ids": np.zeros((0, 0), dtype=np.int64),
                "targets": np.zeros((0, 0), dtype=np.int64),
                "lengths": np.zeros((0,), dtype=np.int64)}
    t_max = max(len(r) for r in rows_ids)
    b = len(rows_ids)
    ids_arr = np.full((b, t_max), END_ID, dtype=np.int64)
    tg_arr = np.full((b, t_max), IGNORE_INDEX, dtype=np.int64)
    lengths = np.zeros((b,), dtype=np.int64)
    for i, (r, t) in enumerate(zip(rows_ids, rows_tg)):
        ids_arr[i, :len(r)] = r
        tg_arr[i, :len(t)] = t
        lengths[i] = len(r)
    return {"input_ids": ids_arr, "targets": tg_arr, "lengths": lengths}


def iter_text_batches(pairs: Optional[Iterable[tuple[str, str]]] = None, *,
                      tokenizer: Optional[SelfTokenizer] = None,
                      batch_size: int = 8, max_seq: int = 160,
                      shuffle: bool = False, seed: int = 0,
                      store_dir=None) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """按批次产出 ``(input_ids, targets)`` int64 NumPy 数组，可直接喂给训练循环。"""
    if int(batch_size) < 1:
        raise ValueError("batch_size must be >= 1")
    pair_list = list(pairs) if pairs is not None else collect_text_pairs(store_dir)
    if not pair_list:
        return
    order = list(range(len(pair_list)))
    if shuffle:
        np.random.default_rng(int(seed)).shuffle(order)
    tok = tokenizer if tokenizer is not None else SelfTokenizer()
    for start in range(0, len(order), max(1, int(batch_size))):
        idx = order[start:start + max(1, int(batch_size))]
        batch = [pair_list[i] for i in idx]
        arrays = encode_text_pairs(batch, tokenizer=tok, max_seq=max_seq)
        if arrays["input_ids"].size:
            yield arrays["input_ids"], arrays["targets"]


def discover_speech_manifests(data_root=None) -> list[Path]:
    root = _resolve_data_root(data_root)
    if not root.is_dir():
        return []
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        if "manifest.jsonl" in filenames:
            found.append(Path(dirpath) / "manifest.jsonl")
    return sorted(found)


def collect_speech_records(data_root=None, *, max_records: Optional[int] = None,
                           dedupe: bool = True) -> list[dict]:
    """扫描 data 根下所有语音语料目录，返回去重后的清单记录。

    每条记录统一包含 ``audio``(Path), ``text``, ``lang``, ``speaker``, ``voice``,
    ``manifest_dir`` 六个字段；跨目录重复的同一音频+文本只保留第一次出现。
    """
    rows: list[dict] = []
    seen: set[tuple[str, str]] = set()
    root = _resolve_data_root(data_root)
    for manifest in discover_speech_manifests(root):
        for rec in speech_corpus_mod.scan_corpus(manifest.parent):
            audio = rec.get("audio")
            if audio is None:
                continue
            audio_path = Path(audio)
            text = str(rec.get("text") or "").strip()
            if not text:
                continue
            key = (str(audio_path.resolve()) if audio_path.exists() else str(audio_path), text)
            if dedupe and key in seen:
                continue
            seen.add(key)
            rows.append({
                "audio": audio_path, "text": text,
                "lang": str(rec.get("lang") or "auto"),
                "speaker": str(rec.get("speaker") or ""),
                "voice": str(rec.get("voice") or ""),
                "manifest_dir": str(manifest.parent),
            })
            if max_records is not None and len(rows) >= int(max_records):
                return rows
    return rows


def speech_data_summary(data_root=None) -> dict:
    manifests = discover_speech_manifests(data_root)
    records = collect_speech_records(data_root)
    langs: dict[str, int] = {}
    for rec in records:
        lang = rec["lang"] or "auto"
        langs[lang] = langs.get(lang, 0) + 1
    return {
        "manifest_files": len(manifests),
        "speech_records": len(records),
        "languages": dict(sorted(langs.items(), key=lambda kv: (-kv[1], kv[0]))),
        "data_root": str(_resolve_data_root(data_root)),
    }


def all_training_data_summary(store_dir=None, data_root=None) -> dict:
    """返回工程内所有文本/语音训练数据的统一统计与路径。"""
    text = text_data_summary(store_dir)
    speech = speech_data_summary(data_root)
    return {
        "schema": TRAINING_DATA_SCHEMA,
        "text": text,
        "speech": speech,
        "total_text_pairs": text["merged_text_pairs"],
        "total_speech_records": speech["speech_records"],
    }


__all__ = [
    "TRAINING_DATA_SCHEMA", "project_root", "default_data_root", "default_store_dir",
    "load_pair_records", "load_text_jsonl_pairs", "load_eval_pairs", "builtin_text_pairs",
    "collect_text_pairs", "text_data_summary", "encode_text_pairs", "iter_text_batches",
    "discover_speech_manifests", "collect_speech_records", "speech_data_summary",
    "all_training_data_summary",
]