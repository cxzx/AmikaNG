# DUTY-20270102-yanzhou 砚舟岗位探针巡检报告（git_dirty）

## 0. 结论与指令冲突说明

- **结论**：本轮**不能判定** `git_dirty` 通过或失败。原因是 L1 同时包含「必须执行本轮探针并贴真实输出」与末段【纯模型推理服务】「本次只做一次推理……不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签」。本报告按团队事实库既定冲突处理口径，服从末段单次推理约束，**未执行探针、未执行 `role_skills.py show yanzhou`，不编造任何命令输出，也不引用历史 DUTY 巡检报告充当本轮证据**。
- **可核实的静态证据**：调度器本轮注入了两份真实文件快照：探针脚本全文（2040 字，来源路径位于 outbox）与 `team/role_skills.py` 前 11000 字。下文行号仅引用这两份已注入快照中能逐行核对的内容；未贴出的部分一律标「待核实」。
- **岗位检查结论**：`git_dirty` 只能回答「六个仓库的 Git 工作区是否干净」，**不能回答**本轮轮岗技能「指令数据筛选与自举」的核心验收——通过率、去重后类别分布、低质/重复样本是否被挡在训练外。即使探针全 PASS，也不能推出语料可进训练集。

## 1. 岗位使命

- 岗位使命：让语料干净、配比合理、指令可用、训练集不泄露，数据账算得清（来源：L1 岗位技能卡注入）。
- 本轮轮岗重点技能：**指令数据筛选与自举**——高质量、多样、统一助手口吻的指令优先于堆量；用种子池自举新任务，去重后再过滤。
- 本轮验收口径（来源：L1 任务原文）：
  1. 通过率与去重后类别分布有数；
  2. 低质/重复样本被挡在训练外。
- 通用底座要求：事实分型与出处核查、独立/端到端双轨评测、规划—行动—反省、记忆召回带原文（来源：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 快照 `GENERAL` 列表及 L1 通用底座注入）。

## 2. 检查范围

按 2026-12-28 仓库拆分口径，本轮 `git_dirty` 探针脚本声明的检查范围为 6 个仓库（证据：探针快照 `REPOS`，第 17–24 行）：

1. `D:\AmikaNG`（主库/总入口/兼容层与运行数据、文档目录）
2. `D:\AmikaRepos\AmikaCore`（公共核心）
3. `D:\AmikaRepos\AmikaQinglong`（青龙模型；模型与训练源码优先取证仓）
4. `D:\AmikaRepos\AmikaTeam`（团队模型）
5. `D:\AmikaRepos\AmikaAssistant`（龙女助手）
6. `D:\AmikaRepos\AmikaDSH`（DSH 版）

职责相关检查项：
- 仓库工作区清洁度（`git_dirty` 探针）；
- 岗位技能卡中「指令数据筛选与自举」的可执行口径（`team/role_skills.py` 的 `yanzhou` 段未包含在本轮前 11000 字快照内，**待核实**）；
- 指令语料的过滤通过率、去重后类别分布、低质/重复拦截证据（本轮未提供数据集路径与统计输出，**未验证**）。

## 3. 证据

### 3.1 本轮探针执行状态与待执行命令

证据等级：**未验证·待执行**（不是 PASS，也不是 FAIL）。

待在工作目录 `C:\Users\Terry\DoubaoWork\AmikaTest` 执行的命令原文：

```bat
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py --json
