"""Amika 自研 ASR 解码后端（0.29.0）：字符 n-gram 语言模型 + CTC 前缀束搜索。

纯标准库 + NumPy，替代外部 KenLM / pyctcdecode：
  * CharNgramLM：从文本语料统计字符 unigram/bigram 对数概率（加 K 平滑 + 回退）；
  * ctc_prefix_beam_search：标准 CTC 前缀束搜索（合并 blank/重复字符前缀），并用 LM 重打分；
  * train_lm_file：从 JSONL/TXT 语料训练并保存 `asr_lm.json`。

边界：字符级 n-gram 只能改善局部搭配与常见词，不能替代大规模语言模型，也不能把低质量
声学模型的乱码变成可靠转写；仍需真实语料和评测。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Iterable, Optional

import numpy as np

LM_VERSION = "0.29.0-char-ngram"
LM_FILE = "asr_lm.json"
NEG_INF = -1e30


class CharNgramLM:
    def __init__(self, *, alpha: float = 0.2):
        self.alpha = float(alpha)
        self.uni: dict[str, float] = {}
        self.bigram: dict[str, dict[str, float]] = {}
        self.total = 0.0
        self.vocab: set[str] = set()
        self._log_total: Optional[float] = None
        self._log_uni: dict[str, float] = {}

    def train(self, texts: Iterable[str]) -> "CharNgramLM":
        from collections import Counter, defaultdict
        uni: Counter[str] = Counter()
        bi: dict[str, Counter[str]] = defaultdict(Counter)
        total = 0
        for text in texts:
            s = "".join(str(text or "").split())
            if not s:
                continue
            prev = ""
            for ch in s:
                uni[ch] += 1
                total += 1
                if prev:
                    bi[prev][ch] += 1
                prev = ch
        self.uni = dict(uni)
        self.bigram = {k: dict(v) for k, v in bi.items()}
        self.total = float(total)
        self.vocab = set(uni)
        self._log_total = None
        self._log_uni = {}
        return self

    @classmethod
    def from_file(cls, path: str | Path, *, alpha: float = 0.2) -> "CharNgramLM":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        lm = cls(alpha=float(data.get("alpha", alpha)))
        lm.uni = {str(k): float(v) for k, v in (data.get("uni") or {}).items()}
        lm.bigram = {str(k): {str(k2): float(v2) for k2, v2 in (v or {}).items()}
                     for k, v in (data.get("bigram") or {}).items()}
        lm.total = float(data.get("total") or sum(lm.uni.values()))
        lm.vocab = set(lm.uni)
        return lm

    def save(self, path: str | Path) -> str:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": LM_VERSION, "alpha": self.alpha, "total": self.total,
                   "uni": self.uni, "bigram": self.bigram,
                   "vocab_size": len(self.vocab)}
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(p)

    def _uni_logp(self, ch: str) -> float:
        if self._log_total is None:
            self._log_total = math.log(max(self.total + self.alpha * (len(self.vocab) + 1), 1e-9))
        count = self.uni.get(ch, 0.0)
        return math.log((count + self.alpha) / math.exp(self._log_total))

    def logp(self, prev: Optional[str], ch: str) -> float:
        """字符条件对数概率 P(ch | prev)，无 bigram 统计时回退 unigram。"""
        if prev is not None:
            row = self.bigram.get(prev)
            if row:
                row_total = sum(row.values())
                c = row.get(ch, 0.0)
                if c > 0:
                    v = max(1, len(row) + len(self.vocab))
                    return math.log((c + self.alpha) / (row_total + self.alpha * v))
        return self._uni_logp(ch) - 1.0

    def score(self, text: str) -> float:
        s = "".join(str(text or "").split())
        if not s:
            return 0.0
        total = self._uni_logp(s[0])
        for a, b in zip(s, s[1:]):
            total += self.logp(a, b)
        return total


def _logaddexp(a: float, b: float) -> float:
    if a <= NEG_INF / 2:
        return b
    if b <= NEG_INF / 2:
        return a
    if a < b:
        a, b = b, a
    return a + math.log1p(math.exp(b - a))


def ctc_prefix_beam_search(log_probs: np.ndarray, vocab: list[str], *, lm: Optional[CharNgramLM] = None,
                           beam_size: int = 8, lm_weight: float = 0.25, blank: int = 0,
                           top_k: int = 8) -> tuple[str, float]:
    """CTC 前缀束搜索（log 域），返回 (文本, 融合分数)。"""
    lp = np.asarray(log_probs, dtype=np.float64)
    if lp.ndim != 2:
        raise ValueError("log_probs 需为 [T, V]")
    if lp.size == 0:
        return "", 0.0
    V = lp.shape[1]
    k = max(1, min(int(top_k), V))
    beams: dict[tuple[int, ...], tuple[float, float]] = {(): (0.0, NEG_INF)}
    for t in range(lp.shape[0]):
        frame = lp[t]
        order = np.argsort(frame)[::-1][:k]
        new: dict[tuple[int, ...], list[float]] = {}

        def add(prefix: tuple[int, ...], pb: float, pnb: float) -> None:
            cur = new.get(prefix)
            if cur is None:
                new[prefix] = [pb, pnb]
            else:
                cur[0] = _logaddexp(cur[0], pb)
                cur[1] = _logaddexp(cur[1], pnb)

        for prefix, (pb, pnb) in beams.items():
            last = prefix[-1] if prefix else None
            add(prefix, _logaddexp(pb, pnb) + float(frame[blank]), NEG_INF)
            for c_raw in order:
                c = int(c_raw)
                if c == blank:
                    continue
                p = float(frame[c])
                if c == last:
                    # 重复字符：非 blank 连续重复折叠为原前缀；blank 后重复产生新字符
                    add(prefix, NEG_INF, pnb + p)
                    add(prefix + (c,), NEG_INF, pb + p)
                else:
                    add(prefix + (c,), NEG_INF, _logaddexp(pb, pnb) + p)
        scored = []
        for prefix, (pb, pnb) in new.items():
            prob = _logaddexp(pb, pnb)
            text = "".join(vocab[i] if 0 <= i < len(vocab) else "" for i in prefix)
            total = prob + (float(lm_weight) * lm.score(text) if lm is not None else 0.0)
            scored.append((total, prefix, prob, pnb))
        scored.sort(key=lambda x: x[0], reverse=True)
        beams = {prefix: (pb, pnb) for _, prefix, pb, pnb in scored[:max(1, int(beam_size))]}
    best_text, best_score = "", NEG_INF
    for prefix, (pb, pnb) in beams.items():
        prob = _logaddexp(pb, pnb)
        text = "".join(vocab[i] if 0 <= i < len(vocab) else "" for i in prefix)
        total = prob + (float(lm_weight) * lm.score(text) if lm is not None else 0.0)
        if total > best_score:
            best_text, best_score = text, total
    return best_text, best_score


def _iter_corpus_texts(corpus_dir: str | Path) -> Iterable[str]:
    root = Path(corpus_dir)
    if root.is_file():
        files = [root]
    else:
        files = sorted([p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in (".jsonl", ".json", ".txt", ".md")])
    for f in files:
        try:
            if f.suffix.lower() == ".jsonl":
                for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                        if isinstance(row, dict) and row.get("text"):
                            yield str(row["text"])
                    except Exception:
                        continue
            elif f.suffix.lower() == ".json":
                data = json.loads(f.read_text(encoding="utf-8", errors="ignore"))
                rows = data if isinstance(data, list) else (data.get("rows") if isinstance(data, dict) else [])
                for row in rows or []:
                    if isinstance(row, dict) and row.get("text"):
                        yield str(row["text"])
            else:
                yield f.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue


def train_lm_file(corpus_dir: str | Path, out_path: str | Path, *, alpha: float = 0.2) -> dict:
    lm = CharNgramLM(alpha=alpha).train(_iter_corpus_texts(corpus_dir))
    op = Path(out_path)
    if op.is_dir() or op.suffix.lower() != ".json":
        op = op / LM_FILE
    out = lm.save(op)
    return {"ok": True, "engine": "amika-self-char-ngram-lm", "corpus": str(corpus_dir),
            "out": out, "vocab_size": len(lm.vocab), "total_chars": int(lm.total),
            "bigram_rows": len(lm.bigram)}


def lm_status(model_dir: str | Path) -> dict:
    p = Path(model_dir) / LM_FILE
    if not p.is_file():
        return {"ok": False, "path": str(p), "available": False}
    try:
        lm = CharNgramLM.from_file(p)
        return {"ok": True, "path": str(p), "available": True, "vocab_size": len(lm.vocab),
                "total_chars": int(lm.total), "bigram_rows": len(lm.bigram), "version": LM_VERSION}
    except Exception as exc:
        return {"ok": False, "path": str(p), "available": False, "error": f"{type(exc).__name__}: {exc}"}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Amika 自研字符 n-gram ASR 语言模型")
    ap.add_argument("action", choices=["train", "status"])
    ap.add_argument("--corpus", default="data/speech_multi/corpus_all")
    ap.add_argument("--out", default="data/speech_multi/pro_asr/asr_lm.json")
    ap.add_argument("--alpha", type=float, default=0.2)
    args = ap.parse_args(argv)
    if args.action == "train":
        print(json.dumps(train_lm_file(args.corpus, args.out, alpha=args.alpha), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(lm_status(Path(args.out).parent), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())