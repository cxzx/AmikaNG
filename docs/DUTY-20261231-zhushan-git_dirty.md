# DUTY-20261231-zhushan｜铸山岗位探针巡检（git_dirty）

## 岗位使命

铸山负责开发交付与发版裁决，兼任发版工程和交付质量否决。本轮以发布清单完整性、制品到 commit 的可追溯性、制品校验和的可验证性为验收标准。

## 检查范围

- 岗位：铸山（开发负责人（交付与发版））
- 本轮轮岗重点：发布工程与版本节奏；版本号、变更日志、制品、环境和发布窗口统一管理。
- 本轮探针：`git_dirty`，参数：无。
- 目标仓职责：公共核心 `D:\AmikaRepos\AmikaCore`、青龙模型 `D:\AmikaRepos\AmikaQinglong`、团队模型 `D:\AmikaRepos\AmikaTeam`、龙女助手 `D:\AmikaRepos\AmikaAssistant`、DSH 版 `D:\AmikaRepos\AmikaDSH`；`D:\AmikaNG` 为主库、兼容层、运行数据和文档入口，不作为唯一源码依据。

## 证据

### 岗位技能依据

任务唯一规范要求中的轮岗技能为：

> 发布工程与版本节奏——版本号、变更日志、制品、环境、发布窗口统一管理；每次发布有唯一制品与来源提交。

检查标准：

1. 发布清单完整。
2. 每个制品能对应到来源 commit 与校验和。

### 探针执行证据

要求执行：

```text
cd C:\Users\Terry\DoubaoWork\AmikaTest\team
python .\role_skills.py show zhushan
git --no-pager status --short --branch
