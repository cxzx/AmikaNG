# -*- coding: utf-8 -*-
"""对照实验：Copilot/Claude 的 503 是否与 prompt 长度 / max_tokens 相关"""
import json

import requests

BASE = "http://127.0.0.1:5800/v1/chat/completions"
LONG = ("请逐条分析下面的工程日志并给出结论。\n" + "- 训练在第 5000 步后 gate loss 持续恶化，从 1.13 涨到 1.50。\n" * 60)


def call(model, prompt, max_tokens, timeout=120):
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens}
    try:
        r = requests.post(BASE, json=body, timeout=timeout)
        if r.status_code == 200:
            d = r.json()
            fb = (d.get("amika") or {}).get("fallback_model")
            return f"200 fb={fb} len={len(d['choices'][0]['message']['content'])}"
        return f"{r.status_code} {r.text[:120]}"
    except Exception as e:
        return f"ERR {type(e).__name__}: {str(e)[:100]}"


cases = [
    ("短 prompt / 小 max_tokens", "hi", 16),
    ("短 prompt / 大 max_tokens", "hi", 9000),
    ("长 prompt(约3千字) / 小 max_tokens", LONG[:1500], 32),
    ("长 prompt(约3千字) / 大 max_tokens", LONG[:1500], 9000),
]
for name, prompt, mt in cases:
    print(f"[{name}] claude-sonnet-5.5 -> {call('claude-sonnet-5.5', prompt, mt)}")