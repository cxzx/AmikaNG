# 岗位巡检报告｜board_health

- 任务：`DUTY-20261231-yanwei-r2`
- 岗位：研微（研发工程师（实验与实现））
- 轮岗重点：固定基线、单变量、多 seed、冻结集评估、均值与波动
- 巡检时间：2026-12-31
- 状态：部分阻塞；未伪造探针证据或完成结果

## 岗位使命

按照岗位技能卡对实验执行做真实巡检：

- 对照条件明确
- 固定基线和随机种子
- 一次只改变一个变量
- 使用冻结集评估
- 报告均值和波动
- 不把一次偶然结果当作提升

## 棡查范围

优先检查拆分仓职责；本轮未依据主库 `D:\AmikaNG` 的可访问性作为阻塞理由。

已核验的本地事实：

- 仓库拆分于 2026-12-28
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH：`D:\AmikaRepos\AmikaDSH`

本轮应检查的职责边界：

- 对照实验与多 seed 结果：青龙模型仓、团队模型仓或公共核心仓
- 岗位技能卡与运行探针：团队模型仓或主库兼容层
- 文档落盘：`docs/` 或 `docs/academic/`

## 探针执行证据

执行：

```text
python role_skills.py show yanwei
