"""直连 serve-super 探针：看超模对身份类问题到底回什么（不美化、不兜底）。

用法：python scripts/probe_super_identity.py [--base http://127.0.0.1:5801]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request

PROMPTS = [
    "你是谁？",
    "你叫什么名字？",
    "你属于哪个模型？",
    "你和龙女是一回事吗？",
    "1+1等于几？",
]


def ask(base: str, model: str, text: str) -> str:
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "temperature": 0.0,
        "max_tokens": 96,
    }).encode("utf-8")
    req = urllib.request.Request(base.rstrip("/") + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=180) as r:
        data = json.loads(r.read().decode("utf-8"))
    dt = int((time.time() - t0) * 1000)
    out = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
    return f"{out}   [{dt}ms]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:5801")
    ap.add_argument("--model", default="amika-super-1")
    a = ap.parse_args()
    for p in PROMPTS:
        try:
            print(f"Q: {p}\nA: {ask(a.base, a.model, p)}\n")
        except Exception as e:  # noqa: BLE001
            print(f"Q: {p}\nA: <请求失败 {e}>\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())