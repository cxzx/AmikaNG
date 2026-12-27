# -*- coding: utf-8 -*-
"""汇总所有训练线的真实产物与指标，用于进度汇报。"""
import json
import os
from pathlib import Path

K = Path(r"C:\Users\Terry\DoubaoWork\kaggle_publish")
print("=== 各训练目录最后活动时间与关键文件 ===")
for d in sorted([p for p in K.iterdir() if p.is_dir()], key=lambda p: p.stat().st_mtime, reverse=True):
    files = sorted([f for f in d.rglob("*") if f.is_file()], key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        continue
    latest = files[0]
    import datetime
    t = datetime.datetime.fromtimestamp(latest.stat().st_mtime).strftime("%m-%d %H:%M")
    total = sum(f.stat().st_size for f in files)
    print(f"{t}  {d.name:<24} 文件{len(files):>4} 共{total/1e6:>8.1f}MB  最新: {latest.name}")

print()
print("=== 评测结果文件里的核心指标 ===")
for f in sorted(K.rglob("*eval*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:14]:
    try:
        d = json.load(open(f, encoding="utf-8"))
    except Exception:
        continue
    bits = []
    for key in ("step", "ok"):
        if key in d:
            bits.append(f"{key}={d[key]}")
    for sec in ("knowledge", "coding", "trained", "heldout", "summary", "metrics"):
        v = d.get(sec)
        if isinstance(v, dict):
            for k in ("accuracy", "passed", "n", "score", "pass_rate", "top1"):
                if k in v:
                    bits.append(f"{sec}.{k}={v[k]}")
    import datetime
    t = datetime.datetime.fromtimestamp(f.stat().st_mtime).strftime("%m-%d %H:%M")
    print(f"{t}  {f.relative_to(K)}")
    print(f"        {' '.join(bits) if bits else '（无汇总字段）'}")

print()
print("=== 训练日志的最后一行（看是否收敛/中断）===")
logs = sorted(K.rglob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[:10]
for f in logs:
    lines = [l for l in f.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
    if not lines:
        continue
    import datetime
    t = datetime.datetime.fromtimestamp(f.stat().st_mtime).strftime("%m-%d %H:%M")
    print(f"{t}  {f.relative_to(K)}")
    print(f"        {lines[-1][:160]}")