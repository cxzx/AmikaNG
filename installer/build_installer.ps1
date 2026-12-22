<#
.SYNOPSIS
  构建 AmikaNG 单文件 EXE 安装程序：AmikaNG-Setup-<版本>.exe

.DESCRIPTION
  0.5 原生高性能算子编译/保留到 runtime\native；0.6 将统一清单内全部 Python 依赖包只安装到程序目录 runtime\pydeps（不写宿主机 site-packages）
  1. 按排除规则把项目源码打成 payload\AmikaNG.zip（不含 runtime/models/data/output 等）
  1.5 把内置融合运行时（runtime/pydeps 全部依赖包、runtime/native、runtime/asr）打成 payload\runtime.zip
  2. 复制 Python 3.11.9 64 位官方安装器作为缺 Python 时的静默安装载荷（可选）
  3. 用 Pillow 生成图标
  4. 用 PyInstaller onefile 打包 installer\amika_installer.py，输出到项目上级目录

.EXAMPLE
  pwsh -File installer\build_installer.ps1
  pwsh -File installer\build_installer.ps1 -PythonInstaller "C:\Users\Terry\Downloads\python-3.11.9-amd64.exe"
#>
param(
    [string]$Python = "py -3.11",
    [string]$PythonInstaller = "C:\Users\Terry\Downloads\python-3.11.9-amd64.exe",
    [string]$PipIndex = "https://mirrors.huaweicloud.com/repository/pypi/simple/",
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
$proj = Split-Path -Parent $PSScriptRoot
$build = Join-Path $proj "build\installer"
$payload = Join-Path $build "payload"
$version = (Select-String -Path (Join-Path $proj "amika_ng\__init__.py") -Pattern '__version__\s*=\s*"([^"]+)"').Matches[0].Groups[1].Value
$exeName = "AmikaNG-Setup-$version"
if (-not $OutputDir) { $OutputDir = Split-Path -Parent $proj }
$pyArgs = $Python -split "\s+"
function Invoke-Py {
    param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest)
    $exe = $pyArgs[0]
    $prefix = @()
    if ($pyArgs.Length -gt 1) { $prefix = $pyArgs[1..($pyArgs.Length - 1)] }
    & $exe @prefix @Rest
    if ($LASTEXITCODE -ne 0) { throw "命令失败（exit=$LASTEXITCODE）：$exe $($prefix -join ' ') $($Rest -join ' ')" }
}

Write-Host "== AmikaNG $version 安装程序构建 =="
Write-Host "项目目录: $proj"

# 打包前预检：自研 NumPy 主核心 / 多模态 / 视觉工具箱可导入且 CLI 可用
Write-Host "== 预检：自研 NumPy 主核心工具箱 =="
Invoke-Py (Join-Path $proj "scripts\verify_selfmodel_toolbox.py")

# 清理旧构建目录（保留 build\tools 中已下载的便携编译器）
if (Test-Path $build) {
    Get-ChildItem -LiteralPath $build -Force | Where-Object { $_.Name -ne "tools" } | Remove-Item -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $payload | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $proj "runtime\native") | Out-Null

# ---------- 0.5) 原生高性能算子（自研 C++ CPU ABI；缺失编译器时保留已有 DLL） ----------
$nativeSrc = Join-Path $proj "native\amika_ops.cpp"
$nativeDll = Join-Path $proj "runtime\native\amika_ops.dll"
$needBuild = -not (Test-Path -LiteralPath $nativeDll)
if (-not $needBuild) {
    $needBuild = (Get-Item -LiteralPath $nativeSrc).LastWriteTimeUtc -gt (Get-Item -LiteralPath $nativeDll).LastWriteTimeUtc
}
if ($needBuild) {
    $zigExe = Join-Path $build "tools\ziglang\zig.exe"
    $compiled = $false
    if (Test-Path -LiteralPath $zigExe) {
        Write-Host "编译原生算子: $zigExe"
        & $zigExe c++ -O3 -shared -target x86_64-windows-gnu $nativeSrc -o $nativeDll
        if ($LASTEXITCODE -eq 0) { $compiled = $true }
    }
    if (-not $compiled) {
        foreach ($cc in @("g++", "clang++", "cl")) {
            $cmd = Get-Command $cc -ErrorAction SilentlyContinue
            if (-not $cmd) { continue }
            Write-Host "编译原生算子: $($cmd.Source)"
            if ($cc -eq "cl") {
                & $cmd.Source /nologo /O2 /LD /std:c++17 $nativeSrc /Fe:$nativeDll
            } else {
                & $cmd.Source -O3 -shared -std=c++17 $nativeSrc -o $nativeDll
            }
            if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $nativeDll)) { $compiled = $true; break }
        }
    }
    if (-not $compiled) {
        if (Test-Path -LiteralPath $nativeDll) {
            Write-Warning "未找到 C++ 编译器，沿用已有 runtime/native/amika_ops.dll"
        } else {
            Write-Warning "未找到 C++ 编译器且没有预编译 amika_ops.dll：安装后原生算子将回退 NumPy/ndarray"
        }
    }
}
if (Test-Path -LiteralPath $nativeDll) {
    Get-ChildItem -LiteralPath (Join-Path $proj "runtime\native") -Force | Where-Object { @(".lib", ".pdb") -contains $_.Extension.ToLowerInvariant() } | Remove-Item -Force -ErrorAction SilentlyContinue
    Write-Host "原生算子: runtime/native/amika_ops.dll ($([math]::Round((Get-Item -LiteralPath $nativeDll).Length / 1KB, 1)) KB)"
} else {
    Write-Warning "安装包将只包含原生源码与 NumPy/ndarray 主核回退"
}

