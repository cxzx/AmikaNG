# -*- coding: utf-8 -*-
"""从 board.json 生成任务看板静态页（数据真实，不做任何手工编排）。"""
import json, html, os, datetime
from collections import Counter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
board = json.load(open(os.path.join(ROOT, "board.json"), encoding="utf-8"))
tasks = board.get("tasks", [])
status = Counter(t.get("status") for t in tasks)
owners = Counter(t.get("owner") or "未分配" for t in tasks)
doing = [t for t in tasks if t.get("status") == "doing"]
done_recent = [t for t in tasks if t.get("status") == "done"][-8:]

def esc(s):
    return html.escape(str(s or ""))

kpis = [
    ("任务总数", len(tasks)),
    ("已完成", status.get("done", 0)),
    ("进行中", status.get("doing", 0)),
    ("待办", status.get("pending", 0)),
    ("团队成员", len([o for o in owners if o not in ("未分配",)])),
]

rows = "".join(
    f"<tr><td>{esc(o)}</td><td class='num'>{n}</td></tr>"
    for o, n in owners.most_common(14)
)
doing_items = "".join(
    f"<li><span class='tag'>{esc(t.get('id'))}</span>{esc(t.get('title'))[:78]}<em>{esc(t.get('owner'))}</em></li>"
    for t in doing[:8]
) or "<li>当前无进行中任务</li>"
done_items = "".join(
    f"<li><span class='tag ok'>{esc(t.get('id'))}</span>{esc(t.get('title'))[:78]}<em>{esc(t.get('owner'))}</em></li>"
    for t in done_recent
)
kpi_html = "".join(f"<div class='kpi'><b>{v}</b><span>{k}</span></div>" for k, v in kpis)

tpl = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>青龙研发组 · 任务看板</title>
<style>
*{{box-sizing:border-box}}
body{{margin:0;background:#0b1016;color:#e6edf3;font-family:"Microsoft YaHei","Segoe UI",sans-serif}}
header{{padding:26px 34px 18px;border-bottom:1px solid #1d2a36;display:flex;justify-content:space-between;align-items:flex-end}}
h1{{margin:0;font-size:26px;letter-spacing:1px}}
h1 span{{color:#35d0ba}}
.sub{{color:#7d8f9e;font-size:13px;margin-top:6px}}
.kpis{{display:grid;grid-template-columns:repeat(5,1fr);gap:14px;padding:22px 34px}}
.kpi{{background:#121b24;border:1px solid #1e2c39;border-radius:12px;padding:16px 18px}}
.kpi b{{display:block;font-size:30px;color:#35d0ba;line-height:1.1}}
.kpi span{{font-size:12px;color:#8095a5}}
.grid{{display:grid;grid-template-columns:1.15fr 1fr;gap:18px;padding:0 34px 30px}}
.card{{background:#121b24;border:1px solid #1e2c39;border-radius:12px;padding:18px 20px}}
.card h2{{margin:0 0 12px;font-size:15px;color:#9fb3c2;font-weight:600;letter-spacing:.5px}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
td{{padding:6px 4px;border-bottom:1px solid #1a2531;color:#cfdae3}}
td.num{{text-align:right;color:#35d0ba;font-weight:600}}
ul{{margin:0;padding:0;list-style:none;font-size:13px}}
li{{padding:7px 0;border-bottom:1px solid #1a2531;color:#cfdae3}}
.tag{{display:inline-block;min-width:46px;color:#4fb6ff;font-weight:600;margin-right:8px}}
.tag.ok{{color:#3ddc97}}
em{{float:right;color:#76899a;font-style:normal;font-size:12px}}
footer{{padding:0 34px 26px;color:#5d7285;font-size:12px}}
</style></head><body>
<header>
  <div><h1>青龙研发组 · <span>任务看板</span></h1>
  <div class="sub">数据源 team/board.json · 生成时间 {datetime.datetime.now():%Y-%m-%d %H:%M}</div></div>
  <div class="sub">AmikaNG · 多模型自治研发团队</div>
</header>
<div class="kpis">{kpi_html}</div>
<div class="grid">
  <div class="card"><h2>成员任务分布（按负责人）</h2><table>{rows}</table></div>
  <div class="card"><h2>进行中</h2><ul>{doing_items}</ul>
    <h2 style="margin-top:16px">最近完成</h2><ul>{done_items}</ul></div>
</div>
<footer>本页由 gen_board_html.py 从 board.json 直接渲染，未做人工美化或虚构数据。</footer>
</body></html>"""

out = os.path.join(os.path.dirname(__file__), "dashboard.html")
open(out, "w", encoding="utf-8").write(tpl)
print("OK", out, len(tasks))