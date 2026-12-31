# DUTY-20261231-zhushan｜铸山岗位探针巡检（board_health）

## 岗位使命

把研发成果变成可发布的版本，发布具备备份、灰度、回滚、健康检查和准出门门槛。

本轮轮岗重点是“回滚与灰度演练”：

- 发布前备份或保留旧版
- 准备回滚脚本与健康检查
- 先小范围灰度，再全量
- 回滚命令实际演练过
- 灰度存在通过判据和回滚判据

## 检查范围

- 岗位：铸山（开发负责人（交付与发版））
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位卡命令：`python role_skills.py show zhushan`
- 探针：`board_health`
- 探针参数：无
- 目标仓：
  - `D:\AmikaRepos\AmikaCore`
  - `D:\AmikaRepos\AmikaQinglong`
  - `D:\AmikaRepos\AmikaTeam`
  - `D:\AmikaRepos\AmikaAssistant`
  - `D:\AmikaRepos\AmikaDSH`

本轮未读取或复用历史 DUTY巡检报告作为证据。

## 探针结论

**结果：未能取得真实 `board_health` 输出；巡检判定为未实测，不判定通过。**

本轮尝试运行角色技能卡和仓库取证时，实际工具统一返回：

```text
Permission denied because no interactive user response was available
