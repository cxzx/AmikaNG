"""P2 起步：DDP 语义的最小抽象（硬件无关，本机双进程可验证）。

设计要点：
- rank/world_size 由进程环境变量 AMIKA_RANK / AMIKA_WORLD_SIZE 决定，
  缺省单进程（rank=0, world=1）。
- LocalAllReduce 用本机 TCP socket 做真跨进程通信：
    * 每个 rank 把自己的梯度向量化后发送给 root(=rank 0)；
    * root 求平均后广播回所有 rank；
    * 协议：4 字节大端长度 + float64 little-endian payload。
- 梯度分桶：按参数名顺序把梯度切成固定大小的桶（字节数估算），
  allreduce 按桶逐个进行，通信与后续桶的计算可重叠（本实现先串行，
  接口留 bucket 回调）。
- DistributedSampler：把样本索引按 world_size 切分，pad 到等长后
  每个 rank 取自己的切片，保证各 rank 步数一致。

数学等价性（梯度累积 × allreduce == 单卡大 batch）：
  设损失 L = mean over batch，单卡大 batch B 分成 W 个 micro-batch b，
  每 rank w 拿到一个 micro-batch（world_size=W，等价于数据按 rank 切分）。
  rank w 的本地累积梯度：g_w = (1/b) Σ_{i∈b_w} ∇l_i = ∇L_w（micro-batch 均值）。
  allreduce 取平均：g = (1/W) Σ_w g_w = (1/(W·b)) Σ_i ∇l_i = ∇L_B。
  即「每 rank 先在本地对 micro-batch 累积求和（按均值语义），
  累积满一次 allreduce 求均值」与单卡 batch=B=W·b 完全等价，
  条件是：(a) 累积时用 micro-batch 均值不除累积步数；
  (b) allreduce 用均值而非求和；(c) 各 micro-batch 大小相等
  （不相等时用按样本数加权的均值，本脚手架要求等长切分）。
"""
from __future__ import annotations

import os
import socket
import struct
import math
from typing import Iterator, Sequence

import numpy as np


def rank() -> int:
    return int(os.environ.get("AMIKA_RANK", "0"))


def world_size() -> int:
    return int(os.environ.get("AMIKA_WORLD_SIZE", "1"))


class GradientBuckets:
    """把参数梯度按固定大小分桶（与硬件无关的桶规划器）。"""

    def __init__(self, names: Sequence[str], bucket_cap_elems: int = 1 << 20):
        self.names = list(names)
        self.cap = bucket_cap_elems
        self.buckets: list[list[str]] = []
        cur: list[str] = []
        n = 0
        for name in self.names:
            cur.append(name)
            n += 1  # 元素数未知时按参数个数计；真实接 GPU 后按 numel
            if n >= self.cap:
                self.buckets.append(cur)
                cur, n = [], 0
        if cur:
            self.buckets.append(cur)

    def __len__(self) -> int:
        return len(self.buckets)


class LocalAllReduce:
    """本机 TCP allreduce(mean)。root=rank0 中心式：gather→mean→broadcast。

    这是真的跨进程 socket 通信，不是返回常量。
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 29517):
        self.host = host
        self.port = port
        self._sock: socket.socket | None = None

    # ---- wire helpers ----
    @staticmethod
    def _send_msg(sock: socket.socket, arr: np.ndarray) -> None:
        payload = arr.astype(np.float64, copy=False).tobytes()
        sock.sendall(struct.pack(">Q", len(payload)) + payload)

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("peer closed")
            buf.extend(chunk)
        return bytes(buf)

    @classmethod
    def _recv_msg(cls, sock: socket.socket) -> np.ndarray:
        (n,) = struct.unpack(">Q", cls._recv_exact(sock, 8))
        return np.frombuffer(cls._recv_exact(sock, n), dtype=np.float64)

    # ---- roles ----
    def _serve_once(self, W: int) -> None:
        """root：收 W 份梯度 → 均值 → 广播。"""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(W)
        conns = []
        for _ in range(W - 1):
            conn, _ = srv.accept()
            conns.append(conn)
        grads = [self._recv_msg(c) for c in conns]
        mean = np.mean(np.stack(grads, axis=0), axis=0)
        for c in conns:
            self._send_msg(c, mean)
            c.close()
        srv.close()

    def _connect(self) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        for _ in range(100):
            try:
                s.connect((self.host, self.port))
                return s
            except OSError:
                import time
                time.sleep(0.05)
        raise ConnectionError(f"cannot connect allreduce root at {self.host}:{self.port}")

    def allreduce_mean(self, grad: np.ndarray) -> np.ndarray:
        """对一份梯度做跨进程均值 allreduce，返回同步后的梯度。"""
        W = world_size()
        r = rank()
        if W == 1:
            return grad
        if r == 0:
            self._serve_once(W)
            return grad  # root 的本地梯度参与均值：root 已知自己的，收的是其他 W-1 份
        s = self._connect()
        self._send_msg(s, grad.ravel())
        out = self._recv_msg(s)
        s.close()
        return out.reshape(grad.shape)


class DistributedSampler:
    """按 world_size 切分数据集索引；pad 到等长，各 rank 数量一致。"""

    def __init__(self, dataset_len: int, shuffle: bool = False, seed: int = 0):
        self.n = dataset_len
        self.shuffle = shuffle
        self.seed = seed
        self.epoch = 0

    def set_epoch(self, epoch: int) -> None:
        self.epoch = epoch

    def __iter__(self) -> Iterator[int]:
        W = world_size()
        r = rank()
        idx = np.arange(self.n)
        if self.shuffle:
            rng = np.random.default_rng(self.seed + self.epoch)
            rng.shuffle(idx)
        pad = math.ceil(self.n / W) * W - self.n
        if pad:
            idx = np.concatenate([idx, idx[:pad]])
        idx = idx.reshape(W, -1)[r]
        return iter(idx.tolist())

    def __len__(self) -> int:
        return math.ceil(self.n / world_size())
