"""基于本地/远端 LLM 的句级翻译器：术语表 + 数字/日期/编号占位保护 + 可选回译复核 + 高精度自动重译。"""
from __future__ import annotations

import re
from typing import Iterable, Optional

from .languages import _RAW as _RAW_LANGS, normalize_lang
from .models import TranslationResult
from .textguard import (mask_text, missing_numbers, restore_text, text_similarity)

# 兼容旧代码：translator.LANGUAGE_NAMES 仍可用，范围扩展到 whisper 全部 100 种语言/方言
LANGUAGE_NAMES: dict[str, str] = {}
for _code, (_en, _zh, _native) in _RAW_LANGS.items():
    LANGUAGE_NAMES[_code] = f"{_en}（{_zh}）" if _zh and _zh != _en else _en
LANGUAGE_NAMES.update({
    "zh-cn": "Simplified Chinese (简体中文)",
    "zh-tw": "Traditional Chinese (繁體中文)",
    "zh": "Simplified Chinese (简体中文)",
    "yue": "Cantonese (粵語)",
    "en-us": "English",
    "en-gb": "English",
    "ru-ru": "Russian (Русский)",
    "uk-ua": "Ukrainian (Українська)",
    "pt-br": "Brazilian Portuguese (Português)",
    "es-es": "Spanish (Español)",
    "fr-fr": "French (Français)",
    "de-de": "German (Deutsch)",
})


def language_name(code: str) -> str:
    code = (code or "").strip().lower().replace("_", "-")
    if not code or code == "auto":
        return "the source language (auto-detect)"
    if code in LANGUAGE_NAMES:
        return LANGUAGE_NAMES[code]
    base = normalize_lang(code)
    # 显式区分繁简中文
    if base == "zh":
        if code.endswith("-tw") or code.endswith("-hk") or code.endswith("-mo") or code.endswith("-hant"):
            return "Traditional Chinese (繁體中文)"
        return "Simplified Chinese (简体中文)"
    if base in LANGUAGE_NAMES:
        return LANGUAGE_NAMES[base]
    return code


def supported_languages() -> list[str]:
    """当前翻译提示词可描述的语种（= whisper 全语种 100 个 + 区域变体）。"""
    return sorted(set(LANGUAGE_NAMES))


def same_language(a: str, b: str) -> bool:
    def base(x: str) -> str:
        return (x or "").strip().lower().replace("_", "-").split("-")[0]
    return bool(base(a)) and base(a) == base(b)


class TranslationError(Exception):
    pass


