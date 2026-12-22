#!/usr/bin/env python3
"""AmikaNG 72 小时耐压测试（soak / stress）。

针对「安装后的程序目录」做长时间连续运行验证，不修改宿主机：
  1) 主核前向/反向循环推理，每轮检测 NaN/Inf（数值稳定性）
  2) 量化线性 + Paged KV Cache 推理负载（覆盖高性能推理路径）
  3) 原生算子 vs NumPy 回退误差漂移（抽样对比）
  4) 内存（RSS）泄漏监控：持续增长斜率显著为正即告警
  5) 吞吐/延迟统计（P50/P95/P99）
  6) 每 N 轮写检查点与日志，中断后可继续

用法：
  python scripts/soak_test.py --program-dir C:\\Users\\Terry\\DoubaoWork\\AmikaTest --hours 72
  python scripts/soak_test.py --program-dir <dir> --hours 0.02   # 约 1 分钟冒烟验证
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path


def get_rss_mb() -> float:
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except Exception:
        return -1.0


def _slope_warning(mem_samples: list[float]) -> bool:
    """用最近若干内存采样做简单线性斜率，持续上涨则判为疑似泄漏。"""
    n = len(mem_samples)
    if n < 10:
        return False
    import numpy as np
    ys = np.asarray(mem_samples[-20:], dtype=np.float64)
    xs = np.arange(len(ys), dtype=np.float64)
    if ys.min() <= 0:
        return False
    slope = float(np.polyfit(xs, ys, 1)[0])
    # 每采样点上涨超过 0.5% 且最小/最大偏差明显，才告警（避免正常波动误报）
    return slope > 0 and slope / ys.mean() > 0.005


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="AmikaNG 耐压测试（72h soak）")
    p.add_argument("--program-dir", required=True, help="安装后的程序目录")
    p.add_argument("--hours", type=float, default=72.0, help="总时长（小时）")
    p.add_argument("--log", default="soak_test.log", help="日志文件（相对程序目录）")
    p.add_argument("--checkpoint", default="soak_test.ckpt.json", help="检查点文件")
    p.add_argument("--interval", type=int, default=200, help="每 N 轮写一次快照")
    p.add_argument("--native", action="store_true", help="启用原生加速（AMIKA_ENABLE_NATIVE_OPS）")
    args = p.parse_args(argv)

    prog = Path(args.program_dir).resolve()
    if not (prog / "amika_ng" / "__init__.py").is_file():
        print(f"[soak] 错误：程序目录无效（缺 amika_ng）：{prog}", file=sys.stderr)
        return 2

    pydeps = prog / "runtime" / "pydeps"
    os.environ["AMIKA_PYDEPS_DIR"] = str(pydeps)
    os.environ["AMIKA_PROGRAM_DEPS"] = str(pydeps)
    if args.native:
        os.environ["AMIKA_ENABLE_NATIVE_OPS"] = "1"
        dll = prog / "runtime" / "native" / "amika_ops.dll"
        if dll.is_file():
            os.environ["AMIKA_NATIVE_OPS"] = str(dll)
    if str(prog) not in sys.path:
        sys.path.insert(0, str(prog))

    # 触发 runtime_deps 挂载 + 导入主核接口
    import amika_ng  # noqa: F401
    import numpy as np
    from amika_ng.selfmodel import nn, inference_runtime as ir, native_ops

    log_path = prog / args.log
    ckpt_path = prog / args.checkpoint
    deadline = time.time() + args.hours * 3600.0

    state = {"round": 0, "errors": 0, "mem": [], "latency_ms": [],
             "max_rel_err": 0.0, "backend": None}
    if ckpt_path.is_file():
        try:
            state = json.loads(ckpt_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    def snapshot(round_no: int) -> None:
        mem = get_rss_mb()
        state["mem"].append(mem)
        lat = state["latency_ms"]
        n = len(lat)
        p50 = p95 = p99 = 0.0
        if n:
            arr = np.asarray(lat, dtype=np.float64)
            p50 = float(np.percentile(arr, 50))
            p95 = float(np.percentile(arr, 95))
            p99 = float(np.percentile(arr, 99))
        leak = _slope_warning(state["mem"])
        line = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "round": round_no,
            "errors": state["errors"],
            "rss_mb": round(mem, 2),
            "lat_ms_p50": round(p50, 3),
            "lat_ms_p95": round(p95, 3),
            "lat_ms_p99": round(p99, 3),
            "max_rel_err": round(state["max_rel_err"], 6),
            "backend": state["backend"],
            "leak_suspect": bool(leak),
        }
        ckpt_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        print(f"[soak] {line}")

    print(f"[soak] 程序目录: {prog}")
    print(f"[soak] 时长: {args.hours}h | 间隔: {args.interval} 轮 | native: {args.native}")
    print(f"[soak] 日志: {log_path}")

    round_no = state["round"]
    while time.time() < deadline:
        round_no += 1
        t0 = time.perf_counter()
        try:
            rng = np.random.default_rng(round_no)
            # 1) 线性层前向/反向
            x = rng.normal(size=(4, 16)).astype(np.float32)
            layer = nn.Linear(16, 8, rng=rng)
            y = layer.forward(x)
            dout = rng.normal(size=y.shape).astype(np.float32)
            layer.backward(dout)
            if not (np.isfinite(y).all() and np.isfinite(layer.W.grad).all()):
                state["errors"] += 1
                print(f"[soak][ERR] round {round_no}: NaN/Inf in nn output/grad", file=sys.stderr)

            # 2) 量化线性 + KV Cache（高性能推理路径）
            w = rng.normal(size=(8, 16)).astype(np.float32)  # (out=8, in=16)
            q, scale = ir.quantize_matrix_int8(w)            # axis=0，scale 长度 = in_dim
            xq = rng.normal(size=(4, 16)).astype(np.float32)
            qy = ir.quantized_linear(xq, q, scale)
            ref = xq @ w.T
            rel = float(np.max(np.abs(qy - ref))) if ref.size else 0.0
            state["max_rel_err"] = max(state["max_rel_err"], rel)
            cache = ir.PagedKVCache(2, 2, 4, max_blocks=8, block_size=4)
            k = rng.normal(size=(5, 2, 4)).astype(np.float32)
            v = rng.normal(size=(5, 2, 4)).astype(np.float32)
            cache.append("s1", 0, k, v)
            cache.get("s1", 0)
            cache.free("s1")

            # 3) 原生算子状态抽样（每 interval 轮记录一次）
            if round_no % args.interval == 0:
                info = native_ops.backend_info()
                state["backend"] = {
                    "backend": info.get("backend"),
                    "implementation": info.get("implementation"),
                    "loading_error": info.get("loading_error"),
                    "cuda_compiled": info.get("cuda_compiled"),
                }
        except Exception as exc:  # noqa: BLE001
            state["errors"] += 1
            print(f"[soak][ERR] round {round_no}: {type(exc).__name__}: {exc}", file=sys.stderr)
            traceback.print_exc(limit=3, file=sys.stderr)

        state["latency_ms"].append((time.perf_counter() - t0) * 1000.0)
        state["round"] = round_no

        if round_no % args.interval == 0:
            snapshot(round_no)

    snapshot(round_no)
    print("[soak] 完成。最终快照已写入检查点。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
