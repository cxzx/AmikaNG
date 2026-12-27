"""把 T150 重置为 pending，并补上"可读参照文件"的提示（不动 requirements）。"""

import json
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json")
b = json.loads(p.read_text(encoding="utf-8"))
hint = ("\n补充（上一轮卡点）：快照截断导致你无法核实 AdamW/SelfLM 接口，这轮只读预算已提到单文件 16000 字。"
        "需要看完整实现就直接发 [[read:amika_ng/selfmodel/train.py]]；"
        "要核对接口再发 [[read:amika_ng/selfmodel/model.py]] 或 [[read:amika_ng/selfmodel/latent_moe.py]]（只读，不要改）。"
        "看清楚再动手，用 ```patch: 或 ```file: 落盘都行；确实写不了就写 blocked 并说明缺哪个符号。")
for t in b["tasks"]:
    if t["id"] == "T150":
        if "补充（上一轮卡点）" not in t["detail"]:
            t["detail"] += hint
        t["status"] = "pending"
        t["result"] = ""
        t["started"] = ""
        print("T150 已重置 pending，detail 长度", len(t["detail"]))
p.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")