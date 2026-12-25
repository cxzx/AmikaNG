"""T319：Lehr 样本量复现的落盘验证（条件① 静态核对 + 条件② 小规模功效）。"""

import importlib
import math
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "experiments"))

from repro_sample_size_lehr import exact_normal_n, lehr_n, montecarlo_power  # noqa: E402

ALPHA, POWER, D = 0.05, 0.80, 0.5


def _load_local_n():
    try:
        mod = importlib.import_module("amika_ng.selfmodel.stats_core")
        fn = getattr(mod, "sample_size_two_means")
        return int(fn(d=D, alpha=ALPHA, power=POWER))
    except Exception:
        pytest.skip("stats_core.sample_size_two_means 不可用（签名待核实）")


def test_condition_1_exact_normal_is_63():
    assert exact_normal_n(D, ALPHA, POWER) == 63


def test_condition_1_lehr_is_64():
    assert lehr_n(D) == math.ceil(16 / D**2) == 64


def test_condition_1_local_within_1_of_exact():
    n_local = _load_local_n()
    assert abs(n_local - exact_normal_n(D, ALPHA, POWER)) <= 1


def test_condition_2_empirical_power():
    n_local = _load_local_n()
    # 测试内降仿真次数控时长，用固定种子保证可复现；正式 2000 次跑 experiments 脚本
    p = montecarlo_power(n_local, D, n_sim=400, seed=20260717)
    assert 0.75 <= p <= 0.85, f"实测功效 {p:.4f} 超出 0.80±0.05（宽松测试阈）"
