# -*- coding: utf-8 -*-
"""把 OS 子项目的团队产出汇总成一份可交付的 Markdown。"""
import json
from pathlib import Path
from datetime import datetime

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
b = json.load(open(TEAM / "board.json", encoding="utf-8"))
roster = json.load(open(TEAM / "roster.json", encoding="utf-8"))
NAME = {m["id"]: m["name"] for m in roster["members"]}
SCOPES = {"autodrive-os": "AutoDriveOS（船/车/农机/人形四域）",
          "villa-os": "VillaOS（Debian13+PVE9.3 离线服务器系统）",
          "amika-ng": "AmikaNG（超模 + 龙女）"}

sub = [t for t in b["tasks"] if t.get("scope") in SCOPES]
done = [t for t in sub if t["status"] == "done"]
blocked = [t for t in sub if t["status"] == "blocked"]
total_chars = sum(len(str(t.get("result") or "")) for t in done)

L = []
A = L.append
A("# 团队攻坚批次交付汇总（AutoDriveOS / VillaOS）")
A("")
A(f"生成时间：{datetime.now():%Y-%m-%d %H:%M}　|　"
  f"完成 **{len(done)}** 条　|　挂起待主控 **{len(blocked)}** 条　|　"
  f"产出正文合计 **{total_chars:,}** 字")
A("")
A("> 交付形态：团队负责「定位 + 改法 + 验收命令 + 风险」，主控负责落地代码并在 Linux 云主机跑全量验收。")
A("> 原因见文末「交付链路说明」——三位模型在 code 模式下均拒绝输出整文件，改方案制后 26 条全部产出。")
A("")

for scope, title in SCOPES.items():
    items = [t for t in sub if t.get("scope") == scope]
    if not items:
        continue
    d = [t for t in items if t["status"] == "done"]
    bl = [t for t in items if t["status"] == "blocked"]
    A(f"## {title}")
    A("")
    A(f"完成 {len(d)} 条，挂起 {len(bl)} 条。")
    A("")
    A("| 任务 | 标题 | 负责人 | 字数 |")
    A("|---|---|---|---|")
    for t in d:
        A(f"| {t['id']} | {t['title']} | {NAME.get(t['owner'], t['owner'])} | "
          f"{len(str(t.get('result') or ''))} |")
    A("")
    for t in d:
        A(f"### {t['id']}　{t['title']}")
        A("")
        A(f"负责人：{NAME.get(t['owner'], t['owner'])}　状态：done")
        A("")
        body = str(t.get("result") or "").strip()
        A(body if body else "（无正文）")
        A("")
    if bl:
        A("### 挂起（需云主机/实机，团队本机无环境）")
        A("")
        for t in bl:
            A(f"- **{t['id']}** {t['title']}——{str(t.get('result') or '')[:120]}")
        A("")

A("## 交付链路说明（本轮工程侧修复）")
A("")
A("| # | 坑 | 现象 | 修复 |")
A("|---|---|---|---|")
A("| 1 | 任务 owner 写成花名 | `SystemExit: 没有这个成员：白露`，线程秒退 | 36 条 owner 批量改为成员 id |")
A("| 2 | `CODE_ALLOWED_ROOTS` 不含 `os` | 代码任务写不进仓库 | 加入 `os` |")
A("| 3 | 用 junction 挂源码 | 模型枚举不到文件，回「缺少实际源码」 | 改实体副本 `robocopy /E` |")
A("| 4 | 模型在 code 模式拒绝输出整文件 | 3 轮 BLOCKED，称「缺少完整方法体」——真因见第 6 条，它确实没有文件 | 修好第 6 条后 code 模式恢复可用，T187 实测已落盘 |")
A("| 5 | 模型把占位符当路径 | `src/<CI入口文件>` → Windows `OSError 22` 炸整条任务 | `code_targets` 过滤 `<>*?\"|` 并记账 |")
A("| 6 | 团队成员跑在远端沙箱（工作目录 `/mnt/data`） | 它调 read 得到 `Path filter had no matches.`，本机 os/ 目录它根本看不见——此前所有「缺少源码」都是真的没有文件，不是偷懒 | `task_text` 支持目录挂载，把源码按文件注入任务简报；测试文件与小文件优先排序，避免 decision_hub.py(25K)/e2e_adapter.py(35K) 这类大文件先把预算吃光 |")
A("| 7 | 审核用 `git diff HEAD` 判空 | 新增未跟踪文件（REALITY.md）被判「diff 为空」驳回 | 审核前 `git add -A -- <files>`，改对索引做 `diff --cached` |")
A("")
A("## 下一步（主控执行）")
A("")
A("1. 按各条「改法」在云主机落地代码，逐条跑 `python3 -m unittest` 验收；")
A("2. VillaOS 用 12-25 版 `villa-late.sh` 增量重建 v4 镜像，再跑首启五条验收；")
A("3. 8 条实机任务（T184/T186/T191/T192/T193/T195/T198/T201）在云主机逐条推进；")
A("4. 本机 `os-src` 与 `ng/os` 的源码副本同步到含 `f93d168` 的版本。")

out = TEAM / "DELIVERY-OS-2026-12-25.md"
out.write_text("\n".join(L), encoding="utf-8")
print("已生成:", out, len("\n".join(L)), "字")
print("完成:", len(done), "挂起:", len(blocked))