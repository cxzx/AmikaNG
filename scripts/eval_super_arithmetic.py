"""超模算术口径自检：直接打推理服务，只看"答得对不对"，不看措辞。

用法：
    python scripts/eval_super_arithmetic.py                       # 默认打 http://127.0.0.1:5801
    python scripts/eval_super_arithmetic.py --base http://127.0.0.1:5801 --n 12

判定：回答里出现正确的乘积（容忍空格/中文乘号差异）即算通过；否则记为错。
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import urllib.request


def ask(base: str, model: str, question: str, max_tokens: int) -> str:
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": question}],
                       "max_tokens": max_tokens}).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return str((data.get("choices") or [{}])[0].get("message", {}).get("content") or "")


def hit(text: str, value: int) -> bool:
    if re.search(rf"(?<!\d){value}(?!\d)", text):
        return True
    return str(value) in text.replace(" ", "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5801")
    ap.add_argument("--model", default="amika-super-1")
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--max-tokens", type=int, default=32)
    args = ap.parse_args(argv)
    random.seed(20261227)
    cases = []
    for a, b in [(37, 89), (12, 34), (7, 8), (45, 6), (99, 9)]:
        cases.append((a, b))
    while len(cases) < args.n:
        cases.append((random.randint(11, 99), random.randint(2, 99)))
    ok = 0
    print(f"{'题目':<22}{'期望':>8}  回答")
    for a, b in cases:
        q = f"{a} 乘以 {b} 等于多少？"
        try:
            got = ask(args.base, args.model, q, args.max_tokens)
        except Exception as exc:  # noqa: BLE001
            print(f"{q:<22}{a * b:>8}  <请求失败 {type(exc).__name__}: {exc}>")
            continue
        good = hit(got, a * b)
        ok += int(good)
        print(f"{q:<22}{a * b:>8}  {'✓' if good else '✗'} {got[:60]}")
    print(f"\n算术准确率：{ok}/{len(cases)} = {ok / max(1, len(cases)):.0%}")
    return 0 if ok == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))