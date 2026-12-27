# -*- coding: utf-8 -*-
"""T585 方案 C 单测：preflight 校验、单例换出状态机、内存上限常量。"""
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location(
    "job_object_guard", HERE.parent / "team" / "ops" / "job_object_guard.py")
jog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(jog)


class TestJobObjectGuard(unittest.TestCase):
    def test_mem_limits_defined(self):
        self.assertEqual(jog.MEM_LIMIT_1P5B, 2500 * 1024 * 1024)
        self.assertEqual(jog.MEM_LIMIT_0P5B, 1500 * 1024 * 1024)

    def test_ctx_bounds(self):
        jog.preflight(ctx=2048, out_dir=r"D:\AmikaNG\out", proxy="")
        jog.preflight(ctx=4096, out_dir=r"D:\AmikaNG\out", proxy="127.0.0.1:7890")
        with self.assertRaises(ValueError):
            jog.preflight(ctx=8192, out_dir=r"D:\AmikaNG\out", proxy="")

    def test_write_outside_whitelist_rejected(self):
        with self.assertRaises(PermissionError):
            jog.preflight(ctx=2048, out_dir=r"C:\Windows\Temp\evil", proxy="")

    def test_direct_network_rejected(self):
        with self.assertRaises(PermissionError):
            jog.preflight(ctx=2048, out_dir=r"D:\AmikaNG\out", proxy="1.2.3.4:8080")

    def test_flags(self):
        self.assertTrue(jog.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE & 0x2000)
        self.assertTrue(jog.JOB_OBJECT_LIMIT_PROCESS_MEMORY & 0x200)


if __name__ == "__main__":
    unittest.main()
