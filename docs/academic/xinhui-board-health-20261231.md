# 【薪火｜科研工程师】board_health 岗位探针巡检

任务：DUTY-20261231-xinhui-r2（优先级 3）

## 岗位使命

以论文复现与实验岗位能力执行真实巡检：对照与消融设计要求单变量改变、控制其他变量、多 seed 复现，并报告均值、方差与样本量；验收标准是能说明提升来自哪个变量，且有方差与对照。

## 棩查范围

- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 本轮探针：`board_health`，参数：无
- 目标职责仓：公共核心 `D:\AmikaRepos\AmikaCore`、青龙模型 `D:\AmikaRepos\AmikaQinglong`、团队模型 `D:\AmikaRepos\AmikaTeam`、龙女助手 `D:\AmikaRepos\AmikaAssistant`、DSH 版 `D:\AmikaRepos\AmikaDSH`
- 主库定位：`D:\AmikaNG` 仅为主库、总入口、兼容层与运行数据、文档目录，不作为唯一源码依据

## 证据

### 岗位技能卡入口

任务资料明确要求执行：

`python role_skills.py show xinhui`

该命令在 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的命令行说明中列明（任务附件摘录第 17-24 行）。

### 本轮真实探针尝试

读取岗位技能卡、执行探针和访问工作区时，运行工具返回：

```text
Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or try an alternative that does not require this permission.
