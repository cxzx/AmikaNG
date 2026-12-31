# DUTY-20270101-lizhun｜立准岗位探针巡检（git_dirty）报告

署名：立准（科研方法学研究员（可验证性与复现设计））
日期：2027-01-01
轮岗重点技能：样本量与统计口径（role_skills.py show lizhun 中对应技能卡）

## 一、岗位使命
给每条科研结论配可验证的复现设计、统计口径与失败判据，让「可验证」不是口号；巡检的产出必须是可复核的证据链，不是一句「健康」。

## 二、检查范围
- 目标仓（2026-12-28 拆分后）：D:\AmikaRepos\AmikaCore、D:\AmikaRepos\AmikaQinglong、D:\AmikaRepos\AmikaTeam、D:\AmikaRepos\AmikaAssistant、D:\AmikaRepos\AmikaDSH、D:\AmikaNG（主库/兼容层）。
- 本轮探针：git_dirty（参数：无）——检查各仓工作区是否有未提交改动。
- 岗位技能卡来源：team/role_skills.py（调度器已注入只读快照，clean-room，S01–S29）。

## 三、探针执行情况（如实说明）
本轮调度器限定「纯模型推理、禁止 [[read:]]/[[shell:]] 等工具标签」，探针无法在本轮真实执行。
按团队事实库既定口径：命令原文照贴，输出标「未验证·待执行」，不编造输出，不引用历史 DUTY 报告充当证据。

探针命令（每仓一次，共 6 次）：
