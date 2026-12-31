# 【薪火｜科研工程师（论文复现与实验）】board_health 岗位探针巡检

任务：`DUTY-20270101-xinhui-r2`

## 岗位使命

薪火负责论文复现与实验：使用可复现的实验脚手架、单变量对照、消融设计和偏差归因台账判断训练结论是否成立。本轮按训练稳定性与显存优化巡检：显存不足时先降精度、启用梯度检查点、采用小 batch 累积；再考虑蒸馏或量化减规模，不临时购买算力。验收口径是训练在预算内稳定，并保留峰值显存与降档记录。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能命令：`python role_skills.py show xinhui`
- 本轮探针：`board_health`
- 探针参数：无
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主入口与兼容层：`D:\AmikaNG`

## 证据

本轮未引用历史 DUTY 巡检报告、standup 或旧探针结论。

### 岗位技能卡读取尝试

执行：

```text
python role_skills.py show xinhui
