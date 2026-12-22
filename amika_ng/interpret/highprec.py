"""离线同传高精度模块（0.6.2）：把 README 第 8.2 节的高精度设计真正落到代码。

组成（全部本地 / 离线，零云端依赖）：
1. 两遍识别：实时 / 文件先用标准 whisper.cpp 模型出结果，句末或整段再用高精度大模型
   （ggml-large-v3-turbo-q5_0 等）在同一段音频上重识别并校正（`TwoPassAsr` / `refine_with_accurate`）；
2. 热词 / 术语注入：配置的 hotwords + 长期记忆库术语表自动拼进 whisper.cpp 的 `--prompt`，
   同时作为翻译术语表（占位还原为目标译法）保证专名一致；
3. 关键信息保护 + 自动重译：数字、日期、金额、编号、型号、邮箱、URL 用占位符保护；若译文漏了
   占位符或数字，`Translator(verify=True)` 自动用更严格提示重译并择优（见 translator.py）；
4. 回译复核：高精度 / 混合模式下把译文回译回源语言，比较数字与 2-gram 相似度，低置信时重译一次；
5. 领域记忆：从长期记忆库检索与本句相关的历史会议 / 资料片段，作为术语上下文注入翻译提示；
6. 人工修正闭环：`MeetingSession.correct_segment(..., add_glossary=True)` 把修正结果写回术语表，
   下次同场景自动命中（CLI：`meetings correct`）。
7. 高精度大模型按需下载：`ensure_high_model()` 走 bootstrap 的下载器，带进度与最小字节校验。
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Optional

from .asr import AsrError, AsrUnavailable, TwoPassAsr, WhisperCppAsr
from .languages import normalize_lang

MAX_HOTWORD_CHARS = 170
MAX_HOTWORDS = 40


# ---------------------------------------------------------------------- 热词 / 提示词
def normalize_hotwords(hotwords: Optional[Iterable] = None) -> list[str]:
    """接受字符串（用逗号/顿号/分号分隔）或字符串列表，去重保序。"""
    words: list[str] = []
    if hotwords is None:
        return words
    items: list[str] = []
    if isinstance(hotwords, str):
        raw = hotwords.replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",")
        items = raw.split(",")
    else:
        for item in hotwords:
            if isinstance(item, dict):
                items.append(str(item.get("term") or item.get("text") or ""))
            else:
                items.append(str(item or ""))
    for item in items:
        w = " ".join(item.split())
        if w and w not in words:
            words.append(w)
        if len(words) >= MAX_HOTWORDS:
            break
    return words


def build_asr_prompt(base_prompt: str = "", hotwords: Optional[Iterable] = None,
                     source_lang: str = "auto") -> str:
    """把基础提示词与热词拼成 whisper.cpp 的 `--prompt`（控制长度，避免挤占上下文）。"""
    base = str(base_prompt or "").strip()
    words = normalize_hotwords(hotwords)
    if not words:
        return base
    lang = normalize_lang(source_lang)
    if lang == "zh" or lang == "yue":
        hint = "可能出现的专名与术语：" + "、".join(words) + "。"
    else:
        hint = "Proper nouns and terms that may appear: " + ", ".join(words) + "."
    out = base
    budget = MAX_HOTWORD_CHARS - len(base) - 1
    if budget > 8:
        if len(hint) > budget:
            hint = hint[: max(0, budget - 1)].rstrip("、, ") + "…"
        out = (base + " " + hint).strip() if base else hint
    return out


def collect_hotwords(config: dict, store=None, target_lang: Optional[str] = None) -> list[str]:
    """收集热词：config.interpret.hotwords / asr.hotwords + 长期记忆术语表的源语术语。"""
    icfg = config.get("interpret") or {}
    acfg = icfg.get("asr") or {}
    words = normalize_hotwords(icfg.get("hotwords"))
    for w in normalize_hotwords(acfg.get("hotwords")):
        if w not in words:
            words.append(w)
    if store is not None:
        lang = target_lang or icfg.get("target_lang") or "zh-CN"
        try:
            for item in store.list_terms(lang):
                term = str(item.get("term") or "").strip()
                if term and term not in words and term not in (item.get("translation") or ""):
                    words.append(term)
        except Exception:
            pass
    return words[:MAX_HOTWORDS]


# ---------------------------------------------------------------------- 两遍识别
def refine_with_accurate(accurate_asr: WhisperCppAsr, wav_path: str | Path,
                         language: Optional[str] = None):
    """句末用高精度大模型对同一段音频重识别；失败抛 AsrError / AsrUnavailable 由调用方兜底。"""
    if accurate_asr is None:
        return []
    if hasattr(accurate_asr, "available") and not accurate_asr.available():
        raise AsrUnavailable("高精度 ASR 模型或 whisper.cpp 不存在")
    detected, segments = accurate_asr.transcribe(wav_path, language=language)
    return [(detected or ""), [s for s in segments if (s.text or "").strip()]]


def join_segment_text(segments: Iterable) -> str:
    return " ".join(str(getattr(s, "text", "") or "").strip() for s in segments if str(getattr(s, "text", "") or "").strip())


# ---------------------------------------------------------------------- 领域记忆上下文
def domain_context(store, text: str, target_lang: Optional[str] = None, *, k: int = 2,
                   max_chars: int = 360, min_score: float = 0.18) -> str:
    """从长期记忆库检索与本句相关的历史会议 / 资料片段，作为术语上下文（失败静默返回空）。"""
    if store is None or not (text or "").strip():
        return ""
    try:
        hits = store.search(text, k=max(1, int(k)))
    except Exception:
        return ""
    parts: list[str] = []
    for hit in hits or []:
        if float(hit.get("score") or 0.0) < min_score:
            continue
        title = str(hit.get("title") or "").strip()
        content = str(hit.get("content") or "").strip().replace("\n", " ")
        if not content:
            continue
        snippet = (f"{title}: {content}" if title else content)[: max_chars // max(1, k)]
        if snippet:
            parts.append(snippet)
    out = " | ".join(parts)
    return out[:max_chars]


# ---------------------------------------------------------------------- 高精度资源状态
def resolve_asr_models(config: dict) -> tuple[Path, Path, Path]:
    from ..config import resolve_config_path
    acfg = (config.get("interpret") or {}).get("asr") or {}
    binary = resolve_config_path(config, acfg.get("binary") or "runtime/asr/whisper-cli.exe")
    fast = resolve_config_path(config, acfg.get("model") or "runtime/asr/models/ggml-base-q5_1.bin")
    high = resolve_config_path(config, acfg.get("model_high") or "runtime/asr/models/ggml-large-v3-turbo-q5_0.bin")
    return binary, fast, high


def ensure_high_model(config: dict, *, log=None, force: bool = False) -> Path:
    """确保高精度 ASR 大模型存在，缺失则联网下载（HuggingFace ggerganov/whisper.cpp）。"""
    _binary, _fast, high = resolve_asr_models(config)
    if high.is_file() and not force:
        return high
    from .. import bootstrap
    url = bootstrap.ASR_MODEL_BASE_URL + high.name
    min_bytes = bootstrap.MIN_BYTES.get("asr_high", 100 * 1024 * 1024)
    if log:
        log(f"  [高精度 ASR] 下载 {url}（约 0.6GB）")
    high.parent.mkdir(parents=True, exist_ok=True)
    downloaded = bootstrap.download_file(url, high, min_bytes=min_bytes, force=force)
    return Path(downloaded)


def high_precision_status(config: dict, store=None) -> dict:
    """给 doctor / interpret / 设置界面用的高精度模块就绪状态。"""
    icfg = config.get("interpret") or {}
    binary, fast, high = resolve_asr_models(config)
    tcfg = icfg.get("tts") or {}
    hotwords = collect_hotwords(config, store, icfg.get("target_lang"))
    from .languages import PIPER_VOICES
    m = icfg.get("mode") or "standard"
    return {
        "mode": m,
        "two_pass_ready": binary.is_file() and fast.is_file() and high.is_file(),
        "fast_model": str(fast), "fast_model_exists": fast.is_file(),
        "high_model": str(high), "high_model_exists": high.is_file(),
        "back_check": bool(icfg.get("back_check", True)),
        "verify": True,
        "hotwords": hotwords,
        "hotword_count": len(hotwords),
        "domain_memory": bool((config.get("memory") or {}).get("enabled", True)),
        "languages_supported": 100,
        "tts_voices": len(tcfg.get("voices") or {}),
        "piper_voice_catalog": len(PIPER_VOICES),
    }


__all__ = [
    "MAX_HOTWORDS", "MAX_HOTWORD_CHARS", "normalize_hotwords", "build_asr_prompt",
    "collect_hotwords", "refine_with_accurate", "join_segment_text", "domain_context",
    "resolve_asr_models", "ensure_high_model", "high_precision_status", "TwoPassAsr",
]