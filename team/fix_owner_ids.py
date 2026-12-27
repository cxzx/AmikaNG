"""修复：任务 owner 必须写成员 id（bailu），不能写花名（白露）。
orchestrator 的 MEMBERS 按 id 索引，花名会触发 SystemExit「没有这个成员」。
"""
import json
import shutil
import time

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(P, P + ".bak-owner-" + time.strftime("%Y%m%d-%H%M%S"))

NAME2ID = {
    "墨岩": "moyan", "青岚": "qinglan", "松间": "songjian", "云迟": "yunchi",
    "白露": "bailu", "长庚": "changeng", "砚舟": "yanzhou", "玄圃": "xuanpu",
    "停云": "tingyun", "知微": "zhiwei", "守拙": "shouzhuo", "执衡": "zhiheng",
}
VALID = set(NAME2ID.values())

b = json.load(open(P, encoding="utf-8"))
fixed = []
for t in b["tasks"]:
    o = str(t.get("owner") or "")
    if o in VALID:
        continue
    if o in NAME2ID:
        t["owner"] = NAME2ID[o]
        fixed.append((t["id"], o, t["owner"]))

json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 顺便把上次并发误判成 doing 却无产出的 OS 任务放回 pending
b = json.load(open(P, encoding="utf-8"))
SCOPES = {"autodrive-os", "villa-os", "amika-ng"}
reset = []
for t in b["tasks"]:
    if t.get("scope") in SCOPES and t.get("status") in ("doing", "blocked") and not str(t.get("result") or "").strip():
        t["status"] = "pending"
        t.pop("claimed_by", None)
        reset.append(t["id"])
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

print(f"owner 由花名改为 id：{len(fixed)} 条")
for f in fixed[:25]:
    print("  ", f[0], f[1], "->", f[2])
print("无产出卡住的任务放回 pending：", reset)

import collections
b = json.load(open(P, encoding="utf-8"))
sub = [t for t in b["tasks"] if t.get("scope") in SCOPES]
print("OS 任务状态：", collections.Counter([t["status"] for t in sub]))
bad = [t["id"] for t in sub if str(t.get("owner")) not in VALID]
print("仍非法的 owner：", bad or "无")