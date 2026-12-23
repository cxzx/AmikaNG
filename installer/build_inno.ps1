#requires -Version 5.1
<#
Build the modern Inno Setup installer for AmikaNG.
Prerequisites: Inno Setup 6 (iscc.exe) and a prepared payload under dist\inno-payload.

Usage:
  powershell -ExecutionPolicy Bypass -File installer\build_inno.ps1
  powershell -ExecutionPolicy Bypass -File installer\build_inno.ps1 -SkipPayload
#>
[CmdletBinding()]
param(
    [switch]$SkipPayload,
    [string]$Iscc = ''
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$payloadRoot = Join-Path $root 'dist\inno-payload'
$appDst = Join-Path $payloadRoot 'app'

if (-not $SkipPayload) {
    Write-Host '==> Preparing inno payload'
    if (Test-Path -LiteralPath $payloadRoot) { Remove-Item -LiteralPath $payloadRoot -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $appDst | Out-Null
    $copyItems = @('amika_ng', 'README.md', 'LICENSE', 'pyproject.toml', 'config.example.json', 'docs')
    foreach ($item in $copyItems) {
        $src = Join-Path $root $item
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $appDst $item) -Recurse -Force
        }
    }
    $runtimeSrc = Join-Path $root 'runtime'
    if (Test-Path -LiteralPath $runtimeSrc) {
        Copy-Item -LiteralPath $runtimeSrc -Destination (Join-Path $payloadRoot 'runtime') -Recurse -Force
    }
    if (Test-Path -LiteralPath (Join-Path $root 'python')) {
        Copy-Item -LiteralPath (Join-Path $root 'python') -Destination (Join-Path $payloadRoot 'python') -Recurse -Force
    }
    $launcher = Join-Path $root 'AmikaNG.cmd'
    if (Test-Path -LiteralPath $launcher) { Copy-Item -LiteralPath $launcher -Destination (Join-Path $payloadRoot 'AmikaNG.cmd') -Force }
}

if (-not $Iscc) {
    $candidates = @(
        (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue),
        'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
        'C:\Program Files\Inno Setup 6\ISCC.exe'
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
    $Iscc = $candidates | Select-Object -First 1
}
if (-not $Iscc) {
    Write-Host 'Inno Setup (ISCC.exe) was not found.' -ForegroundColor Yellow
    Write-Host 'Install Inno Setup 6 from https://jrsoftware.org/isdl.php, then rerun this script.'
    exit 2
}

$iss = Join-Path $PSScriptRoot 'AmikaNG.Setup.iss'
Write-Host "==> Compiling $iss"
& $Iscc $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC failed with exit code $LASTEXITCODE" }
Write-Host "==> Installer written to $(Join-Path $root 'dist')" -ForegroundColor Green