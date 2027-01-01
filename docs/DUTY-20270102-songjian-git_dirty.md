# 松间岗位巡检｜git_dirty

## 岗位使命
让知识库进得去、查得到、答得准、引得到原文；保证文档、配置、示例和命令同步且不前后打架。

## 检查范围
- 岗位技能：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的 `songjian` 技能卡
- 探针：`git_dirty`
- 检查仓：`D:\AmikaNG`、`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`

## 结论
**本轮未取得真实工作区状态。** 岗位技能命令、真实仓库状态检查和落盘均因交互授权被拒绝，不能判定仓库是否 CLEAN 或 DIRTY，也不能把旧巡检报告当作本轮证据。

## 依据

岗位技能要求文档按“结论 / 依据 / 待定项”组织，配置、示例、命令同步更新，读者不用追问；旧说法需要废弃标记。依据来自任务输入中已贴出的 `role_skills.py` 快照。

`git_dirty` 探针规则要求逐仓执行：

```text
git -C <repo> status --porcelain
