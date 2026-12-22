"""Amika 0.40.0 P0–P5 阶段门禁（纯主核自检，不安装/不修改宿主机）。

用法：``python scripts/phase_gate.py [--json]``
每一阶段执行真实、轻量的主核检查，并诚实报告未编译/未运行的外部工具链边界。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _p0() -> dict:
    cfg = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    markers = "markers" in cfg
    tests = sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))
    return {"ok": markers and len(tests) > 0, "name": "P0 基线收口",
            "markers_configured": markers, "test_files": len(tests),
            "note": "分层测试标记已配置；全量 pytest 仍需单独分批执行并记录。"}


def _p1() -> dict:
    import numpy as np
    from amika_ng.selfmodel import nn
    rng = np.random.default_rng(7)
    layer = nn.Linear(3, 2, rng=rng)
    x = rng.normal(size=(2, 3))
    y = rng.normal(size=(2, 2))
    out = layer.forward(x)
    dout = 2.0 * (out - y) / out.size
    layer.backward(dout)
    analytic = layer.W.grad.copy()
    eps = 1e-6
    num = np.zeros_like(layer.W.data)
    for idx in np.ndindex(layer.W.shape):
        old = layer.W.data[idx]
        layer.W.data[idx] = old + eps
        lp = float(np.mean((layer.forward(x) - y) ** 2))
        layer.W.data[idx] = old - eps
        lm = float(np.mean((layer.forward(x) - y) ** 2))
        layer.W.data[idx] = old
        num[idx] = (lp - lm) / (2 * eps)
    err = float(np.max(np.abs(analytic - num)))
    return {"ok": err < 1e-6, "name": "P1 主核工程化",
            "layer_backward_max_error": err, "has_nn_module": True}


def _p2() -> dict:
    import numpy as np
    from amika_ng.selfmodel import compat, hybrid, hybrid_training
    eng = hybrid.NumpyBackend(vocab_size=24, d_model=8, num_layers=1, num_heads=2,
                              ffn_dim=16, max_seq=16, seed=3)
    ids = np.arange(8, dtype=np.int64).reshape(2, 4) % 24
    tgt = (ids + 1) % 24
    res = eng.train_step(ids, tgt)
    state = compat.to_torch_state_dict(eng.model)
    tree = compat.to_jax_pytree(eng.model)
    return {"ok": bool("loss" in res or "grad_norm" in res) and bool(state) and bool(tree),
            "name": "P2 混动训练闭环", "step": res,
            "torch_compat_tensors": len(state), "jax_compat_tensors": len(tree),
            "trainer_available": hasattr(hybrid_training, "HybridTrainer")}


def _p3() -> dict:
    import numpy as np
    from amika_ng.selfmodel import scaling
    est = scaling.estimate_resources("small")
    moe = scaling.MoEExperts(8, 2, rng=np.random.default_rng(5))
    x = np.random.default_rng(6).normal(size=(3, 8))
    y = moe.forward(x)
    dx = moe.backward(np.ones_like(y))
    q = np.random.default_rng(8).normal(size=(1, 1, 7, 4))
    k = np.random.default_rng(9).normal(size=(1, 1, 7, 4))
    v = np.random.default_rng(10).normal(size=(1, 1, 7, 4))
    chunk = scaling.chunked_causal_attention(q, k, v, block_size=3)
    ref = scaling.chunked_causal_attention(q, k, v, block_size=7)
    diff = float(np.max(np.abs(chunk - ref)))
    toks, mids = scaling.pack_multimodal_tokens({"text": np.ones((2, 4)), "image": np.zeros((3, 4))}, dim=4)
    return {"ok": est["parameters"] > 0 and dx.shape == x.shape and diff < 1e-10 and toks.shape == (5, 4),
            "name": "P3 规模扩展", "profiles": sorted(scaling.MODEL_PROFILES),
            "small_parameters": est["parameters"], "chunked_attention_max_diff": diff,
            "unified_tokens": int(mids.shape[0])}


def _p4() -> dict:
    import numpy as np
    from amika_ng.selfmodel import inference_runtime as ir
    from amika_ng.selfmodel import native_ops
    rng = np.random.default_rng(11)
    w = rng.normal(size=(4, 3)).astype(np.float32)
    q, s = ir.quantize_matrix_int8(w, axis=0)
    w2 = ir.dequantize_int8(q, s, axis=0)
    err = float(np.max(np.abs(w - w2)))
    x = rng.normal(size=(2, 3)).astype(np.float32)
    y = ir.quantized_linear(x, q, s)
    ref = x @ w.T
    lin_err = float(np.max(np.abs(y - ref)))
    cache = ir.PagedKVCache(2, 2, 4, max_blocks=8, block_size=4)
    k = np.ones((5, 2, 4), dtype=np.float32)
    v = np.ones((5, 2, 4), dtype=np.float32) * 2
    cache.append("s1", 0, k, v)
    got_k, got_v = cache.get("s1", 0)
    ok = got_k.shape == (5, 2, 4) and float(got_k.sum()) == 40.0 and cache.free("s1")
    info = native_ops.backend_info()
    dll = ROOT / "runtime" / "native" / "amika_ops.dll"
    rust_dll = ROOT / "runtime" / "native" / "amika_ops_rs.dll"
    rust_svc = ROOT / "runtime" / "native" / "amika-service-rs.exe"
    go_svc = ROOT / "runtime" / "native" / "amika-service-go.exe"
    cuda_dll = ROOT / "runtime" / "native" / "amika_ops_cuda.dll"
    portable_nvcc = ROOT / "build" / "tools" / "cuda-env" / "Library" / "bin" / "nvcc.exe"
    nvcc_available = bool(shutil.which("nvcc")) or portable_nvcc.is_file()
    return {"ok": err <= 0.05 and lin_err <= 0.15 and ok,
            "name": "P4 高性能推理", "int8_max_error": err, "quant_linear_max_error": lin_err,
            "paged_kv_cache": ok, "native_backend": info.get("backend"),
            "native_implementation": info.get("implementation"), "dll_present": dll.is_file(),
            "rust_cdylib_present": rust_dll.is_file(), "rust_service_present": rust_svc.is_file(),
            "go_service_present": go_svc.is_file(),
            "cuda_dll_present": cuda_dll.is_file(), "portable_nvcc": portable_nvcc.is_file(),
            "nvcc": nvcc_available, "cargo": bool(shutil.which("cargo")),
            "go": bool(shutil.which("go")),
            "note": "默认 NumPy 主核；C++/Rust 算子与 Rust/Go 服务已随包提供；CUDA 已提供便携 nvcc（build/tools/cuda-env），编译 amika_ops_cuda.dll 需 Windows 上安装 MSVC（VS Build Tools）作为 host 编译器，否则仅保留源码与回退路径。"}


def _p5() -> dict:
    required = [
        "amika_ng/gateway.py", "amika_ng/service.py", "amika_ng/rescue.py",
        "amika_ng/superrescue.py", "amika_ng/selfiterate.py", "amika_ng/selfmaint.py",
        "installer/amika_installer.py", "installer/build_installer.ps1",
        "native/amika_ops.cpp", "native/amika_ops.cu", "native/amika_service.rs",
        "native/amika_service.go", "amika_ng/runtime_manifest.json",
    ]
    missing = [p for p in required if not (ROOT / p).is_file()]
    from amika_ng import gateway, service
    return {"ok": not missing, "name": "P5 生产平台",
            "missing": missing,
            "service_api": hasattr(service, "install_service") and hasattr(service, "run_service"),
            "gateway_api": hasattr(gateway, "create_server"),
            "installer_payload": (ROOT / "installer" / "build_installer.ps1").is_file(),
            "rollback_or_iterate": (ROOT / "amika_ng" / "selfiterate.py").is_file()}


def _architecture() -> dict:
    old = ROOT / "amika_ng" / "supercapabilities.py"
    new = ROOT / "amika_ng" / "selfmodel" / "capabilities.py"
    from amika_ng.selfmodel import capabilities as caps
    removed = not old.exists()
    mat = caps.capability_matrix()
    ranked = caps.rank_capabilities("business.calc", top_k=3)
    ok = removed and new.is_file() and getattr(mat, "ndim", 0) == 2 and bool(ranked)
    return {"ok": ok, "legacy_supercapabilities_removed": removed,
            "capabilities_in_selfmodel": new.is_file(),
            "dispatch_class": hasattr(caps, "CapabilityDispatcher"),
            "capability_count": len(caps.CAPABILITY_SPECS),
            "matrix_shape": list(mat.shape),
            "top_route": ranked[0]["spec"]["name"] if ranked else None}


def collect() -> dict:
    checks = {
        "architecture": _architecture(), "P0": _p0(), "P1": _p1(), "P2": _p2(),
        "P3": _p3(), "P4": _p4(), "P5": _p5(),
    }
    return {"version": "0.40.0-p0p5", "ok": all(c.get("ok") for c in checks.values()),
            "checks": checks}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    report = collect()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"Amika phase gate {report['version']} ok={report['ok']}")
        for key, chk in report["checks"].items():
            print(f"  [{ 'OK' if chk.get('ok') else 'FAIL' }] {key}: {chk.get('name', 'architecture')}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())