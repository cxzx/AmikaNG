import json, datetime, os

TEAM = r"C:\Users\Terry\DoubaoWork\AmikaTest\team"
rp = os.path.join(TEAM, "roster.json")
data = json.load(open(rp, encoding="utf-8"))
members = data["members"] if isinstance(data, dict) else data
now = datetime.datetime(2026, 12, 24, 13, 50)
fixed = []
for m in members:
    if m["id"] == "zhiwei":
        if not m.get("stage"):
            m["stage"] = "试用期"
            m["probation_until"] = (now + datetime.timedelta(days=30)).strftime("%Y-%m-%d")
            m.setdefault("lifecycle", []).insert(0, {
                "at": now.strftime("%Y-%m-%d %H:%M"), "event": "入职",
                "note": "HR 岗补录：入职时间线此前缺失，按建组日 2026-12-24 起算，试用期 30 天"
            })
            fixed.append("zhiwei")
    # 补齐三人 lifecycle 首条（若为空）
    if m["id"] in ("zhiwei", "shouzhuo", "zhiheng") and not m.get("lifecycle"):
        m["lifecycle"] = [{"at": now.strftime("%Y-%m-%d %H:%M"), "event": "入职", "note": "补录"}]
        fixed.append(m["id"] + ":lifecycle")

json.dump(data, open(rp, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
for m in members:
    if m["id"] in ("zhiwei", "shouzhuo", "zhiheng"):
        print(m["id"], m["name"], m.get("stage"), m.get("probation_until"), len(m.get("lifecycle", [])), "条lifecycle")
print("修正:", fixed)