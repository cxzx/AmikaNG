"""重置 T150：清结果、补一条"别只复述结构"的硬要求。"""

import json
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json")
b = json.loads(p.read_text(encoding="utf-8"))
extra = ("\n硬要求（两轮已废在空转上）：这一轮必须给出可落盘的 ```patch: 或 ```file:；"
         "源码会以单文件 3 万字上限完整附给你，train.py 约 2.1 万字，够看全。"
         "不要再要求确认、不要只复述结构。真要 blocked，就写清缺哪个函数/字段名。")
for t in b["tasks"]:
    if t["id"] == "T150":
        if "硬要求（两轮已废在空转上）" not in t["detail"]:
            t["detail"] += extra
        t["status"] = "pending"
        t["result"] = ""
        t["started"] = ""
        print("重置完成，detail 长度", len(t["detail"]))
p.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")