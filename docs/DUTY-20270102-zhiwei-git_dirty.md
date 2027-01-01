# 职位巡检报告：git_dirty

## 岗位使命

把岗位技能矩阵、能力评估、学习培养、编制和效能核算清楚地盘点出来，使能力提升可诊断、可练习、可复测。

本轮按“学习路径与训练闭环”取证：诊断差距、给学习材料、安排练习、反馈纠错、复测同难度新题。学习产物和复测分数是通过证据，不把“看过”当“会了”。

## 检查范围

- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能命令：`python role_skills.py show zhiwei`
- 本轮探针：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`
- 职责相关仓：`D:\AmikaNG`、`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`

## 证据

### 岗位技能与探针口径

- 岗位技能卡要求使用 `python role_skills.py show zhiwei` 查看完整技能卡。
- 技能卡要求学习闭环包括：诊断差距、定练习任务、交产物、反馈纠错、复测同难度新题。
- 验收标准要求学习有产物与复测分数，不把“看过”当“会了”。

探针脚本的真实口径如下：

- 对六个仓逐一执行 `git -C <repo> status --porcelain`。
- 无输出且退出码为 0 判定 PASS。
- 有脏文件、命令失败或执行错误判定 FAIL。
- 任一仓失败或出错，整体退出码为 1。

证据等级：

- 岗位技能卡快照：A，已看到文件路径和口径摘录。
- 探针脚本：A，已定位到完整只读快照。
- 技能卡真实运行输出：C，未验证。
- 本轮真实 `git_dirty` 输出：C，未验证。

### 本轮执行失败证据

真实工具回贴：

```text
Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or try an alternative that does not require this permission.
