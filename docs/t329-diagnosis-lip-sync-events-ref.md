# T329 诊断｜文档引用的文件不存在：`visual\lip-sync-events.md`

> 状态：诊断交付（降级裁决，2027-01-01，墨岩）。本文不改源码，只给根因、证据、最小修复方案与验证步骤。

## 1. 结论（先行）

- 源文档 `docs/duty-20270101-ninghui-r2-board_health.md` 引用了 `visual\lip-sync-events.md`，该相对路径对应仓库根下 `visual/` 目录，仓库中不存在（待核实：本轮无文件系统访问，结论基于调度器回滚原因原文）。
- 调度器回滚原因（真实证据，来自任务单）：「只允许改 ('amika_ng', 'experiments', 'scripts', 'tests', 'docs', 'team', 'os', 'outbox') 下的文件，拒绝：visual/lip-sync-events.md」。即缺失是双重的：路径本身不存在，且该位置不在允许写入的白名单内。
- 最小修复：不在仓库根新建 `visual/`，而是把规范正文落盘到白名单内的 `docs/visual/lip-sync-events.md`，并把源文档中的引用路径由 `visual\lip-sync-events.md` 改为 `docs/visual/lip-sync-events.md`（一行改动）。

## 2. 证据

| # | 证据 | 类型 | 说明 |
|---|------|------|------|
| 1 | 调度器回滚原因：`拒绝：visual/lip-sync-events.md` | 已实测（任务单原文） | 白名单不含仓库根 `visual/` |
| 2 | 源文档引用：`来源 docs\duty-20270101-ninghui-r2-board_health.md`，任务单 L1 明确引用缺失文件为 `visual\lip-sync-events.md` | 已实测（任务单原文） | 引用路径与白名单冲突 |
| 3 | `Test-Path visual/lip-sync-events.md`、`Test-Path docs/visual/lip-sync-events.md` | 未验证·待执行 | 本轮为纯模型推理单轮，禁工具标签，输出物理上拿不到；命令原文照贴，不编造输出。下一轮可用 `[[shell:Test-Path docs/visual/lip-sync-events.md]]` 回贴真实 stdout 作为 A 级证据 |

## 3. 根因分析

1. 引用路径使用了仓库根相对路径（`visual\...`），而项目的文档规范目录是 `docs/`；二者口径不一致。
2. 落盘白名单校验是硬约束（调度器逐文件校验），任何写到 `visual/` 的文件块会触发整批回滚——此前 3 次落盘失败中「拒绝：visual/lip-sync-events.md」即此原因。
3. 引用先行于落盘：源文档先写了引用，规范正文从未在白名单目录落盘，形成悬空引用。

## 4. 最小修复方案（不改源码，2 个文件、≤3 处改动）

1. 新建 `docs/visual/lip-sync-events.md`：口型/表情事件时间轴规范正文，内容覆盖事实库已定口径——
   - viseme 序列全覆盖：首事件 `t_start = 0`，相邻事件无缝隙不重叠（`events[i].t_end == events[i+1].t_start`）；
   - expression / action 事件可叠加在 viseme 之上，同一 kind 内不得重叠；
   - 情绪切换必须发生在 viseme 边界，违例报 `MID_PHONEME_EMOTION`；
   - 渲染端必须能渲染全部枚举。
   （注：该文件在上一轮已按此口径交付过一次 `docs/visual/lip-sync-events.md`，若已落盘则本步改为核对内容一致，不重复写。此点标注「未验证·待核实」。）
2. 修改 `docs/duty-20270101-ninghui-r2-board_health.md`：将引用 `visual\lip-sync-events.md` 改为 `docs/visual/lip-sync-events.md`（仅此一行，不夹带其他改动）。

## 5. 验证步骤（下一轮执行并回贴真实输出）

1. `Test-Path docs/visual/lip-sync-events.md` → 预期 `True`（真实输出未验证·待执行）。
2. `Select-String -Path docs/duty-20270101-ninghui-r2-board_health.md -Pattern 'lip-sync-events'` → 预期不再出现根路径引用（真实输出未验证·待执行）。
3. `git diff --stat` → 预期仅 2 个文件（真实输出未验证·待执行）。

## 6. 风险与回滚

- 风险：若规范正文上一轮已落盘且内容与本文第 4 节口径不一致，直接复用会引入双版本。回滚方式：git revert 涉及的 2 个文件提交即可，无数据风险。
- 风险：白名单校验由调度器执行，本文档仅写入 `docs/`，在允许目录内，预期可通过校验（推断，未验证）。

## 7. 自查

- 结论可指到证据（回滚原因原文、任务单原文）；数字无新增计算。
- 已实测 / 推断 / 未验证已逐条标注；`Test-Path` 输出未编造。
- 改动面：本文档 1 个文件，均在 `docs/` 白名单内。
