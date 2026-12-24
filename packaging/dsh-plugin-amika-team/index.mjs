/**
 * amika-team — 让 DSH NEXT 原生显示「青龙研发组」的只读看板。
 *
 * 设计要点：
 *  - 数据直接从团队目录读（roster.json / board.json / logs/journal.jsonl），
 *    与 Amika 网关的 /team 看板同源，但走 DSH 自己的 webServer，
 *    同源请求，不需要 CORS，也不依赖网关是否在跑。
 *  - 只读：绝不写 board.json，避免与 orchestrator 值守抢写。
 *  - 团队目录可用环境变量 AMIKA_TEAM_DIR 覆盖，和网关侧保持一致。
 *  - 同时提供 /amika-team/page 纯 HTML 版，便于在外部浏览器核对同一份数据。
 */

import fs from "node:fs";
import path from "node:path";

export const name = "amika-team";
export const inject = [];

const DEFAULTS = {
  prefix: "/amika-team",
  teamDir: process.env.AMIKA_TEAM_DIR || "C:\\Users\\Terry\\DoubaoWork\\AmikaTest\\team",
  journalTail: 25,
  recentDone: 8,
  pendingTop: 12,
};

const STATUS_LABEL = { done: "完成", doing: "进行中", pending: "待办", blocked: "受阻", review: "待复核" };

function readJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return fallback;
  }
}

function readJsonlTail(file, limit) {
  let raw = "";
  try {
    raw = fs.readFileSync(file, "utf8");
  } catch {
    return [];
  }
  const lines = raw.split(/\r?\n/).filter((line) => line.trim());
  return lines.slice(-limit);
}

