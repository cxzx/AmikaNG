$ErrorActionPreference = "Continue"

$roots = @(
    "D:\AmikaRepos\AmikaCore",
    "D:\AmikaRepos\AmikaQinglong",
    "D:\AmikaRepos\AmikaTeam",
    "D:\AmikaRepos\AmikaAssistant",
    "D:\AmikaRepos\AmikaDSH"
)

foreach ($root in $roots) {
    if (-not (Test-Path -LiteralPath $root)) {
        Write-Output "[$root] MISSING"
        continue
    }

    if (-not (Test-Path -LiteralPath (Join-Path $root ".git"))) {
        Write-Output "[$root] NOT_A_GIT_REPO"
        continue
    }

    Push-Location $root
    try {
        Write-Output "[$root]"
        & git --no-pager status --short --branch
        if ($LASTEXITCODE -ne 0) {
            Write-Output "git_status_exit=$LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }
}
