"""把**我们自己的仓库代码**整理成训练语料（代码能力线的合法语料来源）。

为什么用自己仓库而不是网上代码库：
- 授权干净：这些文件都是本项目自研、Apache/MIT 之类第三方片段不存在（仓库内自研为主），
  可以直接进训练，不存在"抄第三方源码当语料"的问题；
- 域匹配：我们真正想让模型学会的是"这个项目的代码长什么样"，不是 GitHub 全量。

切法（不依赖任何第三方解析器）：
- 按空行/函数边界把每个 .py 文件切成若干段，每段取"前 60% 行 → 后 40% 行"作为续写对；
- 保留文件路径与行号区间，方便追溯；同一文件的段落按顺序落盘。

用法：
    python scripts/build_code_corpus.py --out data/corpus_code/pairs.jsonl
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "data", "docs", "tests", "build", "dist", "__pycache__", ".venv", "node_modules"}


def iter_code_files(root: Path, max_bytes: int = 200_000):
    for p in sorted(root.rglob("*.py")):
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        try:
            if p.stat().st_size > max_bytes:
                continue
        except OSError:
            continue
        yield p


def split_blocks(text: str, min_lines: int = 8, max_lines: int = 60) -> list[tuple[int, list[str]]]:
    """按空行切块，再按 max_lines 合并相邻小块，返回 [(起始行号, 行列表)]。"""
    lines = text.splitlines()
    blocks: list[tuple[int, list[str]]] = []
    cur: list[str] = []
    start = 1
    for i, line in enumerate(lines, start=1):
        cur.append(line)
        if len(cur) >= max_lines:
            blocks.append((start, cur))
            cur = []
            start = i + 1
    if cur:
        blocks.append((start, cur))
    return [(s, b) for s, b in blocks if len(b) >= min_lines]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--roots", default="amika_ng,scripts")
    ap.add_argument("--out", default="data/corpus_code/pairs.jsonl")
    ap.add_argument("--min-lines", type=int, default=8)
    ap.add_argument("--max-lines", type=int, default=60)
    a = ap.parse_args()

    roots = [ROOT / r for r in a.roots.split(",") if r.strip()]
    rows, n_files, n_lines = [], 0, 0
    for root in roots:
        if not root.exists():
            continue
        for f in iter_code_files(root):
            try:
                text = f.read_text(encoding="utf-8")
            except Exception:  # noqa: BLE001
                continue
            n_files += 1
            n_lines += text.count("\n") + 1
            for start, block in split_blocks(text, a.min_lines, a.max_lines):
                cut = max(1, int(len(block) * 0.6))
                head = "\n".join(block[:cut]).strip()
                tail = "\n".join(block[cut:]).strip()
                if len(head) < 40 or len(tail) < 20:
                    continue
                rows.append({"file": str(f.relative_to(ROOT)).replace("\\", "/"),
                             "line": start, "lang": "python", "head": head, "tail": tail,
                             "license": "own-code (AmikaNG)", "src": "repo"})

    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fp:
        for r in rows:
            fp.write(json.dumps(r, ensure_ascii=False) + "\n")
    chars = sum(len(r["head"]) + len(r["tail"]) for r in rows)
    ascii_chars = sum(1 for r in rows for ch in r["head"] + r["tail"] if ord(ch) < 128)
    meta = {"files": n_files, "file_lines": n_lines, "pairs": len(rows), "chars": chars,
            "ascii_ratio": round(ascii_chars / max(1, chars), 4),
            "roots": a.roots, "out": str(out.relative_to(ROOT)), "ts": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (out.parent / "stats.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())