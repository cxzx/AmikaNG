# T226｜重复手工步骤诊断与最小修复方案

## 结论

本轮只交诊断方案，不改源码、不新增脚本、不新增测试文件。

可确认的重复操作是“环境准备后跑回归并留存证据”。在本轮只读快照中，至少出现了以下三类重复动作：核对验收口径、补回归用例或走查、运行最小回归并留日志。它们被不同岗位重复写入进度与后续 24 小时计划，说明团队缺少一条统一入口来串起准备、执行和留证。

环境事实可核验到仓库索引中的 `setup.bat`、`start_amika_ng.bat`、`requirements-dev.txt`；任务快照也明确说明回归测试应使用仓库根目录下的 Python 3.11 解释器执行 `python -m pytest tests/... -q`。完整操作次数、日志路径和每次耗时未随快照提供，因此精确重复次数标记为“待核实”，不补成编造数字。

## 根因

| 层次 | 当前证据 | 判定 |
|---|---|---|
| 命令入口分散 | 快照列出 `setup.bat`、`start_amika_ng.bat`、`requirements-dev.txt`，但没有单一的团队入口命令 | 环境准备和启动仍依赖人工选命令 |
| 回归动作分散 | 多个后续计划重复要求“补回归用例”“跑最小回归”“留存日志” | 回归验收缺少固定顺序和统一输出 |
| 测试入口不统一 | 快照要求使用指定 Python 3.11 路径执行 `python -m pytest tests/... -q`，但未给出仓库级包装命令 | 不同成员可能使用不同解释器或工作目录 |
| 证据不可复核 | 快照提到日志和报告，但未提供实际日志文件、校验命令、失败行或退出码 | 当前无法由快照证明一次手工流程重复了多少次 |

根因不是某个单一脚本缺失，而是团队没有把“准备环境、运行最小回归、保存验证结果”固化成一条有固定参数和固定产物位置的命令。

## 最小修复方案

只落一个 Windows 可执行入口，例如 `scripts/amika_verify.ps1`；不要同时改配置、源码或测试框架。入口只负责已存在能力的编排：

```powershell
# 建议落盘位置：scripts/amika_verify.ps1
# 目标用法：
#   .\scripts\amika_verify.ps1
# 可选参数：
#   -TestTarget tests/test_example.py
#   -NoSetup

[CmdletBinding()]
param(
    [string]$TestTarget = "tests",
    [switch]$NoSetup
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Python = "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
$LogDir = Join-Path $RepoRoot "logs\verification"

if (-not (Test-Path $Python)) {
    throw "Required interpreter not found: $Python"
}
if (-not $NoSetup) {
    & "$RepoRoot\setup.bat"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$log = Join-Path $LogDir "test-$stamp.log"

Push-Location $RepoRoot
try {
    & $Python -m pytest $TestTarget -q 2>&1 | Tee-Object -FilePath $log
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
