#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 GitHub 仓库调取内容 → 构建自研语料 → 训练 P1 模型（可选）。

示例：
  python tools/p1/github_train.py --repo karpathy/micrograd \
      --work-dir D:/tmp/github_train --replay tools/p1/seed_corpus.jsonl --train \
      --config tools/p1/tiny.json --steps 300 --batch 8 --lr 1e-3
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.github_corpus import (
    build_github_corpus, fetch_repo_archive, parse_repo_ref,
)


def main() -> int:
    ap = argparse.ArgumentParser(description="GitHub 仓库调取与 P1 训练流水线")
    ap.add_argument("--repo", default="", help="owner/repo 或 https://github.com/owner/repo")
    ap.add_argument("--ref", default="", help="分支/标签，默认仓库默认分支")
    ap.add_argument("--source-dir", default="", help="跳过下载，直接使用已解包的本地仓库目录")
    ap.add_argument("--work-dir", required=True, help="工作目录（源码与训练产物）")
    ap.add_argument("--out-dir", default="", help="语料输出目录，默认 <work-dir>/corpus")
    ap.add_argument("--replay", action="append", default=[], help="通用回放 jsonl，可重复")
    ap.add_argument("--max-pairs", type=int, default=2000)
    ap.add_argument("--github-repeat", type=int, default=2)
    ap.add_argument("--max-file-bytes", type=int, default=200_000)
    ap.add_argument("--max-chars", type=int, default=800)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--max-archive-bytes", type=int, default=50 * 1024 * 1024)
    ap.add_argument("--token-env", default="GITHUB_TOKEN")
    ap.add_argument("--allow-copyleft", action="store_true")
    ap.add_argument("--allow-unknown-license", action="store_true")
    ap.add_argument("--train", action="store_true", help="构建完语料后调用 tools/p1/train.py")
    ap.add_argument("--config", default=str(ROOT / "tools/p1/p1.json"))
    ap.add_argument("--tokenizer", default="")
    ap.add_argument("--ckpt-dir", default="")
    ap.add_argument("--resume", default="")
    ap.add_argument("--steps", type=int, default=1000)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--warmup", type=int, default=100)
    ap.add_argument("--save-every", type=int, default=500)
    ap.add_argument("--device", default="cpu")
    a = ap.parse_args()

    work = Path(a.work_dir)
    work.mkdir(parents=True, exist_ok=True)
    out = Path(a.out_dir) if a.out_dir else work / "corpus"
    prov_meta = {"work_dir": str(work), "repo_input": a.repo or a.source_dir}

    try:
        if a.source_dir:
            repo_root = Path(a.source_dir)
            if not repo_root.is_dir():
                raise FileNotFoundError(f"source-dir 不存在：{repo_root}")
            prov_meta.update({"source": "local", "source_dir": str(repo_root)})
        else:
            if not a.repo:
                raise ValueError("必须提供 --repo 或 --source-dir")
            info = parse_repo_ref(a.repo)
            token = os.environ.get(a.token_env) or ""
            fetched = fetch_repo_archive(
                a.repo, work / "src", ref=a.ref, token=token or None,
                max_archive_bytes=a.max_archive_bytes)
            repo_root = Path(fetched["root"])
            prov_meta.update({k: fetched[k] for k in
                              ("owner", "repo", "ref", "archive_url", "archive_bytes") if k in fetched})
    except Exception as exc:
        print(json.dumps({"ok": False, "stage": "fetch", "error": str(exc)},
                         ensure_ascii=False))
        return 2

    try:
        summary = build_github_corpus(
            repo_root, out,
            replay_paths=[Path(p) for p in a.replay],
            max_pairs=a.max_pairs,
            github_repeat=a.github_repeat,
            max_file_bytes=a.max_file_bytes,
            max_chars=a.max_chars,
            seed=a.seed,
            allow_copyleft=a.allow_copyleft,
            allow_unknown_license=a.allow_unknown_license,
            provenance=prov_meta,
        )
    except PermissionError as exc:
        print(json.dumps({"ok": False, "stage": "license", "error": str(exc)},
                         ensure_ascii=False))
        return 3
    except Exception as exc:
        print(json.dumps({"ok": False, "stage": "corpus", "error": str(exc)},
                         ensure_ascii=False))
        return 4

    result = {"ok": True, "stage": "corpus" if not a.train else "train",
              "out_dir": str(out), **{k: summary[k] for k in
              ("license", "files_selected", "pairs", "train", "val", "mixed_train", "replay")}}
    if not a.train or summary["train"] == 0:
        if a.train and summary["train"] == 0:
            result["ok"] = False
            result["error"] = "没有生成可用训练对，未启动训练"
            print(json.dumps(result, ensure_ascii=False))
            return 5
        print(json.dumps(result, ensure_ascii=False))
        return 0

    ckpt = Path(a.ckpt_dir) if a.ckpt_dir else work / "ckpt"
    cmd = [
        sys.executable, str(ROOT / "tools/p1/train.py"),
        "--corpus", str(out / "github_mixed.jsonl"),
        "--val", str(out / "github_val.jsonl"),
        "--config", a.config,
        "--steps", str(a.steps), "--batch", str(a.batch), "--accum", str(a.accum),
        "--lr", str(a.lr), "--warmup", str(a.warmup),
        "--save-every", str(a.save_every), "--ckpt-dir", str(ckpt),
        "--device", a.device,
    ]
    if a.tokenizer:
        cmd += ["--tokenizer", a.tokenizer]
    if a.resume:
        cmd += ["--resume", a.resume]
    proc = subprocess.run(cmd)
    result["train_returncode"] = proc.returncode
    result["ckpt_dir"] = str(ckpt)
    result["ok"] = proc.returncode == 0
    print(json.dumps(result, ensure_ascii=False))
    return 0 if proc.returncode == 0 else proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())