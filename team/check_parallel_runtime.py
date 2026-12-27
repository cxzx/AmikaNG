# -*- coding: utf-8 -*-
"""真实双进程 LocalAllReduce 验证。

本机没有 torch，而 parallel.py 在模块级 import torch。
做法：放一个"只要被真正使用就抛错"的 torch 占位模块在 sys.path 最前面，
     如果 LocalAllReduce 的 socket 逻辑真的不依赖 torch，就能跑通；
     一旦代码里碰了 torch，会立刻以 RuntimeError 暴露，不会给出假绿灯。
"""
import multiprocessing as mp
import os
import sys
import tempfile

REPO = r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG"
STUB_DIR = tempfile.mkdtemp(prefix="torch_stub_")

with open(os.path.join(STUB_DIR, "torch.py"), "w", encoding="utf-8") as f:
    f.write(
        "def __getattr__(name):\n"
        "    raise RuntimeError(f'torch 占位模块被真实调用: {name}')\n"
    )

sys.path.insert(0, STUB_DIR)
sys.path.insert(0, REPO)


def worker(rank: int, port: int, out: list) -> None:
    import numpy as np
    sys.path.insert(0, STUB_DIR)
    sys.path.insert(0, REPO)
    from amika_ng.selfmodel.parallel import LocalAllReduce
    val = np.full(4, float(rank + 1), dtype=np.float64)  # rank0 -> 1s, rank1 -> 2s
    try:
        ar = LocalAllReduce(rank=rank, world_size=2, host="127.0.0.1", port=port)
        summed = ar.allreduce(val)
        out.append((rank, [float(x) for x in np.asarray(summed).ravel()]))
    except Exception as e:  # noqa: BLE001
        out.append((rank, f"ERR {type(e).__name__}: {e}"))


if __name__ == "__main__":
    mgr = mp.Manager()
    out = mgr.list()
    port = 29610
    ps = [mp.Process(target=worker, args=(r, port, out)) for r in range(2)]
    for p in ps:
        p.start()
    for p in ps:
        p.join(timeout=90)
    print("结果:", list(out))
    ok = len(out) == 2 and all(isinstance(v, list) for _, v in out)
    if ok:
        for rank, vals in out:
            expect = 3.0  # 1 + 2
            print(f"rank{rank}: {vals} 期望全为 {expect} -> {'PASS' if all(abs(x-expect) < 1e-9 for x in vals) else 'FAIL'}")
    else:
        print("FAIL：进程未正常返回")
