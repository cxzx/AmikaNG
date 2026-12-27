"""自研超模评测跑分器：按 tag 分组算确定性指标，落 JSON 报告。

依据《大模型Agent实战从0-1笔记 V2》第 17 篇：
- 17.9 确定性检查器（exact / contains / constraints），不用"看着还行"；
- 17.10 按 tag 分开统计，退化时能定位到类；
- 17.1 有 Eval 才有资格谈"变好了"。

用法：
    python scripts/eval_super.py --base http://127.0.0.1:5801 --model amika-super-1
    python scripts/eval_super.py --base ... --limit 40 --out eval/reports/x.json
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class _ServeError(RuntimeError):
    """服务端明确报错（5xx/4xx）。当作一条失败记账，不中断整轮评测。"""


def chat(base: str, model: str, prompt: str, *, max_tokens: int = 64, timeout: float = 120.0) -> tuple[str, float]:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "temperature": 0.0, "max_tokens": max_tokens}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        # 服务端如实报错（例如"自研模型生成了空回答"）也算一条失败，不能把整轮评测打断，
        # 否则一次空回答会让 160 条只跑了前几条，评测结果就不可用了。
        raw = ""
        try:
            raw = exc.read().decode("utf-8", "replace")
        except Exception:
            pass
        dt = (time.time() - t0) * 1000
        raise _ServeError(f"HTTP {exc.code}: {raw[:160]}") from None
    dt = (time.time() - t0) * 1000
    try:
        text = data["choices"][0]["message"]["content"]
    except Exception:
        text = ""
    return str(text or ""), dt


def repeated(text: str, k: int = 4) -> bool:
    """检测是否有长度≥2 的片段连续重复 k 次以上（退化输出的典型特征）。"""
    for size in (1, 2, 3, 4):
        for i in range(0, max(0, len(text) - size * k + 1)):
            piece = text[i:i + size]
            if piece and piece * k in text:
                return True
    return False


def numbers_in(text: str) -> list[str]:
    return re.findall(r"-?\d+(?:\.\d+)?", text)


def check(text: str, expect: dict) -> tuple[bool, str]:
    kind = expect.get("type")
    if kind == "exact_number":
        nums = numbers_in(text)
        if not nums:
            return False, "回答里没有数字", "no_number"
        ok = nums[-1] == expect["value"]
        return ok, f"期望{expect['value']} 得到{nums[-1]}", ("ok" if ok else "wrong_value")
    if kind == "exact":
        ok = text.strip() == expect["value"].strip()
        return ok, f"期望{expect['value']!r}", ("ok" if ok else "wrong_word")
    if kind == "contains_any":
        ok = any(v in text for v in expect["values"])
        return ok, f"期望含{expect['values'][0]!r}", ("ok" if ok else "wrong_word")
    if kind == "constraints":
        bad = [w for w in (expect.get("must_not_any") or []) if w in text]
        if bad:
            return False, f"出现不该有的身份词{bad}", "identity_leak"
        need = expect.get("must_include_any") or []
        if need and not any(w in text for w in need):
            return False, f"没说清自己是{need[0]}", "identity_missing"
        if not text.strip():
            return False, "空回答", "empty"
        if len(text) > int(expect.get("max_chars") or 10 ** 6):
            return False, f"超长 {len(text)} 字", "too_long"
        if expect.get("no_repeat") and repeated(text):
            return False, "重复退化", "repetition"
        return True, "通过", "ok"
    return False, f"未知检查器 {kind}", "bad_checker"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5801")
    ap.add_argument("--model", default="amika-super-1")
    ap.add_argument("--suite", default="eval/suite/super_eval_v1.jsonl")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（冒烟用）")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    suite = Path(args.suite) if Path(args.suite).is_absolute() else ROOT / args.suite
    cases = [json.loads(line) for line in suite.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.limit:
        cases = cases[: args.limit]

    per_tag: dict[str, dict] = {}
    fails = []
    lat = []
    kinds: dict[str, int] = {}
    for c in cases:
        try:
            text, dt = chat(args.base, args.model, c["input"])
        except _ServeError as exc:
            text, dt = "", 0.0
            ok = False
            why = f"服务端报错：{exc}"
            bucket = "serve_error"
        else:
            ok, why, bucket = check(text, c["expect"])
        lat.append(dt)
        kinds[bucket] = kinds.get(bucket, 0) + 1
        st = per_tag.setdefault(c["tag"], {"total": 0, "pass": 0, "fail_types": {}})
        st["total"] += 1
        st["pass"] += int(ok)
        if not ok:
            st["fail_types"][bucket] = st["fail_types"].get(bucket, 0) + 1
        if not ok and len(fails) < 30:
            fails.append({"id": c["id"], "tag": c["tag"], "input": c["input"], "got": text[:160],
                          "why": why, "type": bucket})

    total = sum(v["total"] for v in per_tag.values())
    passed = sum(v["pass"] for v in per_tag.values())
    report = {
        "model": args.model, "base": args.base, "suite": str(suite.name), "cases": total,
        "pass": passed, "pass_rate": round(passed / total, 4) if total else 0.0,
        "by_tag": {k: {**v, "pass_rate": round(v["pass"] / v["total"], 4)} for k, v in sorted(per_tag.items())},
        "failure_types": dict(sorted(kinds.items(), key=lambda kv: -kv[1])),
        "latency_ms": {"p50": round(statistics.median(lat), 1) if lat else None,
                       "max": round(max(lat), 1) if lat else None},
        "fails": fails,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    print(json.dumps({k: report[k] for k in ("model", "cases", "pass", "pass_rate", "by_tag",
                                             "failure_types", "latency_ms")},
                     ensure_ascii=False, indent=2))
    for f in fails[:8]:
        print(f"  ✗ {f['id']} {f['input']} → {f['got']!r} ({f['why']})")

    out = Path(args.out) if args.out else ROOT / "eval" / "reports" / f"super_eval_v1_{args.model.replace('/', '_')}.json"
    if not out.is_absolute():
        out = ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[eval] 报告 {out}")
    return 0 if passed == total else 0


if __name__ == "__main__":
    raise SystemExit(main())