class Translator:
    def __init__(self, router, *, target_lang: str = "zh-CN", source_lang: str = "auto",
                 terms: Optional[Iterable[dict]] = None, model: Optional[str] = None,
                 max_tokens: int = 1024, temperature: float = 0.2, back_check: bool = False,
                 verify: bool = False, retries: int = 1):
        if router is None:
            raise TranslationError("没有可用的翻译后端")
        self.router = router
        self.target_lang = target_lang or "zh-CN"
        self.source_lang = source_lang or "auto"
        self.terms: list[dict] = list(terms or [])
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.back_check = back_check
        # 高精度：漏关键信息 / 回译低置信时用更严格提示自动重译（最多 retries 次）并择优
        self.verify = bool(verify)
        self.retries = max(0, int(retries))

    # ------------------------------------------------------------------ 术语
    def set_terms(self, terms: Iterable[dict]) -> None:
        self.terms = list(terms or [])

    def glossary_pairs(self, target_lang: Optional[str] = None) -> list[tuple[str, str]]:
        target = (target_lang or self.target_lang or "").lower()
        pairs: list[tuple[str, str]] = []
        for item in self.terms:
            term = str(item.get("term") or "").strip()
            translation = str(item.get("translation") or "").strip()
            lang = str(item.get("lang") or "*").lower()
            if not term or not translation:
                continue
            if lang in ("*", "", "any") or lang == target or lang.split("-")[0] == target.split("-")[0]:
                pairs.append((term, translation))
        # 长术语优先，避免短术语先占位拆散长术语
        pairs.sort(key=lambda p: len(p[0]), reverse=True)
        return pairs

    # ------------------------------------------------------------------ 核心
    def _chat(self, messages: list[dict], *, temperature: Optional[float] = None) -> tuple[str, str]:
        try:
            result = self.router.chat(
                messages, model=self.model, max_tokens=self.max_tokens,
                temperature=self.temperature if temperature is None else temperature,
            )
        except Exception as exc:  # noqa: BLE001 - RouterError 等统一包装
            raise TranslationError(f"{type(exc).__name__}: {exc}") from exc
        content = (getattr(result, "content", "") or "").strip()
        model = str(getattr(result, "model", "") or "")
        return content, model

    @staticmethod
    def _clean_output(text: str) -> str:
        text = (text or "").strip()
        text = re.sub(r"^(?:译文|翻译|Translation)\s*[:：]\s*", "", text, flags=re.IGNORECASE)
        if len(text) >= 2 and text[0] in "\"'“”「」" and text[-1] in "\"'“”「」":
            # 只有成对包住整句时才去掉引号（保留句子内部的引号）
            pairs = {'"': '"', "'": "'", "“": "”", "「": "」"}
            if pairs.get(text[0]) == text[-1]:
                text = text[1:-1].strip()
        return text

    def _messages(self, text: str, source_lang: str, target_lang: str,
                  glossary_pairs: list[tuple[str, str]], strict: bool = False) -> list[dict]:
        sys = (
            "You are a professional simultaneous interpreter for live meetings. "
            f"Translate the user's text from {language_name(source_lang)} into {language_name(target_lang)}.\n"
            "Rules:\n"
            "1. Output ONLY the translation. No explanations, no notes, no quotes around the whole result.\n"
            "2. Placeholders like [[0]], [[1]] MUST be copied exactly as-is; never translate, remove or alter them.\n"
            "3. Keep numbers, dates, times, money, names and codes accurate.\n"
            "4. Use natural, concise spoken language suitable for subtitles.\n"
        )
        if glossary_pairs:
            lines = [f"- {src} => {dst}" for src, dst in glossary_pairs]
            sys += "5. Glossary (source => required translation):\n" + "\n".join(lines) + "\n"
        if strict:
            sys += (
                "6. STRICT MODE: copy EVERY [[n]] placeholder exactly once — never drop, merge, renumber or translate them; "
                "never omit or change any number, date, amount, name or code; keep terminology from the glossary.\n"
                "7. Translate the complete meaning faithfully and concisely.\n"
            )
        user = text
        return [{"role": "system", "content": sys}, {"role": "user", "content": user}]

    def _translate_once(self, text: str, *, target: str, source: str,
                        context: Optional[str], pairs: list[tuple[str, str]],
                        strict: bool = False, temperature: Optional[float] = None) -> TranslationResult:
        mask = mask_text(text, pairs)
        messages = self._messages(mask.masked, source, target, pairs, strict=strict)
        if context:
            messages[0]["content"] += f"\nPrevious context (for terminology only): {context[:600]}"
        raw, model = self._chat(messages, temperature=temperature)
        cleaned = self._clean_output(raw)
        restored, missing = restore_text(cleaned, mask.mapping)

        notes: list[str] = []
        confidence = 1.0
        uncertain = False
        if missing:
            uncertain = True
            confidence = max(0.35, confidence - 0.12 * len(missing))
            notes.append("missing_placeholders: " + ", ".join(missing[:6]))
        num_missing = missing_numbers(text, restored)
        if num_missing:
            uncertain = True
            confidence = max(0.35, confidence - 0.1 * len(num_missing))
            notes.append("missing_numbers: " + ", ".join(num_missing[:6]))
        restored = restored.strip()

        back_text = ""
        if self.back_check and not uncertain and source and source.lower() != "auto":
            try:
                back_messages = self._messages(restored, target, source, [])
                back_raw, _ = self._chat(back_messages)
                back_text = self._clean_output(back_raw)
                sim = text_similarity(text, back_text)
                back_missing = missing_numbers(text, back_text)
                notes.append(f"back_similarity={sim:.2f}")
                if back_missing or sim < 0.25:
                    uncertain = True
                    confidence = min(confidence, 0.7)
                    notes.append("back_check_low")
            except TranslationError as exc:
                notes.append(f"back_check_failed: {exc}")

        return TranslationResult(
            text=restored, confidence=round(confidence, 2), uncertain=uncertain,
            notes=notes, back_translation=back_text, model=model,
        )

    # ------------------------------------------------------------------ 高精度重译
    @staticmethod
    def _needs_retry(result: TranslationResult) -> bool:
        if result.uncertain:
            return True
        return any(str(n).startswith(("missing_placeholders", "missing_numbers", "back_check_low"))
                   for n in result.notes)

    @staticmethod
    def _rank(result: TranslationResult) -> tuple:
        """择优：不确定扣分 > 漏项数量 > 置信度 > 回译相似度（越小越好）。"""
        missing = 0
        sim = 0.0
        for note in result.notes:
            text = str(note)
            if text.startswith("missing_placeholders:") or text.startswith("missing_numbers:"):
                payload = text.split(":", 1)[1].strip()
                missing += len([x for x in payload.split(",") if x.strip()])
            elif text.startswith("back_similarity="):
                try:
                    sim = float(text.split("=", 1)[1])
                except ValueError:
                    sim = 0.0
        return (0 if missing == 0 else 1, missing, 0 if not result.uncertain else 1,
                -float(result.confidence), -sim)

    def translate(self, text: str, *, target_lang: Optional[str] = None,
                  source_lang: Optional[str] = None,
                  context: Optional[str] = None) -> TranslationResult:
        text = (text or "").strip()
        target = target_lang or self.target_lang
        source = source_lang or self.source_lang
        if not text:
            return TranslationResult(text="", confidence=1.0)
        if same_language(source, target):
            return TranslationResult(text=text, confidence=1.0, notes=["same_language_skip"])

        pairs = self.glossary_pairs(target)
        best = self._translate_once(
            text, target=target, source=source, context=context, pairs=pairs, strict=False,
        )
        if self.verify and self.retries > 0 and self._needs_retry(best):
            for attempt in range(1, self.retries + 1):
                try:
                    cand = self._translate_once(
                        text, target=target, source=source, context=context, pairs=pairs,
                        strict=True, temperature=0.0,
                    )
                except TranslationError as exc:
                    best.notes.append(f"retry_failed: {exc}")
                    break
                if self._rank(cand) < self._rank(best):
                    cand.notes.append(f"high_precision_retry={attempt}")
                    best = cand
                if not self._needs_retry(best):
                    break
        return best


def terms_from_store(store, target_lang: str) -> list[dict]:
    """从长期记忆库的术语表读取适用于目标语言的术语。"""
    try:
        return store.list_terms(target_lang)
    except Exception:
        return []