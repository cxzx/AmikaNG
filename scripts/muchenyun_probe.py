# -*- coding: utf-8 -*-
"""沐晨云栈通道稳定性抽检：连续 N 次调用，统计成功率与 P95 延迟。

用法（仓库根，Python 3.11）:
  python scripts/muchenyun_probe.py --runs 20
  python scripts/muchenyun_probe.py --runs 20 --models deepseek-v4-pro

行为:
  - 从 config.json 读 provider（name 含 deepseekmc，或 base_url 含 muchenyun.cn）
  - key 从 api_key_env 指定的环境变量取；缺失时报错退出 2，不打印任何凭据
  - 并发 4 线程调用 {base_url}/chat/completions，超时 --timeout 秒
  - 输出 JSON 结果并写 docs/muchenyun_probe_report.json；退出码: 0=全成功 1=有失败 2=配置缺失
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_CONFIG = "config.json"
DEFAULT_MODELS = [
    "deepseek-v4.1-flash-1214",
    "deepseek-v4.1-flash",
    "deepseek-v4-pro",
    "deepseek-flash",
]
REPORT_PATH = "docs/muchenyun_probe_report.json"


def load_provider(config_path: str) -> dict:
    """找 deepseekmc provider；找不到抛 ValueError（不打印 key 相关内容）。"""
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    providers = cfg.get("providers") or []
    for p in providers:
        name = str(p.get("name", ""))
        base = str(p.get("base_url", ""))
        if "deepseekmc" in name.lower() or "muchenyun.cn" in base:
            return p
    raise ValueError(
        "config.json 中未找到 deepseekmc/muchenyun provider，现有: "
        + ", ".join(str(p.get("name")) for p in providers)
    )


def percentile95(latencies_ms: list[float]) -> float:
    """P95 = 升序第 ceil(0.95*n) 个（1-based）。空列表返回 0.0。"""
    if not latencies_ms:
        return 0.0
    xs = sorted(latencies_ms)
    idx = max(0, -(-95 * len(xs) // 100) - 1)
    return xs[idx]


def summarize(results: list[dict]) -> dict:
    """results: [{ok, latency_ms, status, error}] -> 汇总统计。"""
    oks = [r["latency_ms"] for r in results if r["ok"]]
    fails = [r for r in results if not r["ok"]]
    return {
        "total": len(results),
        "success": len(oks),
        "failed": len(fails),
        "success_rate": round(len(oks) / len(results), 4) if results else 0.0,
        "p50_ms": round(percentile95(oks[: len(oks) // 2] or oks), 1) if oks else 0.0,
        "p95_ms": round(percentile95(oks), 1),
        "errors": sorted({str(r.get("error")) for r in fails if r.get("error")}),
    }


def call_once(base_url: str, api_key: str, model: str, timeout_s: float) -> dict:
    url = base_url.rstrip("/") + "/chat/completions"
    payload = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": 8,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            latency = (time.perf_counter() - t0) * 1000.0
            upstream = (body.get("model") or "")
            return {"ok": True, "latency_ms": round(latency, 1),
                    "status": resp.status, "upstream_model": upstream, "error": None}
    except urllib.error.HTTPError as e:
        latency = (time.perf_counter() - t0) * 1000.0
        return {"ok": False, "latency_ms": round(latency, 1),
                "status": e.code, "error": f"HTTP {e.code}"}
    except Exception as e:  # 连接超时/DNS 等
        latency = (time.perf_counter() - t0) * 1000.0
        return {"ok": False, "latency_ms": round(latency, 1),
                "status": None, "error": type(e).__name__}


def run_probe(config_path: str, models: list[str], runs: int,
              concurrency: int, timeout_s: float) -> dict:
    prov = load_provider(config_path)
    api_key = os.environ.get(prov.get("api_key_env", ""), "")
    if not api_key:
        raise ValueError(f"环境变量 {prov.get('api_key_env')} 未设置（key 不打印）")
    base_url = prov["base_url"]
    report: dict = {"base_url": base_url, "runs_per_model": runs,
                    "timeout_s": timeout_s, "models": {}}
    for model in models:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as ex:
            futs = [ex.submit(call_once, base_url, api_key, model, timeout_s)
                    for _ in range(runs)]
            results = [f.result() for f in futs]
        report["models"][model] = summarize(results)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="沐晨云栈通道稳定性抽检")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--models", nargs="*", default=DEFAULT_MODELS)
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--timeout", type=float, default=15.0)
    args = ap.parse_args(argv)
    try:
        report = run_probe(args.config, args.models, args.runs,
                           args.concurrency, args.timeout)
    except ValueError as e:
        print(f"[probe] 配置缺失: {e}", file=sys.stderr)
        return 2
    Path(REPORT_PATH).parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    bad = [m for m, s in report["models"].items() if s["success_rate"] < 1.0]
    print(f"[probe] 报告已写 {REPORT_PATH}；未全通过模型: {bad or '无'}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
