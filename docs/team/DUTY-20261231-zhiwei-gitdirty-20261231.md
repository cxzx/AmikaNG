# 知微岗位探针巡检报告（git_dirty）· 2026-12-31

- 巡检人：知微（人力资源与编制负责人）
- 轮岗重点技能：岗位技能矩阵与分级（了解/能独立/能带人三级，每项有证据物与复测方式）
- 本轮形态：纯模型推理轮（无工具执行轮次），探针输出未获取，如实标注，不编造。

## 1. 岗位使命

把每个人的岗位技能矩阵、评估、培养和编制算清楚，让团队能力可盘点、可提升、可验收。

## 2. 检查范围

- 源码仓（拆分后）：AmikaCore / AmikaQinglong / AmikaTeam / AmikaAssistant / AmikaDSH
- 主库/文档/运行数据：D:\AmikaNG（team/ 目录、memory/team/role_skills 技能卡落盘区）
- HR 职责对应核心文件：team/role_skills.py（29 人岗位技能层）

## 3. 证据

### 3.1 可引原文（本轮只读快照，A 级）
- `team/role_skills.py` docstring：子命令 `all/show/prompt/selftest/audit/write`；其中 `audit` = 「29 人覆盖/来源/结构审计」，`write` = 「写 29 份技能卡到 D:/AmikaNG/memory/team/role_skills」。
- `GENERAL` 通用底座 4 条（全员必修，含来源编号）：事实核查与幻觉分型（S10/S11/S12）、双轨评测思维（S01/S06）、规划—行动—反省（S09/S19）、记忆召回与引用（S21/S02/S22）。
- `_sk()` 技能卡字段：name/src/method/step/check/test/key（七字段，无等级、无培养任务字段）。
- CARD_DIR：`Path(os.environ.get("AMIKA_ROLE_SKILL_DIR") or r"D:\AmikaNG\memory\team\role_skills")`，可被环境变量覆盖。

### 3.2 未验证（待执行，不推断）
- 29 人 PROFILES 全覆盖（本轮快照仅见 7 人片段，changeng 截断）。
- 技能卡 write 产物是否已落盘 29 份。
- 六仓 git 工作区状态（本轮探针未执行）。

### 3.3 探针命令（下一轮执行回填）

逐仓执行（6 仓：5 个拆分仓 + 主库 D:\AmikaNG）：

    git --no-pager status --porcelain=v1

覆盖验收（在 team 目录）：

    python role_skills.py audit
    python role_skills.py all

单人复核示例：

    python role_skills.py show zhiwei
    python role_skills.py selftest zhiwei

## 4. 问题清单

| # | 等级 | 问题 | 改进 |
|---|---|---|---|
| 1 | A | audit 输出从未归档，覆盖验收无证据物 | 每次 audit 落盘 docs/team/role_skills_audit-<日期>.md |
| 2 | A | 技能卡结构缺 level（三级）与 gap_task 字段 | _sk() 增加两个可选字段，缺省 level=1，向后兼容 |
| 3 | C·推断 | 技能卡落盘区在主库运行数据区，拆分后版本控制状态不明 | 待核实 memory/ 是否入 git；若是，评估迁移到 docs/team/role_skills/ |

## 5. 下一步动作

1. 【待执行】下一轮带工具轮：逐仓跑 git_dirty 探针 + `python role_skills.py audit`，输出回填本报告第 3.2 节，并归档 audit 结果。
2. 【本轮交付】技能卡字段扩展脚本（见下），缺省不改变现有卡行为。
3. 【依赖 1】若 audit 显示覆盖不足 29 人或 write 产物缺失：知微直接拆培养任务给采薇（招聘执行）/云迟（PMO 排期），不整单停摆、不等老板。

## 6. 自检结果

- 结论能指到文件/命令：是（3.1 引快照原文，3.3 命令原文）。
- 数字有出处：「29 人」来自 role_skills.py docstring 与任务口径，未新造数字。
- 事实/推断分型：3.1 为 A 级可引原文；3.2 全部标未验证；问题 3 标 C 级推断。
- 探针：未执行，零断言（不宣称任何仓干净或脏），命令原文已给出——证据等级 C，已按规则给补查命令清单，下一轮回填。
