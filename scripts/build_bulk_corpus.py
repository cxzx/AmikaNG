"""把仓库里的中文文本（文档/笔记/资料）汇总成超模可用的正文语料。

目的：现有对话语料只有 15.2 万字，BPE 训练到 1,549 词表就没有可合并的对（见 §13），
先把仓库里已有的中文正文抽出来，才能把词表与语言训练往前推。

用法：
  python scripts/build_bulk_corpus.py                 # 预演，只打印统计
  python scripts/build_bulk_corpus.py --apply         # 写入 data/corpus_bulk/passages.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 只在仓库内部取材，来源清楚、可追溯；外部语料另行登记。
SOURCE_DIRS = ("docs", "team", "corpus", "samples")
ROOT_GLOBS = ("*.md", "README*")
EXTS = {".md", ".txt"}
MIN_PASSAGE = 80          # 短碎片丢掉
MAX_PASSAGE = 600         # 段落太长就切
CJK = re.compile(r"[\u4e00-\u9fff]")

CODE_FENCE = re.compile(r"```.*?```", re.S)
INLINE_CODE = re.compile(r"`[^`]*`")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
MD_TABLE_SEP = re.compile(r"^\|?[\s:|-]+\|$", re.M)
URL = re.compile(r"https?://\S+")
SPACES = re.compile(r"[ \t\u00a0]+")


def clean(text: str) -> str:
    text = CODE_FENCE.sub("\n", text)
    text = INLINE_CODE.sub("", text)
    text = MD_LINK.sub(r"\1", text)
    text = MD_TABLE_SEP.sub("", text)
    text = URL.sub("", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.M)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.M)
    text = re.sub(r"^\s*\d+[.)]\s+", "", text, flags=re.M)
    text = text.replace("\r\n", "\n")
    text = SPACES.sub(" ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def chunks(text: str) -> list[str]:
    out: list[str] = []
    for block in re.split(r"\n\s*\n", text):
        block = block.strip()
        if not block:
            continue
        if len(block) <= MAX_PASSAGE:
            out.append(block)
            continue
        for i in range(0, len(block), MAX_PASSAGE):
            piece = block[i:i + MAX_PASSAGE].strip()
            if piece:
                out.append(piece)
    return out


def iter_files() -> list[Path]:
    seen: set[Path] = set()
    files: list[Path] = []
    for d in SOURCE_DIRS:
        base = ROOT / d
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if p.is_file() and p.suffix.lower() in EXTS:
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    files.append(p)
    for pattern in ROOT_GLOBS:
        for p in ROOT.glob(pattern):
            if p.is_file() and p.suffix.lower() in EXTS:
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    files.append(p)
    return files


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="真正写盘")
    ap.add_argument("--out", default="data/corpus_bulk/passages.jsonl")
    ap.add_argument("--min-cjk", type=int, default=20, help="一段至少含多少汉字才收")
    a = ap.parse_args()

    files = iter_files()
    rows: list[dict] = []
    seen_hash: set[str] = set()
    dropped_short = dropped_dup = 0
    for p in files:
        try:
            raw = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for piece in chunks(clean(raw)):
            if len(piece) < MIN_PASSAGE:
                dropped_short += 1
                continue
            if len(CJK.findall(piece)) < a.min_cjk:
                dropped_short += 1
                continue
            h = hashlib.sha1(piece.encode("utf-8")).hexdigest()
            if h in seen_hash:
                dropped_dup += 1
                continue
            seen_hash.add(h)
            rows.append({"text": piece, "src": str(p.relative_to(ROOT)).replace("\\", "/"), "sha1": h})

    chars = sum(len(r["text"]) for r in rows)
    cjk_chars = sum(len(CJK.findall(r["text"])) for r in rows)
    by_src: dict[str, int] = {}
    for r in rows:
        top = r["src"].split("/")[0]
        by_src[top] = by_src.get(top, 0) + len(r["text"])

    stats = {
        "files": len(files), "passages": len(rows), "chars": chars, "cjk_chars": cjk_chars,
        "est_tokens_char_level": chars,           # 字符级词表下 1 字≈1 token
        "dropped_short": dropped_short, "dropped_dup": dropped_dup,
        "by_top_dir": dict(sorted(by_src.items(), key=lambda kv: -kv[1])),
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    if a.apply:
        out = ROOT / a.out
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        (out.parent / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[bulk] 已写入 {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())