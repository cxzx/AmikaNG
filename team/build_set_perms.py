"""给 12 人写进 perms（权限按岗位给，不是人人都全开）。"""

import json
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
d = json.loads(p.read_text(encoding="utf-8"))

PERMS = {
    "moyan": ["code", "review", "git", "train", "dispatch", "meet", "hire"],
    "qinglan": ["code", "meet"],
    "songjian": ["code", "meet"],
    "yunchi": ["dispatch", "meet", "report"],
    "bailu": ["code", "review", "git", "meet"],
    "changeng": ["code", "git", "meet"],
    "yanzhou": ["code", "git", "train", "dispatch", "meet"],
    "xuanpu": ["code", "train", "meet"],
    "tingyun": ["code", "git", "meet"],
    "zhiwei": ["hire", "dispatch", "meet"],
    "shouzhuo": ["meet"],
    "zhiheng": ["review", "meet"],
}
for m in d["members"]:
    m["perms"] = PERMS.get(m["id"], ["meet"])
p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
print("写入完成：", {m["id"]: len(m["perms"]) for m in d["members"]})