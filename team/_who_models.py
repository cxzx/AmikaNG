# -*- coding: utf-8 -*-
"""查清团队实际在用什么模型：配置层 + 调用层双证据。"""
import json
import collections
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")

r = json.load(open(TEAM / "roster.json", encoding="utf-8"))
print("=== 一、花名册配置（谁的主模型是什么） ===")
print("成员数:", len(r["members"]))
for m in r["members"]:
    fb = m.get("model_fallbacks") or []
    print(f"{m['id']:<9} {m['name']:<4} 主={m['model']:<24} 备={', '.join(fb) if fb else '无'}")

# 网关实际可用通道
gw = None
for cand in [TEAM / "runtime" / "amika_cp" / "config.json"]:
    if cand.exists():
        gw = json.load(open(cand, encoding="utf-8"))
        break

print()
print("=== 二、网关通道（决定哪些模型真的能调） ===")
if gw:
    provs = gw.get("router", {}).get("providers") or gw.get("providers") or []
    if isinstance(provs, dict):
        provs = [{"name": k, **(v if isinstance(v, dict) else {})} for k, v in provs.items()]
    for p in provs:
        print(f"  {p.get('name'):<26} state={p.get('state')} type={p.get('type')} base={str(p.get('base'))[:40]}")
else:
    print("  未找到网关 config.json")

print()
print("=== 三、实际调用分布（journal + usage 双证据） ===")
cnt = collections.Counter()
for name in ("journal.jsonl", "usage.jsonl"):
    p = TEAM / "logs" / name
    if not p.exists():
        continue
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]:
        try:
            d = json.loads(line)
        except Exception:
            continue
        for k in ("model", "provider", "backend"):
            v = d.get(k)
            if v:
                cnt[f"{name}:{v}"] += 1
for k, v in cnt.most_common(20):
    print(f"  {k} → {v}")
if not cnt:
    print("  日志里没有模型字段，改看 transcript 头部")
    tr = sorted((TEAM / "transcripts").glob("*.md"))[-6:]
    for f in tr:
        head = f.read_text(encoding="utf-8", errors="replace")[:300].replace("\n", " ")
        print(f"  {f.name}: {head[:200]}")