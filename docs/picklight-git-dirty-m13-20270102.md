# 拾光岗位巡检：git_dirty（DUTY-20270102-m13）

## 岗位使命
负责桌面客户端与打包工程、端侧资源、打包签名、自动更新和安装升级回归，确保同源码构建产物可复现、更新失败可回退、签名和哈希可核。

## 检查范围
- 岗位技能卡：打包签名与自动更新——依赖锁定、构建可复现、安装包签名、版本号与更新清单一致、失败回滚旧版。
- 本轮探针：`git_dirty`，逐一检查主库及五个拆分仓的 `git status --porcelain`。
- 目标仓：`D:\AmikaNG`、`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`。

## 证据

### 已实测
本轮实际探针执行尝试：

```text
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest'; python team\probes\git_dirty.py --json
