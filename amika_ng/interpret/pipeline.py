"""离线同传文件管线：WAV → whisper.cpp 识别 → LLM 句级翻译 → 会议记录/纪要 → 导出 + 写入长期记忆。

0.6.2 起高精度 / 混合模式真正接入「高精度模块」（highprec.py）：
两遍识别（标准模型 + 高精度大模型）、热词/术语注入 ASR 提示词、关键信息保护 + 自动重译、
回译复核、领域记忆上下文、人工修正写回术语表。
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Optional

from ..config import resolve_config_path
from ..i18n import I18n
from ..lingua_boost import enhance_transcript
from ..selfmodel.memory_store import HashingEmbedder, MemoryStore
from .asr import AsrError, TwoPassAsr, WhisperCppAsr
from .highprec import (
    build_asr_prompt,
    collect_hotwords,
    domain_context,
)
from .meeting import MeetingSession
from .minutes import MinutesGenerator
from .models import InterpretError
from .translator import Translator

MODES = ("standard", "high_precision", "hybrid")
HIGH_MODES = ("high_precision", "hybrid")


def build_store(config: dict) -> MemoryStore:
    mem_cfg = config.get("memory") or {}
    db_path = resolve_config_path(config, mem_cfg.get("db_path") or "data/amika_ng.db")
    emb_cfg = mem_cfg.get("embedding") or {}
    embedder = HashingEmbedder(int(emb_cfg.get("dim") or 256))
    return MemoryStore(db_path, embedder=embedder)


def build_router(config: dict, hardware=None):
    """构建推理路由；没有配置任何可用后端时返回 None（离线翻译会明确报错）。"""
    from ..router import ProviderRouter
    from ..hardware import detect_hardware
    try:
        return ProviderRouter.from_config(config, hardware=hardware or detect_hardware())
    except Exception:
        return None


class OfflineInterpreter:
    """文件级离线同传：用于会议录音/课程录音 → 双语稿 + 结构化纪要。

    实时采集（麦克风 + WASAPI 内录）管线复用同一套会话/翻译接口与高精度模块。
    """

    def __init__(self, config: dict, *, store: Optional[MemoryStore] = None, router=None,
                 i18n: Optional[I18n] = None):
        self.config = config
        self.cfg = config.get("interpret") or {}
        self.store = store
        self.router = router
        self.i18n = i18n or I18n((config.get("ui") or {}).get("locale", "auto"))
        self.notes: list[str] = []
        self._prompt_store = None

    # ------------------------------------------------------------------ 组件构建
    def _asr_cfg(self) -> dict:
        return self.cfg.get("asr") or {}

    def resolve_asr_binary(self) -> Path:
        return resolve_config_path(self.config, self._asr_cfg().get("binary") or "runtime/asr/whisper-cli.exe")

    def _make_asr(self, model: Path, prompt: str = "") -> WhisperCppAsr:
        acfg = self._asr_cfg()
        return WhisperCppAsr(
            self.resolve_asr_binary(), model, threads=int(acfg.get("threads") or 0),
            language=str(acfg.get("language") or "auto"),
            timeout_s=float(acfg.get("timeout_s") or 900),
            prompt=str(prompt or ""),
        )

    def _prompt_for(self, mode: str, store, source_lang: str = "auto") -> str:
        acfg = self._asr_cfg()
        base = str(acfg.get("prompt") or "")
        if mode not in HIGH_MODES:
            return base
        words = collect_hotwords(self.config, store, self.cfg.get("target_lang"))
        return build_asr_prompt(base, words, source_lang)

    def asr_for_mode(self, mode: str, store=None) -> WhisperCppAsr:
        acfg = self._asr_cfg()
        binary = self.resolve_asr_binary()
        model_key = "model_high" if mode in HIGH_MODES else "model"
        model_value = acfg.get(model_key) or acfg.get("model") or ""
        model = resolve_config_path(self.config, model_value)
        std_model = resolve_config_path(self.config, acfg.get("model") or "")
        prompt_store = store if store is not None else (self.store or self._prompt_store)
        prompt = self._prompt_for(mode, prompt_store, str(self.cfg.get("source_lang") or "auto"))
        if mode in HIGH_MODES:
            if not model.is_file() and bool(acfg.get("auto_download_high")):
                try:
                    from .highprec import ensure_high_model
                    self.notes.append(f"高精度识别模型缺失，正在联网下载：{model.name}")
                    ensure_high_model(self.config, log=lambda m: self.notes.append(str(m)))
                except Exception as exc:  # noqa: BLE001
                    self.notes.append(f"高精度识别模型下载失败：{type(exc).__name__}: {exc}")
            if model.is_file():
                accurate = self._make_asr(model, prompt)
                if std_model.is_file() and std_model.resolve() != model.resolve():
                    fast = self._make_asr(std_model, str(acfg.get("prompt") or ""))
                    words = collect_hotwords(self.config, prompt_store, self.cfg.get("target_lang"))
                    self.notes.append(
                        f"高精度两遍识别已启用：{std_model.name} + {model.name}"
                        + (f"；热词/术语 {len(words)} 个" if words else "")
                    )
                    return TwoPassAsr(fast, accurate)
                return accurate
            if std_model.is_file():
                self.notes.append(f"高精度模型不存在，已退回标准模型：{model.name}")
                model = std_model
        return self._make_asr(model, prompt)

    def build_translator(self, store: MemoryStore, *, mode: str, source_lang: str,
                         target_lang: str) -> Optional[Translator]:
        if self.router is None:
            return None
        high = mode in HIGH_MODES
        back_check = bool(self.cfg.get("back_check", True)) and high
        verify = bool(self.cfg.get("verify", True)) and high
        translator = Translator(
            self.router, target_lang=target_lang, source_lang=source_lang,
            terms=store.list_terms(target_lang), model=self.cfg.get("llm_model"),
            max_tokens=int(self.cfg.get("translate_max_tokens") or 1024),
            temperature=float(self.cfg.get("temperature") or 0.2),
            back_check=back_check, verify=verify,
            retries=int(self.cfg.get("verify_retries") or 1),
        )
        return translator

    def _export_dir(self) -> Path:
        meeting_cfg = self.cfg.get("meeting") or {}
        return resolve_config_path(self.config, meeting_cfg.get("export_dir") or "output/meetings")

    # ------------------------------------------------------------------ 主流程
    def transcribe_file(self, wav_path: str | Path, *, title: Optional[str] = None,
                        source_lang: Optional[str] = None, target_lang: Optional[str] = None,
                        mode: Optional[str] = None, speaker: str = "",
                        generate_minutes: bool = True, export: bool = True,
                        formats: tuple[str, ...] = ("md",),
                        write_memory: Optional[bool] = None) -> dict:
        mode = mode or self.cfg.get("mode") or "standard"
        if mode not in MODES:
            raise InterpretError(f"未知模式：{mode}（可选：{', '.join(MODES)}）")
        source_lang = source_lang or self.cfg.get("source_lang") or "auto"
        target_lang = target_lang or self.cfg.get("target_lang") or "zh-CN"
        wav = Path(wav_path)
        if not wav.is_file():
            raise AsrError(f"音频文件不存在：{wav}")

        store = self.store or build_store(self.config)
        self._prompt_store = store
        try:
            asr = self.asr_for_mode(mode)
        finally:
            self._prompt_store = None
        try:
            detected, asr_segments = asr.transcribe(
                wav, language=None if source_lang == "auto" else source_lang
            )
            detected = detected or ("" if source_lang == "auto" else source_lang)
            if not asr_segments:
                return {
                    "meeting_id": None, "title": title or wav.stem, "mode": mode,
                    "segments": [], "minutes": None, "exports": [],
                    "message": self.i18n.t("interpret.no_speech"),
                }

            # 0.25.0：方言规范化 + 多语言增强 + 置信度标记（在翻译之前执行）
            boosts: list[dict] = []
            try:
                enhanced_segments = []
                for item in asr_segments:
                    txt = str(getattr(item, "text", "") or "").strip()
                    if not txt:
                        enhanced_segments.append(item)
                        continue
                    enh = enhance_transcript(txt, detected_lang=detected or source_lang, config=self.config)
                    boosts.append({"text": enh.get("text", txt), "lang": enh.get("lang", ""),
                                   "dialect": enh.get("dialect", ""), "confidence": enh.get("confidence", 1.0),
                                   "needs_review": enh.get("needs_review", False), "applied": enh.get("applied", [])})
                    enhanced_segments.append(replace(item, text=str(enh.get("text") or txt).strip() or txt))
                asr_segments = enhanced_segments
            except Exception:
                boosts = []

            translator = self.build_translator(
                store, mode=mode, source_lang=detected or source_lang, target_lang=target_lang
            ) if self.router is not None else None
            notes = list(self.notes)
            if translator is None:
                notes.append(self.i18n.t("interpret.no_model"))

            meeting_cfg = self.cfg.get("meeting") or {}
            minutes_generator = MinutesGenerator(
                self.router, model=self.cfg.get("llm_model"),
                max_tokens=int(meeting_cfg.get("minutes_max_tokens") or 1500),
            ) if (generate_minutes and self.router is not None) else None

            context_provider = None
            memory_on = bool((self.config.get("memory") or {}).get("enabled", True))
            if mode in HIGH_MODES and bool(self.cfg.get("domain_memory", True)) and memory_on:
                context_provider = lambda text: domain_context(store, text, target_lang)

            session = MeetingSession(
                store, title=title or wav.stem, source_lang=detected or source_lang,
                target_lang=target_lang, mode=mode, translator=translator,
                minutes_generator=minutes_generator, export_dir=self._export_dir(),
                i18n=self.i18n, context_provider=context_provider,
            )
            session.add_asr_segments(asr_segments, source_lang=detected or source_lang, speaker=speaker)
            use_memory = meeting_cfg.get("write_memory", True) if write_memory is None else write_memory
            result = session.finalize(
                title=title or wav.stem, generate_minutes=generate_minutes, export=export,
                formats=formats, write_memory=bool(use_memory) and generate_minutes,
            )
            result["detected_language"] = detected
            result["asr_model"] = str(getattr(asr, "model", ""))
            result["notes"] = notes + result.get("translation_errors", [])
            hotwords = collect_hotwords(self.config, store, target_lang) if mode in HIGH_MODES else []
            result["high_precision"] = {
                "mode": mode,
                "two_pass": isinstance(asr, TwoPassAsr),
                "asr_model": str(getattr(asr, "model", "")),
                "hotwords": hotwords,
                "back_check": bool(translator.back_check) if translator is not None else False,
                "verify": bool(translator.verify) if translator is not None else False,
                "domain_memory": bool(context_provider is not None),
                "lingua_boost": {"enabled": True, "segments": len(boosts),
                                 "dialects": sorted({b.get("dialect") for b in boosts if b.get("dialect")}),
                                 "needs_review": sum(1 for b in boosts if b.get("needs_review"))},
            }
            return result
        finally:
            # 调用方没有传入 store 时由这里负责关闭
            if self.store is None:
                store.close()


def runtime_status(config: dict) -> dict:
    """给 doctor 用的离线同传运行时状态。"""
    icfg = config.get("interpret") or {}
    acfg = icfg.get("asr") or {}
    binary = resolve_config_path(config, acfg.get("binary") or "runtime/asr/whisper-cli.exe")
    model = resolve_config_path(config, acfg.get("model") or "")
    model_high = resolve_config_path(config, acfg.get("model_high") or "")
    tcfg = icfg.get("tts") or {}
    tts_bin = resolve_config_path(config, tcfg.get("binary") or "")
    tts_voices = {k: str(resolve_config_path(config, v)) for k, v in (tcfg.get("voices") or {}).items()}
    mem_cfg = config.get("memory") or {}
    db_path = resolve_config_path(config, mem_cfg.get("db_path") or "data/amika_ng.db")
    return {
        "asr_binary": str(binary), "asr_binary_exists": binary.is_file(),
        "asr_model": str(model), "asr_model_exists": model.is_file(),
        "asr_model_high": str(model_high), "asr_model_high_exists": model_high.is_file(),
        "tts_enabled": bool(tcfg.get("enabled")), "tts_binary_exists": tts_bin.is_file(),
        "tts_voices": tts_voices,
        "memory_db": str(db_path), "memory_db_exists": db_path.is_file(),
    }