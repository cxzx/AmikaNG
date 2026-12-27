"""把当前 blocked 的任务全部重置为 pending，并给每条补上"必须有文件交付"的落盘指引。

阻塞原因清一色是「没有产生任何 ```file: / ```patch: 写入，未改动仓库」，
即成员只出分析不落盘。通道已于本轮全部恢复（copilot 三模型 + deepseek-web），
重排队后用恢复后的通道重跑。
"""

import json
import shutil
import datetime
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json")
stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
shutil.copy2(p, p.with_suffix(f".json.bak-unblock-{stamp}"))

b = json.loads(p.read_text(encoding="utf-8"))

HINT = (
    "\n\n补充（上一轮卡点：只出分析不落盘，被判「未改动仓库」而阻塞，通道现已恢复）："
    "本轮必须有文件交付——改代码给 ```file:相对路径 的整份内容或 ```patch:相对路径 的 diff；"
    "纯执行/调查类任务把结论写成 ```file:reports/{tid}.md，正文包含实际执行的命令与原始输出；"
    "确实做不了就只回 blocked 并写明缺哪个符号/权限，不要交长篇分析。"
)

items = [t for t in b["tasks"] if t.get("status") == "blocked"]
print("blocked before:", len(items))

for t in items:
    tid = t["id"]
    marker = "补充（上一轮卡点：只出分析不落盘"
    if marker not in t.get("detail", ""):
        t["detail"] = (t.get("detail") or "") + HINT.format(tid=tid)
    t["status"] = "pending"
    t["result"] = ""
    t["started"] = ""

p.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")

import collections
c = collections.Counter(x.get("status") for x in b["tasks"])
print("after:", dict(c))
print("reset:", ", ".join(t["id"] for t in items))