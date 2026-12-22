# AmikaNG 0.16.0 - Windows 11 Microsoft Store / MSIX package builder (ASCII only, PowerShell 5.1+ / 7+)
#
# What it does:
#   1. Builds an MSIX layout folder: AppxManifest.xml + Assets\*.png + app\ (<AmikaNG.exe and its files>)
#   2. Packs it into AmikaNG-<ver>-<arch>.msix with Windows SDK makeappx.exe (if installed)
#   3. Optionally signs with signtool.exe (for sideloading / local test)
#   4. Writes an .appinstaller template (for sideloading or web distribution)
#   5. Writes store-submission.md reminders next to the output
#
# Usage:
#   pwsh -NoProfile -File packaging\windows\msix\build_msix.ps1 -AppDir "<folder containing AmikaNG.exe>"
#   pwsh -NoProfile -File packaging\windows\msix\build_msix.ps1 -AppDir "..." -Arch arm64 -Version 0.16.0
#   pwsh -NoProfile -File packaging\windows\msix\build_msix.ps1 -AppDir "..." -Sign -CertPath ".\cert.pfx" -CertPassword "pwd"
#
# Notes:
#   * Microsoft Store submission needs a Partner Center account; this script prepares the exact MSIX package
#     and manifest. Store re-signs packages uploaded via Partner Center, so -Sign is NOT needed for Store upload.
#   * For ARM64 Windows 11 devices pass -Arch arm64 and -AppDir pointing to an ARM64 build of the app.
param(
    [string]$AppDir = "",
    [string]$Version = "0.16.0",
    [ValidateSet("x64", "x86", "arm64")]
    [string]$Arch = "x64",
    [string]$OutputDir = "",
    [switch]$Sign,
    [string]$CertPath = "",
    [string]$CertPassword = "",
    [string]$MakeAppx = "",
    [string]$SignTool = ""
)

$ErrorActionPreference = "Stop"
function Write-Step($m) { Write-Host "[MSIX] $m" -ForegroundColor Cyan }
function Fail($m) { Write-Error $m; exit 1 }

$Here   = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root   = (Resolve-Path (Join-Path $Here "..\..\..")).Path
if (-not $OutputDir) { $OutputDir = Join-Path (Split-Path -Parent $Root) "" }
$Work   = Join-Path $Root "build\msix"
$Layout = Join-Path $Work "layout"
if (-not $OutputDir) { $OutputDir = Join-Path $Root "dist" }
$Dist   = $OutputDir
New-Item -ItemType Directory -Force -Path $Dist | Out-Null

# ---- 1) Version (4-part numeric for manifest)
$v4raw = ($Version.Trim() -replace '[^0-9\.]', '')
$parts = @($v4raw.Split('.') | Where-Object { $_ -ne "" })
while ($parts.Count -lt 4) { $parts += "0" }
$Version4 = ($parts[0..3] -join ".")
if ($Version4 -notmatch '^\d+\.\d+\.\d+\.\d+$') { Fail "Invalid version '$Version' (need numeric x.y.z)" }

# ---- 2) Locate the app folder that contains AmikaNG.exe
if (-not $AppDir) {
    $candidates = @(
        (Join-Path $Root "build\win-unpacked"),
        (Join-Path $Root "build\app"),
        (Join-Path $Root "dist\win-unpacked"),
        (Join-Path $env:LOCALAPPDATA "Programs\AmikaNG")
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path (Join-Path $c "AmikaNG.exe"))) { $AppDir = $c; break }
    }
}
if (-not $AppDir -or -not (Test-Path $AppDir)) {
    Fail "App folder not found. Pass -AppDir '<folder with AmikaNG.exe>'. First build the Windows app exe (PyInstaller) or install AmikaNG 0.16.0 once, then use its install folder."
}
$AppDir = (Resolve-Path $AppDir).Path
$exePath = Join-Path $AppDir "AmikaNG.exe"
if (-not (Test-Path $exePath)) {
    Fail "AmikaNG.exe not found in '$AppDir'. MSIX needs the unpacked app folder (AmikaNG.exe + _internal etc.)."
}

# ---- 3) Build layout
Write-Step "Building MSIX layout for AmikaNG $Version ($Arch) ..."
if (Test-Path $Layout) { Remove-Item -Recurse -Force $Layout }
$appDest = Join-Path $Layout "app"
$assetsDest = Join-Path $Layout "Assets"
New-Item -ItemType Directory -Force -Path $appDest, $assetsDest | Out-Null

