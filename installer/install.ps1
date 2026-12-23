#requires -Version 5.1
<#
AmikaNG one-line installer for Windows.
Usage:
  iwr https://raw.githubusercontent.com/cxzx/AmikaNG/main/installer/install.ps1 -UseBasicParsing | iex
  .\install.ps1 -Prefix "$env:LOCALAPPDATA\AmikaNG" -DryRun
  .\install.ps1 -Uninstall
#>
[CmdletBinding()]
param(
    [string]$Prefix = $(if ($env:AMIKA_PREFIX) { $env:AMIKA_PREFIX } else { Join-Path $env:LOCALAPPDATA 'AmikaNG' }),
    [string]$Version = 'main',
    [string]$FromDir = '',
    [string]$Wheel = '',
    [string]$Python = 'python',
    [switch]$DryRun,
    [switch]$Uninstall,
    [switch]$NoPath,
    [switch]$NoVenv,
    [switch]$WithDeps
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}

function Write-Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text)   { Write-Host "  [ok] $Text" -ForegroundColor Green }
function Write-Warn2([string]$Text){ Write-Host "  [warn] $Text" -ForegroundColor Yellow }

$AppDir = Join-Path $Prefix 'app'
$VenvDir = Join-Path $Prefix 'venv'
$BinDir = Join-Path $Prefix 'bin'
$Shim = Join-Path $BinDir 'amika-ng.cmd'

if ($DryRun) {
    Write-Host 'AmikaNG installation plan (dry run, nothing will be changed)'
    Write-Host "  install root : $Prefix"
    Write-Host "  source       : $(if ($Wheel) { $Wheel } elseif ($FromDir) { $FromDir } else { "https://github.com/cxzx/AmikaNG/archive/refs/heads/$Version.zip" })"
    Write-Host '  steps        : download/copy source -> venv -> pip install -> amika-ng shim -> deploy doctor'
    Write-Host "  python       : $Python"
    exit 0
}

function Remove-UserPathEntry([string]$Dir) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    if ($null -eq $key) { return }
    try {
        $old = [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
        $parts = @($old -split ';' | Where-Object { $_ -and ($_ -ne $Dir) })
        $key.SetValue('Path', ($parts -join ';'), [Microsoft.Win32.RegistryValueKind]::ExpandString)
    } finally { $key.Close() }
}

if ($Uninstall) {
    Write-Step "Uninstalling AmikaNG from $Prefix"
    foreach ($p in @($VenvDir, $AppDir, $BinDir)) {
        if (Test-Path -LiteralPath $p) {
            Remove-Item -LiteralPath $p -Recurse -Force
            Write-Ok "removed $p"
        }
    }
    if (-not $NoPath) { try { Remove-UserPathEntry $BinDir } catch { Write-Warn2 "could not update PATH: $_" } }
    Write-Ok 'uninstall finished (user data outside the install root is kept)'
    exit 0
}

Write-Step 'Checking Python'
$pyExe = $Python
try { $pyExe = (Get-Command $Python -ErrorAction Stop).Source } catch {
    throw "Python 3.9+ was not found in PATH. Install Python from https://www.python.org/downloads/ and retry."
}
$verText = & $pyExe -c "import sys; print('%d.%d.%d' % sys.version_info[:3])"
$verParts = $verText.Trim().Split('.')
if ([int]$verParts[0] -lt 3 -or ([int]$verParts[0] -eq 3 -and [int]$verParts[1] -lt 9)) {
    throw "Python 3.9+ is required, found $verText"
}
Write-Ok "Python $verText ($pyExe)"

Write-Step 'Preparing source'
New-Item -ItemType Directory -Force -Path $Prefix | Out-Null
if (Test-Path -LiteralPath $AppDir) { Remove-Item -LiteralPath $AppDir -Recurse -Force }
if ($Wheel) {
    if (-not (Test-Path -LiteralPath $Wheel)) { throw "Wheel not found: $Wheel" }
} else {
    if ($FromDir) {
        if (-not (Test-Path -LiteralPath $FromDir)) { throw "Source directory not found: $FromDir" }
        Copy-Item -LiteralPath $FromDir -Destination $AppDir -Recurse -Force
        $gitDir = Join-Path $AppDir '.git'
        if (Test-Path -LiteralPath $gitDir) { Remove-Item -LiteralPath $gitDir -Recurse -Force }
        Write-Ok "copied source from $FromDir"
    } else {
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("amika-" + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $tmp | Out-Null
        $zip = Join-Path $tmp 'amika.zip'
        $url = if ($Version -eq 'main') { 'https://github.com/cxzx/AmikaNG/archive/refs/heads/main.zip' } else { "https://github.com/cxzx/AmikaNG/archive/refs/tags/$Version.zip" }
        Write-Host "  downloading $url"
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
        $root = Get-ChildItem -LiteralPath $tmp -Directory | Select-Object -First 1
        if ($null -eq $root) { throw 'downloaded archive was empty' }
        Move-Item -LiteralPath $root.FullName -Destination $AppDir
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
        Write-Ok "downloaded $Version"
    }
}

Write-Step 'Installing into isolated environment'
if ($NoVenv) {
    $targetPy = $pyExe
} else {
    if (Test-Path -LiteralPath $VenvDir) { Remove-Item -LiteralPath $VenvDir -Recurse -Force }
    & $pyExe -m venv $VenvDir
    $targetPy = Join-Path $VenvDir 'Scripts\python.exe'
    Write-Ok "venv created at $VenvDir"
}
$installTarget = if ($Wheel) { $Wheel } else { $AppDir }
$pipArgs = @('-m', 'pip', 'install', '--no-warn-script-location', '--disable-pip-version-check')
if (-not $WithDeps) { $pipArgs += '--no-deps' }
$pipArgs += $installTarget
& $targetPy @pipArgs
if ($LASTEXITCODE -ne 0) { throw "pip install failed with exit code $LASTEXITCODE" }
Write-Ok 'AmikaNG package installed'

Write-Step 'Creating launcher'
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
@(
    '@echo off',
    "`"$targetPy`" -m amika_ng %*"
) | Set-Content -LiteralPath $Shim -Encoding ASCII
Write-Ok $Shim

if (-not $NoPath) {
    try {
        $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
        if ($null -ne $key) {
            $old = [string]$key.GetValue('Path', '', 'DoNotExpandEnvironmentNames')
            $parts = @($old -split ';' | Where-Object { $_ })
            if ($parts -notcontains $BinDir) {
                $new = (($parts + $BinDir) -join ';')
                $key.SetValue('Path', $new, [Microsoft.Win32.RegistryValueKind]::ExpandString)
                Write-Ok "added $BinDir to user PATH (open a new terminal to use it)"
            }
            $key.Close()
        }
    } catch { Write-Warn2 "could not update user PATH: $_" }
}

Write-Step 'Health check'
try {
    & $Shim deploy doctor
    if ($LASTEXITCODE -ne 0) { Write-Warn2 'deploy doctor reported issues; run: amika-ng doctor' }
} catch { Write-Warn2 "health check skipped: $_" }

Write-Host ''
Write-Host 'AmikaNG is installed.' -ForegroundColor Green
Write-Host "  command : `"$Shim`""
Write-Host "  hub     : `"$Shim`" run"
Write-Host "  deploy  : `"$Shim`" deploy doctor"
Write-Host "  docs    : https://github.com/cxzx/AmikaNG"