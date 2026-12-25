"""leak_audit 单元测试：n-gram 重叠审计与 epoch 估算（纯标准库）。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from amika_ng.selfmodel import leak_audit as la


def test_char_ngrams_basic():
  grams = la.char_ngrams("abcdef", n=3)
  assert grams == {"abc", "bcd", "cde", "def"}


def test_char_ngrams_short_text_returns_empty():
  assert la.char_ngrams("abc", n=13) == set()


def test_normalize_text_unifies_quotes_case_and_space():
  a = la.normalize_text("Don’t   Stop")
  b = la.normalize_text("don't stop")
  assert a == b


def test_identical_corpora_are_full_overlap():
  texts = ["龙女是东方青龙的化形，负责长期陪伴与成长。"] * 3
  report = la.overlap_report(texts, texts, n=5, threshold=0.001)
  assert report["overlap_rate"] == pytest.approx(1.0)
  assert report["verdict"] == "fail"
  assert report["leaked_ngrams"] == report["val_ngrams"]


def test_disjoint_corpora_pass():
  train = ["curriculum replay keeps old tasks alive in the ledger"]
  val = ["量化算子需要在受限显存下完成前向与反向计算"]
  report = la.overlap_report(train, val, n=5, threshold=0.001)
  assert report["overlap_rate"] == 0.0
  assert report["verdict"] == "pass"


def test_threshold_boundary_is_strict_less_than():
  # 构造一份验证集，其中恰好一半 n-gram 在训练集里
  train = ["abcdefghij"]
  val = ["abcdefghij", "klmnopqrst"]
  report = la.overlap_report(train, val, n=3, threshold=0.5)
  assert report["overlap_rate"] == pytest.approx(0.5)
  # 不小于阈值即判 fail
  assert report["verdict"] == "fail"


def test_empty_validation_is_insufficient_not_pass():
  report = la.overlap_report(["some training text here"], [], n=5)
  assert report["val_ngrams"] == 0
  assert report["verdict"] == "insufficient"
  assert "无法判定" in report["note"]


def test_worst_samples_sorted_by_rate():
  train = ["the quiet river carries the boat"]
  val = [
      "completely different sentence with no reuse",
      "the quiet river carries the boat",
      "partly the quiet river",
  ]
  report = la.overlap_report(train, val, n=4, top_k=2)
  worst = report["worst_samples"]
  assert len(worst) == 2
  assert worst[0]["rate"] >= worst[1]["rate"]
  assert worst[0]["index"] == 1


def test_estimate_epochs_matches_hand_calculation():
  assert la.estimate_epochs(2_000_000, 500_000) == pytest.approx(4.0)


def test_estimate_epochs_guards_zero_and_negative():
  assert la.estimate_epochs(1000, 0) == 0.0
  with pytest.raises(ValueError):
    la.estimate_epochs(-1, 10)


def test_cli_writes_json_report(tmp_path: Path):
  train = tmp_path / "train.txt"
  val = tmp_path / "val.txt"
  train.write_text("alpha beta gamma delta epsilon\nsecond training line here\n", encoding="utf-8")
  val.write_text("完全无关的一行中文验证样本内容\n", encoding="utf-8")

  repo_root = Path(__file__).resolve().parents[1]
  proc = subprocess.run(
      [sys.executable, "-m", "amika_ng.selfmodel.leak_audit",
       "--train", str(train), "--val", str(val), "--n", "5", "--json"],
      cwd=repo_root, capture_output=True, text=True, encoding="utf-8",
  )
  assert proc.returncode == 0, proc.stderr
  payload = json.loads(proc.stdout)
  assert payload["verdict"] == "pass"
  assert payload["n"] == 5