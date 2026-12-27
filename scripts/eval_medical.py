"""医学留出集评测：拿 40 篇冻结摘要测「续写」，指标是 token-F1 / BLEU-4 / 精确匹配。

为什么用续写而不是问答：1.16M 参数的字符级小模型还答不了问答题，问答题只能测出 0，
测不出「医学语料进没进权重」。续写是它实际被训练做的事，指标才有分辨力。

做法：每篇取前 40% 字符当题干，取紧接的 30% 当参考答案；贪心解码，temperature=0。
"""
import argparse
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.metrics_text import bleu, token_f1  # noqa: E402


def chat(base: str, model: str, prompt: str, *, max_tokens: int, timeout: float = 180.0) -> tuple[str, float]:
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5803")
    ap.add_argument("--model", default="amika-super-1")
    ap.add_argument("--test", default="data/corpus_papers/medical_test.jsonl")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-tokens", type=int, default=90)
    ap.add_argument("--out", default="eval/reports/medical_holdout.json")
    a = ap.parse_args()

    rows = [json.loads(x) for x in Path(ROOT / a.test).read_text(encoding="utf-8").splitlines() if x.strip()]
    if a.limit:
        rows = rows[: a.limit]
    refs, hyps, details = [], [], []
    t0 = time.time()
    for r in rows:
        text = str(r.get("abstract") or "").strip()
        cut1 = int(len(text) * 0.4)
        cut2 = int(len(text) * 0.7)
        prompt, ref = text[:cut1], text[cut1:cut2]
        hyp, ms = chat(a.base, a.model, prompt, max_tokens=a.max_tokens)
        hyp = hyp.strip()
        refs.append(ref)
        hyps.append(hyp)
        details.append({
            "pmid": r.get("pmid") or r.get("id"),
            "title": (r.get("title") or "")[:60],
            "bleu4": round(bleu(ref, hyp, max_n=4), 4),
            "f1": round(token_f1(ref, hyp), 4),
            "empty": not hyp,
            "ms": round(ms, 1),
        })
    report = {
        "n": len(details),
        "base": a.base,
        "bleu4_mean": round(statistics.fmean([d["bleu4"] for d in details]), 4) if details else 0.0,
        "f1_mean": round(statistics.fmean([d["f1"] for d in details]), 4) if details else 0.0,
        "empty_rate": round(sum(d["empty"] for d in details) / max(1, len(details)), 4),
        "exact_match": sum(1 for d in details if d["bleu4"] >= 0.999),
        "seconds": round(time.time() - t0, 1),
        "samples": details[:10],
    }
    out = ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "samples"}, ensure_ascii=False, indent=2))
    print("样例：")
    for d in details[:5]:
        print(" ", d["pmid"], "bleu4", d["bleu4"], "f1", d["f1"], "空" if d["empty"] else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())