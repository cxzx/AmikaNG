#!/usr/bin/env python3
"""开源数据集清洗闸门（AmikaNG 青龙精神元多模态模型）。

在把任何新下载的开源语料并入训练前执行统一清洗：
- NFKC 归一化 / HTML 去标签 / URL、邮箱、密钥脱敏 / 控制字符清理；
- 长度、断句重复、n-gram 重复率、字符脚本语言过滤；
- 精确去重 + SimHash 近重复去重；
- 可选许可证白名单与缺失许可证隔离；
- 可选评测集 13-gram 污染检查（防止 val/test 泄漏到训练）；
- 输出 clean.jsonl.gz、dropped.jsonl.gz 与 manifest.json（passed/统计/哈希）。
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import html
import json
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

SECRET_PATTERNS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9_]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{0,4000}?-----END [A-Z ]*PRIVATE KEY-----"),
]
TAG_RE = re.compile(r"</?(?:script|style|div|span|p|a|br|li|ul|ol|h[1-6]|table|tr|td|img|meta|link|iframe|nav|footer|header|section|article|strong|em|b|i)\b[^>]{0,300}>", re.I)
URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d{9}(?!\d)")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WS_RE = re.compile(r"[ \t\u00a0\u3000]+")
NL_RE = re.compile(r"\n{3,}")
BOILER_RE = re.compile(r"(?i)(accept (?:all )?cookies|cookie policy|privacy policy|subscribe to our newsletter|sign up for our newsletter)")
URL_LINE_RE = re.compile(r"^\s*(?:https?://\S+|www\.\S+|分享到.{0,20}|Share (?:this|on).{0,30}|Read more|阅读原文|点击查看.{0,20}|版权所有.{0,80}|Copyright ©?.{0,80}|All rights reserved.{0,20})\s*$", re.I)
LETTER_RE = re.compile(r"[^\W\d_]", re.U)
HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
LATIN_RE = re.compile(r"[A-Za-z]")
CYR_RE = re.compile(r"[\u0400-\u04ff]")
HANGUL_RE = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
THAI_RE = re.compile(r"[\u0e00-\u0e7f]")
KANA_RE = re.compile(r"[\u3040-\u30ff]")
TOKEN_RE = re.compile(r"[A-Za-z\u0400-\u04ff0-9_]+|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af\u0e00-\u0e7f]", re.U)


def clean_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = html.unescape(s)
    s = TAG_RE.sub(" ", s)
    s = URL_RE.sub(" ", s)
    s = EMAIL_RE.sub(" [EMAIL] ", s)
    s = PHONE_RE.sub(" [PHONE] ", s)
    lines = []
    for ln in s.split("\n"):
        ln = WS_RE.sub(" ", ln).strip()
        if not ln or URL_LINE_RE.match(ln) or BOILER_RE.search(ln) or len(ln) > 4000:
            continue
        lines.append(ln)
    s = CTRL_RE.sub("", "\n".join(lines))
    for p in SECRET_PATTERNS:
        s = p.sub("[REDACTED_SECRET]", s)
    return NL_RE.sub("\n\n", s).strip()


def script_ok(text: str, lang: str) -> bool:
    letters = max(1, len(LETTER_RE.findall(text)))
    han = len(HAN_RE.findall(text)); cyr = len(CYR_RE.findall(text)); hangul = len(HANGUL_RE.findall(text))
    arab = len(ARABIC_RE.findall(text)); thai = len(THAI_RE.findall(text)); lat = len(LATIN_RE.findall(text))
    kana = len(KANA_RE.findall(text))
    if lang == "zh": return han / letters >= 0.25
    if lang == "ru": return cyr / letters >= 0.35
    if lang == "ko": return hangul / letters >= 0.25
    if lang == "ar": return arab / letters >= 0.35
    if lang == "th": return thai / letters >= 0.35
    if lang == "ja": return kana / letters >= 0.12
    if lang == "en": return lat / letters >= 0.55 and han / letters < 0.05
    return lat / letters >= 0.45


def simhash64(text: str) -> int:
    toks = TOKEN_RE.findall(text.lower())
    if len(toks) < 2:
        return 0
    feats = [hash(tuple(toks[i:i + 2])) for i in range(len(toks) - 1)]
    if len(feats) > 4000:
        feats = feats[::max(1, len(feats) // 4000)][:4000]
    vec = [0] * 64
    for f in feats:
        h = f & 0xFFFFFFFFFFFFFFFF
        for b in range(64):
            vec[b] += 1 if (h >> b) & 1 else -1
    out = 0
    for b in range(64):
        if vec[b] > 0:
            out |= 1 << b
    return out


class NearDupIndex:
    def __init__(self, max_hamming: int = 8):
        self.max_hamming = int(max_hamming)
        self.buckets: Dict[Tuple[int, int], List[int]] = collections.defaultdict(list)
        self.sigs: List[int] = []
        self.lens: List[int] = []

    def _chunks(self, sig: int) -> List[int]:
        return [(sig >> (16 * i)) & 0xFFFF for i in range(4)]

    def seen_near(self, sig: int, length: int) -> bool:
        if sig == 0:
            return False
        cand = set()
        for i, ch in enumerate(self._chunks(sig)):
            cand.update(self.buckets.get((i, ch), ()))
        for j in cand:
            if (sig ^ self.sigs[j]).bit_count() <= self.max_hamming:
                la, lb = max(1, length), max(1, self.lens[j])
                if min(la, lb) / max(la, lb) >= 0.7:
                    return True
        return False

    def add(self, sig: int, length: int) -> None:
        if sig == 0:
            return
        idx = len(self.sigs)
        self.sigs.append(sig)
        self.lens.append(length)
        for i, ch in enumerate(self._chunks(sig)):
            self.buckets[(i, ch)].append(idx)


class ContaminationIndex:
    """训练文档若命中评测集的连续 n-gram（默认 13）即判为污染并丢弃。"""

    def __init__(self, eval_texts: Iterable[str], n: int = 13):
        self.n = max(3, int(n))
        self.grams = set()
        for t in eval_texts:
            toks = TOKEN_RE.findall(str(t).lower())
            for i in range(0, max(0, len(toks) - self.n + 1)):
                self.grams.add(hash(tuple(toks[i:i + self.n])))
        self.enabled = bool(self.grams)

    def contaminated(self, text: str) -> bool:
        if not self.enabled:
            return False
        toks = TOKEN_RE.findall(text.lower())
        for i in range(0, max(0, len(toks) - self.n + 1)):
            if hash(tuple(toks[i:i + self.n])) in self.grams:
                return True
        return False


def _repeat_bad(text: str, token_repeat_min: float = 0.45) -> bool:
    nonempty = [x for x in text.split("\n") if x.strip()]
    if len(nonempty) >= 5 and len(set(x.strip().lower() for x in nonempty)) / len(nonempty) < 0.5:
        return True
    words = TOKEN_RE.findall(text.lower())
    if len(words) >= 100:
        ratio = len(set(tuple(words[i:i + 5]) for i in range(len(words) - 4))) / max(1, len(words) - 4)
        if ratio < token_repeat_min:
            return True
    return False


LICENSE_OK_DEFAULT = {
    "cc0", "cc0-1.0", "cc-by", "cc-by-4.0", "cc-by-sa", "cc-by-sa-4.0",
    "mit", "apache-2.0", "apache2", "public-domain", "public_domain", "odc-by", "cdla-permissive-2.0",
}


def license_allowed(license_s: str, allowed: Set[str]) -> bool:
    """允许 CC-BY-2.0-FR 这类版本/地区变体匹配 cc-by 白名单前缀。"""
    norm = str(license_s or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not norm:
        return False
    allow = {str(a).strip().lower().replace("_", "-").replace(" ", "-") for a in allowed}
    if norm in allow:
        return True
    for a in allow:
        if not a:
            continue
        if norm.startswith(a) and len(norm) > len(a) and norm[len(a)] in "-.":
            return True
    return False


def clean_records(records: Iterable[Dict[str, Any]], *, min_chars: int = 50, max_chars: int = 20000,
                  require_license: bool = False, allowed_licenses: Optional[Set[str]] = None,
                  contamination: Optional[ContaminationIndex] = None, near_hamming: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any], List[Dict[str, Any]]]:
    stats: Dict[str, Any] = collections.Counter({"in_docs": 0, "kept_docs": 0, "kept_chars": 0})
    dropped: List[Dict[str, Any]] = []
    kept: List[Dict[str, Any]] = []
    seen_exact = set()
    near = NearDupIndex(max_hamming=near_hamming)
    allow = {x.strip().lower() for x in (allowed_licenses or LICENSE_OK_DEFAULT)}
    for rec in records:
        stats["in_docs"] += 1
        if not isinstance(rec, dict):
            stats["drop_not_dict"] += 1
            continue
        text = clean_text(rec.get("text", ""))
        lang = str(rec.get("lang", "") or "").strip().lower()
        license_s = str(rec.get("license", "") or "").strip().lower()
        reason = ""
        if require_license and not license_s:
            reason = "drop_missing_license"
        elif require_license and allow and not license_allowed(license_s, allow):
            reason = "drop_license"
        elif len(text) < min_chars or len(text) > max_chars:
            reason = "drop_short_long"
        elif lang and not script_ok(text, lang):
            reason = "drop_lang"
        elif _repeat_bad(text):
            reason = "drop_repetition"
        else:
            letters = len(LETTER_RE.findall(text))
            if letters / max(1, len(text)) < (0.08 if lang in ("zh", "ja") else 0.35):
                reason = "drop_quality"
        if not reason and contamination is not None and contamination.contaminated(text):
            reason = "drop_contamination"
        if not reason:
            h = hashlib.sha1(text.lower().encode("utf-8")).hexdigest()
            if h in seen_exact:
                reason = "drop_exact_dup"
            else:
                sig = simhash64(text)
                if near.seen_near(sig, len(text)):
                    reason = "drop_near_dup"
                else:
                    seen_exact.add(h)
                    near.add(sig, len(text))
        if reason:
            stats[reason] += 1
            if len(dropped) < 2000:
                dropped.append({"reason": reason, "id": rec.get("id"), "source": rec.get("source"), "chars": len(text)})
            continue
        out = dict(rec)
        out["text"] = text
        out["clean_version"] = "amika_clean_gate_v1"
        kept.append(out)
        stats["kept_docs"] += 1
        stats["kept_chars"] += len(text)
    stats["out_docs"] = len(kept)
    stats["pass_rate"] = round(len(kept) / max(1, stats["in_docs"]), 5)
    stats["passed"] = bool(len(kept) > 0)
    return kept, dict(stats), dropped


def iter_jsonl(path: str | Path) -> Iterable[Dict[str, Any]]:
    path = Path(path)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(str(path), "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if isinstance(obj, dict):
                yield obj


def write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(str(path), "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="raw JSONL/JSONL.GZ (fields: text, lang, source, license)")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--min-chars", type=int, default=50)
    ap.add_argument("--max-chars", type=int, default=20000)
    ap.add_argument("--require-license", action="store_true")
    ap.add_argument("--allowed-licenses", default=",".join(sorted(LICENSE_OK_DEFAULT)))
    ap.add_argument("--eval-texts", default="", help="可选：评测集纯文本一行一条，用于 13-gram 污染过滤")
    ap.add_argument("--near-hamming", type=int, default=8)
    ap.add_argument("--max-docs", type=int, default=0)
    args = ap.parse_args(argv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    eval_texts: List[str] = []
    if args.eval_texts and Path(args.eval_texts).is_file():
        eval_texts = [ln.strip() for ln in Path(args.eval_texts).read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
    contam = ContaminationIndex(eval_texts) if eval_texts else None
    recs = []
    for i, r in enumerate(iter_jsonl(args.input)):
        recs.append(r)
        if args.max_docs and i + 1 >= args.max_docs:
            break
    allowed = {x.strip().lower() for x in args.allowed_licenses.split(",") if x.strip()}
    kept, stats, dropped = clean_records(recs, min_chars=args.min_chars, max_chars=args.max_chars,
                                         require_license=args.require_license, allowed_licenses=allowed,
                                         contamination=contam, near_hamming=args.near_hamming)
    clean_path = out_dir / "clean.jsonl.gz"
    drop_path = out_dir / "dropped.jsonl.gz"
    write_jsonl(clean_path, kept)
    write_jsonl(drop_path, dropped)
    manifest = {
        "stage": "open_dataset_clean_gate_v1", "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "input": str(args.input), "clean_output": str(clean_path), "dropped_output": str(drop_path),
        "stats": stats, "eval_texts_lines": len(eval_texts), "contamination_n": 13,
        "require_license": bool(args.require_license), "allowed_licenses": sorted(allowed),
        "sha256_clean": hashlib.sha256(clean_path.read_bytes()).hexdigest() if clean_path.is_file() else "",
        "honesty": "清洗后的开源语料仍需抽样人工复核版权/隐私后才能并入正式训练；本闸门不替代许可证法律判断。",
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0 if stats.get("passed") else 2


if __name__ == "__main__":
    raise SystemExit(main())