# ---------- 0.6) 运行时依赖包统一收编到程序目录 runtime/pydeps（不写宿主机） ----------
Write-Host "== 收编运行时依赖包（只安装到程序目录 runtime/pydeps） =="
Invoke-Py (Join-Path $proj "scripts\ensure_runtime_deps.py") `
    "--target" (Join-Path $proj "runtime\pydeps") `
    "--index-url" $PipIndex
if ($LASTEXITCODE -ne 0) { throw "运行时依赖收编失败" }

# ---------- 1) 生成 payload\AmikaNG.zip ----------
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zipPath = Join-Path $payload "AmikaNG.zip"
$excludeDirs = @("runtime", "data", "output", "__pycache__", "samples", ".git", ".venv", "venv", "build", "dist", "installer", ".idea", ".vscode", ".pytest_cache", ".mypy_cache")
$excludeSuffix = @(".gguf", ".bin", ".pyc", ".pyo", ".zip", ".exe", ".db", ".log", ".ico", ".dll", ".pdb")
$excludeFiles = @("config.json", "config.local.json")
$fs = [System.IO.File]::Open($zipPath, [System.IO.FileMode]::CreateNew)
$zip = New-Object System.IO.Compression.ZipArchive($fs, [System.IO.Compression.ZipArchiveMode]::Create)
$count = 0
try {
    $files = Get-ChildItem -Path $proj -Recurse -File -Force | ForEach-Object {
        $rel = $_.FullName.Substring($proj.Length + 1)
        $parts = $rel -split '[\\/]'
        if ($parts | Where-Object { $excludeDirs -contains $_ }) { return }
        if ($parts | Where-Object { $_ -like "*.egg-info" }) { return }
        if ($excludeFiles -contains $parts[-1]) { return }
        if (($excludeSuffix -contains $_.Extension.ToLowerInvariant()) -and -not (($parts -contains "amika_ng") -and ($parts -contains "assets") -and ($_.Extension.ToLowerInvariant() -eq ".bin"))) { return }
        [pscustomobject]@{ File = $_; Rel = ($rel -replace '\\', '/') }
    }
    foreach ($f in ($files | Sort-Object Rel)) {
        $entryName = "AmikaNG/" + $f.Rel
        $entry = $zip.CreateEntry($entryName, [System.IO.Compression.CompressionLevel]::Optimal)
        $out = $entry.Open()
        $in = [System.IO.File]::OpenRead($f.File.FullName)
        try { $in.CopyTo($out) } finally { $in.Dispose(); $out.Dispose() }
        $count++
    }
} finally {
    $zip.Dispose()
    $fs.Dispose()
}
Write-Host "payload zip: $zipPath ($count 文件, $([math]::Round((Get-Item $zipPath).Length / 1KB, 1)) KB)"