function shortTime(value) {
  if (!value) return "";
  const text = String(value);
  // 2026-12-24T05:12:33.123Z → 12-24 08:12（本地时区）
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function buildSummary(cfg) {
  const dir = cfg.teamDir;
  const roster = readJson(path.join(dir, "roster.json"), null);
  const board = readJson(path.join(dir, "board.json"), { tasks: [] });
  const tasks = Array.isArray(board?.tasks) ? board.tasks : [];

  const counts = { done: 0, doing: 0, pending: 0 };
  const perOwner = new Map();
  for (const task of tasks) {
    const status = String(task?.status || "pending");
    counts[status] = (counts[status] || 0) + 1;
    const owner = String(task?.owner || "未指派");
    const row = perOwner.get(owner) || { done: 0, doing: 0, pending: 0, total: 0 };
    row.total += 1;
    row[status] = (row[status] || 0) + 1;
    perOwner.set(owner, row);
  }

  const members = (Array.isArray(roster?.members) ? roster.members : []).map((member) => {
    const id = String(member?.id || "");
    const name = String(member?.name || id || "成员");
    const stat = perOwner.get(id) || perOwner.get(name) || { done: 0, doing: 0, pending: 0, total: 0 };
    const fallbacks = Array.isArray(member?.model_fallbacks)
      ? member.model_fallbacks
      : member?.model_fallback
        ? [member.model_fallback]
        : [];
    return {
      id,
      name,
      post: String(member?.post || ""),
      model: String(member?.model_primary || member?.model || ""),
      fallbacks: fallbacks.map((item) => String(item)),
      style: String(member?.style || ""),
      tasks: stat,
    };
  });

  const byStatus = (status) =>
    tasks
      .filter((task) => String(task?.status || "pending") === status)
      .sort((a, b) => Number(b?.id || 0) - Number(a?.id || 0));

  const doing = byStatus("doing").map((task) => ({
    id: task.id,
    title: String(task?.title || ""),
    owner: String(task?.owner || ""),
    priority: String(task?.priority || ""),
    created: shortTime(task?.created),
  }));
  const recentDone = byStatus("done")
    .slice(0, cfg.recentDone)
    .map((task) => ({
      id: task.id,
      title: String(task?.title || ""),
      owner: String(task?.owner || ""),
      finished: shortTime(task?.finished || task?.created),
    }));
  const pendingTop = byStatus("pending")
    .slice(0, cfg.pendingTop)
    .map((task) => ({
      id: task.id,
      title: String(task?.title || ""),
      owner: String(task?.owner || ""),
      priority: String(task?.priority || ""),
    }));

  const journal = readJsonlTail(path.join(dir, "logs", "journal.jsonl"), cfg.journalTail).map((line) => {
    try {
      const item = JSON.parse(line);
      return {
        at: shortTime(item?.at || item?.ts || item?.time),
        kind: String(item?.kind || item?.event || ""),
        text: String(item?.message || item?.text || item?.detail || "").slice(0, 300),
      };
    } catch {
      return { at: "", kind: "", text: line.slice(0, 300) };
    }
  });

  let loopLog = "";
  try {
    const tail = readJsonlTail(path.join(dir, "logs", "loop.log"), 6);
    loopLog = tail.join("\n");
  } catch {
    loopLog = "";
  }

  return {
    ok: true,
    generatedAt: new Date().toISOString(),
    teamDir: dir,
    team: {
      name: String(roster?.team_name || "青龙研发组"),
      updated: shortTime(roster?.updated),
      gateway: String(roster?.gateway || ""),
      codeRoot: String(roster?.code_root || ""),
    },
    counts: { done: counts.done || 0, doing: counts.doing || 0, pending: counts.pending || 0, total: tasks.length },
    members,
    doing,
    recentDone,
    pendingTop,
    journal,
    loopLog,
  };
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderPage(data) {
  const memberCards = data.members
    .map((member) => {
      const fallbacks = member.fallbacks.length
        ? member.fallbacks.map((item) => `<span class="chip">${escapeHtml(item)}</span>`).join("")
        : `<span class="chip muted">无兜底</span>`;
      return `<article class="card">
        <header><strong>${escapeHtml(member.name)}</strong><span class="post">${escapeHtml(member.post)}</span></header>
        <div class="model">${escapeHtml(member.model)}</div>
        <div class="chips">${fallbacks}</div>
        <div class="stat"><span>完成 ${member.tasks.done || 0}</span><span>进行 ${member.tasks.doing || 0}</span><span>待办 ${member.tasks.pending || 0}</span></div>
      </article>`;
    })
    .join("");
  const list = (items, mapper) =>
    items.length
      ? `<ol>${items
          .map(
            (item) =>
              `<li><span class="id">#${escapeHtml(item.id)}</span><span class="title">${escapeHtml(item.title)}</span><span class="owner">${escapeHtml(item.owner)}</span></li>`,
          )
          .join("")}</ol>`
      : `<p class="empty">（暂无）</p>`;
  const journal = data.journal.length
    ? `<ul class="journal">${data.journal
        .slice()
        .reverse()
        .map((item) => `<li><span class="at">${escapeHtml(item.at)}</span><span class="kind">${escapeHtml(item.kind)}</span>${escapeHtml(item.text)}</li>`)
        .join("")}</ul>`
    : `<p class="empty">（暂无日志）</p>`;

  return `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>${escapeHtml(data.team.name)} · 团队看板</title>
<meta http-equiv="refresh" content="10">
<style>
:root{color-scheme:light dark}
body{margin:0;padding:20px;font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;background:#0f1115;color:#e6e8ee}
h1{font-size:18px;margin:0 0 4px}
.sub{color:#8b93a7;font-size:12px;margin-bottom:16px}
.kpi{display:flex;gap:12px;margin-bottom:18px;flex-wrap:wrap}
.kpi div{background:#171a21;border:1px solid #232734;border-radius:10px;padding:10px 14px;min-width:96px}
.kpi b{display:block;font-size:20px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:12px;margin-bottom:22px}
.card{background:#171a21;border:1px solid #232734;border-radius:10px;padding:12px}
.card header{display:flex;justify-content:space-between;align-items:baseline;margin-bottom:6px}
.post{color:#8b93a7;font-size:12px}
.model{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:#9ad0ff;word-break:break-all}
.chips{display:flex;gap:4px;flex-wrap:wrap;margin:6px 0}
.chip{background:#1e2430;border-radius:999px;padding:1px 8px;font-size:11px;color:#a9b4c9}
.chip.muted{color:#6b7488}
.stat{display:flex;gap:10px;font-size:12px;color:#8b93a7;border-top:1px solid #232734;padding-top:6px;margin-top:6px}
section{margin-bottom:20px}
h2{font-size:14px;margin:0 0 8px;color:#cfd6e4}
ol,ul{margin:0;padding:0;list-style:none}
li{display:flex;gap:10px;padding:5px 0;border-bottom:1px solid #1b1f29;font-size:13px}
.id{color:#6b7488;font-family:ui-monospace,Consolas,monospace;min-width:42px}
.title{flex:1}
.owner{color:#8b93a7;font-size:12px}
.journal .at{color:#6b7488;font-family:ui-monospace,Consolas,monospace;min-width:88px}
.journal .kind{color:#f0b46b;min-width:64px;font-size:12px}
.empty{color:#6b7488;font-size:13px}
</style></head><body>
<h1>${escapeHtml(data.team.name)}</h1>
<div class="sub">成员 ${data.members.length} · 任务 ${data.counts.total} · 花名册更新 ${escapeHtml(data.team.updated)} · 数据 ${escapeHtml(
    data.generatedAt,
  )}（每 10s 刷新）</div>
<div class="kpi">
  <div><b>${data.counts.done}</b>完成</div>
  <div><b>${data.counts.doing}</b>进行中</div>
  <div><b>${data.counts.pending}</b>待办</div>
</div>
<section><h2>花名册</h2><div class="grid">${memberCards || '<p class="empty">（空）</p>'}</div></section>
<section><h2>进行中</h2>${list(data.doing)}</section>
<section><h2>最近完成</h2>${list(data.recentDone)}</section>
<section><h2>待办（前 ${data.pendingTop.length}）</h2>${list(data.pendingTop)}</section>
<section><h2>日志</h2>${journal}</section>
</body></html>`;
}

function send(res, status, body, type) {
  try {
    if (res.headersSent) {
      res.end();
      return;
    }
    res.writeHead(status, {
      "Content-Type": type || "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    });
    res.end(body);
  } catch {
    /* socket 已关闭 */
  }
}

export function apply(ctx, config) {
  const cfg = { ...DEFAULTS, ...(config && typeof config === "object" ? config : {}) };
  const prefix = String(cfg.prefix || "/amika-team");
  const apiPrefix = `${prefix}/api`;

  ctx.inject(["connection", "webServer"], (webCtx) => {
    webCtx.effect(
      () =>
        webCtx.webServer.register({
          kind: "prefix",
          path: `${prefix}`,
          auth: "required",
          handler: (req, res) => {
            let url;
            try {
              url = new URL(req.url || "/", "http://localhost");
            } catch {
              send(res, 400, JSON.stringify({ ok: false, error: "invalid-url" }));
              return;
            }
            let pathname = url.pathname.replace(/\/+$/, "") || prefix;
            if (pathname === `${prefix}/page` || pathname === `${prefix}/html`) {
              try {
                send(res, 200, renderPage(buildSummary(cfg)), "text/html; charset=utf-8");
              } catch (error) {
                send(res, 500, `看板渲染失败：${String(error && error.message ? error.message : error)}`, "text/plain; charset=utf-8");
              }
              return;
            }
            if (pathname === apiPrefix || pathname === `${apiPrefix}/summary` || pathname === prefix) {
              try {
                send(res, 200, JSON.stringify(buildSummary(cfg)));
              } catch (error) {
                send(res, 500, JSON.stringify({ ok: false, error: String(error && error.message ? error.message : error) }));
              }
              return;
            }
            send(res, 404, JSON.stringify({ ok: false, error: "not-found" }));
          },
        }),
      "amika-team: web routes",
    );
  });
}
