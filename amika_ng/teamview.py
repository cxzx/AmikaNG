"""青龙研发组的只读看板数据与页面（给网关 /team 路由用）。

团队本身的运行状态是 files-first 的：roster.json / board.json / logs/journal.jsonl
都在 AmikaTest/team 目录下，没有服务化。这里只做"读文件 → 渲染"，不写任何东西，
避免和 orchestrator 抢文件。

环境变量：
    AMIKA_TEAM_DIR  团队目录（默认 C:\\Users\\Terry\\DoubaoWork\\AmikaTest\\team）
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

DEFAULT_TEAM_DIR = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")


def team_dir() -> Path:
    raw = os.environ.get("AMIKA_TEAM_DIR", "").strip()
    return Path(raw) if raw else DEFAULT_TEAM_DIR


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def summary() -> dict:
    d = team_dir()
    roster = _load_json(d / "roster.json", {})
    board = _load_json(d / "board.json", {})
    tasks = board.get("tasks") if isinstance(board, dict) else []
    if not isinstance(tasks, list):
        tasks = []

    members = []
    for m in (roster.get("members") or []):
        members.append({
            "id": m.get("id"), "name": m.get("name"), "post": m.get("post"),
            "model": m.get("model"),
            "fallbacks": m.get("model_fallbacks") or ([m["model_fallback"]] if m.get("model_fallback") else []),
        })

    by_status: dict[str, int] = {}
    by_owner: dict[str, dict[str, int]] = {}
    for t in tasks:
        st = str(t.get("status") or "?")
        by_status[st] = by_status.get(st, 0) + 1
        ow = str(t.get("owner") or "?")
        by_owner.setdefault(ow, {})
        by_owner[ow][st] = by_owner[ow].get(st, 0) + 1

    recent = sorted(tasks, key=lambda t: str(t.get("created") or ""), reverse=True)[:20]
    recent_out = [{
        "id": t.get("id"), "title": str(t.get("title") or "")[:120],
        "owner": t.get("owner"), "status": t.get("status"),
        "priority": t.get("priority"), "created": t.get("created"),
        "finished": t.get("finished"),
        "result_head": str(t.get("result") or "")[:300],
    } for t in recent]

    journal_lines: list[str] = []
    jp = d / "logs" / "journal.jsonl"
    if jp.exists():
        try:
            raw = jp.read_text(encoding="utf-8", errors="replace").splitlines()
            journal_lines = raw[-25:]
        except Exception:
            pass

    return {
        "team_dir": str(d),
        "updated": roster.get("updated"),
        "team_name": roster.get("team_name"),
        "counts": {
            "members": len(members),
            "tasks": len(tasks),
            "by_status": by_status,
        },
        "members": members,
        "by_owner": by_owner,
        "recent_tasks": recent_out,
        "journal_tail": journal_lines,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def html() -> str:
    return """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>青龙研发组 · 看板</title>
<style>
:root{--bg:#0f1216;--card:#171c23;--line:#242c36;--fg:#e8eef6;--dim:#8fa0b4;--ok:#46d39a;--warn:#f5b455;--bad:#ef6b6b;--blue:#5aa9f8}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 "Segoe UI","Microsoft YaHei",sans-serif}
header{display:flex;align-items:baseline;gap:12px;padding:16px 22px;border-bottom:1px solid var(--line)}
h1{font-size:17px;margin:0}
.meta{color:var(--dim);font-size:12px}
main{padding:18px 22px;display:grid;gap:16px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.card h2{font-size:13px;margin:0 0 10px;color:var(--dim);font-weight:600;letter-spacing:.04em}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--dim);font-weight:600;font-size:12px}
.pill{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;border:1px solid var(--line)}
.s-done{color:var(--ok);border-color:#25463a}
.s-doing{color:var(--blue);border-color:#22384f}
.s-pending{color:var(--warn);border-color:#4a3a20}
.s-blocked{color:var(--bad);border-color:#4a2626}
.big{font-size:26px;font-weight:700}
.log{white-space:pre-wrap;font:12px/1.5 ui-monospace,Consolas,monospace;color:#b8c6d8;max-height:300px;overflow:auto}
code{color:#9fd0ff}
</style></head>
<body>
<header>
  <h1>青龙研发组 · 运行看板</h1>
  <span class="meta" id="meta">加载中…</span>
  <span class="meta" style="margin-left:auto">每 10 秒自动刷新</span>
</header>
<main>
  <div class="grid" id="stats"></div>
  <div class="card"><h2>成员与通道（主模型 → 兜底链）</h2><div id="members"></div></div>
  <div class="card"><h2>最近 20 条任务</h2><div id="tasks"></div></div>
  <div class="card"><h2>日志尾部（journal.jsonl）</h2><div class="log" id="log"></div></div>
</main>
<script>
const esc = s => String(s ?? '').replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
function pill(st){
  const cls = st==='done'?'s-done':st==='doing'?'s-doing':st==='blocked'?'s-blocked':'s-pending';
  return `<span class="pill ${cls}">${esc(st)}</span>`;
}
async function load(){
  const r = await fetch('/team/data', {cache:'no-store'});
  const d = await r.json();
  document.getElementById('meta').textContent =
    `${d.team_name || '团队'} · 目录 ${d.team_dir} · 生成于 ${d.generated_at}`;
  const bs = d.counts.by_status || {};
  document.getElementById('stats').innerHTML = [
    ['成员', d.counts.members], ['任务总数', d.counts.tasks],
    ['已完成', bs.done ?? 0], ['进行中', bs.doing ?? 0],
    ['待办', bs.pending ?? 0], ['阻塞', bs.blocked ?? 0],
  ].map(([k,v]) => `<div class="card"><h2>${k}</h2><div class="big">${v}</div></div>`).join('');

  document.getElementById('members').innerHTML = '<table><tr><th>姓名</th><th>岗位</th><th>主模型</th><th>兜底链</th><th>任务分布</th></tr>' +
    d.members.map(m => {
      const own = d.by_owner[m.id] || {};
      const dist = Object.entries(own).map(([k,v]) => `${esc(k)} ${v}`).join(' / ') || '—';
      const fb = (m.fallbacks || []).join(' → ') || '—';
      return `<tr><td><b>${esc(m.name)}</b><br><span class="meta">${esc(m.id)}</span></td>
        <td>${esc(m.post)}</td><td><code>${esc(m.model)}</code></td>
        <td><code>${esc(fb)}</code></td><td>${dist}</td></tr>`;
    }).join('') + '</table>';

  document.getElementById('tasks').innerHTML = '<table><tr><th>ID</th><th>状态</th><th>负责人</th><th>标题</th><th>创建</th></tr>' +
    d.recent_tasks.map(t => `<tr><td>${esc(t.id)}</td><td>${pill(t.status)}</td>
      <td>${esc(t.owner)}</td><td>${esc(t.title)}</td><td class="meta">${esc(t.created)}</td></tr>`).join('') + '</table>';

  document.getElementById('log').textContent = (d.journal_tail || []).join('\\n') || '（暂无日志）';
}
load(); setInterval(load, 10000);
</script>
</body></html>
"""