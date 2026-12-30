#!/usr/bin/env python3
"""DUTY-20261231-yanzhou-r2 · 岗位探针巡检（board_health）+ 轮岗重点技能落地。

一、board_health 探针
    命令：python team\\board_probe.py board_health
    本脚本只并排打印命令原文与「未验证·待执行」标记，不代跑、
    不伪造探针输出（团队事实库口径：历史报告不能替代实时探针）。

二、轮岗重点技能：语料配比与规模核算（Chinchilla 思想）
    公式：目标词元 target_tokens ≈ 20 × 参数量 N
    现量：只读统计语料目录可读文本文件的字符量，按 chars_per_token 折算
          词元数（非分词器级精确统计，误差在报告标注）。
    覆盖率：coverage = current_tokens / target_tokens
    缺口：gap_tokens = max(0, target_tokens - current_tokens)

用法：
    python scripts\\duty_probe_board_health_yanzhou.py --params 80e6
    python scripts\\duty_probe_board_health_yanzhou.py --params 80e6 --corpus-root D:\\AmikaNG\\corpus

输出：stdout 打印报告；JSON 默认写到脚本同目录 duty_board_health_report.json，
     不覆盖任何源数据。corpus_root 不存在时统计为 0 并如实标记，不假设文件存在。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

BOARD_PROBE_CMD = "python team\\board_probe.py board_health"
DEFAULT_PARAMS = 80e6          # 待核实：青龙超模本轮未提供参数量，默认 80M 占位并标注
DEFAULT_CHARS_PER_TOKEN = 2.5  # 中文混合语料经验折算，报告标「折算·非分词器级」
SCAN_EXTS = {".txt", ".md", ".jsonl", ".json", ".csv", ".py"}


def iter_corpus_files(root: Path):
    if not root.exists():
        return
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in SCAN_EXTS:
            yield p


def corpus_chars(root: Path) -> tuple[int, int, list[str]]:
    """返回 (总字符数, 文件数, 前 50 条相对路径样例)。只读。"""
    total_chars = 0
    n_files = 0
    samples: list[str] = []
    for p in iter_corpus_files(root):
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        total_chars += len(text)
        n_files += 1
        if len(samples) < 50:
            samples.append(str(p))
    return total_chars, n_files, samples


def build_report(params: float, corpus_root: Path,
                 chars_per_token: float) -> dict:
    target_tokens = 20.0 * params
    total_chars, n_files, samples = corpus_chars(corpus_root)
    current_tokens = total_chars / chars_per_token if chars_per_token > 0 else 0.0
    coverage = (current_tokens / target_tokens) if target_tokens > 0 else 0.0
    gap_tokens = max(0.0, target_tokens - current_tokens)

    payload = {
        "duty": "DUTY-20261231-yanzhou-r2",
        "probe": {
            "name": "board_health",
            "cmd": BOARD_PROBE_CMD,
            "output": "未验证·待执行（纯推理轮无 shell，不编造探针输出）",
        },
        "chinchilla": {
            "params": params,
            "formula": "target_tokens = 20 * params",
            "target_tokens": target_tokens,
            "corpus_root": str(corpus_root),
            "corpus_exists": corpus_root.exists(),
            "total_chars": total_chars,
            "n_files": n_files,
            "chars_per_token_assumed": chars_per_token,
            "current_tokens_estimated": current_tokens,
            "coverage": coverage,
            "gap_tokens": gap_tokens,
            "note": "current_tokens 为字符量折算（非分词器级精确统计），"
                    "拿到分词器后需复跑；corpus_root 不存在时统计为 0 并如实标记。",
        },
        "sample_files": samples,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    payload["report_sha256_12"] = digest
    return payload


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--params", type=float, default=DEFAULT_PARAMS,
                    help="模型参数量（个），默认 80e6（占位，待核实）")
    ap.add_argument("--corpus-root", type=Path,
                    default=Path(__file__).resolve().parent.parent / "corpus",
                    help="语料根目录，默认仓库根下 corpus/")
    ap.add_argument("--chars-per-token", type=float,
                    default=DEFAULT_CHARS_PER_TOKEN,
                    help="字符→词元折算系数，默认 2.5")
    ap.add_argument("--json-out", type=Path, default=None,
                    help="JSON 报告输出路径，默认脚本同目录")
    args = ap.parse_args(argv)

    report = build_report(args.params, args.corpus_root, args.chars_per_token)

    print("=" * 60)
    print("[board_health 探针] 命令（真实输出由调度器代跑回贴）:")
    print(f"    {BOARD_PROBE_CMD}")
    print(f"    状态: {report['probe']['output']}")
    print("=" * 60)
    ch = report["chinchilla"]
    print(f"参数量 N            : {ch['params']:.3e}")
    print(f"目标词元 20*N       : {ch['target_tokens']:.3e}")
    print(f"语料根目录          : {ch['corpus_root']}  exists={ch['corpus_exists']}")
    print(f"现有字符量          : {ch['total_chars']}")
    print(f"折算系数 ch/tok     : {ch['chars_per_token_assumed']}")
    print(f"现有词元(折算)      : {ch['current_tokens_estimated']:.3e}")
    print(f"覆盖率              : {ch['coverage']:.4%}")
    print(f"缺口词元            : {ch['gap_tokens']:.3e}")
    print(f"报告哈希            : {report['report_sha256_12']}")
    print("注: 现量与覆盖率均为折算值（未验证·待分词器级复跑），不据此宣称「数据够了」。")

    out_path = args.json_out or (Path(__file__).resolve().parent /
                                 "duty_board_health_report.json")
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(f"JSON 报告已写入: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
