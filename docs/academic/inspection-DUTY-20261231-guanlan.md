# 岗位巡检报告｜观澜（学术研究负责人）
任务编号：DUTY-20261231-guanlan｜优先级 3｜探针：git_dirty（参数：无）
日期：2026-12-31

## 一、岗位使命
基于 team/role_skills.py 中通用底座与本岗位职责（文献检索与筛选轮岗重点），
让学术产出可检索、可复现、可溯源：每条结论带出处（标题/作者/年份/DOI/URL），
检索过程每步有数量记录，纳入排除标准事先写定。

## 二、检查范围
1. 轮岗重点技能：文献检索与筛选（关键词/引文扩展检索 → 去重 → 按纳入排除标准筛选 → 记录每步数量）。
2. 本轮探针：git_dirty。
3. 仓库职责定位（2026-12-28 拆分后）：
   - 公共核心 D:\AmikaRepos\AmikaCore
   - 青龙模型 D:\AmikaRepos\AmikaQinglong
   - 团队模型 D:\AmikaRepos\AmikaTeam
   - 龙女助手 D:\AmikaRepos\AmikaAssistant
   - DSH 版 D:\AmikaRepos\AmikaDSH
   - D:\AmikaNG：主库/总入口/兼容层/运行数据与文档目录，不再是唯一源码仓。

## 三、证据
### 3.1 探针 git_dirty【未验证·本轮未实测】
本轮为纯推理交付，调度器未回贴探针真实输出。按 L0 规则 5 与诚实原则，
不引用历史 DUTY 报告充当证据，也不编造输出。
复现命令（下轮执行并贴原始输出）：
```bash
git -C D:\AmikaNG status --porcelain
git -C D:\AmikaRepos\AmikaCore status --porcelain
git -C D:\AmikaRepos\AmikaTeam status --porcelain
