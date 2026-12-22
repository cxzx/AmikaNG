# AmikaNG 运行时准备脚本（兼容旧命令）
# 0.4.0 起所有环境检测与安装统一由 `python -m amika_ng setup` 负责（whisper.cpp、ASR 模型、
# 默认 GGUF 模型、pip 依赖、llama.cpp 绑定、配置复制）。这里只是转发：
#
#   powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1 -HighModel
#
# 说明：-HighModel 在统一命令里对应 --all（同时会装高精度模型、python-docx、默认 GGUF 模型）。
param(
    [switch]$HighModel,
    [switch]$SkipWhisper,
    [switch]$SkipModel,
    [string]$PipIndex = ""
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$argsList = @("-m", "amika_ng", "setup", "--skip-pip")
if ($HighModel) { $argsList += "--all" }
if ($SkipModel) { $argsList += "--skip-model" }
if ($PipIndex) { $argsList += @("--pip-index", $PipIndex) }
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { $py = Get-Command py -ErrorAction SilentlyContinue }
if (-not $py) { throw "未找到 Python，请先安装 Python 3.10+ 或直接运行 AmikaNG-Setup.exe 安装程序。" }
Write-Host ("调用统一环境自举: " + $py.Source + " " + ($argsList -join " "))
& $py.Source @argsList
exit $LASTEXITCODE