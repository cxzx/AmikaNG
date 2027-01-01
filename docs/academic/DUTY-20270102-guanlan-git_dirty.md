# DUTY-20270102-guanlan：观澜岗位探针巡检（git_dirty）

## 结论

本轮 `git_dirty` **未实测**，六个仓的 PASS/FAIL 均为**未验证**。原因是本任务末段【纯模型推理服务】明确要求「只做一次推理」「不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签」，与 L1 前段「必须执行本轮探针并贴真实输出」冲突；按团队事实库既定冲突口径，执行末段更具体的单次推理约束，不伪造探针输出。

本轮可确认的是静态口径：已注入快照中的探针会依次检查 `D:\AmikaNG` 与五个拆分仓，任一仓失败即返回退出码 1。该结论证据等级为 **A（调度器注入的真实文件快照）**，不等于本轮工作区状态已验证。

## 岗位使命

观澜负责学术选题与证据分级，使命是把文献检索、事实核查、证据分级和结构化综述连接到可验证的自研路线：每条结论指回一手出处，区分已实测、推断与未验证，不用文献堆砌或历史报告替代本轮证据。

本轮轮岗重点为「综述结构化写作」：按主题聚类、时间线、方法对比、共识/争议/空白组织材料，并将空白转成可验证研究问题。本巡检不属于文献综述正文，因此仅将该标准用于组织证据、冲突与空白，不虚构图表或文献结论。

## 检查范围

按 2026-12-28 仓库拆分口径，检查对象应为：

1. `D:\AmikaNG`：主库、总入口、兼容层、运行数据与文档目录。
2. `D:\AmikaRepos\AmikaCore`：公共核心。
3. `D:\AmikaRepos\AmikaQinglong`：青龙模型。
4. `D:\AmikaRepos\AmikaTeam`：团队模型。
5. `D:\AmikaRepos\AmikaAssistant`：龙女助手。
6. `D:\AmikaRepos\AmikaDSH`：DSH 版。

静态检查文件：

