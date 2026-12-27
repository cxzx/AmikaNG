# -*- coding: utf-8 -*-
"""把 GitHub 平台能力（Issue/PR/CI/Release）按岗位下放到 roster.json 的 perms。

新增权限项：
  issue   —— 建 Issue、评论、建 PR
  ci      —— 看/触发/重跑 GitHub Actions
  release —— 发 Release（仅 CTO，且代码里强制 --confirm + 草稿态）
只读操作（repo/列表/读文件）不需要任何权限，人人可用。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
shutil.copy(P, P.with_suffix(".json.bak-gh-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
d = json.load(open(P, encoding="utf-8"))

ADD = {
    "moyan":    ["issue", "ci", "release"],
    "bailu":    ["issue", "ci"],
    "changeng": ["issue", "ci"],
    "yanzhou":  ["issue"],
    "tingyun":  ["issue"],
    "songjian": ["issue"],
}

for m in d["members"]:
    extra = ADD.get(m["id"]) or []
    got = list(m.get("perms") or [])
    for p in extra:
        if p not in got:
            got.append(p)
    m["perms"] = got

json.dump(d, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
for m in d["members"]:
    print(m["id"], m["name"], "|", ",".join(m["perms"]))