# DUTY-20261231-songjian-r2｜松间岗位巡检（board_health）

## 岗位使命

让知识库进得去、查得到、答得准、引得到原文；文档与事实口径保持一致。

## 检查范围

- 岗位：松间（文档与知识库负责人）
- 轮岗技能：RAG 引用与忠实度
- 检查标准：每条关键结论可回点原文，无出处回答比例为 0
- 本轮探针：`board_health`，参数：无
- 目标仓：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`、`D:\AmikaNG`

本轮只按职责取证，不把 `D:\AmikaNG` 当作唯一源码依据。

## 结论

**已实测：本轮无法启动本地探针执行。**尝试运行松间技能卡命令时，运行时在启动本地 Shell 前返回权限拒绝，因此不能提供伪造的 `board_health` 看板输出，也不能据此判断看板健康状态。

冲突说明：任务要求“必须执行探针并贴真实输出”，但本轮运行时没有向本地 Shell/仓库读写工具授予交互权限。按事实核查规则，探针状态只写为“未实测”，不写成失败、成功或健康。

## 真实探针证据

尝试的技能卡命令：

```text
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest\team'
python role_skills.py show songjian
