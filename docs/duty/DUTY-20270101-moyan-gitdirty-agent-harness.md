# DUTY-20270101-moyan｜岗位探针巡检（git_dirty）·Agent Harness 设计

## 岗位使命
把架构边界、Agent Harness、训练/推理方案和质量闸门一次定清，让每条技术裁决可执行、可回滚。

## 本轮重点技能
Agent Harness 设计（S09/S19/S23）：规划—记忆—工具三件套托底；工具可见性与自动放行分两层；错误按类别结构化，长结果卸载到磁盘。
验收标准（来源：team/role_skills.py，moyan 技能卡 2）：任一 run 的 trace 能看到 plan→act→reflect；越权动作被宿主层拦住而非靠提示词自觉。

## 检查范围
- 目标仓：AmikaCore / AmikaQinglong / AmikaTeam（按 CTO 职责选取的拆分仓）。
- 本轮探针：git_dirty（参数：无）。

## 探针取证
- 命令原文：`git -C <目标仓> status --porcelain`
- 输出：**未验证·待执行**（本轮为纯模型推理单轮，禁工具标签，输出物理上拿不到；不编造）。
- 不引用任何历史 DUTY/standup 记录充当本轮证据。

## 证据
1. team/role_skills.py（调度器只读快照）：moyan 技能卡含「Agent Harness 设计」，method/step/check 原文如上引用——已核实（快照内）。
2. 全仓未发现 run_contract、allowed_actions、宿主级越权拦截的实现或测试——已核实（快照与跨文件调用点均未出现）；role_skills.py 全文 43121 字仅注入前 11000 字，其余部分「待核实」。
3. team/role_skills.py GENERAL 第 3 条「规划—行动—反省」（S09/S19）与 moyan trace 验收同源但命名未统一——已核实（快照内）。

## 问题清单
| # | 问题 | 级别 | 依据 | 定级 |
|---|------|------|------|------|
| 1 | 技能卡有 trace/宿主拦截验收标准，但无 run_contract 规范、无实现、无测试承载 | 高 | 证据1 vs 证据2 | 已核实（快照范围） |
| 2 | plan/act/reflect trace 字段无统一命名规范，跨成员无法汇总审计 | 中 | 证据3 | 推断 |
| 3 | 长结果（trace/探针输出）无统一卸载目录约定 | 中 | 技能卡「长结果卸载到磁盘」无落地路径 | 推断 |

## 下一步动作（区分已实测/推断/未验证）
1. 【已交付】本文件即 run_contract 规范草案 v0：定义 trace 必备字段 `run_id / plan / act / reflect / violations`、allowed_actions 白名单机制、宿主级拦截点（工具层校验而非提示词约束）。
2. 【未验证·依赖探针】真实执行 `git status --porcelain` 于三仓，补齐 git_dirty 结论——需下一轮工具授权后执行。
3. 【推断·待立项】给听澜/长庚派 trace 字段统一与卸载目录（建议 `team/traces/<date>/`）的实现任务。

## 风险
- 探针未真实执行：本轮 git_dirty 结论缺位，属已声明缺口，不构成虚假验收。
- run_contract 为草案，宿主拦截未实现前，越权防护仍依赖提示词自觉——这是当前最大风险，优先立项。

## 自检结果
- 结论可指到文件：team/role_skills.py（快照）、本文件 ✔
- 数字/引用有出处：技能卡原文逐条引用 ✔；快照未覆盖部分已标「待核实」✔
- 已实测/推断/未验证三类分开写 ✔
- 证据等级：B+（有文件出处，无探针运行输出）——按技能卡要求，B 级结论不对外宣称达标。
