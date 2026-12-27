# 所有内容优先存 D 盘（2026-12-27 老板指令）

## 规则
从即刻起，所有新内容默认保存到 D 盘，C 盘只保留运行脚本、必要配置和轻量运行态。1) 统一根目录：D:\AmikaNG。2) 目录规范：团队文档 D:\AmikaNG\docs\team；学习笔记 D:\AmikaNG\docs\study；GitHub 克隆 D:\AmikaNG\repos；下载 D:\AmikaNG\downloads；交付物/产物 D:\AmikaNG\artifacts 与 D:\AmikaNG\team\out/outbox；数据集 D:\AmikaNG\datasets；实验 D:\AmikaNG\experiments；模型 D:\AmikaNG\models；日志 D:\AmikaNG\logs；临时文件 D:\AmikaNG\tmp；备份 D:\AmikaNG\backups。3) 禁止把大文件、模型、视频、图片、数据集、克隆仓库、训练产物、归档包写到 C 盘；任务单里的相对路径 docs/...、out/... 一律优先解析到 D:\AmikaNG 下。4) 安全例外：凭据/密钥（team/vault、secrets 等）仍留在 C 盘本地受限目录，绝不复制进 D:\AmikaNG 这个 git 仓库，也不进日志。5) 现有 C 盘团队文档、out、outbox 已归档一份到 D:\AmikaNG\backups\team-c-20261227；新产出不要再写 C 盘，运行中的旧服务可暂留 C 盘脚本，但输出必须切到 D 盘。6) 每次交付前自查：产物路径必须在 D:\AmikaNG 下；若发现写到了 C 盘，立即迁移到 D 盘并在结果里说明。D 盘当前剩余约 730GB，空间充足。
