# -*- coding: utf-8 -*-
"""第二组对照：system 消息 / 流式 / temperature 是否触发 Copilot 503"""
import json

import requests

BASE = "http://127.0.0.1:5800/v1/chat/completions"
SYS = ("你是青龙研发组的后端负责人长庚。你在本机 AmikaNG 仓库里工作，"
       "只能通过调度器执行工具，落盘必须用 file:/patch: 围栏。")


def nonstream(system=True, temperature=None):
    msgs = []
    if system:
        msgs.append({"role": "system", "content": SYS})
    msgs.append({"role": "user", "content": "用一句话说明你会怎么改 train.py 的回放采样"})
    body = {"model": "claude-sonnet-5.5", "messages": msgs, "max_tokens": 9000}
    if temperature is not None:
        body["temperature"] = temperature
    try:
        r = requests.post(BASE, json=body, timeout=180)
        if r.status_code == 200:
            d = r.json()
            return f"200 fb={(d.get('amika') or {}).get('fallback_model')} len={len(d['choices'][0]['message']['content'])}"
        return f"{r.status_code} {r.text[:100]}"
    except Exception as e:
        return f"ERR {type(e).__name__}"


def stream():
    body = {"model": "claude-sonnet-5.5", "messages": [{"role": "user", "content": "数到三"}],
            "max_tokens": 200, "stream": True}
    try:
        with requests.post(BASE, json=body, stream=True, timeout=180) as r:
            if r.status_code != 200:
                return f"{r.status_code} {r.text[:100]}"
            n = 0
            for line in r.iter_lines():
                if line:
                    n += 1
                if n > 40:
                    break
            return f"200 流式收到 {n} 行"
    except Exception as e:
        return f"ERR {type(e).__name__}: {str(e)[:80]}"


print("带 system 消息 / 非流式      ->", nonstream(system=True))
print("不带 system / 非流式        ->", nonstream(system=False))
print("带 temperature=0.7 / 非流式 ->", nonstream(system=True, temperature=0.7))
print("流式                       ->", stream())