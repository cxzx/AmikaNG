"""离线同传校准 / 评测：对带标准答案的音频集统计识别准确率与关键信息保真率。

口径（与 README 8.2 一致，可复现、不做虚假承诺）：
- 识别：中/日/韩等按字符统计 CER（字错率 = 编辑距离 / 参考字符数），其余语种按词统计 WER；
  `asr_accuracy = max(0, 1 - error_rate)`；
- 翻译：以源语标准文本逐句调用本地 LLM 翻译，统计「关键信息保真」——
  受保护片段（数字 / 日期 / 金额 / 编号 / 型号 / 邮箱 / URL）、术语表译法、must_keep 词是否出现在译文中；
  `fidelity = 命中数 / 检查总数`（本句无关键信息时视为通过）；
- 综合分 `score = 0.5 * asr_accuracy + 0.5 * fidelity`，逐条加权平均得到总分；
- 目标默认 0.98（98%），低于目标即判定未达标并给出逐条明细。

清单（manifest.json）格式：
{
  "name": "...", "target": 0.98,
  "cases": [
    {"id": "en-demo", "audio": "samples/demo_en.wav", "lang": "en",
     "reference": "标准原文", "source_lang": "en", "target_lang": "zh-CN",
     "glossary": [{"term": "budget", "translation": "预算"}],
     "must_keep": ["预算"]}
  ]
}
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Optional

from .languages import CJK_LANGS, normalize_lang
from .textguard import extract_protected, normalize_digits

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?\.])\s*|\n+")


# ---------------------------------------------------------------------- 文本归一化与编辑距离
def normalize_text(text: str, lang: str = "en") -> str:
    """评测用小写、去标点、压缩空白；CJK 语言直接去掉空白（按字符比较）。"""
    base = normalize_lang(lang)
    t = str(text or "").strip().lower().replace("ё", "е")
    t = _PUNCT_RE.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if base in CJK_LANGS:
        t = t.replace(" ", "")
    return t


def tokenize(text: str, lang: str = "en") -> list[str]:
    base = normalize_lang(lang)
    norm = normalize_text(text, base)
    if base in CJK_LANGS:
        return list(norm)
    return [w for w in norm.split(" ") if w]


def levenshtein(ref: list, hyp: list) -> int:
    if ref == hyp:
        return 0
    if not ref:
        return len(hyp)
    if not hyp:
        return len(ref)
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, start=1):
        cur = [i]
        for j, h in enumerate(hyp, start=1):
            cost = 0 if r == h else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def char_error_rate(reference: str, hypothesis: str, lang: str = "zh") -> dict:
    ref = list(normalize_text(reference, lang).replace(" ", ""))
    hyp = list(normalize_text(hypothesis, lang).replace(" ", ""))
    dist = levenshtein(ref, hyp)
    denom = max(1, len(ref))
    return {"distance": dist, "ref_len": len(ref), "hyp_len": len(hyp), "rate": round(dist / denom, 4)}


def word_error_rate(reference: str, hypothesis: str, lang: str = "en") -> dict:
    ref = tokenize(reference, lang)
    hyp = tokenize(hypothesis, lang)
    dist = levenshtein(ref, hyp)
    denom = max(1, len(ref))
    return {"distance": dist, "ref_len": len(ref), "hyp_len": len(hyp), "rate": round(dist / denom, 4)}


def asr_error(reference: str, hypothesis: str, lang: str = "en") -> dict:
    """按语种选择 CER（CJK）或 WER（其它），返回错误率与准确率（下限 0）。"""
    base = normalize_lang(lang)
    metric = "CER" if base in CJK_LANGS else "WER"
    detail = char_error_rate(reference, hypothesis, base) if base in CJK_LANGS \
        else word_error_rate(reference, hypothesis, base)
    acc = max(0.0, 1.0 - float(detail["rate"]))
    return {"metric": metric, **detail, "accuracy": round(acc, 4)}


def split_sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENT_SPLIT_RE.split(str(text or "")) if p and p.strip()]
    return parts or ([str(text).strip()] if str(text or "").strip() else [])


# ---------------------------------------------------------------------- 关键信息保真
def check_key_info(source_sentence: str, translation: str,
                   glossary: Optional[list[dict]] = None,
                   must_keep: Optional[list[str]] = None) -> dict:
    """检查一句话译文是否保留关键信息：受保护片段、命中术语表的译文、must_keep 词。"""
    checks: list[dict] = []
    dst_norm = normalize_digits(translation or "")
    dst_lower = (translation or "").lower()
    for token in extract_protected(source_sentence):
        key = normalize_digits(token)
        ok = bool(key) and key in dst_norm
        checks.append({"kind": "protected", "token": token, "ok": ok})
    for item in glossary or []:
        term = str(item.get("term") or "").strip()
        translation_term = str(item.get("translation") or "").strip()
        if not term or not translation_term:
            continue
        if term.lower() in (source_sentence or "").lower():
            ok = translation_term.lower() in dst_lower
            checks.append({"kind": "glossary", "token": f"{term}=>{translation_term}", "ok": ok})
    for word in must_keep or []:
        w = str(word or "").strip()
        if not w:
            continue
        ok = normalize_digits(w).lower() in dst_norm.lower()
        checks.append({"kind": "must_keep", "token": w, "ok": ok})
    hit = sum(1 for c in checks if c["ok"])
    total = len(checks)
    return {"checks": checks, "hits": hit, "total": total,
            "fidelity": round(hit / total, 4) if total else 1.0}


# ---------------------------------------------------------------------- 单条评测
def _resolve_audio(root: Path, manifest_dir: Path, value: str) -> Path:
    p = Path(value)
    if p.is_absolute():
        return p
    for base in (manifest_dir, root):
        cand = base / p
        if cand.is_file():
            return cand
    return root / p


def evaluate_case(case: dict, config: dict, *, root: Path, manifest_dir: Path, mode: str = "standard",
                  store=None, router=None, interpreter=None, translator_factory=None,
                  use_llm: bool = True) -> dict:
    """评测单条：识别（真实 whisper.cpp）+ 翻译关键信息保真（真实本地 LLM，可选）。"""
    from .pipeline import OfflineInterpreter
    from .translator import Translator

    cid = str(case.get("id") or Path(str(case.get("audio") or ""))).strip()
    lang = normalize_lang(case.get("lang") or case.get("source_lang") or "en")
    target_lang = case.get("target_lang") or "zh-CN"
    reference = str(case.get("reference") or "").strip()
    wav = _resolve_audio(root, manifest_dir, str(case.get("audio") or ""))
    out: dict = {"id": cid, "audio": str(wav), "lang": lang, "target_lang": target_lang,
                 "reference": reference, "mode": mode, "errors": []}

    interp = interpreter or OfflineInterpreter(config, store=store, router=router)
    asr = interp.asr_for_mode(mode)
    try:
        detected, segments = asr.transcribe(wav, language=None if lang == "auto" else lang)
        hyp = " ".join(str(s.text or "").strip() for s in segments if str(s.text or "").strip())
    except Exception as exc:  # noqa: BLE001
        hyp = ""
        detected = ""
        out["errors"].append(f"ASR: {type(exc).__name__}: {exc}")
    out["detected_language"] = detected
    out["hypothesis"] = hyp
    out["asr_model"] = str(getattr(asr, "model", ""))
    err = asr_error(reference, hyp, lang)
    out["asr"] = err

    fidelity = 1.0
    details: list[dict] = []
    translations: list[dict] = []
    if use_llm and reference:
        translator = None
        if translator_factory is not None:
            translator = translator_factory(case)
        elif router is not None:
            glossary_terms = []
            if store is not None:
                try:
                    glossary_terms.extend(store.list_terms(target_lang))
                except Exception:
                    pass
            glossary_terms.extend(case.get("glossary") or [])
            translator = Translator(router, target_lang=target_lang, source_lang=lang,
                                    terms=glossary_terms, model=config.get("interpret", {}).get("llm_model"),
                                    back_check=False, verify=False)
        if translator is not None:
            case_glossary = case.get("glossary") or []
            for sentence in split_sentences(reference):
                try:
                    res = translator.translate(sentence, target_lang=target_lang, source_lang=lang)
                    text, conf, uncertain = res.text, res.confidence, res.uncertain
                except Exception as exc:  # noqa: BLE001
                    text, conf, uncertain = "", 0.0, True
                    out["errors"].append(f"translate: {type(exc).__name__}: {exc}")
                check = check_key_info(sentence, text, case_glossary, None)
                details.append({"sentence": sentence, **check})
                translations.append({"sentence": sentence, "translation": text,
                                     "confidence": conf, "uncertain": bool(uncertain)})
            # must_keep 按整条用例的完整译文检查，避免要求每个短句都凭空包含全部关键词
            if case.get("must_keep"):
                joined = " ".join(t["translation"] for t in translations)
                keep = check_key_info("", joined, None, case.get("must_keep"))
                if keep.get("checks"):
                    details.append({"sentence": "（整条用例译文）", **keep})
            total_hits = sum(d["hits"] for d in details)
            total_checks = sum(d["total"] for d in details)
            fidelity = round(total_hits / total_checks, 4) if total_checks else 1.0
        else:
            out["errors"].append("翻译评测跳过：没有可用的翻译后端")
    out["translation_fidelity"] = fidelity
    out["translation_details"] = details
    out["translations"] = translations
    out["score"] = round(0.5 * float(err["accuracy"]) + 0.5 * float(fidelity), 4)
    return out


# ---------------------------------------------------------------------- 整体评测
def evaluate_manifest(config: dict, manifest_path: str | Path, *, mode: Optional[str] = None,
                      target: Optional[float] = None, use_llm: bool = True,
                      only: Optional[str] = None, store=None, router=None, log=None) -> dict:
    root = Path(config.get("_config_path") or Path.cwd()).resolve().parent
    manifest_path = Path(manifest_path)
    if not manifest_path.is_file():
        raise FileNotFoundError(f"找不到校准清单：{manifest_path}")
    manifest_dir = manifest_path.resolve().parent
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    mode = mode or (config.get("interpret") or {}).get("mode") or "standard"
    target = float(target if target is not None else manifest.get("target") or 0.98)

    from .pipeline import OfflineInterpreter
    interp = OfflineInterpreter(config, store=store, router=router)
    results: list[dict] = []
    for case in manifest.get("cases") or []:
        cid = str(case.get("id") or "")
        if only and cid != only:
            continue
        if log:
            log(f"[校准] {cid} …")
        res = evaluate_case(case, config, root=root, manifest_dir=manifest_dir, mode=mode,
                            store=store, router=router, interpreter=interp, use_llm=use_llm)
        results.append(res)
        if log:
            a = res["asr"]
            log(f"          ASR {a['metric']}={a['rate']:.2%} 准确率={a['accuracy']:.2%} | "
                f"关键信息保真={res['translation_fidelity']:.2%} | 综合={res['score']:.2%}")
    if not results:
        raise ValueError("校准清单里没有匹配的用例")

    weights = [max(1, len(r.get("reference") or "")) for r in results]
    def wmean(values: list[float]) -> float:
        return round(sum(v * w for v, w in zip(values, weights)) / max(1, sum(weights)), 4)

    summary = {
        "name": manifest.get("name") or manifest_path.name,
        "manifest": str(manifest_path),
        "mode": mode,
        "target": target,
        "cases": len(results),
        "asr_accuracy": wmean([r["asr"]["accuracy"] for r in results]),
        "translation_fidelity": wmean([r["translation_fidelity"] for r in results]),
        "score": wmean([r["score"] for r in results]),
        "min_case_score": min(r["score"] for r in results),
        "worst_asr_case": min(results, key=lambda r: r["asr"]["accuracy"])["id"],
        "worst_translation_case": min(results, key=lambda r: r["translation_fidelity"])["id"],
        "uncertain_segments": sum(1 for r in results for t in r.get("translations") or [] if t["uncertain"]),
    }
    summary["passed"] = bool(summary["score"] >= target)
    summary["gap_to_target"] = round(max(0.0, target - summary["score"]), 4)
    return {"summary": summary, "results": results,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}


def render_report(report: dict) -> str:
    s = report["summary"]
    lines = [
        f"# 离线同传校准报告 — {s['name']}",
        "",
        f"- 时间：{report.get('generated_at', '')}",
        f"- 模式：`{s['mode']}`；目标：**{s['target']:.0%}**",
        f"- 识别加权准确率：**{s['asr_accuracy']:.2%}**",
        f"- 翻译关键信息保真率：**{s['translation_fidelity']:.2%}**",
        f"- 综合得分：**{s['score']:.2%}**（最低单条 {s['min_case_score']:.2%}；"
        f"距目标 {s['gap_to_target']:.2%}）",
        f"- 结论：{'✅ 达标' if s['passed'] else '❌ 未达标'}（{s['cases']} 条用例，"
        f"低置信片段 {s['uncertain_segments']} 句）",
        "",
        "| 用例 | 语种 | ASR 指标 | 错误率 | 识别准确率 | 关键信息保真 | 综合 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in report["results"]:
        a = r["asr"]
        lines.append(f"| {r['id']} | {r['lang']} → {r['target_lang']} | {a['metric']} | "
                     f"{a['rate']:.2%} | {a['accuracy']:.2%} | {r['translation_fidelity']:.2%} | {r['score']:.2%} |")
    lines += ["", "## 逐条明细", ""]
    for r in report["results"]:
        lines.append(f"### {r['id']}（{r['lang']} → {r['target_lang']}）")
        lines.append(f"- 标准原文：{r['reference']}")
        lines.append(f"- 识别结果：{r['hypothesis'] or '（空）'}")
        for t in r.get("translations") or []:
            flag = " ⚠低置信" if t.get("uncertain") else ""
            lines.append(f"- 译文：{t['sentence']} → {t['translation']}{flag}")
        for d in r.get("translation_details") or []:
            if d.get("checks"):
                misses = [c["token"] for c in d["checks"] if not c["ok"]]
                if misses:
                    lines.append(f"- 缺失关键信息：{', '.join(misses)}")
        if r.get("errors"):
            lines.append(f"- 错误：{'; '.join(r['errors'])}")
        lines.append("")
    return "\n".join(lines)


def default_output_dir(config: dict) -> Path:
    from ..config import resolve_config_path
    return resolve_config_path(config, "output/calibration")


def write_report(report: dict, config: dict) -> tuple[Path, Path]:
    out_dir = default_output_dir(config)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    json_path = out_dir / f"calibration-{stamp}.json"
    md_path = out_dir / f"calibration-{stamp}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(render_report(report), encoding="utf-8")
    return json_path, md_path


__all__ = [
    "normalize_text", "tokenize", "levenshtein", "char_error_rate", "word_error_rate",
    "asr_error", "split_sentences", "check_key_info", "evaluate_case", "evaluate_manifest",
    "render_report", "write_report", "default_output_dir",
]