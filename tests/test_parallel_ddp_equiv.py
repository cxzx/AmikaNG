"""双进程 DDP 等价性测试：world_size=2 下同步梯度 ≈ 单进程全 batch 梯度（1e-6）。

跑法：python tests/test_parallel_ddp_equiv.py（内置子进程编排），
或直接 pytest tests/test_parallel_ddp_equiv.py。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.parallel import LocalAllReduce, rank, world_size  # noqa: E402

# 固定小模型：y = W2 @ tanh(W1 @ x)，对 W1/W2 求梯度（手写，无框架依赖）
D_IN, D_H, D_OUT = 16, 32, 8
PORT = 29611


def model_grads(X: np.ndarray, W1: np.ndarray, W2: np.ndarray):
    H = np.tanh(X @ W1)          # (N,D_H)
    Y = H @ W2                   # (N,D_OUT)
    target = X[:, :D_OUT]
    loss = ((Y - target) ** 2).mean()
    dY = 2.0 * (Y - target) / (X.shape[0] * D_OUT)   # mean over batch*dim
    gW2 = H.T @ dY
    dH = dY @ W2.T
    gW1 = X.T @ (dH * (1 - H ** 2))
    return loss, gW1, gW2


def worker(rank_id: int) -> None:
    os.environ["AMIKA_RANK"] = str(rank_id)
    os.environ["AMIKA_WORLD_SIZE"] = "2"
    rng = np.random.default_rng(42)
    X = rng.standard_normal((32, D_IN))
    W1 = rng.standard_normal((D_IN, D_H)) * 0.1
    W2 = rng.standard_normal((D_H, D_OUT)) * 0.1

    # 每个 rank 取 16 条样本（micro-batch），本地累积一次 = 一个 micro-batch 梯度
    my = X[rank_id * 16:(rank_id + 1) * 16]
    _, gW1, gW2 = model_grads(my, W1, W2)

    ar = LocalAllReduce(port=PORT)
    gW1 = ar.allreduce_mean(gW1)
    gW2 = ar.allreduce_mean(gW2)

    # 与单进程全 batch(32) 梯度比（只 rank0 有数据落盘供对比；这里直接各自断言）
    _, refW1, refW2 = model_grads(X, W1, W2)
    assert np.max(np.abs(gW1 - refW1)) < 1e-6, f"W1 diff={np.max(np.abs(gW1-refW1))}"
    assert np.max(np.abs(gW2 - refW2)) < 1e-6, f"W2 diff={np.max(np.abs(gW2-refW2))}"


def test_ddp_2proc_equivalence():
    """起 2 个子进程，各跑 worker，等价性断言在子进程内做，退出码即结果。"""
    script = Path(__file__).resolve()
    procs = []
    for r in range(2):
        code = (
            "import sys;sys.path.insert(0,%r);"
            "from tests.test_parallel_ddp_equiv import worker;"
            "worker(%d)" % (str(ROOT), r)
        )
        procs.append(subprocess.Popen(
            [sys.executable, "-c", code], cwd=str(ROOT),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE))
    outs = [p.communicate() for p in procs]
    for i, p in enumerate(procs):
        assert p.returncode == 0, f"rank{i} failed:\n{outs[i][1].decode()}"


if __name__ == "__main__":
    test_ddp_2proc_equivalence()
    print("PASS: 2-process DDP grads match single-process full-batch grads (1e-6)")
