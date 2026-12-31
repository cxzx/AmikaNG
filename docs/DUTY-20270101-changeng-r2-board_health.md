# 长庚岗位探针巡检（board_health）· 本轮重点：训练/推理资源与显存管理

## 一、岗位使命
让后端服务边界清、接口稳、资源可控、故障能分类定位。本轮按「训练/推理资源与显存管理」技能卡执行：
单卡先算显存账（权重+梯度+优化器状态+激活）→ 设 batch 与梯度累积 → 开梯度检查点/混合精度 → 测峰值 → OOM 有降档路径。
验收标准：给出峰值显存数字与降档策略；任务不会因 OOM 白跑。

## 二、指令冲突声明
L1 前段要求「必须执行本轮探针并贴真实输出」，末段限定「纯模型推理：只做一次推理，禁止 [[shell:]] 等工具标签、一次交付」。
处理口径：探针命令原文照贴、输出标「未验证·待执行」；不编造探针输出；不引用历史 DUTY/standup 记录充当本轮证据。

## 三、检查范围（按拆分仓口径）
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`（调度器只读快照已注入，其中 changeng 技能卡「服务分层与 API 契约」片段可见，「训练/推理资源与显存管理」条目完整文本未在快照内，待核实）
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- 主库兼容层：`D:\AmikaNG`（运行数据/文档，非唯一源码仓）
本轮不以「无法访问 D:\AmikaNG」为阻塞。

## 四、探针（board_health）
命令原文：
