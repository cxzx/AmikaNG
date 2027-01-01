# DUTY-20270102-ninghui｜凝辉岗位探针巡检（git_dirty）

## 0. 冲突声明与证据口径（L0 规则 3/5）
- L1 前段：「本轮探针：git_dirty（参数：无）。必须执行本轮探针并贴真实输出」；「用 [[read:]]/[[grep:]]/[[shell:]] 查真实文件」。
- L1 末段「纯模型推理服务」：「本次只做一次推理……不要写 [[read:]]/[[shell:]]/[[grep:]] 等工具标签，不要多轮往返。直接一次给出最终交付」。
- 处理：两段同属 L1 互相矛盾，按末段更具体的「单次推理、禁止工具标签」执行。因此**本轮未真实运行 git_dirty**，不引用历史 DUTY 报告充当本轮证据；所有探针结果标「未验证·待执行」。
- 证据等级：本文除已注入源码片段外均为 **C（未验证推断/命令未跑）**，不得据此判定任何仓库 PASS 或 FAIL。

## 1. 岗位使命
让每个视觉资产有来源、有规范、有一致性、有版本、有评测。
本轮轮岗重点技能（来源：系统注入岗位技能卡，标注源自「多模态大模型、Transformer详解」）：**表情口型资产规范**——表情、口型按事件标签与帧序列组织，和文本/语音时间轴对齐；验收口径为「标签统一、时序对齐；极端情绪不穿帮」。附带技能「资产评测与检索」要求有评分、版本记录与可检索索引。

岗位技能卡源码核对状态（部分已验证）：
- 已注入 `team/role_skills.py` 前 11000 字：含文件头、`SOURCES`（S17=Transformer详解、S20=多模态大模型）、`GENERAL` 4 项通用底座，以及 PROFILES 中 moyan / mingshu / qinglan / songjian / yunchi / bailu / changeng（截断）的条目；**该片段内未出现 `"ninghui"` 键，后半段未提供，是否已登记凝辉条目：未验证·待核实**。
- 注：团队事实库提示「任何修复先修复可执行校验」，本轮受纯推理约束未改代码。

## 2. 检查范围
git_dirty 探针覆盖 6 个仓（出处：已注入探针源码 `team/outbox/DUTY_20270101_tanyuan_r1/team/probes/git_dirty.py` 的 `REPOS` 列表）：
1. `D:\AmikaNG`（主库/总入口/文档与运行数据）
2. `D:\AmikaRepos\AmikaCore`（公共核心）
3. `D:\AmikaRepos\AmikaQinglong`（青龙模型）
4. `D:\AmikaRepos\AmikaTeam`（团队模型）
5. `D:\AmikaRepos\AmikaAssistant`（龙女助手，立绘/口型前端最可能所在仓，归属推断·未验证）
6. `D:\AmikaRepos\AmikaDSH`（DSH 版）

职责相关取证目标（表情口型事件与资产，均未验证）：
- 主库 `amika_ng/interaction/expression.py` 是否存在及类签名（事实库标「待核实」）。
- `docs/visual/lip-sync-events.md`（事实库摘录称其含「viseme 序列必须无缝覆盖整段语音」）。
- 资产库中的表情/口型事件表、帧序列清单与提示词/参数台账。

## 3. 证据（区分已实测 / 推断 / 未验证）
### 3.1 已实测（仅指本轮已注入只读文本，非本轮命令执行）
- 探针源码 `git_dirty.py`（已注入全文 2040 字）：
  - `check(repo)` 执行 `git -C <repo> status --porcelain`，超时 60s；`returncode != 0` 或异常时 `pass=False` 并记 `error`；空行列表时 `pass=True`。
  - `main()` 支持 `--json`；任一仓 FAIL 或异常返回退出码 1，全 PASS 返回 0。注释明确「空列表/全失败都不许当通过」。
  - **注意路径**：该文件位于 `team/outbox/DUTY_20270101_tanyuan_r1/team/probes/git_dirty.py`，属历史任务 outbox 快照路径；主仓工作路径 `team/probes/git_dirty.py` 是否存在：**未验证**。
- `role_skills.py` 片段行号级事实：`SOURCES` 定义 S17、S20；`GENERAL` 含「事实核查与幻觉分型」（证据级 A=有路径/命令/日志，B=有数字没出处，C=裸断言）。本文探针结论因无真实命令输出，按该口径自评为 C 级，不作事实断言。

### 3.2 本轮探针输出（未验证·待执行，非真实输出）
拟执行命令（工作目录 `C:\Users\Terry\DoubaoWork\AmikaTest`，解释器按团队规范用 Python311）：
```text
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py --json
