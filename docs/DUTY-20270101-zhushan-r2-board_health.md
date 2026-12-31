# DUTY-20270101-zhushan-r2｜铸山 board_health 岗位巡检（轮岗重点：集成测试与准出门）

## 岗位使命
把研发成果变成可发布的版本：发布有清单、有回滚、有准出门、有故障归因。本轮重点验证「准出门」：发版前冒烟、关键回归、架构审计、性能阈值；不通过不发。

## 冲突声明（先行）
L1 前段要求「必须执行 board_health 探针并贴真实输出、用 [[shell:]] 取证」；末段限定「纯模型推理：只做一次推理，禁止工具标签、一次交付」。两者不可同时满足，按团队事实库既定口径：探针命令原文照贴、输出标「未验证·待执行」，不编造探针输出，不引用历史 DUTY/standup 记录充当本轮证据。

## 检查范围
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，成员 id `zhushan`（查卡命令：`python role_skills.py show zhushan`）
- 本轮探针：`board_health`，参数：无
- 职责仓（按 2026-12-28 拆分口径）：
  - `D:\AmikaRepos\AmikaCore`（公共核心）
  - `D:\AmikaRepos\AmikaQinglong`（青龙模型）
  - `D:\AmikaRepos\AmikaTeam`（团队模型）
  - `D:\AmikaRepos\AmikaAssistant`（龙女助手）
  - `D:\AmikaRepos\AmikaDSH`（DSH 版）
  - `D:\AmikaNG`（主库/总入口/兼容层与运行数据、文档；不再是唯一源码仓）

## 证据
### 1. 本轮探针命令（照贴，未验证·待执行）
```text
python role_skills.py show zhushan          # 技能卡，未验证·待执行
python role_skills.py selftest zhushan      # 自测题与通过线，未验证·待执行
