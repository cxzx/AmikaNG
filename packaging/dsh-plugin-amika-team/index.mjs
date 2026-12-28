/**
 * amika-team — 让 DSH NEXT 原生显示「青龙研发组」的只读看板。
 *
 * 设计要点：
 *  - 数据直接从团队目录读（roster.json / board.json / channels.json / logs/*），
 *    与 Amika 网关的 /team 看板同源，但走 DSH 自己的 webServer，
 *    同源请求，不需要 CORS，也不依赖网关是否在跑。
 *  - 只读：绝不写 board.json，避免与 orchestrator 值守抢写。
 *  - 团队目录可用环境变量 AMIKA_TEAM_DIR 覆盖，和网关侧保持一致。
 *  - 同时提供 /amika-team/page 纯 HTML 版，便于在外部浏览器核对同一份数据。
 *
 * v2（补职能短板）新增：
 *  - 组织层级：CEO → 各线 → 人（reports_to），以及编制缺口
 *  - 成本台账：当日调用/花费/零成本占比 + 最新台账文件名
 *  - 通道健康：来自 channels.json（真实调用回灌 + 探针），标出探针可疑
 *  - 阻塞清单：blocked 任务与卡住原因，不再只显示数字
 *  - 空转名单：手上 0 活的人，直接点名
 *  - 权限矩阵：谁能裁决/终审/发钱/发活
 *  - 值守心跳：板面更新时间、最后派发距今多久，判断值守是否停摆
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
  usageTail: 4000,
};

const STATUS_LABEL = { done: "完成", doing: "进行中", pending: "待办", blocked: "受阻", review: "待复核" };

// 免费/包月通道：Copilot 订阅里的 6 个模型 + DeepSeek 网页版 + 本机超模。付费 API 只作最后兜底。
const FREE_SET = new Set([
  "copilot",
  "claude-opus-5.5",
  "claude-sonnet-5.5",
  "claude-fable-5",
  "gpt-6.2-sol",
  "gpt-6.1-sol",
  "deepseek-web-chat",
  "deepseek-web-reasoner",
  "amika-super-1",
  // GLM 两条线：2.5% 折扣计费、几乎等于免费，面板按免费备用统计
  "glm-5.3",
  "glm-5.3-flash",
  // Kimi（muchenyun 独立密钥/独立分组 0.25x）：单独一条通道
  "kimi-k3.2-flash",
]);

// 岗位 → 编制线（按关键词，先匹配先生效）
const LINE_RULES = [
  ["首席执行官", "管理线"],
  ["技术总负责人", "技术线"],
  ["CTO", "技术线"],
  ["研发工程师", "研发线"],
  ["研发负责人", "研发线"],
  ["开发负责人", "开发线"],
  ["开发工程师", "开发线"],
  ["客户端", "开发线"],
  ["前端", "开发线"],
  ["后端", "开发线"],
  ["学术", "学术线"],
  ["科研", "科研线"],
  ["算法", "科研线"],
  ["训练", "科研线"],
  ["数据", "科研线"],
  ["财务", "财务线"],
  ["人力", "HR 线"],
  ["招聘", "HR 线"],
  ["法务", "法务线"],
  ["视觉", "视觉线"],
  ["设计", "设计线"],
  ["文档", "文档线"],
  ["知识库", "文档线"],
  ["调度", "调度线"],
  ["测试", "质量线"],
  ["质量", "质量线"],
  ["行政", "行政线"],
  ["运营", "行政线"],
  ["检索", "检索线"],
  ["记忆", "检索线"],
];

// 每条线的最低编制（缺口按这个算）
const LINE_MIN = {
  管理线: 1,
  技术线: 1,
  研发线: 2,
  开发线: 5,
  学术线: 3,
  科研线: 3,
  财务线: 1,
  "HR 线": 2,
  法务线: 1,
  设计线: 1,
  视觉线: 1,
  文档线: 1,
  调度线: 1,
  质量线: 1,
  行政线: 1,
  检索线: 1,
};

// 关键职权：面板要能一眼看出谁有这个权
const KEY_PERMS = ["ceo_all", "arbitrate", "final_review", "reassign", "hire", "dispatch", "ledger_write", "budget_propose", "rnd_scope", "deploy"];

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

function ageSeconds(value) {
  if (!value) return null;
  const date = new Date(String(value).replace(" ", "T"));
  if (Number.isNaN(date.getTime())) return null;
  return Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
}

function lineOf(post) {
  const text = String(post || "");
  for (const [keyword, line] of LINE_RULES) {
    if (text.includes(keyword)) return line;
  }
  return "其他";
}

function readDirSafe(dir) {
  try {
    return fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return [];
  }
}

function buildOrg(members, roster) {
  const byLine = new Map();
  for (const m of members) {
    const line = lineOf(m.post);
    const row = byLine.get(line) || { line, members: [] };
    row.members.push({ id: m.id, name: m.name, post: m.post, reportsTo: String(m.reportsTo || "") });
    byLine.set(line, row);
  }
  const order = Object.keys(LINE_MIN).concat(["其他"]);
  const lines = Array.from(byLine.values()).sort((a, b) => {
    const ia = order.indexOf(a.line);
    const ib = order.indexOf(b.line);
    return (ia === -1 ? 99 : ia) - (ib === -1 ? 99 : ib);
  });
  const gaps = order
    .map((line) => {
      const have = byLine.get(line)?.members.length || 0;
      const need = LINE_MIN[line] || 0;
      return { line, have, need, gap: Math.max(0, need - have) };
    })
    .filter((row) => row.need > 0);

  // 决策层：找 CEO / CTO，其余按是否有人向它汇报算出"带人"的岗位
  const byId = new Map(members.map((m) => [m.id, m]));
  const reports = new Map();
  for (const m of members) {
    const boss = String(m.reportsTo || "");
    if (!boss) continue;
    reports.set(boss, (reports.get(boss) || 0) + 1);
  }
  const chain = members
    .filter((m) => !String(m.reportsTo || "") || String(m.reportsTo) === "老板")
    .map((m) => ({ id: m.id, name: m.name, post: m.post, span: reports.get(m.id) || 0 }));
  const managers = members
    .filter((m) => (reports.get(m.id) || 0) > 0 && !chain.some((c) => c.id === m.id))
    .map((m) => ({ id: m.id, name: m.name, post: m.post, span: reports.get(m.id) || 0, to: String(byId.get(String(m.reportsTo || ""))?.name || m.reportsTo || "") }));

  return { lines, gaps, chain, managers };
}

function buildFinance(dir, usageLines) {
  const today = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  const day = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
  let calls = 0;
  let yuan = 0;
  let freeCalls = 0;
  let tokens = 0;
  for (const line of usageLines) {
    let row;
    try {
      row = JSON.parse(line);
    } catch {
      continue;
    }
    if (String(row?.day || "") !== day) continue;
    calls += 1;
    yuan += Number(row?.yuan || 0);
    tokens += Number(row?.total_tokens || 0);
    if (!Number(row?.yuan || 0)) freeCalls += 1;
  }
  const financeDir = path.join(dir, "docs", "finance");
  const files = readDirSafe(financeDir)
    .filter((item) => item.isFile() && item.name.endsWith(".md"))
    .map((item) => {
      const full = path.join(financeDir, item.name);
      let mtime = 0;
      try {
        mtime = fs.statSync(full).mtimeMs;
      } catch {
        mtime = 0;
      }
      return { name: item.name, mtime };
    })
    .sort((a, b) => b.mtime - a.mtime);
  return {
    day,
    calls,
    yuan: Number(yuan.toFixed(4)),
    tokens,
    freeCalls,
    freeRatio: calls ? Number(((freeCalls / calls) * 100).toFixed(1)) : 0,
    ledgerFile: files[0]?.name || "",
    ledgerAt: files[0] ? shortTime(new Date(files[0].mtime).toISOString()) : "",
  };
}

function buildChannels(dir) {
  const state = readJson(path.join(dir, "channels.json"), { channels: {} });
  const chans = state?.channels || {};
  const rows = Object.entries(chans).map(([model, c]) => ({
    model,
    ok: c?.ok !== false,
    fails: Number(c?.fails || 0),
    latency: c?.latency == null ? null : Number(c.latency),
    lastOk: shortTime(c?.last_ok),
    lastReal: shortTime(c?.last_real),
    error: String(c?.error || "").slice(0, 80),
    suspect: Boolean(c?.probe_suspect),
  }));
  rows.sort((a, b) => (a.ok === b.ok ? b.fails - a.fails : a.ok ? -1 : 1));
  return { updated: shortTime(state?.updated), rows };
}

function buildHealth(dir, journalItems) {
  let boardAge = null;
  try {
    boardAge = Math.round((Date.now() - fs.statSync(path.join(dir, "board.json")).mtimeMs) / 1000);
  } catch {
    boardAge = null;
  }
  // 面板只取 25 条日志，里面常常没有 dispatch；这里单独多读一段来找「最后派发」。
  const deep = readJsonlTail(path.join(dir, "logs", "journal.jsonl"), 900)
    .map((line) => {
      try {
        return JSON.parse(line);
      } catch {
        return null;
      }
    })
    .filter(Boolean);
  const pick = (event) => {
    for (let i = deep.length - 1; i >= 0; i -= 1) {
      if (String(deep[i]?.event || "") === event) return deep[i];
    }
    return null;
  };
  const lastDispatchItem = pick("dispatch");
  const lastAny = deep[deep.length - 1] || journalItems[journalItems.length - 1] || null;
  const lastDispatch = shortTime(lastDispatchItem?.ts);
  const lastDispatchAge = ageSeconds(lastDispatchItem?.ts);
  const lastEventAge = ageSeconds(lastAny?.ts);
  let verdict = "未知";
  if (boardAge != null && boardAge > 1800) verdict = "值守疑似停摆（看板 30 分钟没更新）";
  else if (lastDispatchAge != null && lastDispatchAge < 900) verdict = "在干活（15 分钟内有派发）";
  else if (lastEventAge != null && lastEventAge < 900) verdict = "在干活（15 分钟内有调度事件）";
  else verdict = "空闲（15 分钟内没有派发）";
  return { boardAge, lastDispatch, lastDispatchAge, lastEvent: shortTime(lastAny?.ts), lastEventAge, verdict };
}

export function buildSummary(cfg) {
  const dir = cfg.teamDir;
  const roster = readJson(path.join(dir, "roster.json"), null);
  const board = readJson(path.join(dir, "board.json"), { tasks: [] });
  const tasks = Array.isArray(board?.tasks) ? board.tasks : [];

  const counts = { done: 0, doing: 0, pending: 0, blocked: 0 };
  const perOwner = new Map();
  for (const task of tasks) {
    const status = String(task?.status || "pending");
    counts[status] = (counts[status] || 0) + 1;
    const owner = String(task?.owner || "未指派");
    const row = perOwner.get(owner) || { done: 0, doing: 0, pending: 0, blocked: 0, total: 0 };
    row.total += 1;
    row[status] = (row[status] || 0) + 1;
    perOwner.set(owner, row);
  }

  const members = (Array.isArray(roster?.members) ? roster.members : []).map((member) => {
    const id = String(member?.id || "");
    const name = String(member?.name || id || "成员");
    const stat = perOwner.get(id) || perOwner.get(name) || { done: 0, doing: 0, pending: 0, blocked: 0, total: 0 };
    const fallbacks = Array.isArray(member?.model_fallbacks)
      ? member.model_fallbacks
      : member?.model_fallback
        ? [member.model_fallback]
        : [];
    const perms = Array.isArray(member?.perms) ? member.perms.map((p) => String(p)) : [];
    return {
      id,
      name,
      post: String(member?.post || ""),
      line: lineOf(member?.post),
      reportsTo: String(member?.reports_to || ""),
      stage: String(member?.stage || ""),
      model: String(member?.model || member?.model_primary || ""),
      fallbacks: fallbacks.map((item) => String(item)),
      freeFallbacks: fallbacks.filter((item) => FREE_SET.has(String(item))).map((item) => String(item)),
      paidFallbacks: fallbacks.filter((item) => !FREE_SET.has(String(item))).map((item) => String(item)),
      style: String(member?.style || ""),
      perms,
      keyPerms: perms.filter((p) => KEY_PERMS.includes(p)),
      tasks: stat,
    };
  });

  const nameById = new Map(members.map((m) => [m.id, m.name]));
  const idle = members
    .filter((m) => (m.tasks.doing || 0) + (m.tasks.pending || 0) === 0)
    .map((m) => ({ id: m.id, name: m.name, post: m.post, done: m.tasks.done || 0 }));

  const byStatus = (status) =>
    tasks
      .filter((task) => String(task?.status || "pending") === status)
      .sort((a, b) => Number(String(b?.id || "0").replace(/\D/g, "") || 0) - Number(String(a?.id || "0").replace(/\D/g, "") || 0));

  const doing = byStatus("doing").map((task) => ({
    id: task.id,
    title: String(task?.title || ""),
    owner: String(nameById.get(String(task?.owner || "")) || task?.owner || ""),
    priority: String(task?.priority ?? ""),
    created: shortTime(task?.created || task?.started),
  }));
  const recentDone = byStatus("done")
    .slice(0, cfg.recentDone)
    .map((task) => ({
      id: task.id,
      title: String(task?.title || ""),
      owner: String(nameById.get(String(task?.owner || "")) || task?.owner || ""),
      finished: shortTime(task?.finished || task?.created),
    }));
  const pendingTop = byStatus("pending")
    .slice(0, cfg.pendingTop)
    .map((task) => ({
      id: task.id,
      title: String(task?.title || ""),
      owner: String(nameById.get(String(task?.owner || "")) || task?.owner || ""),
      priority: String(task?.priority ?? ""),
    }));
  const blocked = byStatus("blocked").map((task) => ({
    id: task.id,
    title: String(task?.title || ""),
    owner: String(nameById.get(String(task?.owner || "")) || task?.owner || ""),
    reason: String(task?.blocked_reason || task?.result || "").slice(0, 140),
    rejects: Number(task?.rejects || 0),
  }));

  const journalRaw = readJsonlTail(path.join(dir, "logs", "journal.jsonl"), cfg.journalTail).map((line) => {
    try {
      return JSON.parse(line);
    } catch {
      return null;
    }
  }).filter(Boolean);

  const journal = journalRaw.map((item) => ({
    at: shortTime(item?.at || item?.ts || item?.time),
    kind: String(item?.kind || item?.event || ""),
    text: String(item?.message || item?.text || item?.detail || "").slice(0, 300),
  }));

  let loopLog = "";
  try {
    const tail = readJsonlTail(path.join(dir, "logs", "loop.log"), 6);
    loopLog = tail.join("\n");
  } catch {
    loopLog = "";
  }

  const org = buildOrg(members, roster);
  const finance = buildFinance(dir, readJsonlTail(path.join(dir, "logs", "usage.jsonl"), cfg.usageTail));
  const channels = buildChannels(dir);
  const health = buildHealth(dir, journalRaw);

  const grants = Array.isArray(roster?.perm_grants) ? roster.perm_grants : [];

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
    counts: {
      done: counts.done || 0,
      doing: counts.doing || 0,
      pending: counts.pending || 0,
      blocked: counts.blocked || 0,
      total: tasks.length,
    },
    members,
    org,
    idle,
    doing,
    recentDone,
    pendingTop,
    blocked,
    finance,
    channels,
    health,
    grants: grants.slice(-5).map((g) => ({ at: shortTime(g?.at), by: String(g?.by || ""), note: String(g?.note || "").slice(0, 200) })),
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
      const chips = (list, cls) => list.map((item) => `<span class="chip ${cls}">${escapeHtml(item)}</span>`).join("");
      const fallbacks = member.fallbacks.length
        ? `<div class="chips">${chips(member.freeFallbacks || [], "free")}${chips(member.paidFallbacks || [], "paid")}</div>
           <div class="tier">免费备用 ${(member.freeFallbacks || []).length} 条 · 付费兜底 ${(member.paidFallbacks || []).length} 条</div>`
        : `<div class="chips"><span class="chip muted">无兜底</span></div>`;
      const keyPerms = (member.keyPerms || []).length
        ? `<div class="chips">${chips(member.keyPerms, "perm")}</div>`
        : "";
      return `<article class="card">
        <header><strong>${escapeHtml(member.name)}</strong><span class="post">${escapeHtml(member.post)}</span></header>
        <div class="line">${escapeHtml(member.line)}${member.reportsTo ? ` · 汇报 ${escapeHtml(member.reportsTo)}` : ""}</div>
        <div class="model">主用 ${escapeHtml(member.model)}</div>
        ${fallbacks}
        ${keyPerms}
        <div class="stat"><span>完成 ${member.tasks.done || 0}</span><span>进行 ${member.tasks.doing || 0}</span><span>待办 ${member.tasks.pending || 0}</span><span>受阻 ${member.tasks.blocked || 0}</span></div>
      </article>`;
    })
    .join("");

  const lineRows = data.org.lines
    .map((row) => `<li><span class="id">${escapeHtml(row.line)}</span><span class="title">${row.members
      .map((m) => `${escapeHtml(m.name)}（${escapeHtml(m.post)}）`)
      .join("、")}</span><span class="owner">${row.members.length} 人</span></li>`)
    .join("");
  const gapRows = data.org.gaps
    .filter((g) => g.gap > 0)
    .map((g) => `<li><span class="id">${escapeHtml(g.line)}</span><span class="title">缺 ${g.gap} 人（现有 ${g.have} / 编制 ${g.need}）</span></li>`)
    .join("");
  const chainRows = data.org.chain
    .map((c) => `<li><span class="id">顶层</span><span class="title">${escapeHtml(c.name)} · ${escapeHtml(c.post)}</span><span class="owner">直属 ${c.span} 人</span></li>`)
    .join("");
  const managerRows = data.org.managers
    .map((m) => `<li><span class="id">带人</span><span class="title">${escapeHtml(m.name)} · ${escapeHtml(m.post)}</span><span class="owner">${m.span} 人 → ${escapeHtml(m.to)}</span></li>`)
    .join("");

  const list = (items, mapper) =>
    items.length
      ? `<ol>${items.map(mapper).join("")}</ol>`
      : `<p class="empty">（暂无）</p>`;
  const taskRow = (item) =>
    `<li><span class="id">#${escapeHtml(item.id)}</span><span class="title">${escapeHtml(item.title)}</span><span class="owner">${escapeHtml(item.owner)}</span></li>`;

  const blockedRows = list(data.blocked, (item) =>
    `<li><span class="id">#${escapeHtml(item.id)}</span><span class="title">${escapeHtml(item.title)}<em class="reason">${escapeHtml(item.reason)}</em></span><span class="owner">${escapeHtml(item.owner)} · 驳回 ${item.rejects}</span></li>`,
  );
  const idleRows = list(data.idle, (item) =>
    `<li><span class="id">${escapeHtml(item.id)}</span><span class="title">${escapeHtml(item.name)} · ${escapeHtml(item.post)}</span><span class="owner">完成 ${item.done} · 手上 0 活</span></li>`,
  );

  const chanRows = data.channels.rows
    .map(
      (c) =>
        `<li><span class="id">${c.ok ? "✅" : "⛔"}</span><span class="title">${escapeHtml(c.model)}${c.suspect ? ' <em class="reason">探针可疑</em>' : ""}${
          c.error ? `<em class="reason">${escapeHtml(c.error)}</em>` : ""
        }</span><span class="owner">失败 ${c.fails} · ${c.latency == null ? "—" : `${c.latency}s`} · 真实调用 ${escapeHtml(c.lastReal || "—")}</span></li>`,
    )
    .join("");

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
.line{color:#c9a86a;font-size:11px;margin-bottom:4px}
.model{font-family:ui-monospace,Consolas,monospace;font-size:12px;color:#9ad0ff;word-break:break-all}
.chips{display:flex;gap:4px;flex-wrap:wrap;margin:6px 0}
.chip{background:#1e2430;border-radius:999px;padding:1px 8px;font-size:11px;color:#a9b4c9}
.chip.muted{color:#6b7488}
.chip.free{background:#16281c;color:#88d3a0}
.chip.paid{background:#2b1d18;color:#d19a72;opacity:.85}
.chip.perm{background:#1c2130;color:#93a7d8}
.tier{font-size:10.5px;color:#6b7488;margin-bottom:4px}
.stat{display:flex;gap:10px;font-size:12px;color:#8b93a7;border-top:1px solid #232734;padding-top:6px;margin-top:6px}
section{margin-bottom:20px}
h2{font-size:14px;margin:0 0 8px;color:#cfd6e4}
ol,ul{margin:0;padding:0;list-style:none}
li{display:flex;gap:10px;padding:5px 0;border-bottom:1px solid #1b1f29;font-size:13px}
.id{color:#6b7488;font-family:ui-monospace,Consolas,monospace;min-width:48px}
.title{flex:1}
.reason{display:block;color:#c98b6b;font-size:11.5px;font-style:normal}
.owner{color:#8b93a7;font-size:12px;text-align:right}
.journal .at{color:#6b7488;font-family:ui-monospace,Consolas,monospace;min-width:88px}
.journal .kind{color:#f0b46b;min-width:64px;font-size:12px}
.empty{color:#6b7488;font-size:13px}
.health{font-size:12.5px;color:#9fd0a8;margin-bottom:14px}
</style></head><body>
<h1>${escapeHtml(data.team.name)}</h1>
<div class="sub">成员 ${data.members.length} · 任务 ${data.counts.total} · 花名册更新 ${escapeHtml(data.team.updated)} · 数据 ${escapeHtml(
    data.generatedAt,
  )}（每 10s 刷新）</div>
<div class="health">值守状态：${escapeHtml(data.health.verdict)} · 板面更新 ${data.health.boardAge == null ? "—" : `${data.health.boardAge}s 前`} · 最后派发 ${escapeHtml(
    data.health.lastDispatch || "—",
  )}</div>
<div class="kpi">
  <div><b>${data.counts.done}</b>完成</div>
  <div><b>${data.counts.doing}</b>进行中</div>
  <div><b>${data.counts.pending}</b>待办</div>
  <div><b>${data.counts.blocked}</b>受阻</div>
  <div><b>${data.idle.length}</b>手上 0 活</div>
  <div><b>￥${data.finance.yuan}</b>今日花费</div>
</div>
<section><h2>组织与汇报</h2>${chainRows ? `<ol>${chainRows}${managerRows}</ol>` : '<p class="empty">（无层级信息）</p>'}</section>
<section><h2>编制线</h2>${lineRows ? `<ol>${lineRows}</ol>` : '<p class="empty">（空）</p>'}</section>
<section><h2>编制缺口</h2>${gapRows ? `<ol>${gapRows}</ol>` : '<p class="empty">（无缺口）</p>'}</section>
<section><h2>成本与台账</h2><ol>
<li><span class="id">${escapeHtml(data.finance.day)}</span><span class="title">调用 ${data.finance.calls} 次 · ${data.finance.tokens.toLocaleString?.() || data.finance.tokens} tokens · 零成本占比 ${data.finance.freeRatio}%</span><span class="owner">￥${data.finance.yuan}</span></li>
<li><span class="id">台账</span><span class="title">${escapeHtml(data.finance.ledgerFile || "（还没生成台账）")}</span><span class="owner">${escapeHtml(data.finance.ledgerAt || "—")}</span></li>
</ol></section>
<section><h2>通道健康</h2>${chanRows ? `<ol>${chanRows}</ol>` : '<p class="empty">（无状态，通道看守未运行）</p>'}</section>
<section><h2>阻塞清单（${data.blocked.length}）</h2>${blockedRows}</section>
<section><h2>手上 0 活（${data.idle.length}）</h2>${idleRows}</section>
<section><h2>花名册</h2><div class="grid">${memberCards || '<p class="empty">（空）</p>'}</div></section>
<section><h2>进行中</h2>${list(data.doing, taskRow)}</section>
<section><h2>最近完成</h2>${list(data.recentDone, taskRow)}</section>
<section><h2>待办（前 ${data.pendingTop.length}）</h2>${list(data.pendingTop, taskRow)}</section>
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
            // 分片接口：面板只想要一块数据时不必拉整包
            const part = pathname.startsWith(`${apiPrefix}/`) ? pathname.slice(apiPrefix.length + 1) : "";
            if (["org", "finance", "channels", "blocked", "health", "idle"].includes(part)) {
              try {
                const data = buildSummary(cfg);
                send(res, 200, JSON.stringify({ ok: true, [part]: data[part] }));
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