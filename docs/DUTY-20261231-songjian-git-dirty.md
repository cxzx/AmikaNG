# DUTY-20261231-songjian｜松间岗位巡检（git_dirty）

## 岗位使命

让知识库进得去、查得到、答得准、引得到原文；文档保持语义一致、可检索、可回溯。

## 检查范围

- 岗位技能：知识库分块与索引
- 检查重点：语义分块、标题/来源/版本元数据、关键词与向量混合检索、块到原始文件的回溯
- 本轮探针：git_dirty
- 目标仓：AmikaCore、AmikaQinglong、AmikaTeam、AmikaAssistant、AmikaDSH、D:\AmikaNG

## 结论

**已实测：本轮巡检执行环境在启动本地命令前被权限拦截；`git_dirty` 未产出任何仓库状态，不应据此判断仓库是否干净。**

未生成、修改或删除任何文件。未声称已确认分块实现、索引状态或 Git 状态。

## 真实探针证据

尝试执行：

```text
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest\team'
python role_skills.py show songjian
