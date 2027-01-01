# DUTY-20270102-bailu｜白露岗位巡检：git_dirty

**巡检人：** 白露
**巡检日期：** 2027-01-02
**优先级：** 3
**探针：** `git_dirty`
**参数：** 无

## 岗位使命

用分层测试、双轨评测和证据链守住质量，不让坏改动过关；本轮重点是幻觉与事实核查测试，即测试对无出处、冲突材料、诱导性问题的表现，并核验忠实性、事实性与拒答边界。

## 检查范围

- 岗位技能卡：白露的「幻觉与事实核查测试」方法、步骤和验收口径。
- 本轮探针实现：主库及五个拆分仓的 `git status --porcelain` 清洁检查。
- 本轮只执行 `git_dirty`，不沿用历史 DUTY 报告作为实时证据。

## 探针证据

本轮要求执行的真实命令：

```text
& 'C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe' 'C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\git_dirty.py' --json