# ---------- 1.5) 生成 payload\runtime.zip：内置融合运行时（不进系统安装，解压即用） ----------
# 包含：runtime/pydeps（统一清单内全部 Python 依赖包：数值/ML/音频/文档/PDF/PPTX/图像/监控，只解压到程序目录）
#       自研高性能原生算子（runtime/native/amika_ops.dll）、Rust/Go 服务（native/bin）
#       runtime/asr 的 whisper.cpp 可执行文件与 Silero VAD 模型
$runtimeZip = Join-Path $payload "runtime.zip"
$runtimeItems = New-Object System.Collections.ArrayList
$pydepsDir = Join-Path $proj "runtime\pydeps"
if (Test-Path -LiteralPath $pydepsDir) {
    Get-ChildItem -LiteralPath $pydepsDir -Recurse -File -Force | Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and @('.pyc', '.pyo') -notcontains $_.Extension.ToLowerInvariant() } | ForEach-Object { [void]$runtimeItems.Add($_) }
}
$asrDir = Join-Path $proj "runtime\asr"
if (Test-Path -LiteralPath $asrDir) {
    Get-ChildItem -LiteralPath $asrDir -File -Force | Where-Object { @('.exe', '.dll') -contains $_.Extension.ToLowerInvariant() } | ForEach-Object { [void]$runtimeItems.Add($_) }
    $silero = Join-Path $asrDir "models\silero_vad.onnx"
    if (Test-Path -LiteralPath $silero) { [void]$runtimeItems.Add((Get-Item -LiteralPath $silero)) }
}
$nativeDir = Join-Path $proj "runtime\native"
if (Test-Path -LiteralPath $nativeDir) {
    Get-ChildItem -LiteralPath $nativeDir -File -Force | Where-Object { @('.dll', '.exe', '.so') -contains $_.Extension.ToLowerInvariant() } | ForEach-Object { [void]$runtimeItems.Add($_) }
}
$nativeBinDir = Join-Path $proj "native\bin"
if (Test-Path -LiteralPath $nativeBinDir) {
    Get-ChildItem -LiteralPath $nativeBinDir -File -Force | Where-Object { @('.exe', '.dll', '.so') -contains $_.Extension.ToLowerInvariant() } | ForEach-Object { [void]$runtimeItems.Add($_) }
}
$hasRuntimeZip = $false
if ($runtimeItems.Count -gt 0) {
    $fs2 = [System.IO.File]::Open($runtimeZip, [System.IO.FileMode]::Create)
    $rz = New-Object System.IO.Compression.ZipArchive($fs2, [System.IO.Compression.ZipArchiveMode]::Create)
    $rcount = 0
    try {
        foreach ($f in ($runtimeItems | Sort-Object FullName)) {
            $rel = ($f.FullName.Substring($proj.Length + 1) -replace '\\', '/')
            $entry = $rz.CreateEntry($rel, [System.IO.Compression.CompressionLevel]::Optimal)
            $out = $entry.Open()
            $in = [System.IO.File]::OpenRead($f.FullName)
            try { $in.CopyTo($out) } finally { $in.Dispose(); $out.Dispose() }
            $rcount++
        }
    } finally {
        $rz.Dispose(); $fs2.Dispose()
    }
    $hasRuntimeZip = $true
    Write-Host "runtime zip: $runtimeZip ($rcount 文件, $([math]::Round((Get-Item $runtimeZip).Length / 1MB, 1)) MB)"
} else {
    Write-Warning "未找到 runtime/pydeps 等内置运行时，runtime.zip 未生成（将依赖首次运行联网补齐）"
}

# ---------- 2) Python 安装器载荷 ----------
if ($PythonInstaller -and (Test-Path -LiteralPath $PythonInstaller)) {
    Copy-Item -LiteralPath $PythonInstaller -Destination (Join-Path $payload (Split-Path -Leaf $PythonInstaller)) -Force
    Write-Host "已内置 Python 安装器: $(Split-Path -Leaf $PythonInstaller) ($([math]::Round((Get-Item -LiteralPath $PythonInstaller).Length / 1MB, 1)) MB)"
} else {
    Write-Warning "未找到 $PythonInstaller，安装包不内置 Python 安装器（缺失 Python 时将联网下载）"
}

# ---------- 3) 图标 ----------
$ico = Join-Path $build "amika.ico"
Invoke-Py (Join-Path $PSScriptRoot "make_icon.py") $ico

# ---------- 4) PyInstaller ----------
$pyExe = $pyArgs[0]
$pyPrefix = @()
if ($pyArgs.Length -gt 1) { $pyPrefix = $pyArgs[1..($pyArgs.Length - 1)] }
& $pyExe @pyPrefix -m PyInstaller --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "安装 PyInstaller…"
    & $pyExe @pyPrefix -m pip install --disable-pip-version-check --no-input --index-url $PipIndex pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 安装失败" }
}

$work = Join-Path $build "work"
$dist = Join-Path $build "dist"
$addData = @("--add-data", "$zipPath;payload")
if ($hasRuntimeZip) { $addData += @("--add-data", "$runtimeZip;payload") }
$pyPayload = Join-Path $payload (Split-Path -Leaf $PythonInstaller)
if (Test-Path -LiteralPath $pyPayload) { $addData += @("--add-data", "$pyPayload;payload") }
$pyiArgs = @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
    "--name", $exeName, "--icon", $ico,
    "--distpath", $dist, "--workpath", $work, "--specpath", $work
) + $addData + @((Join-Path $PSScriptRoot "amika_installer.py"))
Invoke-Py @pyiArgs

$builtExe = Join-Path $dist "$exeName.exe"
if (-not (Test-Path -LiteralPath $builtExe)) { throw "PyInstaller 未产出 $builtExe" }
New-Item -ItemType Directory -Force -Path $OutputDir | Out-Null
$finalExe = Join-Path $OutputDir "$exeName.exe"
Copy-Item -LiteralPath $builtExe -Destination $finalExe -Force
Write-Host ""
Write-Host "构建完成: $finalExe ($([math]::Round((Get-Item -LiteralPath $finalExe).Length / 1MB, 1)) MB)"