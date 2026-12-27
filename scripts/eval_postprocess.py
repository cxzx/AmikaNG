"""后处理 A/B：在 160 条冻结评测集上，量出"原始输出 vs 后处理输出"的差别。

依据《多模态大模型：从理论到实践》12.2.3（输出解析与后处理）与 12.3.1（Accuracy/F1/BLEU 指标）。
只取思路：后处理实现见 `amika_ng.selfmodel.postprocess`，指标实现见 `amika_ng.selfmodel.metrics_text`，
两者都是自研纯标准库代码，未使用书中任何 FastAPI/nltk 示例代码。

结论要能分清两件事：
- 可读性指标（重复退化率、乱码率、空回答率、平均长度）——后处理应该改善；
- 正确性指标（检查器通过率、BLEU-4、token-F1）——后处理**不该**凭空变好，若变好也须解释来源。

用法：
    python scripts/eval_postprocess.py --base http://127.0.0.1:5801 --model amika-super-1
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from amika_ng.selfmodel.metrics_text import bleu, corpus_bleu, token_f1  # noqa: E402
from amika_ng.selfmodel.postprocess import (gibberish_ratio, has_ngram_repetition,  # noqa: E402
                                            postprocess)
from eval_super import check  # noqa: E402  （复用同一套确定性检查器，避免两份口径）


def chat(base: str, model: str, prompt: str, *, max_tokens: int = 64, timeout: float = 120.0) -> tuple[str, float]:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.0, "max_tokens": max_tokens}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    dt = (time.time() - t0) * 1000
    try:
        text = data["choices"][0]["message"]["content"]
    except Exception:  # noqa: BLE001
        text = ""
    return str(text or ""), dt


def reference_of(expect: dict) -> str:
    kind = expect.get("type")
    if kind == "exact_number":
        return str(expect.get("value", ""))
    if kind == "exact":
        return str(expect.get("value", ""))
    if kind == "contains_any":
        vals = expect.get("values") or [""]
        return str(vals[0])
    return ""


def summarize(rows: list[dict], key: str) -> dict:
    texts = [r[key] for r in rows]
    pairs = [(r["reference"], r[key]) for r in rows if r["reference"]]
    n = len(rows)
    return {
        "empty_rate": round(sum(1 for t in texts if not t.strip()) / n, 4),
        "repetition_rate": round(sum(1 for t in texts if has_ngram_repetition(t)) / n, 4),
        "gibberish_rate": round(sum(1 for t in texts if gibberish_ratio(t) > 0.35) / n, 4),
        "avg_chars": round(statistics.fmean([len(t) for t in texts]), 1),
        "mean_gibberish": round(statistics.fmean([gibberish_ratio(t) for t in texts]), 4),
        "corpus_bleu4": corpus_bleu(pairs) if pairs else 0.0,
        "mean_token_f1": round(statistics.fmean([token_f1(r, h) for r, h in pairs]), 4) if pairs else 0.0,
        "ref_cases": len(pairs),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5801")
    ap.add_argument("--model", default="amika-super-1")
    ap.add_argument("--suite", default="eval/suite/super_eval_v1.jsonl")
    ap.add_argument("--max-tokens", type=int, default=64)
    ap.add_argument("--max-chars", type=int, default=200)
    ap.add_argument("--out", default="eval/reports/postprocess_ab.json")
    a = ap.parse_args()

    suite = Path(a.suite) if Path(a.suite).is_absolute() else ROOT / a.suite
    cases = [json.loads(x) for x in suite.read_text(encoding="utf-8").splitlines() if x.strip()]

    rows, lat, action_counter = [], [], {}
    for c in cases:
        raw, dt = chat(a.base, a.model, c["input"], max_tokens=a.max_tokens)
        lat.append(dt)
        pp = postprocess(raw, max_chars=a.max_chars)
        for act in pp["actions"]:
            action_counter[act] = action_counter.get(act, 0) + 1
        ok_raw, why_raw, bucket_raw = check(raw, c["expect"])
        ok_pp, why_pp, bucket_pp = check(pp["text"], c["expect"])
        rows.append({"id": c["id"], "tag": c["tag"], "input": c["input"],
                     "reference": reference_of(c["expect"]),
                     "raw": raw, "post": pp["text"], "actions": pp["actions"], "flags": pp["flags"],
                     "ok_raw": ok_raw, "ok_post": ok_pp, "bucket_raw": bucket_raw, "bucket_post": bucket_pp,
                     "bleu_raw": bleu(reference_of(c["expect"]), raw) if reference_of(c["expect"]) else None,
                     "bleu_post": bleu(reference_of(c["expect"]), pp["text"]) if reference_of(c["expect"]) else None})

    n = len(rows)
    by_tag = {}
    for tag in sorted({r["tag"] for r in rows}):
        sub = [r for r in rows if r["tag"] == tag]
        by_tag[tag] = {"total": len(sub),
                       "pass_raw": sum(r["ok_raw"] for r in sub),
                       "pass_post": sum(r["ok_post"] for r in sub)}

    report = {
        "model": a.model, "suite": suite.name, "cases": n,
        "pass_raw": sum(r["ok_raw"] for r in rows), "pass_post": sum(r["ok_post"] for r in rows),
        "pass_rate_raw": round(sum(r["ok_raw"] for r in rows) / n, 4),
        "pass_rate_post": round(sum(r["ok_post"] for r in rows) / n, 4),
        "degraded_cases": sum(1 for r in rows if ("gibberish" in r["flags"] or "empty" in r["flags"])),
        "degraded_ids": [r["id"] for r in rows if ("gibberish" in r["flags"] or "empty" in r["flags"])],
        "changed_cases": sum(1 for r in rows if r["raw"] != r["post"]),
        "verdict_flip": [{"id": r["id"], "raw_vs_post": f"{r['bucket_raw']}->{r['bucket_post']}"}
                         for r in rows if r["ok_raw"] != r["ok_post"]],
        "by_tag": by_tag,
        "bucket_raw": {k: sum(1 for r in rows if r["bucket_raw"] == k)
                       for k in sorted({r["bucket_raw"] for r in rows})},
        "bucket_post": {k: sum(1 for r in rows if r["bucket_post"] == k)
                        for k in sorted({r["bucket_post"] for r in rows})},
        "raw_stats": summarize(rows, "raw"),
        "post_stats": summarize(rows, "post"),
        "actions": dict(sorted(action_counter.items(), key=lambda kv: -kv[1])),
        "latency_ms": {"p50": round(statistics.median(lat), 1), "max": round(max(lat), 1)},
        "samples": [{"input": r["input"], "raw": r["raw"][:120], "post": r["post"][:120],
                     "actions": r["actions"]} for r in rows[:6]],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    print(json.dumps({k: report[k] for k in ("cases", "pass_raw", "pass_post", "pass_rate_raw", "pass_rate_post",
                                             "by_tag", "bucket_raw", "bucket_post", "raw_stats", "post_stats",
                                             "actions", "latency_ms")},
                     ensure_ascii=False, indent=2))

    out = Path(a.out) if Path(a.out).is_absolute() else ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[postprocess] 报告 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())