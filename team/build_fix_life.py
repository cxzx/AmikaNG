import json, os

rp = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json"
data = json.load(open(rp, encoding="utf-8"))
members = data["members"] if isinstance(data, dict) else data
n = 0
for m in members:
    for ev in m.get("lifecycle") or []:
        if "stage" not in ev and "event" in ev:
            ev["stage"] = ev.pop("event")
            ev.setdefault("by", "知微（HR）")
            n += 1
json.dump(data, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("修正字段数:", n)