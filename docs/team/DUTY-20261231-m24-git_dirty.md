# 问渠岗位巡检｜git_dirty｜DUTY-20261231-m24

## 岗位使命
- 岗位：评测与数据标注负责人。
- 本轮重点：冻结集构建与防泄露。
- 检查标准：冻结集有版本、维度分布、泄露审计报告，且不被训练污染。
- 本轮探针：`git_dirty`（参数：无）。

## 检查范围
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库/兼容层/运行数据：`D:\AmikaNG`
- 当前工作区：`C:\Users\Terry\DoubaoWork\AmikaTest`

本轮不引用历史巡检报告充当证据。

## 真实证据
技能卡命令：

```text
python C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show m24
