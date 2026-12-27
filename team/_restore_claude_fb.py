# -*- coding: utf-8 -*-
"""把已恢复的 Claude 通道装回团队兜底链（主模型保持 deepseek，Claude 作为第一顺位兜底）"""
import json
import shutil
import time

ROSTER = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json"
CLAUDE = "claude-sonnet-5.5"
WANT = ["deepseek-v4-pro", CLAUDE, "deepseek-v4.1-plus", "deepseek-v4.1-flash-1214", "glm-5.3"]

bak = ROSTER + ".bak-claudefb-" + time.strftime("%Y%m%d-%H%M%S")
shutil.copy2(ROSTER, bak)
print("备份:", bak)

d = json.load(open(ROSTER, encoding="utf-8"))
container = d["members"] if isinstance(d, dict) and "members" in d else d
items = container if isinstance(container, list) else list(container.values())

changed = 0
for m in items:
    old = list(m.get("model_fallbacks") or [])
    new = [x for x in WANT if x != m.get("model")]
    # 去重且保持顺序
    seen, out = set(), []
    for x in new:
        if x not in seen:
            seen.add(x)
            out.append(x)
    if out != old:
        m["model_fallbacks"] = out
        changed += 1
        print(f"{m.get('id'):10s} {old} -> {out}")

json.dump(d, open(ROSTER, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("更新成员数:", changed)