# DUTY-20270102-lizhun｜立准岗位探针巡检（git_dirty）

署名：立准（科研方法学研究员（可验证性与复现设计））  
任务日期：2027-01-02  
本轮技能：验收指标与准出——指标要有定义、数据来源、冻结集、防泄露与失败判据；指标口径变更要版本化。

## 一、岗位使命

给每条科研结论配可验证的复现设计、统计口径与失败判据。对 `git_dirty` 巡检而言，合格交付不是一句「仓库健康」，而是可复核的：命令原文、退出码、stdout/stderr、仓库 HEAD、探针版本、逐仓判定和失败原因。

本轮结论：**`git_dirty` 当前不能判为 PASS；运行结果未验证。** 已从调度器注入的探针源码快照核对指标实现，发现口径版本信息不足、测量结果可能被报告落盘自身污染、探针执行路径不唯一三项问题。

## 二、检查范围

探针静态范围以其源码 `REPOS` 为准，共 6 个目录（出处：探针快照第 17–24 行）：

1. `D:\AmikaNG`
2. `D:\AmikaRepos\AmikaCore`
3. `D:\AmikaRepos\AmikaQinglong`
4. `D:\AmikaRepos\AmikaTeam`
5. `D:\AmikaRepos\AmikaAssistant`
6. `D:\AmikaRepos\AmikaDSH`

职责取证边界：本轮只核对调度器提供的 `role_skills.py` 首部快照与 `git_dirty.py` 完整快照；未把历史 DUTY 报告、站会记录或他人结论当作本轮探针输出。

## 三、证据

### 3.1 本轮探针与技能卡执行状态

L1 前段要求「必须执行本轮探针并贴真实输出」，后段「纯模型推理服务」又明确「只做一次推理」「不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签」。本报告按后段单次推理约束执行，因此以下命令仅列出、未在本轮运行：

```powershell
# 在 C:\Users\Terry\DoubaoWork\AmikaTest\team 目录执行
python role_skills.py show lizhun

# 在 C:\Users\Terry\DoubaoWork\AmikaTest 目录执行
python team/probes/git_dirty.py
python team/probes/git_dirty.py --json
