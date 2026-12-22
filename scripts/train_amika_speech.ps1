param(
    [int]$Epochs = 260,
    [string]$OutDir = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONPATH = $root
$py = if ($env:AMIKA_PYTHON) { $env:AMIKA_PYTHON } else { "python" }
if ($OutDir) {
    & $py -m amika_ng.selfmodel.speech train --epochs $Epochs --out-dir $OutDir
} else {
    & $py -m amika_ng.selfmodel.speech train --epochs $Epochs
}
