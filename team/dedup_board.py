"""清理看板：去重 T179、把 T182 放回待办、统计可跑任务。"""
import json
import shutil
import time
from collections import Counter

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(P, P + ".bak-dedup-" + time.strftime("%Y%m%d-%H%M%S"))
b = json.load(open(P, encoding="utf-8"))

cnt = Counter(t["id"] for t in b["tasks"])
dups = {k: v for k, v in cnt.items() if v > 1}
print("重复 id:", dups)

seen = set()
keep = []
for t in b["tasks"]:
    tid = t["id"]
    if tid in seen:
        print("  丢弃重复:", tid, "|", t.get("title", "")[:30], "|", t.get("status"))
        continue
    seen.add(tid)
    keep.append(t)
b["tasks"] = keep

for t in b["tasks"]:
    if t["id"] == "T182":
        t["status"] = "pending"
        t["result"] = ""
        t.pop("claimed_by", None)
        print("T182 放回 pending")

json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
b = json.load(open(P, encoding="utf-8"))
SCOPES = {"autodrive-os", "villa-os", "amika-ng"}
sub = [t for t in b["tasks"] if t.get("scope") in SCOPES]
print("总任务:", len(b["tasks"]), "| OS:", len(sub), Counter([t["status"] for t in sub]))
print("OS pending:", sorted(t["id"] for t in sub if t["status"] == "pending"))