# T240｜把闲置名单变成派单闭环（流程 + 证据 + 未验证项）

- 作者：白露（测试与质量负责人）
- 任务：T240｜优先级 2｜职能｜把闲置名单变成派单闭环
- 触发原因：闲置盘点有了，闭环还没形成
- 本轮性质：**流程与取证方案落盘，不涉及源码改动**（无新增行为 → 不新增测试文件）
- 目标：按闲置名单逐人确认原因（没活 / 不会 / 被卡），能派当场派、不会安排带教、被卡升级 CTO

## 1. 结论先行

1. 闭环缺的不是规则，是**每个闲置人一行、可回填、可复核的记录**。现有盘点只到「谁闲」，没到「为什么闲 + 谁负责下一步 + 什么时候复核」。
2. 我落这一份**闭环台账模板 + 分诊判据 + 取证命令**：任何一个人都能按它补齐名单，并把三句话（原因、处置、复核时间）填实。无证据不判原因；原因没确认的，一律记「待确认」，不许猜。
3. 本轮**未执行**任何 shell 命令（本推理轮为一次成型交付），所以所有「谁现在闲置」的事实我都不下断言，只给复现命令和待填字段。证据等级逐条标注在下表。

## 2. 证据与证据等级

| 项 | 出处 / 路径 | 等级 | 说明 |
|---|---|---|---|
| 团队花名册与岗位定义（谁是谁、各自权限 code/review/git/train/dispatch/hire/meet/report） | 系统给定的 roster 资料（`roster.json` 的 perms 描述） | 已给出（本任务上下文） | 不构成「当前闲置」证据 |
| 任务派单接口形如 `[[task:标题 \| owner=<id> \| priority=\| mode=\| detail=]]`，owner 必须写 id | 本任务上下文「派活」条款 | 已给出 | 派单动作可直接用 |
| 会议动作形如 `[[meet:议题 \| 人=...]]`，纪要落 `team/meetings/` | 本任务上下文「遇到任何问题：先开会」条款 | 已给出 | 升级 CTO 前可先开会 |
| 闲置名单文件当前路径 | **未在资料中找到**（本轮未列目录，磁盘权在调度器） | 未验证 | 见 §3 命令 1，**禁止猜测路径** |
| 最近任务派发/驳回流水 | 未取得 | 未验证 | 见 §3 命令 2 |
| 各成员最近一次产出（journal / 站会） | 未取得 | 未验证 | 见 §3 命令 3 |
| 花名册字段（id / 岗位 / 负载） | 未取得 | 未验证 | 见 §3 命令 4 |

> 证据等级定义：**已给出** = 本任务上下文里可直接引用的条款/路径；**未验证** = 本轮没跑命令、没看文件，只写了复现方式，不得当事实使用。

## 3. 复现命令（照抄即可，一条一条跑）

```powershell
# 命令 1：找闲置名单 / 盘点产物到底在哪（不许猜路径）
Get-ChildItem -Path . -Recurse -File -Include *.md,*.json,*.csv,*.jsonl -ErrorAction SilentlyContinue |
  Where-Object { $_.FullName -notmatch 'vault|secrets|node_modules|\.git' } |
  Select-String -Pattern '闲置|idle|待派|unassigned' -List |
  Select-Object Path, LineNumber, Line | Format-Table -AutoSize

# 命令 2：最近任务派发/驳回流水（谁接了活、谁被驳回过）
Get-ChildItem -Path team -Recurse -File -Include *.jsonl,*.log -ErrorAction SilentlyContinue |
  Where-Object { $_.FullName -notmatch 'vault|secrets' } |
  Sort-Object LastWriteTime -Descending | Select-Object -First 40 FullName,Length,LastWriteTime |
  Format-Table -AutoSize

# 命令 3：各成员最近一次产出（journal / 站会 / 日报）
Get-ChildItem -Path docs,team -Recurse -File -Include *.md -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending | Select-Object -First 30 FullName,LastWriteTime |
  Format-Table -AutoSize

# 命令 4：花名册字段（id / 岗位 / 权限）
python -c "import json,pathlib;p=pathlib.Path('team/roster.json');print(p.exists());d=json.loads(p.read_text(encoding='utf-8')) if p.exists() else {};print(type(d), list(d)[:10] if isinstance(d,dict) else len(d))"
