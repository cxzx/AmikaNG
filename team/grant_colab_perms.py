# -*- coding: utf-8 -*-
"""把 Colab Pro 通道下放：新增 colab 权限，给做训练/实验的岗位。"""
import json
import shutil
from datetime import datetime
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
shutil.copy(P, P.with_suffix(".json.bak-colab-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
d = json.load(open(P, encoding="utf-8"))

ADD = {
    "moyan": ["colab"],
    "yanzhou": ["colab"],
    "xuanpu": ["colab"],
    "changeng": ["colab"],
    "bailu": ["colab"],
}

for m in d["members"]:
    got = list(m.get("perms") or [])
    for p in ADD.get(m["id"]) or []:
        if p not in got:
            got.append(p)
    m["perms"] = got

json.dump(d, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
for m in d["members"]:
    print(f"{m['id']:10s} {','.join(m['perms'])}")