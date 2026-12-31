# 岗位巡检报告｜git_dirty

- 任务：DUTY-20270101-yanwei
- 岗位：研微（研发工程师（实验与实现））
- 轮岗重点技能：对照实验执行——固定基线，一次只改一个变量，多 seed 与冻结集评估，报均值和波动
- 巡检时间：2027-01-01
- 状态：探针命令未在本轮实际执行，输出全部标「未验证·待执行」

## 岗位使命
按岗位技能卡对对照实验执行做真实巡检：固定基线、单变量、多 seed、冻结集评估、报告均值与波动，不把偶然当提升。

## 指令冲突声明
L1 前段要求「执行本轮探针并贴真实输出」，末段限定「纯模型推理、禁止工具标签、一次交付」。按 L0 规则 3，本轮以「命令原文照贴 + 输出未验证」方式处理，不伪造探针结果，不引用 12-31 两次 DUTY、01-01 语料报告等历史记录充当本轮证据。

## 检查范围
按拆分仓职责取证（2026-12-28 拆分），不把「无法访问 D:\AmikaNG」当阻塞：
- 公共核心：D:\AmikaRepos\AmikaCore
- 青龙模型：D:\AmikaRepos\AmikaQinglong（对照实验主战场）
- 团队模型：D:\AmikaRepos\AmikaTeam
- 龙女助手：D:\AmikaRepos\AmikaAssistant
- DSH 版：D:\AmikaRepos\AmikaDSH

## 探针证据（git_dirty，命令原文照贴）

对五个拆分仓逐一执行：

```text
git -C D:\AmikaRepos\AmikaCore   status --porcelain -b
git -C D:\AmikaRepos\AmikaQinglong status --porcelain -b
git -C D:\AmikaRepos\AmikaTeam   status --porcelain -b
git -C D:\AmikaRepos\AmikaAssistant status --porcelain -b
git -C D:\AmikaRepos\AmikaDSH    status --porcelain -b
