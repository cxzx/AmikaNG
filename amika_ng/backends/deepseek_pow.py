"""DeepSeek 网页版 Proof-of-Work 求解（0.22.0，纯自研实现）。

DeepSeek 网页端在 ``/api/v0/chat/create_pow_challenge`` 下发
``DeepSeekHashV1`` 挑战：求最小 nonce ``0 <= n < difficulty``，使

    DeepSeekHashV1(prefix + str(n)) == challenge_hex

其中 ``prefix = f"{salt}_{expire_at}_"``。
``DeepSeekHashV1`` 是 SHA3-256（rate=136, domain=0x06）的变体：Keccak-f[1600]
**跳过第 0 轮**（只跑 1..23 轮）。标准库 hashlib 无法计算，因此这里给出两份求解器：

1. **Node + 官方 WASM（快速，默认优先）**：调用本机 Node.js 实例化随包分发的
   ``deepseek_pow.wasm``，144000 难度通常毫秒级完成；
2. **纯 Python 后备（零依赖）**：直接实现 Keccak-f23 穷举，适合低难度或没有
   Node 的环境（144000 难度会较慢，但有明确提示）。

不依赖第三方 Python 包。
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

WASM_FILENAME = "deepseek_pow.wasm"
WASM_URL = "https://fe-static.deepseek.com/chat/static/sha3_wasm_bg.7b9ca65ddd.wasm"

_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [
    [0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61],
    [28, 55, 25, 21, 56], [27, 20, 39, 8, 14],
]
_MASK64 = (1 << 64) - 1

_NODE_HELPER = r"""
const fs = require('fs');
(async () => {
  try {
    const bytes = fs.readFileSync(process.argv[2]);
    const { instance } = await WebAssembly.instantiate(bytes, { wbg: {} });
    const e = instance.exports;
    const enc = new TextEncoder();
    const ch = JSON.parse(process.argv[3]);
    const cBytes = enc.encode(ch.challenge);
    const pBytes = enc.encode(`${ch.salt}_${ch.expire_at}_`);
    const cP = e.__wbindgen_export_0(cBytes.length, 1) >>> 0;
    const pP = e.__wbindgen_export_0(pBytes.length, 1) >>> 0;
    new Uint8Array(e.memory.buffer).set(cBytes, cP);
    new Uint8Array(e.memory.buffer).set(pBytes, pP);
    const sp = e.__wbindgen_add_to_stack_pointer(-16);
    e.wasm_solve(sp, cP, cBytes.length, pP, pBytes.length, Number(ch.difficulty));
    const dv = new DataView(e.memory.buffer);
    const code = dv.getInt32(sp, true);
    const answer = dv.getFloat64(sp + 8, true);
    console.log(JSON.stringify({ code, answer }));
  } catch (err) {
    console.log(JSON.stringify({ code: 0, error: String(err && err.message || err) }));
  }
})();
"""


class PowError(RuntimeError):
    """PoW 求解失败。"""


def wasm_path_default() -> Path:
    env = os.environ.get("DEEPSEEK_POW_WASM") or os.environ.get("AMIKA_DS_POW_WASM")
    if env:
        return Path(env)
    return Path(__file__).with_name(WASM_FILENAME)


def _rol(x: int, n: int) -> int:
    if not n:
        return x
    return ((x << n) | (x >> (64 - n))) & _MASK64


def keccak_f23(state: list) -> list:
    """Keccak-f[1600] 跳过第 0 轮（DeepSeekHashV1 的核心改动）。"""
    s = state
    for r in range(1, 24):
        c = [s[x] ^ s[x + 5] ^ s[x + 10] ^ s[x + 15] ^ s[x + 20] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        for x in range(5):
            dx = d[x]
            s[x] ^= dx
            s[x + 5] ^= dx
            s[x + 10] ^= dx
            s[x + 15] ^= dx
            s[x + 20] ^= dx
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(s[x + 5 * y], _ROT[x][y])
        for x in range(5):
            x1 = (x + 1) % 5
            x2 = (x + 2) % 5
            for y in range(5):
                idx = x + 5 * y
                s[idx] = b[idx] ^ ((~b[x1 + 5 * y] & _MASK64) & b[x2 + 5 * y])
        s[0] ^= _RC[r]
    return s


def deepseek_hash_v1(data: bytes) -> bytes:
    """计算 DeepSeekHashV1（SHA3-256 变体，23 轮），返回 32 字节摘要。"""
    rate = 136
    buf = bytearray(data)
    buf.append(0x06)
    while len(buf) % rate:
        buf.append(0)
    buf[-1] |= 0x80
    s = [0] * 25
    for off in range(0, len(buf), rate):
        block = buf[off:off + rate]
        for i in range(rate // 8):
            s[i] ^= int.from_bytes(block[i * 8:i * 8 + 8], "little")
        keccak_f23(s)
    return b"".join(x.to_bytes(8, "little") for x in s)[:32]


def solve_pow_python(challenge: dict, *, time_limit: Optional[float] = None) -> int:
    """纯 Python 穷举求解。"""
    target = str(challenge.get("challenge") or "").lower()
    salt = str(challenge.get("salt") or "")
    expire_at = challenge.get("expire_at")
    difficulty = int(challenge.get("difficulty") or 0)
    if not target or not salt or expire_at is None or difficulty <= 0:
        raise PowError("PoW challenge 缺少 challenge/salt/expire_at/difficulty 字段")
    prefix = f"{salt}_{expire_at}_"
    started = time.time()
    for n in range(difficulty):
        if time_limit is not None and (n & 0x3FF) == 0 and time.time() - started > time_limit:
            raise PowError(f"纯 Python PoW 求解超时（已尝试 {n}/{difficulty}）")
        if deepseek_hash_v1((prefix + str(n)).encode("utf-8")).hex() == target:
            return n
    raise PowError(f"PoW 在 0..{difficulty} 范围内没有找到解")


def _node_bin(node_bin: Optional[str] = None) -> Optional[str]:
    cand = node_bin or os.environ.get("AMIKA_NODE") or os.environ.get("NODE_BIN") or "node"
    try:
        return shutil.which(cand) or (cand if Path(cand).is_file() else None)
    except Exception:
        return None


def solve_pow_node(challenge: dict, *, node_bin: Optional[str] = None,
                   wasm_path: Optional[str | os.PathLike] = None, timeout: float = 30.0) -> int:
    node = _node_bin(node_bin)
    if not node:
        raise PowError("未找到 Node.js")
    wasm = Path(wasm_path) if wasm_path else wasm_path_default()
    if not wasm.is_file():
        raise PowError(f"缺少 PoW WASM 文件：{wasm}")
    helper = Path(tempfile.gettempdir()) / "amika_deepseek_pow_helper.cjs"
    if not helper.exists() or helper.read_text(encoding="utf-8", errors="ignore") != _NODE_HELPER:
        helper.write_text(_NODE_HELPER, encoding="utf-8")
    payload = {
        "algorithm": challenge.get("algorithm") or "DeepSeekHashV1",
        "challenge": challenge.get("challenge"),
        "salt": challenge.get("salt"),
        "difficulty": challenge.get("difficulty"),
        "expire_at": challenge.get("expire_at"),
    }
    try:
        proc = subprocess.run([node, str(helper), str(wasm), json.dumps(payload)],
                              capture_output=True, text=True, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        raise PowError(f"Node PoW 求解失败：{type(exc).__name__}: {exc}") from exc
    if proc.returncode != 0:
        raise PowError(f"Node PoW 进程退出码 {proc.returncode}: {(proc.stderr or '')[:160]}")
    line = (proc.stdout or "").strip().splitlines()[-1] if (proc.stdout or "").strip() else ""
    try:
        out = json.loads(line)
    except Exception as exc:  # noqa: BLE001
        raise PowError(f"Node PoW 输出无法解析：{line[:120]}") from exc
    code = out.get("code")
    ans = out.get("answer")
    if code != 1 or not isinstance(ans, (int, float)) or not math.isfinite(ans) or ans <= 0:
        raise PowError(f"Node PoW 未找到解（code={code}）：{out.get('error') or ''}")
    return int(ans)


def build_pow_payload(challenge: dict, answer: int, target_path: str) -> dict:
    return {
        "algorithm": challenge.get("algorithm") or "DeepSeekHashV1",
        "challenge": challenge.get("challenge"),
        "salt": challenge.get("salt"),
        "answer": int(answer),
        "signature": challenge.get("signature"),
        "target_path": target_path,
    }


def solve_pow(challenge: dict, *, solver: str = "auto", node_bin: Optional[str] = None,
              wasm_path: Optional[str | os.PathLike] = None,
              python_time_limit: Optional[float] = 20.0) -> int:
    """求解 PoW。solver: auto（Node WASM 优先，失败回退纯 Python）/ node / python。"""
    algo = str(challenge.get("algorithm") or "DeepSeekHashV1")
    if algo != "DeepSeekHashV1":
        raise PowError(f"不支持的 PoW 算法：{algo}")
    kind = (solver or "auto").lower()
    if kind in ("auto", "node"):
        try:
            return solve_pow_node(challenge, node_bin=node_bin, wasm_path=wasm_path)
        except PowError:
            if kind == "node":
                raise
    if str(challenge.get("algorithm") or "") == "DeepSeekHashV1":
        return solve_pow_python(challenge, time_limit=python_time_limit)
    raise PowError("没有可用的 PoW 求解器")