# Copy app payload (robocopy exits 0-7 on success)
$rc = Start-Process -FilePath "robocopy.exe" -ArgumentList @("`"$AppDir`"", "`"$appDest`"", "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XD", "data", "/XF", "config.json") -Wait -PassThru -WindowStyle Hidden
if ($rc.ExitCode -ge 8) { Fail "robocopy failed with exit code $($rc.ExitCode)" }
# Make sure config.json exists (default template) so first launch has a config
if (-not (Test-Path (Join-Path $appDest "config.json"))) {
    $ex = Join-Path $appDest "config.example.json"
    if (Test-Path $ex) { Copy-Item $ex (Join-Path $appDest "config.json") -Force }
}

# Assets: generate with pure-python make_assets.py (or reuse pre-generated Assets next to this script)
$assetsSrc = Join-Path $Here "Assets"
if (Test-Path $assetsSrc) {
    Copy-Item (Join-Path $assetsSrc "*") $assetsDest -Force
} else {
    $py = $null
    foreach ($cand in @("python", "python3", (Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\python.exe"))) {
        try { & $cand -c "import sys; sys.exit(0)" 2>$null; if ($LASTEXITCODE -eq 0) { $py = $cand; break } } catch {}
    }
    if (-not $py) { Fail "Python not found to generate MSIX assets (run make_assets.py manually into packaging\windows\msix\Assets)." }
    & $py (Join-Path $Here "make_assets.py") $assetsDest | Out-Null
}
foreach ($need in @("StoreLogo.png","Square44x44Logo.png","Square71x71Logo.png","Square150x150Logo.png","Square310x310Logo.png","Wide310x150Logo.png","SplashScreen.png")) {
    if (-not (Test-Path (Join-Path $assetsDest $need))) { Fail "Missing asset $need" }
}

# Manifest from template
$tpl = Get-Content (Join-Path $Here "AppxManifest.xml") -Raw -Encoding UTF8
$manifest = $tpl.Replace("__VERSION4__", $Version4).Replace("__ARCH__", $Arch)
[System.IO.File]::WriteAllText((Join-Path $Layout "AppxManifest.xml"), $manifest, (New-Object System.Text.UTF8Encoding($false)))
Write-Step "Layout ready: $Layout"

# ---- 4) Locate makeappx.exe / signtool.exe
function Find-SdkTool([string]$name, [string]$given) {
    if ($given -and (Test-Path $given)) { return $given }
    $cmd = Get-Command $name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $kits = Join-Path ${env:ProgramFiles(x86)} "Windows Kits\10\bin"
    if (Test-Path $kits) {
        $found = Get-ChildItem $kits -Recurse -Filter $name -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}
if (-not $MakeAppx) { $MakeAppx = Find-SdkTool "makeappx.exe" "" }
if (-not $SignTool) { $SignTool = Find-SdkTool "signtool.exe" "" }

$msixName = "AmikaNG-$Version-$Arch.msix"
$msixPath = Join-Path $Dist $msixName
$appInstaller = Join-Path $Dist ("AmikaNG-$Version-$Arch.appinstaller")
$ai = @"
<?xml version="1.0" encoding="utf-8"?>
<AppInstaller xmlns="http://schemas.microsoft.com/appx/appinstaller/2018" Version="$Version4" Uri="https://example.com/amika/$msixName">
  <MainPackage Name="AmikaNG.AmikaNG" Publisher="CN=AmikaNG" Version="$Version4" ProcessorArchitecture="$Arch" Uri="https://example.com/amika/$msixName" />
  <UpdateSettings>
    <OnLaunch HoursBetweenUpdateChecks="24" />
    <AutomaticBackgroundTask />
  </UpdateSettings>
</AppInstaller>
"@
[System.IO.File]::WriteAllText($appInstaller, $ai, (New-Object System.Text.UTF8Encoding($false)))

if (-not $MakeAppx) {
    Write-Host ""
    Write-Host "[MSIX] makeappx.exe (Windows SDK) was not found. Layout + manifest + assets + .appinstaller were generated." -ForegroundColor Yellow
    Write-Host "  Layout      : $Layout"
    Write-Host "  AppInstaller: $appInstaller (replace https://example.com/amika/ with your hosting URL)"
    Write-Host "  To finish packing, install the Windows SDK (winget install Microsoft.WindowsSDK.10.0.26100) or the MSIX Packaging Tool, then run:"
    Write-Host "    makeappx pack /d `"$Layout`" /p `"$msixPath`" /o"
    Write-Host "  Or re-run this script after installing the SDK."
    Write-Host "  Store submission checklist : $Here\store-submission.md"
    exit 0
}

Write-Step "Packing with $MakeAppx ..."
& $MakeAppx pack /d "$Layout" /p "$msixPath" /o
if ($LASTEXITCODE -ne 0) { Fail "makeappx failed with exit code $LASTEXITCODE" }
Write-Step "Packed: $msixPath ($([math]::Round((Get-Item $msixPath).Length / 1MB, 1)) MB)"

# ---- 5) Optional code signing (sideloading / local test). Store upload does NOT require this.
if ($Sign) {
    if (-not $CertPath -or -not (Test-Path $CertPath)) { Fail "-Sign requires -CertPath '<.pfx file>'" }
    if (-not $SignTool) { Fail "signtool.exe not found (install Windows SDK) - cannot sign." }
    $args = @("sign", "/fd", "SHA256", "/f", $CertPath)
    if ($CertPassword) { $args += @("/p", $CertPassword) }
    $args += @("/d", "AmikaNG", "$msixPath")
    & $SignTool @args
    if ($LASTEXITCODE -ne 0) { Fail "signtool failed with exit code $LASTEXITCODE" }
    Write-Step "Signed: $msixPath"
} else {
    Write-Host "[MSIX] Package is unsigned (normal for Microsoft Store upload - Partner Center signs it)." -ForegroundColor DarkGray
    Write-Host "[MSIX] For local sideload testing, sign with a trusted cert: -Sign -CertPath cert.pfx -CertPassword pwd" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
Write-Host "  MSIX         : $msixPath"
Write-Host "  AppInstaller : $appInstaller"
Write-Host "  Store guide  : $Here\store-submission.md"
Write-Host "  Sideload test: Add-AppxPackage -Path `"$msixPath`"   (after signing with a trusted certificate)"