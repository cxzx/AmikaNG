/**
 * amika-team — DSH NEXT 浏览器端：侧栏「青龙研发组」面板。
 *
 * 结构照 DSH 客户端插件约定（window.__ModuleLoader__.load + factory），
 * 数据来自本插件宿主端 /amika-team/api/summary（同源，无需 CORS）。
 * 只读展示：花名册、任务统计、进行中、最近完成、待办、日志。
 */
window.__ModuleLoader__.load({
  id: "dsh-plugin-amika-team",
  factory: (require) => {
    const React = require("react");
    const h = React.createElement;

    const PANEL_ID = "amika-team";
    const API = "/amika-team/api/summary";
    const POLL_MS = 10000;

    const C = {
      panel: { padding: "18px 20px", height: "100%", overflow: "auto", fontFamily: "inherit", fontSize: 13, lineHeight: 1.6 },
      head: { display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap", marginBottom: 4 },
      title: { fontSize: 17, fontWeight: 600, margin: 0 },
      sub: { fontSize: 12, opacity: 0.62, marginBottom: 14 },
      kpis: { display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 16 },
      kpi: { border: "1px solid rgba(128,140,165,0.28)", borderRadius: 10, padding: "8px 14px", minWidth: 88 },
      kpiNum: { display: "block", fontSize: 19, fontWeight: 600, lineHeight: 1.2 },
      kpiLabel: { fontSize: 11, opacity: 0.66 },
      grid: { display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(210px,1fr))", gap: 10, marginBottom: 18 },
      card: { border: "1px solid rgba(128,140,165,0.26)", borderRadius: 10, padding: "10px 12px" },
      cardHead: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8, marginBottom: 4 },
      name: { fontWeight: 600 },
      post: { fontSize: 11, opacity: 0.6 },
      model: { fontFamily: "ui-monospace,Consolas,monospace", fontSize: 11.5, color: "#7fb6ff", wordBreak: "break-all" },
      chips: { display: "flex", gap: 4, flexWrap: "wrap", margin: "6px 0" },
      chip: { fontSize: 10.5, padding: "1px 7px", borderRadius: 999, background: "rgba(128,140,165,0.18)", opacity: 0.86 },
      stat: { display: "flex", gap: 10, fontSize: 11.5, opacity: 0.72, borderTop: "1px solid rgba(128,140,165,0.18)", paddingTop: 5, marginTop: 5 },
      section: { marginBottom: 18 },
      h2: { fontSize: 13, fontWeight: 600, margin: "0 0 6px", opacity: 0.86 },
      row: { display: "flex", gap: 10, padding: "4px 0", borderBottom: "1px solid rgba(128,140,165,0.14)", fontSize: 12.5 },
      id: { fontFamily: "ui-monospace,Consolas,monospace", opacity: 0.5, minWidth: 42 },
      rowTitle: { flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
      owner: { fontSize: 11.5, opacity: 0.6, whiteSpace: "nowrap" },
      at: { fontFamily: "ui-monospace,Consolas,monospace", opacity: 0.5, minWidth: 86 },
      kind: { minWidth: 62, color: "#e0a862", fontSize: 11.5 },
      empty: { fontSize: 12.5, opacity: 0.55, margin: "2px 0" },
      error: { border: "1px solid rgba(240,120,120,0.5)", background: "rgba(240,120,120,0.1)", borderRadius: 8, padding: "8px 10px", fontSize: 12.5, marginBottom: 12 },
      button: { fontSize: 11.5, padding: "2px 9px", borderRadius: 6, border: "1px solid rgba(128,140,165,0.4)", background: "transparent", color: "inherit", cursor: "pointer" },
      meta: { display: "flex", alignItems: "center", gap: 8, fontSize: 11.5, opacity: 0.6, marginBottom: 10 },
    };

    function Row({ item, showTime, timeKey }) {
      return h(
        "div",
        { style: C.row },
        h("span", { style: C.id }, `#${item.id}`),
        h("span", { style: C.rowTitle, title: item.title }, item.title || "（无标题）"),
        item.priority ? h("span", { style: { ...C.owner, color: "#e0a862" } }, item.priority) : null,
        showTime ? h("span", { style: C.at }, item[timeKey] || "") : null,
        h("span", { style: C.owner }, item.owner || ""),
      );
    }

    function Section({ title, items, showTime, timeKey }) {
      return h(
        "div",
        { style: C.section },
        h("div", { style: C.h2 }, title),
        items && items.length
          ? items.map((item, index) => h(Row, { key: `${item.id}-${index}`, item, showTime, timeKey }))
          : h("div", { style: C.empty }, "（暂无）"),
      );
    }

    function TeamPanel() {
      const [data, setData] = React.useState(null);
      const [error, setError] = React.useState("");
      const [loading, setLoading] = React.useState(false);

      const load = React.useCallback(async () => {
        setLoading(true);
        try {
          const response = await fetch(new URL(API, document.baseURI), { credentials: "include", cache: "no-store" });
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          const json = await response.json();
          if (!json || json.ok !== true) throw new Error("数据格式异常");
          setData(json);
          setError("");
        } catch (err) {
          setError(String(err && err.message ? err.message : err));
        } finally {
          setLoading(false);
        }
      }, []);

      React.useEffect(() => {
        let alive = true;
        const tick = () => {
          if (alive) void load();
        };
        tick();
        const timer = setInterval(tick, POLL_MS);
        return () => {
          alive = false;
          clearInterval(timer);
        };
      }, [load]);

      const counts = data?.counts || { done: 0, doing: 0, pending: 0, blocked: 0, total: 0 };
      const members = data?.members || [];
      const org = data?.org || { chain: [], managers: [], lines: [], gaps: [] };
      const finance = data?.finance || {};
      const channelRows = (data?.channels?.rows || []).slice(0, 8);
      const blockedTasks = (data?.blocked || []).slice(0, 10);
      const idleMembers = data?.idle || [];
      const health = data?.health || {};

      const SimpleRow = (key, left, mid, right) =>
        h(
          "div",
          { key, style: C.row },
          h("span", { style: C.id }, left),
          h("span", { style: C.rowTitle, title: mid }, mid),
          h("span", { style: C.owner }, right || ""),
        );

      return h(
        "div",
        { style: C.panel },
        h(
          "div",
          { style: C.head },
          h("h1", { style: C.title }, data?.team?.name || "青龙研发组"),
          h("span", { style: { ...C.post, fontSize: 12 } }, data ? `成员 ${members.length} · 任务 ${counts.total}` : "加载中…"),
        ),
        h(
          "div",
          { style: C.meta },
          h("span", null, data ? `花名册更新 ${data.team?.updated || "—"}` : ""),
          h("span", null, data ? `· 数据 ${new Date(data.generatedAt).toLocaleTimeString()}` : ""),
          h("button", { type: "button", style: C.button, onClick: () => void load(), disabled: loading }, loading ? "刷新中" : "刷新"),
        ),
        error ? h("div", { style: C.error }, `读不到团队数据：${error}`) : null,
        h(
          "div",
          { style: C.kpis },
          h("div", { style: C.kpi }, h("span", { style: C.kpiNum }, counts.doing), h("span", { style: C.kpiLabel }, "进行中")),
          h("div", { style: C.kpi }, h("span", { style: C.kpiNum }, counts.done), h("span", { style: C.kpiLabel }, "已完成")),
          h("div", { style: C.kpi }, h("span", { style: C.kpiNum }, counts.pending), h("span", { style: C.kpiLabel }, "待办")),
          h("div", { style: C.kpi }, h("span", { style: C.kpiNum }, counts.blocked || 0), h("span", { style: C.kpiLabel }, "受阻")),
          h("div", { style: C.kpi }, h("span", { style: C.kpiNum }, idleMembers.length), h("span", { style: C.kpiLabel }, "手上 0 活")),
          h("div", { style: C.kpi }, h("span", { style: C.kpiNum }, `￥${finance.yuan ?? 0}`), h("span", { style: C.kpiLabel }, "今日花费")),
        ),
        h("div", { style: { ...C.sub, color: "#8fd6a6" } }, `值守状态：${health.verdict || "—"} · 板面更新 ${health.boardAge == null ? "—" : `${health.boardAge}s 前`} · 最后派发 ${health.lastDispatch || "—"}`),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, "组织与汇报"),
          (org.chain || []).length
            ? org.chain.map((c, i) => SimpleRow(`chain-${i}`, "顶层", `${c.name} · ${c.post}`, `直属 ${c.span} 人`))
            : h("div", { style: C.empty }, "（无层级信息）"),
          (org.managers || []).map((m, i) => SimpleRow(`mgr-${i}`, "带人", `${m.name} · ${m.post}`, `${m.span} 人 → ${m.to}`)),
        ),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, "编制线与缺口"),
          (org.lines || []).map((line, i) => SimpleRow(`line-${i}`, line.line, line.members.map((m) => m.name).join("、"), `${line.members.length} 人`)),
          (org.gaps || []).filter((g) => g.gap > 0).map((g, i) =>
            SimpleRow(`gap-${i}`, g.line, `缺 ${g.gap} 人（现有 ${g.have} / 编制 ${g.need}）`, ""),
          ),
        ),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, "成本与台账"),
          SimpleRow("fin-day", finance.day || "—", `调用 ${finance.calls || 0} 次 · ${finance.tokens || 0} tokens · 零成本占比 ${finance.freeRatio || 0}%`, `￥${finance.yuan ?? 0}`),
          SimpleRow("fin-ledger", "台账", finance.ledgerFile || "（还没生成台账）", finance.ledgerAt || "—"),
        ),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, "通道健康"),
          channelRows.length
            ? channelRows.map((c, i) => SimpleRow(`ch-${i}`, c.ok ? "✅" : "⛔", `${c.model}${c.suspect ? "（探针可疑）" : ""}${c.error ? ` · ${c.error}` : ""}`, `失败 ${c.fails} · ${c.latency == null ? "—" : `${c.latency}s`}`))
            : h("div", { style: C.empty }, "（通道看守未运行）"),
        ),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, `阻塞（${counts.blocked || 0}）`),
          blockedTasks.length
            ? blockedTasks.map((t, i) => SimpleRow(`blk-${i}`, `#${t.id}`, `${t.title}${t.reason ? ` · ${t.reason}` : ""}`, `${t.owner}｜驳回 ${t.rejects}`))
            : h("div", { style: C.empty }, "（无阻塞）"),
        ),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, `手上 0 活（${idleMembers.length}）`),
          idleMembers.length
            ? idleMembers.map((m, i) => SimpleRow(`idle-${i}`, m.id, `${m.name} · ${m.post}`, `完成 ${m.done}`))
            : h("div", { style: C.empty }, "（全员有活）"),
        ),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, "花名册"),
          h(
            "div",
            { style: C.grid },
            members.length
              ? members.map((member) =>
                  h(
                    "div",
                    { key: member.id || member.name, style: C.card },
                    h(
                      "div",
                      { style: C.cardHead },
                      h("span", { style: C.name }, member.name),
                      h("span", { style: C.post }, member.post),
                    ),
                    h("div", { style: C.model }, `主用 ${member.model || "—"}`),
                    h("div", { style: { fontSize: 10.5, color: "#c9a86a" } }, `${member.line || ""}${member.reportsTo ? ` · 汇报 ${member.reportsTo}` : ""}`),
                    h(
                      "div",
                      { style: C.chips },
                      (member.freeFallbacks || []).map((item) =>
                        h("span", { key: "f-" + item, style: { ...C.chip, background: "#16281c", color: "#8fd6a6" } }, item),
                      ),
                      (member.paidFallbacks || []).map((item) =>
                        h("span", { key: "p-" + item, style: { ...C.chip, background: "#2b1d18", color: "#d6a077", opacity: 0.85 } }, item),
                      ),
                      !(member.fallbacks || []).length
                        ? h("span", { style: { ...C.chip, opacity: 0.5 } }, "无兜底")
                        : null,
                    ),
                    h(
                      "div",
                      { style: { fontSize: 10.5, color: "#6b7488" } },
                      `免费备用 ${(member.freeFallbacks || []).length} · 付费兜底 ${(member.paidFallbacks || []).length}`,
                    ),
                    (member.keyPerms || []).length
                      ? h(
                          "div",
                          { style: C.chips },
                          member.keyPerms.map((p) => h("span", { key: "k-" + p, style: { ...C.chip, background: "#1c2130", color: "#9db0e0" } }, p)),
                        )
                      : null,
                    h(
                      "div",
                      { style: C.stat },
                      h("span", null, `完成 ${member.tasks?.done || 0}`),
                      h("span", null, `进行 ${member.tasks?.doing || 0}`),
                      h("span", null, `待办 ${member.tasks?.pending || 0}`),
                    ),
                  ),
                )
              : h("div", { style: C.empty }, "（暂无成员）"),
          ),
        ),
        h(Section, { title: "进行中", items: data?.doing || [] }),
        h(Section, { title: "最近完成", items: data?.recentDone || [], showTime: true, timeKey: "finished" }),
        h(Section, { title: `待办（前 ${(data?.pendingTop || []).length}）`, items: data?.pendingTop || [] }),
        h(
          "div",
          { style: C.section },
          h("div", { style: C.h2 }, "日志"),
          data?.journal && data.journal.length
            ? data.journal
                .slice()
                .reverse()
                .map((item, index) =>
                  h(
                    "div",
                    { key: `j-${index}`, style: C.row },
                    h("span", { style: C.at }, item.at || ""),
                    h("span", { style: C.kind }, item.kind || ""),
                    h("span", { style: C.rowTitle, title: item.text }, item.text || ""),
                  ),
                )
            : h("div", { style: C.empty }, "（暂无日志）"),
        ),
      );
    }

    function TeamIcon({ size }) {
      const s = size || 18;
      return h(
        "svg",
        { width: s, height: s, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.7, strokeLinecap: "round", strokeLinejoin: "round" },
        h("circle", { cx: 12, cy: 7.5, r: 3 }),
        h("path", { d: "M4.5 20c0-3.4 3.3-5.6 7.5-5.6s7.5 2.2 7.5 5.6" }),
        h("path", { d: "M18.5 10.5c1.4 1 2.2 2.4 2.2 4" }),
      );
    }

    function apply(ctx) {
      ctx.slots.inject("main", function* () {
        yield ctx.slots.register({ name: "main", key: PANEL_ID }, TeamPanel);
      });
      ctx.slots.inject("sidebar.panellist", () =>
        ctx.slots.register(
          {
            name: "sidebar.panellist",
            id: PANEL_ID,
            order: 6,
            label: () => "青龙研发组",
          },
          TeamIcon,
        ),
      );
    }

    return { apply, inject: ["slots"] };
  },
});