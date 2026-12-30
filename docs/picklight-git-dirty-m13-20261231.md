# 拾光岗位巡检：git_dirty（DUTY-20261231-m13）

## 岗位使命

负责桌面应用集成、打包、签名、安装器、自动更新和端侧性能，确保断网、端口占用或模型不可用时界面仍可运行，并给出明确提示。

## 检查范围

- 岗位卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的 `m13`
- 本轮重点：主进程、界面、子进程、端口、配置和日志边界
- 降级标准：断网、端口占用、模型挂掉时界面可用且提示明确
- 本轮探针：`git_dirty`，无参数
- 目标仓：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`、兼容层及运行目录 `D:\AmikaNG`

## 真实证据

本轮未得到仓库工作区状态，原因是命令执行通道拒绝启动。

实际执行命令：

```powershell
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest'
@(
  'D:\AmikaRepos\AmikaCore',
  'D:\AmikaRepos\AmikaQinglong',
  'D:\AmikaRepos\AmikaTeam',
  'D:\AmikaRepos\AmikaAssistant',
  'D:\AmikaRepos\AmikaDSH',
  'D:\AmikaNG'
) | ForEach-Object {
  if (Test-Path $_) {
    Write-Output "== $_ =="
    git -C $_ status --porcelain=v1 --branch 2>&1
  } else {
    Write-Output "== $_ =="
    Write-Output 'NOT_FOUND'
  }
}
