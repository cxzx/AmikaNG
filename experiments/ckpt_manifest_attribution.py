#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""T234 / T226 重做：ckpt 与语料 manifest 归因。

用法（在仓库根运行）：
    python experiments/ckpt_manifest_attribution.py --root .

行为：
  1) 递归搜索 best.pt / best.npz，打印绝对路径、真实字节数、SHA-256（分块）。
  2) 搜索 manifest / 语料清单文件（*.json/*.jsonl/*.yaml/*.yml/*.md/*.csv），
     在 kaggle_publish/、data/、corpus/、docs/ 下优先。
  3) 尝试建立 ckpt -> manifest 的归因：
     - 若 manifest 内记录了 sha256 / step / kernel，直接匹配；
     - 否则列出同目录/上级目录的 manifest 候选并标注「未命中」。
  4) 输出 JSON 到 stdout，并同时写 docs/p0_ckpt_attribution.json。
不修改任何 ckpt。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from typing import Dict, List, Optional

CKPT_NAMES = {"best.pt", "best.npz"}
MANIFEST_EXTS = {".json", ".jsonl", ".yaml", ".yml", ".md", ".csv", ".txt"}
MANIFEST_HINTS = ("manifest", "manifesto", "corpus", "dataset", "语料", "清单")
PRIORITY_DIRS = ("kaggle_publish", "data", "corpus", "docs", "experiments")
CHUNK = 8 * 1024 * 1024  # 8MB


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def find_ckpts(root: str) -> List[str]:
    hits: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        # 跳过明显无关的大目录，避免扫描 node_modules / .git
        dirnames[:] = [
            d for d in dirnames
            if d not in {".git", "node_modules", "__pycache__", ".venv", "venv"}
        ]
        for fn in filenames:
            if fn in CKPT_NAMES:
                hits.append(os.path.abspath(os.path.join(dirpath, fn)))
    return sorted(hits)


def _score_manifest(path: str) -> int:
    low = path.lower().replace("\\", "/")
    score = 0
    for i, d in enumerate(PRIORITY_DIRS):
        if f"/{d}/" in low or low.startswith(d + "/"):
            score += (len(PRIORITY_DIRS) - i) * 10
    base = os.path.basename(low)
    if any(h in base for h in MANIFEST_HINTS):
        score += 20
    if low.endswith((".json", ".jsonl")):
        score += 5
    return score


def find_manifests(root: str) -> List[str]:
    hits: List[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            d for d in dirnames
            if d not in {".git", "node_modules", "__pycache__", ".venv", "venv"}
        ]
        for fn in filenames:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in MANIFEST_EXTS:
                continue
            low = fn.lower()
            if not any(h in low for h in MANIFEST_HINTS):
                # 也接受位于优先目录下的 json/jsonl（可能是清单）
                rel = os.path.abspath(os.path.join(dirpath, fn)).replace("\\", "/").lower()
                if not any(f"/{d}/" in rel for d in PRIORITY_DIRS):
                    continue
                if ext not in (".json", ".jsonl"):
                    continue
            hits.append(os.path.abspath(os.path.join(dirpath, fn)))
    # 去重 + 按相关度排序
    uniq = list(dict.fromkeys(hits))
    uniq.sort(key=_score_manifest, reverse=True)
    return uniq


def read_manifest_text(path: str, limit: int = 200_000) -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(limit)
    except Exception:
        return ""


def attribute(ckpt: Dict, manifests: List[str]) -> Dict:
    """尝试用 sha256/step/kernel 在 manifest 文本中匹配。"""
    out = {
        "matched": False,
        "matched_manifest": None,
        "matched_by": None,
        "candidates": [],
    }
    keys = [ckpt["sha256"]]
    if ckpt.get("step") is not None:
        keys.append(str(ckpt["step"]))
    for mp in manifests:
        txt = read_manifest_text(mp)
        if not txt:
            continue
        rel = os.path.relpath(mp, ckpt["_root"])
        cand = {"path": rel, "size": os.path.getsize(mp)}
        out["candidates"].append(cand)
        for k in keys:
            if k and k in txt:
                out["matched"] = True
                out["matched_manifest"] = rel
                out["matched_by"] = "sha256" if k == ckpt["sha256"] else k
                return out
    return out


def parse_step_from_name(path: str) -> Optional[int]:
    base = os.path.basename(path).lower()
    # 例: best_step5000.pt / step_5000 / step-5000
    import re
    m = re.search(r"step[_-]?(\d+)", base)
    if m:
        return int(m.group(1))
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".", help="仓库根目录")
    ap.add_argument("--out", default=None, help="JSON 输出路径，默认 docs/p0_ckpt_attribution.json")
    args = ap.parse_args()

    root = os.path.abspath(args.root)
    t0 = time.time()

    ckpt_paths = find_ckpts(root)
    manifests = find_manifests(root)

    ckpts: List[Dict] = []
    for p in ckpt_paths:
        st = os.stat(p)
        item = {
            "_root": root,
            "path": os.path.relpath(p, root),
            "abs_path": p,
            "size_bytes": st.st_size,
            "sha256": sha256_file(p),
            "mtime": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(st.st_mtime)),
            "step": parse_step_from_name(p),
        }
        ckpts.append(item)

    attr_results: List[Dict] = []
    for c in ckpts:
        r = attribute(c, manifests)
        attr_results.append(r)

    result = {
        "root": root,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_sec": round(time.time() - t0, 3),
        "ckpt_count": len(ckpts),
        "manifest_count": len(manifests),
        "ckpts": ckpts,
        "manifests": [os.path.relpath(m, root) for m in manifests[:200]],
        "attribution": attr_results,
        "verdict": (
            "MATCHED" if any(r["matched"] for r in attr_results)
            else ("NO_CKPT" if not ckpts else "NO_MATCH")
        ),
    }

    out_path = args.out or os.path.join(root, "docs", "p0_ckpt_attribution.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        "verdict": result["verdict"],
        "ckpt_count": result["ckpt_count"],
        "manifest_count": result["manifest_count"],
        "out": os.path.relpath(out_path, root),
    }, ensure_ascii=False))
    for c, r in zip(ckpts, attr_results):
        print(f"[ckpt] {c['path']} size={c['size_bytes']} sha256={c['sha256'][:16]}... step={c['step']} -> matched={r['matched']} by={r['matched_by']} manifest={r['matched_manifest']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
