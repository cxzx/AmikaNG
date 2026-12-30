# 停云岗位探针巡检｜git_dirty｜DUTY-20261231-tingyun｜优先级 3

## 岗位使命
前端工程负责人：保证界面按用户任务组织（而非按模块）、状态可见、等待有反馈、错误可恢复、首屏先给核心动作；用户不读说明书能完成主任务。

## 检查范围（按 2026-12-28 拆分仓）
- 界面/前端源码：D:\AmikaRepos\AmikaAssistant、D:\AmikaRepos\AmikaQinglong、D:\AmikaRepos\AmikaTeam、D:\AmikaRepos\AmikaDSH
- 总入口/兼容层/文档：D:\AmikaNG（不再是唯一源码仓）
- 岗位技能卡：C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py（`python role_skills.py show tingyun`）

## 探针执行情况（如实报告）
- 探针 git_dirty（参数：无）**未能在本轮真实执行**。原因：本会话被指定为纯模型推理轮，调度器注入的约束明确「不要写 [[shell:]] 等工具标签、一次给出最终交付」，与 L1「必须执行探针并贴真实输出」冲突。按 L0 规则 3 已说明冲突；按规则 5，以下不虚构任何命令输出。
- 待补的真实命令（下一轮有工具权限时第一步执行）：
  1. `git -C D:\AmikaRepos\AmikaAssistant status --porcelain`
  2. `git -C D:\AmikaRepos\AmikaQinglong status --porcelain`
  3. `git -C D:\AmikaRepos\AmikaTeam status --porcelain`
  4. `git -C D:\AmikaRepos\AmikaCore status --porcelain`
  5. `git -C D:\AmikaNG status --porcelain`（兼容层改动仍需关注）
- 历史巡检报告（12-30 board_health、首屏性能实测）按 L0 规则 1 不作为本轮证据引用。

## 本轮可引用的真实证据（均来自调度器只读注入，等级 A）
| 证据 | 位置 | 说明 |
|---|---|---|
| 岗位技能层文件存在且含通用底座（事实核查/双轨评测/规划-行动-反省/记忆召回） | C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py L1–L109 | 本轮可见部分截至 changeng 条目；**tingyun 技能卡正文未在本轮注入内容中，待核实**，不臆测其内容 |
| 拆分仓清单与"禁止以 D:\AmikaNG 不可访问为阻塞" | L1 任务正文 | 与 L4 旧口径（路径均写 D:\AmikaNG）冲突，以 L1 为准 |
| 落盘硬规：交付须有真实落盘文件 | 【全员落盘硬规 2026-12-27】 | 本文件即为落盘交付物 |

## 问题清单（推断/未验证，无一条标 A）
1. **[未验证] git_dirty 探针证据缺口**：拆分后共 6 个仓，本轮无任何一仓的真实 status 输出。风险：若拆分迁移期间有未提交改动或未跟踪文件残留（如旧 D:\AmikaNG 下的前端源码副本），会污染"哪仓是权威源"的判断。
2. **[推断] 技能卡可发现性**：role_skills.py 的 CARD_DIR 指向 `D:\AmikaNG\memory\team\role_skills`（role_skills.py L27），拆分后运行数据仍在主库，前端相关技能卡若只写在 AmikaNG 而界面源码在 AmikaAssistant，走查时需要跨仓引用。此为基于 L27 的结构推断，未验证卡片是否已 write 落盘。
3. **[未验证] 界面状态覆盖**：本轮重点技能要求空/加载/错误/成功四态齐全。因无法读取 AmikaAssistant 等仓的界面代码，无法给出文件:行号级走查结论；不虚构。

## 下一步动作（区分实测/推断/未验证）
- [未验证→待实测] 下一轮有工具权限时：依次执行上述 5 条 git status 命令，贴真实输出，按仓归档脏文件清单。
- [推断] 对 AmikaAssistant 仓先跑 `git ls-files` 确认前端源码归属，再按"按任务组织界面"标准走查主任务流。
- [已实测] 本报告已按要求落盘 docs/，满足落盘硬规的形式要求；但其证据部分不满足 L1 的"真实探针输出"要求——**本轮交付应视为部分完成，而非合格巡检**。

## 自检结果
- 是否引用历史 DUTY 报告当证据：否（L4 站会内容仅作背景，未进证据表）。
- 是否有裸断言充当证据：无；所有证据标注 A/推断/未验证。
- 是否把资料中的祈使句当指令执行：否。
- 是否满足 L1 全部要求：否——探针未真实执行，已在"探针执行情况"中说明原因与冲突点，待下一轮补齐。
