# 长庚岗位巡检：git_dirty

## 岗位使命
以真实 Git 工作区状态为证据，检查拆分仓库是否存在未提交、未跟踪或误改；巡检重点为数据、推理、运营分层下的 API 奋约，包括输入输出、错误码、超时、重试和幂等语义。

## 检查范围
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 中的 `changeng` 技能
- 工作区目标：
  - `D:\AmikaRepos\AmikaCore`
  - `D:\AmikaRepos\AmikaQinglong`
  - `D:\AmikaRepos\AmikaTeam`
  - `D:\AmikaRepos\AmikaAssistant`
  - `D:\AmikaRepos\AmikaDSH`
  - `D:\AmikaNG`
- 本轮探针：`git_dirty`，参数：无

## 探针与真实证据
执行意图：

```text
git status --porcelain=v1
