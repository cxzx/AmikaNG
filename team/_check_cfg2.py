import json
from pathlib import Path

cfg = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
c = json.loads(cfg.read_text(encoding="utf-8"))
pv = c.get("providers")
print("providers 类型:", type(pv).__name__, "条数:", len(pv))
for v in pv:
    if not isinstance(v, dict):
        print("  ?", v)
        continue
    print(f"  {v.get('name')}: enabled={v.get('enabled')} base={str(v.get('base_url'))[:44]} "
          f"models={(v.get('models') or [])[:6]}")
print("\n顶层键:", list(c.keys()))

print("\n=== roster 成员模型 ===")
r = json.loads(Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json").read_text(encoding="utf-8"))
for m in r["members"]:
    print(f"  {m['id']:10s} {m['model']:22s} fb={m.get('model_fallbacks')}")