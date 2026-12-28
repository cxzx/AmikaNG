# -*- coding: utf-8 -*-
"""muchenyun_probe 纯函数测试：不联网、不读真实 config。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from muchenyun_probe import load_provider, percentile95, summarize  # noqa: E402


class TestPercentile95(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(percentile95([]), 0.0)

    def test_single(self):
        self.assertEqual(percentile95([123.0]), 123.0)

    def test_twenty(self):
        # n=20, ceil(0.95*20)=19 -> 第 19 个（1-based）= 升序下标 18
        xs = [float(i) for i in range(1, 21)]
        self.assertEqual(percentile95(xs), 19.0)


class TestSummarize(unittest.TestCase):
    def test_all_ok(self):
        rs = [{"ok": True, "latency_ms": 2000.0 + i, "status": 200,
               "error": None} for i in range(20)]
        s = summarize(rs)
        self.assertEqual(s["total"], 20)
        self.assertEqual(s["success"], 20)
        self.assertEqual(s["success_rate"], 1.0)
        self.assertEqual(s["p95_ms"], 2018.0)

    def test_with_failures(self):
        rs = [{"ok": True, "latency_ms": 100.0, "status": 200, "error": None}] * 18
        rs += [{"ok": False, "latency_ms": 0.0, "status": None, "error": "TimeoutError"},
               {"ok": False, "latency_ms": 0.0, "status": 500, "error": "HTTP 500"}]
        s = summarize(rs)
        self.assertEqual(s["success_rate"], 0.9)
        self.assertEqual(set(s["errors"]), {"TimeoutError", "HTTP 500"})


class TestLoadProvider(unittest.TestCase):
    def _write(self, providers):
        fd, path = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"providers": providers}, f)
        return path

    def test_found_by_name(self):
        p = self._write([{"name": "deepseekmc", "base_url": "https://muchenyun.cn/v1",
                          "api_key_env": "X_KEY"}])
        try:
            self.assertEqual(load_provider(p)["api_key_env"], "X_KEY")
        finally:
            os.unlink(p)

    def test_not_found_raises(self):
        p = self._write([{"name": "amika-super"}])
        try:
            with self.assertRaises(ValueError):
                load_provider(p)
        finally:
            os.unlink(p)


if __name__ == "__main__":
    unittest.main()
