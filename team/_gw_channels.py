# -*- coding: utf-8 -*-
"""看网关各通道的模型映射与状态：为什么干活时会落到 deepseek。"""
import json
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
c = json.load(open(P, encoding="utf-8"))
print("顶层键:", list(c.keys()))

provs = c.get("providers") or c.get("router", {}).get("providers")
if isinstance(provs, dict):
    items = list(provs.items())
    for name, v in items:
        if isinstance(v, dict):
            models = v.get("models") or v.get("model_map") or []
            if isinstance(models, dict):
                models = list(models.keys())
            print(f"\n[{name}] enabled={v.get('enabled')} type={v.get('type')} base={str(v.get('base_url') or v.get('base'))[:46]}")
            print("   models:", models if models else "（未列，按请求名直传）")
            if v.get("api_key") or v.get("key"):
                print("   key: 已配置")
        else:
            print(f"\n[{name}] = {str(v)[:80]}")
elif isinstance(provs, list):
    for p in provs:
        print(f"\n[{p.get('name')}] enabled={p.get('enabled')} type={p.get('type')} base={str(p.get('base_url'))[:46]}")
        print("   models:", p.get("models"))
else:
    print("providers 结构未识别")

print("\n=== 路由规则 ===")
r = c.get("router") or {}
for k in ("default", "route", "rules", "fallback", "order"):
    if k in r:
        print(k, "=", json.dumps(r[k], ensure_ascii=False)[:600])