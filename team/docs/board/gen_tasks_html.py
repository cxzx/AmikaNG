# -*- coding: utf-8 -*-
"""从 board.json 生成「任务明细」页（真实数据，按负责人分组）。"""
import json, html, os, datetime
from collections import defaultdict

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
board = json.load(open(os.path.join(ROOT, "board.json"), encoding="utf-8"))
tasks = board.get("tasks", [])

buckets = defaultdict(list)
for t in tasks:
    if t.get("status") in ("doing", "pending"):
        buckets[t.get("owner") or "未分配"].append(t)

def esc(s):
    return html.escape(str(s or ""))

blocks = []
for owner, items in sorted(buckets.items(), key=lambda kv: -len(kv[1]))[:9]:
    rows = "".join(
        "<tr><td class='id'>%s</td><td class='st %s'>%s</td><td>%s</td></tr>"
        % (esc(t.get("id")), esc(t.get("status")), "进行中" if t.get("status") == "doing" else "待办",
           esc((t.get("title") or "")[:64]))
        for t in items[:6]
    )
    blocks.append(
        "<div class='card'><h2>%s<span>%d 项在途</span></h2><table>%s</table></div>"
        % (esc(owner), len(items), rows)
    )

total_doing = sum(1 for t in tasks if t.get("status") == "doing")
total_pending = sum(1 for t in tasks if t.get("status") == "pending")

tpl = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>青龙研发组 · 任务明细</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#0b1016;color:#e6edf3;font-family:"Microsoft YaHei","Segoe UI",sans-serif}
header{padding:24px 32px 16px;border-bottom:1px solid #1d2a36}
h1{margin:0;font-size:24px}h1 span{color:#35d0ba}
.sub{color:#7d8f9e;font-size:12px;margin-top:6px}
.bar{display:flex;gap:22px;padding:14px 32px;color:#9fb3c2;font-size:13px;border-bottom:1px solid #1a2531}
.bar b{color:#35d0ba;font-size:18px;margin-right:6px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:14px;padding:16px 32px 26px}
.card{background:#121b24;border:1px solid #1e2c39;border-radius:10px;padding:12px 14px}
.card h2{margin:0 0 8px;font-size:14px;color:#cfe0ea;font-weight:600}
.card h2 span{float:right;color:#6d8496;font-weight:400;font-size:12px}
table{width:100%;border-collapse:collapse;font-size:12px}
td{padding:5px 3px;border-bottom:1px solid #182430;color:#c3d1dc}
td.id{color:#4fb6ff;width:52px;font-weight:600}
td.st{width:52px;color:#3ddc97}td.st.pending{color:#8b9aa8}
footer{padding:0 32px 22px;color:#5d7285;font-size:12px}
</style></head><body>
<header><h1>青龙研发组 · <span>任务明细</span></h1>
<div class="sub">数据源 team/board.json · 生成时间 __TIME__ · 按负责人分组</div></header>
<div class="bar"><div><b>__DOING__</b>进行中</div><div><b>__PEND__</b>待办</div><div><b>__OWNERS__</b>负责人</div><div><b>__TOTAL__</b>任务总数</div></div>
<div class="grid">__BLOCKS__</div>
<footer>本页由 gen_tasks_html.py 从 board.json 直接渲染，未做人工编辑。</footer>
</body></html>"""

out = tpl
out = out.replace("__TIME__", datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))
out = out.replace("__DOING__", str(total_doing)).replace("__PEND__", str(total_pending))
out = out.replace("__OWNERS__", str(len(buckets))).replace("__TOTAL__", str(len(tasks)))
out = out.replace("__BLOCKS__", "".join(blocks))

path = os.path.join(os.path.dirname(__file__), "tasks.html")
open(path, "w", encoding="utf-8").write(out)
print("OK", path, "doing=%d pending=%d owners=%d" % (total_doing, total_pending, len(buckets)))