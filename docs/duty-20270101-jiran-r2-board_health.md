# DUTY-20270101-jiran-r2 · 计然（CFO）岗位探针巡检报告（board_health + 预算均摊与告警）

## 一、岗位使命
把每一笔钱、每一度算力、每一份收入算清楚，只认凭证，不靠感觉。本轮聚焦技能「预算均摊与告警」：按剩余天数和余额算每日额度，设告警线/硬停线，周/月对账，凭证归档。

## 二、检查范围
- 仓库拆分（2026-12-28）后按职责取证：财务/成本/预算资料在主库 D:\AmikaNG（docs/、team/、运行数据、usage_config.json）；算力用量相关代码在各拆分仓（AmikaCore / AmikaQinglong / AmikaTeam / AmikaAssistant / AmikaDSH）。
- 本轮探针：board_health（参数：无）。
- 岗位技能口径：`team/role_skills.py`（C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py，L1 已注入前 11000 字为已读证据；jiran 完整技能卡全文未注入，标「待核实」，可用 `python role_skills.py show jiran` 复核）。

## 三、探针执行情况（如实说明）
本轮为纯模型推理、一轮交付，调度器未回贴探针真实输出。按团队事实库口径，命令原文照贴、输出不编造：
