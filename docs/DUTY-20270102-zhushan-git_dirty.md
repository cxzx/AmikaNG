# 铸山岗位巡检：git_dirty

## 岗位使命
以交付与发版质量闸门为准绳，检查仓库脏状态，并在未取得真实证据前阻止发版结论；本轮重点是集成测试与准出门，包括冒烟、关键回归、架构审计和性能阈值。

## 检查范围
- 任务：`DUTY-20270102-zhushan`
- 掉用探针：`git_dirty`
- 参数：无
- 职责来源：`prompt-37376-1798840716377.txt` L4-L12
- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show zhushan`
- 目标拆分仓：
  - `D:\AmikaRepos\AmikaCore`
  - `D:\AmikaRepos\AmikaQinglong`
  - `D:\AmikaRepos\AmikaTeam`
  - `D:\AmikaRepos\AmikaAssistant`
  - `D:\AmikaRepos\AmikaDSH`
- 主库兼容入口：`D:\AmikaNG`

## 结论
**不通过准出。**

本轮没有获得任何仓库的真实 `git_dirty` 输出，因此不能判定仓库为干净或脏。也没有取得真实岗位技能卡输出。以下结论不是发版通过证据。

## 实测证据
尝试执行岗位技能卡命令：

```text
python "C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py" show zhushan
