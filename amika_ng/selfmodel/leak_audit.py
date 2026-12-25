"""训练/验证同源泄漏审计（clean-room 自研，纯标准库，无第三方 ML 依赖）。

只登记公开思想与链接，不复制第三方源码：

- Kaggle《Memecoins: Pump or Dump?》quickstart（官方竞赛说明，2026-12）
  https://www.kaggle.com/competitions/memecoins-pump-or-dump/overview/quickstart
  可复用思想：
  1. 判定某个特征是否泄漏，用「删掉它之后才发生的数据，看该特征值变不变」——
     变了就说明它在看未来；这条可以直接搬到「训练/验证是否同源」的判定上：
     把验证集 n-gram 从训练集里删掉看还剩多少，剩下多少就是泄漏多少。
  2. 不要用打乱的 KFold 做验证，要按时间/来源切分并留出间隔。
  3. 该竞赛主办方让头部队伍剥掉泄漏特征重算，排行榜几乎没动 ——
     泄漏往往不带来真实增益，只是把已有工作悄悄作废。这提醒我们：
     高指标先怀疑子，再谈能力。

- Kaggle《Adaptive Learning Architecture of Dual-Process Hebbian-MoE》讨论帖
  https://www.kaggle.com/paladim/discussion
  可复用思想（只登记为路线，不在本模块实现）：
  快适应层（LoRA）与稳定层分离、优先经验回放缓冲（TD error/loss/novelty/age 多信号）、
  EWC 巩固、专家按新颖性扩张；工程建议是先小规模验证再放大，先调 EWC 强度。

- Kaggle《Forecasting Sticker Sales》讨论 557127
  https://www.kaggle.com/competitions/playground-series-s5e1/discussion/557127
  可复用思想：重复 KFold / 样本打乱在存在时间结构时会给出过于乐观的 CV，
  必须按时间/分组切分。

本模块只做「给定两份文本集合，量出重叠率并给判定」，不训练、不评测能力、不猜分数。
产品实体仅东方青龙（龙女）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

DEFAULT_N = 13
# 团队闸门：13-gram 重叠率 < 0.1% 才允许把验证集指标当基准。
DEFAULT_THRESHOLD = 0.001

_PUNCT = re.compile(r"[\s\u3000]+")
_STRIP = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "—": "-", "–": "-"})


def normalize_text(text: str) -> str:
  """统一大小写、引号、标点与空白，避免「同一句话写法不同」被当成不重叠。"""
  if not text:
    return ""
  s = text.translate(_QUOTES).lower()
  s = _PUNCT.sub(" ", s)
  s = _STRIP.sub(" ", s)
  return s.strip()


def char_ngrams(text: str, n: int = DEFAULT_N) -> set[str]:
  """字符级 n-gram 集合（对中英文都成立，不依赖分词器）。"""
  if n <= 0:
    raise ValueError("n 必须为正整数")
  s = normalize_text(text)
  if len(s) < n:
    return set()
  return {s[i:i + n] for i in range(len(s) - n + 1)}


def _ngrams_of_many(texts: Iterable[str], n: int) -> set[str]:
  out: set[str] = set()
  for t in texts:
    out |= char_ngrams(t, n=n)
  return out


def overlap_report(
    train_texts: Sequence[str],
    val_texts: Sequence[str],
    n: int = DEFAULT_N,
    threshold: float = DEFAULT_THRESHOLD,
    top_k: int = 5,
) -> dict[str, Any]:
  """量出验证集有多少 n-gram 在训练集里也出现，并给出判定。

  判定口径：overlap_rate < threshold 才算 pass；验证集无有效 n-gram 时判 insufficient，
  不允许拿「没有验证集」冒充「没有泄漏」。
  """
  train_set = _ngrams_of_many(train_texts, n)
  val_total = 0
  val_leaked = 0
  per_sample: list[dict[str, Any]] = []

  for idx, raw in enumerate(val_texts):
    grams = char_ngrams(raw, n=n)
    val_total += len(grams)
    hit = len(grams & train_set) if grams else 0
    val_leaked += hit
    if grams:
      per_sample.append({
          "index": idx,
          "ngrams": len(grams),
          "leaked": hit,
          "rate": hit / len(grams),
          "preview": (normalize_text(raw)[:60] or ""),
      })

  rate = (val_leaked / val_total) if val_total else 0.0
  if val_total == 0:
    verdict = "insufficient"
    note = "验证集没有可用 n-gram（过短或为空），无法判定是否同源泄漏"
  elif rate < threshold:
    verdict = "pass"
    note = f"重叠率 {rate:.6f} 低于阈值 {threshold}，验证集与训练集不同源"
  else:
    verdict = "fail"
    note = f"重叠率 {rate:.6f} 不低于阈值 {threshold}，验证集与训练集同源，指标不可当基准"

  worst = sorted(per_sample, key=lambda d: d["rate"], reverse=True)[:max(top_k, 0)]

  return {
      "n": n,
      "threshold": threshold,
      "train_ngrams": len(train_set),
      "val_ngrams": val_total,
      "leaked_ngrams": val_leaked,
      "overlap_rate": rate,
      "verdict": verdict,
      "note": note,
      "worst_samples": worst,
  }


def estimate_epochs(processed_tokens: int, corpus_tokens: int) -> float:
  """训练总 epoch = 已处理 token ÷ 去重后语料 token。

  过拟合的自变量是 epoch 数，不是步数：同样 5 万步，语料 7 万 token 是 2700+ epoch，
  语料 500 万 token 只有几个 epoch。语料为空时返回 0.0，不返回 inf。
  """
  if processed_tokens < 0 or corpus_tokens < 0:
    raise ValueError("token 数不能为负")
  if corpus_tokens == 0:
    return 0.0
  return processed_tokens / corpus_tokens


def _read_lines(path: Path) -> list[str]:
  text = path.read_text(encoding="utf-8")
  return [ln for ln in text.splitlines() if ln.strip()]


def main(argv: Sequence[str] | None = None) -> int:
  parser = argparse.ArgumentParser(description="训练/验证同源泄漏审计（n-gram 重叠率）")
  parser.add_argument("--train", required=True, help="训练集文本文件（一行一条）")
  parser.add_argument("--val", required=True, help="验证集文本文件（一行一条）")
  parser.add_argument("--n", type=int, default=DEFAULT_N)
  parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
  parser.add_argument("--json", action="store_true", help="以 JSON 输出，便于流水线消费")
  args = parser.parse_args(argv)

  train_path, val_path = Path(args.train), Path(args.val)
  for p in (train_path, val_path):
    if not p.exists():
      print(f"文件不存在：{p}", file=sys.stderr)
      return 2

  report = overlap_report(
      _read_lines(train_path),
      _read_lines(val_path),
      n=args.n,
      threshold=args.threshold,
  )
  if args.json:
    print(json.dumps(report, ensure_ascii=False, indent=2))
  else:
    print(f"n={report['n']} 阈值={report['threshold']}")
    print(f"训练集 n-gram={report['train_ngrams']} 验证集 n-gram={report['val_ngrams']} "
          f"重叠={report['leaked_ngrams']} 重叠率={report['overlap_rate']:.6f}")
    print(f"判定={report['verdict']}｜{report['note']}")
    if report["worst_samples"]:
      print("命中最高样本：")
      for s in report["worst_samples"]:
        print(f"  #{s['index']} rate={s['rate']:.3f} {s['preview']}")
  return 0 if report["verdict"] != "fail" else 1


if __name__ == "__main__":
  raise SystemExit(main())