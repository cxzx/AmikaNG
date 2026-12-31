# DUTY-20270101-zhushan｜铸山 git_dirty 岗位巡检

## 岗位使命

铸山负责发版裁决、交付质量否决。本轮以回滚与灰度演练为巡检重点：发布前备份、保留旧版、准备回滚脚本与健康检查；先小范围灰度，确认通过判据后再全量。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，成员 `zhushan`
- 本轮探针：`git_dirty`，参数：无
- 职责仓：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`
- 主入口及兼容层：`D:\AmikaNG`
- 本轮证据口径：只采用实时 shell/文件输出，不引用历史 DUTY、standup 或旧结论充当证据

## 证据

### 岗位技能口径

本轮资料明确要求：

- 回滚命令实际演练过
- 灰度存在通过/回滚判据
- 发布前执行备份或保留旧版
- 回滚脚本与健康检查可用
- 先小范围灰度，再全量

证据来源：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`（本任务所提供只读快照）。具体行号：待核实。

### git_dirty 实时探针

实时探针未能执行。实际工具原文：

```text
Permission denied because no interactive user response was available.
Retry in an interactive session so the user can approve it, or try an alternative that does not require this permission.
