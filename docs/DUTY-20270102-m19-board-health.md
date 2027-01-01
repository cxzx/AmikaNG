# 听澜｜board_health 岗位巡检

巡检编号：DUTY-20270102-m19-r2
巡检日期：2027-01-02
探针：board_health（参数：无）

## 岗位使命

负责本地长期记忆检索、向量/关键词混合检索、上下文压缩、检索评测与去重。
本轮按“检索评测与去重”执行：命中率、MRR、忠实度、延迟、重复与过期记忆清理、版本对齐。

岗位技能卡要求评测集包含样本与基线，重复、过期记忆必须清理。
证据来源：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，岗位卡片中已明确对应职责与验收口径。

## 棹查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 只读快照：`C:\Users\Terry\DoubaoWork\AmikaTest\tools\copilot-cli\smoke\prompt-37376-1798844799026.txt`
- split 仓：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`
- 主库/兼容层：`C:\Users\Terry\DoubaoWork\AmikaTest`、`D:\AmikaNG`

## 探针结果

本轮未取得真实 `board_health` JSON 运行结果。

已尝试执行：

```text
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest\team'
python role_skills.py show m19