- 岗位技能定义：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 本次快照提供的探针文件：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`

尚未核验的实时项目：

- `python role_skills.py show guanlan` 的本轮真实输出：未验证。
- 上述六个仓本轮 `git status --porcelain` 输出：未验证。
- 仓库内正式路径 `team/probes/git_dirty.py` 是否存在、内容是否与快照一致：未验证。

## 证据

### E1：岗位技能卡静态证据（A，快照已注入；命令未执行）

文件：`team/role_skills.py`

快照可确认：

- 模块 docstring 给出命令行入口：`python role_skills.py show <id>`。
- `GENERAL` 首项「事实核查与幻觉分型」要求按 A/B/C 分级：A=有路径/命令/日志，B=有数字没出处，C=裸断言；无出处标「推测」。
- 同模块明确：`GENERAL` 是「全队通用底座」，不因岗位不同而免修。

本轮限制：快照只给出 `role_skills.py` 前 11000 字，未展示 `guanlan` 的 `PROFILES` 条目。因此，观澜专属技能卡的完整原文、技能数量和 `show guanlan` 真实输出均标为**待核实/未验证**，不能仅凭任务提示词宣称已执行该命令。

### E2：探针实现静态证据（A，快照已注入；未代表运行结果）

文件：`team/outbox/DUTY_20270101_tanyuan_r1/team/probes/git_dirty.py`

关键口径：

- L16–L23：`REPOS` 固定列出六个仓，路径与本轮拆分范围一致。
- L26–L40：`check(repo)` 执行 `git -C <repo> status --porcelain`；非空行为 `dirty`，空列表且返回码为 0 时 `pass=True`；命令异常或返回码非零时 `pass=False`，不静默通过。
- L47–L58：默认输出逐仓打印 `[PASS]`/`[FAIL]`、错误与脏文件；`--json` 输出 JSON；最后仅在 `all(r["pass"] for r in results)` 时返回 0，否则返回 1。

探针通过线（来自该文件 docstring）：每个仓 `git status --porcelain` 输出为空即 PASS；非空即 FAIL 并列出脏文件。

### E3：本轮动态证据

| 项目 | 应执行命令 | 本轮真实输出 | 状态 |
|---|---|---|---|
| 观澜技能卡 | `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show guanlan` | 未执行（单次推理约束） | 未验证 |
| git_dirty 探针 | `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py --json` | 未执行（单次推理约束） | 未验证 |

以上两条是**待执行命令原文**，不是已运行记录，也没有任何 PASS/FAIL 结论。

## 问题清单

### P1：本轮探针未真实执行，不能形成岗位巡检的动态证据

- 证据等级：A（指令冲突与本轮行为可直接确认）。
- 位置：L1 前段要求执行探针；L1 末段【纯模型推理服务】禁止 `[[shell:]]` 等标签。
- 影响：若把静态实现或 L4 历史记录写成本轮输出，会违反「不得把历史巡检报告、推断值或示例值冒充本轮真实输出」。
- 状态：已实测本轮未调用工具；六仓工作区状态未验证。

### P2：当前快照中的探针路径位于历史 outbox，正式运行入口未核实

- 证据等级：A（路径来自已注入文件头）；正式入口是否存在为未验证。
- 文件路径：`team/outbox/DUTY_20270101_tanyuan_r1/team/probes/git_dirty.py`。
- 问题：路径含 `outbox/DUTY_20270101_tanyuan_r1`，属于另一任务（tanyuan）的历史交付目录。直接把它当长期公共探针入口，可能随 outbox 清理、分支差异或任务目录变化而不可复用。
- 边界：不能据此断言正式 `team/probes/git_dirty.py` 不存在；该点标为未验证。

### P3：六仓串行、每仓 60 秒超时，最坏等待时间与调度器单条命令上限存在张力

- 证据等级：A（静态代码事实）+ 推断（对调度器实际超时行为的影响）。
- 位置：上述探针文件 L16–L23（六个串行检查对象）、L29–L32（`subprocess.run(..., timeout=60)`）、L47（列表推导逐个执行 `check`）。
- 推断：若多个仓同时卡住直到超时，串行总等待可能接近六个超时周期之和；任务说明给单条 `[[shell:]]` 上限为 240 秒，可能在外层先超时，拿不到末尾仓库结果。
- 注意：这是基于静态参数的风险推断，不是本轮已发生的超时；本轮未运行探针。

## 下一步动作

### 最小可执行动作（下轮允许工具后立即做）

1. 先核实正式探针入口，不修改任何仓工作区：

   `[[shell:Test-Path C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\git_dirty.py; if (Test-Path C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\git_dirty.py) { Get-FileHash C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\git_dirty.py }]]`

2. 在同一非推理约束轮次执行技能卡与探针，保留完整 stdout、stderr 和退出码：

   `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show guanlan`

   `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py --json`

3. 若确认正式 `team/probes/git_dirty.py` 存在，再比对两个文件哈希，并优先运行正式入口。报告中逐仓贴 `--json` 原始结果，不用「整体干净」概括未展示的仓库。

4. 最小代码改进候选（需另开 code 任务并补测试，本轮不改代码）：将六仓检查改为有上限的并发执行或显式缩短单仓超时，同时保持返回码语义与 `--json` schema 不变。验收测试至少覆盖：单仓非零返回码、超时、脏文件、空列表不得误当通过。当前不直接改探针，因为本轮只允许文档落盘，且未核验正式源码路径。

## 自检结果

| 检查项 | 结果 | 说明 |
|---|---|---|
| 结论是否区分已实测/推断/未验证 | 通过 | 静态代码事实标 A；超时总等待标推断；六仓状态标未验证 |
| 是否冒充本轮探针输出 | 未发生 | 明确列出待执行命令，未编造 stdout/stderr/退出码 |
| 引用是否能指回快照文件 | 通过 | `role_skills.py` 与快照内 `git_dirty.py` 均给出路径和静态口径 |
| 是否引用历史 DUTY 报告充当证据 | 未引用 | L4 历史内容未用于证明本轮仓库状态 |
| 综述结构化技能验收 | 部分适用 | 已按共识口径/冲突/证据空白组织；本巡检没有足够材料做文献方法对比，不虚构 |
| 证据等级 | A（静态）/ C（动态结论不成立，故不写成结论） | 本轮动态巡检证据缺失，不能宣称巡检通过 |
| 风险 | 已说明 | 最大风险是把「探针实现如此」误读成「六个仓现在清洁」；其次是把历史 outbox 路径固化为正式入口 |
