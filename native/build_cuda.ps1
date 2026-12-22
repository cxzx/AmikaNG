# AmikaNG CUDA 算子一键编译脚本
#
# 编译 native/amika_ops.cu -> runtime/native/amika_ops_cuda.dll（针对本机 N 卡，默认 sm_61 = GTX 1050）
# 说明：
#   * 便携 nvcc（CUDA 12.6）已随项目工具链内置在 build\tools\cuda-env，无需向宿主机安装 CUDA Toolkit。
#   * nvcc 在 Windows 上编译 host 代码必须使用 MSVC（Visual Studio Build Tools，含 cl.exe）。
#     本机未安装 VS Build Tools 时会给出明确提示并退出，不会静默失败。
#   * 编译成功后会把 cudart64_12.dll（运行时依赖）一并复制到 runtime\native。
#
# 用法：
#   pwsh -NoProfile -File native\build_cuda.ps1
#   pwsh -NoProfile -File native\build_cuda.ps1 -Arch "sm_61"   # 多架构可用逗号分隔，如 "sm_61,sm_70"
param(
    [string]$Arch = "sm_61"
)

$ErrorActionPreference = "Stop"
$proj  = Split-Path -Parent $PSScriptRoot
$nvcc  = Join-Path $proj "build\tools\cuda-env\Library\bin\nvcc.exe"
$cudartDll = Join-Path $proj "build\tools\cuda-env\Library\bin\cudart64_12.dll"
$src   = Join-Path $proj "native\amika_ops.cu"
$out   = Join-Path $proj "runtime\native\amika_ops_cuda.dll"

function Fail([string]$m) { Write-Host "[CUDA] $m" -ForegroundColor Red; exit 1 }

Write-Host "[CUDA] 1/3 检查便携 nvcc ..." -ForegroundColor Cyan
if (-not (Test-Path $nvcc)) {
    Fail "未找到便携 nvcc：$nvcc。请先在项目根执行便携 CUDA 工具链安装（conda 装入 build\tools\cuda-env）。"
}
& $nvcc --version 2>&1 | Select-Object -First 1 | ForEach-Object { Write-Host "  $_" }

Write-Host "[CUDA] 2/3 检查 MSVC host 编译器 (cl.exe) ..." -ForegroundColor Cyan
$cl = $null
$vswhere = Get-Command vswhere.exe -ErrorAction SilentlyContinue
if (-not $vswhere) { $vswhere = Join-Path $proj "build\tools\cuda-env\Library\bin\vswhere.exe" }
if (Test-Path $vswhere) {
    $vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath 2>$null
    if ($vs) {
        $cand = Get-ChildItem (Join-Path $vs "VC\Tools\MSVC") -Recurse -Filter cl.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match 'Hostx64\\x64\\cl\.exe$' } | Sort-Object FullName -Descending | Select-Object -First 1
        if ($cand) { $cl = $cand.FullName }
    }
}
if (-not $cl) { $cl = Get-Command cl.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source }

if (-not $cl) {
    Fail @"
未找到 MSVC 编译器 cl.exe。
CUDA 的 nvcc 在 Windows 上必须用 MSVC 编译 host 代码（这是 NVIDIA 的硬性要求，MSVC C++ 头文件受微软许可约束，无法便携内置）。
请先安装 Visual Studio 2022 Build Tools（勾选「使用 C++ 的桌面开发」，含 MSVC v143 工具集）：
  winget install Microsoft.VisualStudio.2022.BuildTools --override "--add Microsoft.VisualStudio.Workload.VCTools --passive --wait"
装好后重跑本脚本即可一键编译。
"@
}
Write-Host "  cl.exe: $cl"

Write-Host "[CUDA] 3/3 编译 $src -> $out" -ForegroundColor Cyan
$archArgs = @("-arch=$Arch")
& $nvcc -O3 -shared @archArgs -o $out $src
if ($LASTEXITCODE -ne 0) { Fail "nvcc 编译失败（exit=$LASTEXITCODE）。" }

if (Test-Path $cudartDll) {
    Copy-Item $cudartDll (Join-Path $proj "runtime\native\cudart64_12.dll") -Force
    Write-Host "  cudart64_12.dll 已复制到 runtime\native"
}

$mb = [math]::Round((Get-Item $out).Length / 1MB, 2)
Write-Host ""
Write-Host "完成：$out ($mb MB)" -ForegroundColor Green
Write-Host "验证：python -c \"import ctypes; d=ctypes.CDLL(r'$out'); print(d.amika_cuda_relu_f32)\"" -ForegroundColor DarkGray
Write-Host "运行依赖：NVIDIA 驱动（本机 GTX 1050 可用）+ cudart64_12.dll（已随包复制）。" -ForegroundColor DarkGray
