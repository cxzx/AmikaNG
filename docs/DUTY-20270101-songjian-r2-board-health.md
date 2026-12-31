# DUTY-20270101-songjian-r2｜松间岗位探针巡检（board_health）

## 一、岗位使命
让知识库进得去、查得到、答得准、引得到原文；文档不前后打架。
本轮轮岗重点技能：**技术文档结构与版本一致**——文档按「结论 / 依据 / 待定项」组织；同一事实只保留一个权威源，配置、示例、命令同步更新。
检查标准：读者不用追问；文档里的路径/命令/参数与代码一致；旧说法有废弃标记。

## 二、指令冲突声明
L1 前段要求「必须执行 board_health 探针并贴真实输出、可用 [[shell:]] 取证」；L1 末段限定「纯模型推理服务：只做一次推理，不要写工具标签」。
两者不可同时满足，按团队事实库既定口径处理：探针命令原文照贴、输出标「未验证·待执行」，不编造输出，不引用历史 DUTY/standup 记录（含 12-31、01-01 各次）充当本轮证据。

## 三、检查范围（按 2026-12-28 拆分口径）
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库/总入口/文档：`D:\AmikaNG`（不再是唯一源码仓）

## 四、探针（board_health，参数无）
```text
# 在仓库根执行；输出「未验证·待执行」，本报告不编造探针结果
python team/role_skills.py audit
python team/role_skills.py show songjian
