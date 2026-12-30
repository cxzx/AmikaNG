# -*- coding: utf-8 -*-
"""面板首屏与自动刷新耗时测量脚本（停云 / T230）。

用法一（浏览器 console 模式，零依赖，推荐先跑这个拿第一批数据）：
  1. 打开面板页面，按 F12 打开 DevTools Console
  2. 粘贴运行 python scripts/perf_probe.py --emit-snippet 输出的 JS 片段
  3. 回调把 JSONL 结果复制出来，粘进 team/out/perf_report.jsonl

用法二（Node + puppeteer 模式，可无人值守）：
  node scripts/perf_probe.js --url http://127.0.0.1:PORT/ --runs 10 \
       --out team/out/perf_report.jsonl
  （需要 npm i puppeteer；Windows 下本机执行权限已由团队开通）

口径定义（避免「卡顿」这种主观词）：
  first_paint_ms  = performance.getEntriesByName('first-paint')[0].startTime
  fcp_ms          = performance.getEntriesByName('first-contentful-paint')[0].startTime
  refresh_ms      = 手动触发一次刷新动作（点击刷新按钮或派发自定义事件），
                    从「触发」到 requestAnimationFrame 回调确认 DOM 已更新 的耗时，
                    连续测 N 次，取中位数 + p95。
判定（口径在 docs/perf_firstscreen_refresh.md）：
  first_screen 预算 1500ms（业界常见首屏口径），refresh 预算 100ms。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# 浏览器 console 里可直接粘贴的测量片段（无依赖，纯 Performance API + rAF）
CONSOLE_SNIPPET = r"""
(async () => {
  const runs = __RUNS__;
  const out = { mode: "browser-console", url: location.href, runs: [] };
  const nav = performance.getEntriesByType("navigation")[0];
  out.first_paint_ms = (performance.getEntriesByName("first-paint")[0] || {}).startTime ?? null;
  out.fcp_ms = (performance.getEntriesByName("first-contentful-paint")[0] || {}).startTime ?? null;
  out.nav_domContentLoaded = nav ? nav.domContentLoadedEventEnd : null;
  out.nav_load = nav ? nav.loadEventEnd : null;
  const refreshBtn = document.querySelector("[data-refresh], #refresh-btn, .refresh");
  for (let i = 0; i < runs; i++) {
    const t0 = performance.now();
    if (refreshBtn) { refreshBtn.click(); }
    else { window.dispatchEvent(new CustomEvent("amika:refresh")); }
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
    const t1 = performance.now();
    out.runs.push({ i, refresh_ms: +(t1 - t0).toFixed(2) });
  }
  const ms = out.runs.map(r => r.refresh_ms).sort((a, b) => a - b);
  const med = ms.length ? ms[Math.floor(ms.length / 2)] : null;
  const p95 = ms.length ? ms[Math.min(ms.length - 1, Math.floor(ms.length * 0.95))] : null;
  out.refresh_median_ms = med;
  out.refresh_p95_ms = p95;
  console.log("PERF_RESULT_BEGIN");
  console.log(JSON.stringify(out, null, 2));
  console.log("PERF_RESULT_END");
})();
"""


def emit_snippet(runs: int) -> str:
    return CONSOLE_SNIPPET.replace("__RUNS__", str(runs))


def main() -> int:
    ap = argparse.ArgumentParser(description="面板首屏/刷新耗时测量助手")
    ap.add_argument("--emit-snippet", action="store_true", help="输出可粘贴到浏览器 Console 的测量 JS")
    ap.add_argument("--runs", type=int, default=10, help="刷新测量次数（默认 10）")
    ap.add_argument("--url", help="Node/puppeteer 模式的面板地址")
    ap.add_argument("--out", default=str(Path("team") / "out" / "perf_report.jsonl"))
    args = ap.parse_args()

    if args.emit_snippet:
        sys.stdout.write(emit_snippet(args.runs))
        return 0

    if not args.url:
        # 没给 url 且没要 snippet，就只打印说明并生成 snippet 到文件，方便下一步
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        snippet_path = out.with_suffix(".console.js")
        snippet_path.write_text(emit_snippet(args.runs), encoding="utf-8")
        print(f"[perf_probe] 未给 --url，已生成 console 片段：{snippet_path}")
        print(f"[perf_probe] 用法：node {Path(__file__).name} --url http://127.0.0.1:PORT/ --out {out}")
        return 0

    # puppeteer 模式需要用户先 npm i puppeteer；这里只负责给脚本，不替用户装依赖
    print("[perf_probe] Node 模式请使用 scripts/perf_probe.js（puppeteer 版）。", file=sys.stderr)
    print("[perf_probe] 若尚未生成，请先运行：python scripts/perf_probe.py --emit-snippet > tmp.js", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
