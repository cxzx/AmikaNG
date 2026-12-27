"""二次下发权限：补 deploy/gui/spend 三个新权限，不缩已给的。"""

import json
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
d = json.loads(p.read_text(encoding="utf-8"))

EXTRA = {
    "moyan": ["deploy", "gui", "spend"],
    "changeng": ["deploy"],
    "tingyun": ["deploy"],
    "yanzhou": ["deploy"],
    "bailu": ["deploy", "gui"],
    "qinglan": ["gui"],
    "shouzhuo": ["gui"],
    "yunchi": ["spend"],
}
for m in d["members"]:
    got = list(m.get("perms") or [])
    for x in EXTRA.get(m["id"], []):
        if x not in got:
            got.append(x)
    m["perms"] = got
p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
print({m["id"]: m["perms"] for m in d["members"]})