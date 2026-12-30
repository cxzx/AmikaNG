"""Amika 自研字节级 BPE 分词器（纯原创实现，不依赖任何第三方分词库 / 开源模型代码）。

设计（从零实现，仅借鉴公开的 BPE 思路）：
  * 词表 = 4 个特殊标记（<|end|> <|user|> <|assistant|> <|sys|>）+ 256 个原始字节 + 训练得到的合并 token；
  * 训练：在语料上反复统计相邻 token 对，把最高频的一对合并成新 token（记录合并表 ranks）；
  * 编码：把文本按正则切成小块 → UTF-8 字节 → 按 ranks 贪心合并；
  * 解码：把 token 展开回字节再按 UTF-8 解码；
  * 序列化：JSON（specials / merges），体积小、可跨平台复现。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Iterable, Optional

SPECIALS = ["<|end|>", "<|user|>", "<|assistant|>", "<|sys|>"]
SPECIAL_IDS = {name: i for i, name in enumerate(SPECIALS)}
END_ID = SPECIAL_IDS["<|end|>"]
USER_ID = SPECIAL_IDS["<|user|>"]
ASSISTANT_ID = SPECIAL_IDS["<|assistant|>"]
SYS_ID = SPECIAL_IDS["<|sys|>"]
BYTE_OFFSET = len(SPECIALS)            # 4
BASE_VOCAB = BYTE_OFFSET + 256         # 260
# 正则切块：英文/数字/空白/标点/单字（中文等逐字），避免超长块拖慢合并
_CHUNK_RE = re.compile(r"[A-Za-z]+|\d+|\s+|.", re.UNICODE | re.DOTALL)


class SelfTokenizer:
    def __init__(self, merges: Optional[list] = None, specials: Optional[list] = None):
        self.specials = list(specials or SPECIALS)
        self.special_ids = {s: i for i, s in enumerate(self.specials)}
        self.merges: list[tuple[int, int]] = [tuple(m) for m in (merges or [])]
        self.ranks: dict[tuple[int, int], int] = {}
        self._rebuild()

    # ------------------------------------------------------------------ 词表构建
    def _rebuild(self) -> None:
        self.ranks = {pair: i for i, pair in enumerate(self.merges)}
        base = len(self.specials) + 256
        tok_bytes: list[bytes] = []
        for s in self.specials:
            tok_bytes.append(s.encode("utf-8"))
        for b in range(256):
            tok_bytes.append(bytes([b]))
        for a, b in self.merges:
            tok_bytes.append(tok_bytes[a] + tok_bytes[b])
        self.tok_bytes = tok_bytes
        self.vocab_size = len(tok_bytes)

    @property
    def base_vocab(self) -> int:
        return len(self.specials) + 256

    # ------------------------------------------------------------------ 训练
    def train(self, texts: Iterable[str], *, vocab_size: int = 760, min_pair_count: int = 2,
              max_chars: int = 120000, verbose: bool = False) -> "SelfTokenizer":
        """在文本语料上学习 BPE 合并表，直到词表达到 vocab_size 或没有可合并的对。"""
        chunks: list[list[int]] = []
        total = 0
        for text in texts:
            for piece in _CHUNK_RE.findall(str(text or "")):
                ids = [BYTE_OFFSET + b for b in piece.encode("utf-8", errors="replace")]
                if ids:
                    chunks.append(ids)
                    total += len(ids)
            if total >= max_chars:
                break
        target_merges = max(0, int(vocab_size) - BASE_VOCAB)
        merges: list[tuple[int, int]] = []
        for step in range(target_merges):
            counts: Counter = Counter()
            for seq in chunks:
                if len(seq) < 2:
                    continue
                prev = seq[0]
                for cur in seq[1:]:
                    counts[(prev, cur)] += 1
                    prev = cur
            if not counts:
                break
            pair, freq = counts.most_common(1)[0]
            if freq < min_pair_count:
                break
            new_id = BASE_VOCAB + len(merges)
            merges.append((int(pair[0]), int(pair[1])))
            a, b = pair
            # 在每个块中把所有不重叠的 (a,b) 替换成 new_id
            for i, seq in enumerate(chunks):
                if len(seq) < 2:
                    continue
                out = []
                j = 0
                n = len(seq)
                changed = False
                while j < n:
                    if j + 1 < n and seq[j] == a and seq[j + 1] == b:
                        out.append(new_id)
                        j += 2
                        changed = True
                    else:
                        out.append(seq[j])
                        j += 1
                if changed:
                    chunks[i] = out
            if verbose and (step + 1) % 100 == 0:
                print(f"[tokenizer] merge {step + 1}/{target_merges} 词表={new_id + 1} 频次={freq}", flush=True)
        self.merges = merges
        self._rebuild()
        return self

    # ------------------------------------------------------------------ 编码 / 解码
    def _encode_piece(self, piece: str) -> list[int]:
        seq = [BYTE_OFFSET + b for b in piece.encode("utf-8", errors="replace")]
        if len(seq) < 2 or not self.ranks:
            return seq
        ranks = self.ranks
        while len(seq) >= 2:
            best_rank = None
            best_pair = None
            for i in range(len(seq) - 1):
                r = ranks.get((seq[i], seq[i + 1]))
                if r is not None and (best_rank is None or r < best_rank):
                    best_rank = r
                    best_pair = (seq[i], seq[i + 1])
            if best_pair is None:
                break
            a, b = best_pair
            new_id = BASE_VOCAB + best_rank
            out = []
            i = 0
            n = len(seq)
            while i < n:
                if i + 1 < n and seq[i] == a and seq[i + 1] == b:
                    out.append(new_id)
                    i += 2
                else:
                    out.append(seq[i])
                    i += 1
            seq = out
        return seq

    def encode(self, text: str, *, allowed_special: bool = True) -> list[int]:
        s = str(text or "")
        ids: list[int] = []
        if allowed_special and self.specials:
            pat = "(" + "|".join(re.escape(sp) for sp in self.specials) + ")"
            parts = re.split(pat, s)
        else:
            parts = [s]
        for part in parts:
            if not part:
                continue
            sp_id = self.special_ids.get(part)
            if sp_id is not None:
                ids.append(sp_id)
                continue
            for piece in _CHUNK_RE.findall(part):
                ids.extend(self._encode_piece(piece))
        return ids

    def decode(self, ids: Iterable[int], *, skip_special: bool = True) -> str:
        buf: list[bytes] = []
        nspec = len(self.specials)
        for i in ids:
            i = int(i)
            if i < 0 or i >= self.vocab_size:
                continue
            if i < nspec:
                if not skip_special:
                    buf.append(self.tok_bytes[i])
                continue
            buf.append(self.tok_bytes[i])
        return b"".join(buf).decode("utf-8", errors="replace")

    # ------------------------------------------------------------------ 序列化
    def to_dict(self) -> dict:
        return {"version": 1, "specials": self.specials, "merges": [list(m) for m in self.merges]}

    def save(self, path) -> str:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")
        return str(p)

    @classmethod
    def load(cls, path) -> "SelfTokenizer":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(merges=data.get("merges") or [], specials=data.get("specials") or SPECIALS)

    @classmethod
    def from_file(cls, path) -> "SelfTokenizer":
        return cls.load(path)