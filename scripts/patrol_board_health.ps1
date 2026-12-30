[CmdletBinding()]
param()

$ErrorActionPreference = "Continue"

$Repositories = @(
    "D:\AmikaRepos\AmikaCore",
    "D:\AmikaRepos\AmikaQinglong",
    "D:\AmikaRepos\AmikaTeam",
    "D:\AmikaRepos\AmikaAssistant",
    "D:\AmikaRepos\AmikaDSH",
    "D:\AmikaNG"
)

$Patterns = @{
    retrieval = "(?i)\b(rag|hybrid.?retriev|vector.?search|bm25|keyword.?retriev)"
    reranking = "(?i)\b(rerank|cross.?encoder|coherence)"
    memory = "(?i)\b(memory.?window|summary|summariz|conversation.?history)"
    chunking = "(?i)\b(chunk|splitter|segment)"
    budget = "(?i)\b(token.?budget|max.?tokens|truncat|context.?limit)"
    source = "(?i)\b(citation|source|reference|出处)"
    cache = "(?i)\b(cache|ttl|hit.?rate)"
    latency = "(?i)\b(p95|latency|elapsed|duration)"
}

$Result = [ordered]@{
    probe = "board_health"
    timestampUtc = [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
    status = "passed"
    repositories = @()
}

foreach ($Repo in $Repositories) {
    $RepositoryResult = [ordered]@{
        path = $Repo
        exists = Test-Path -LiteralPath $Repo -PathType Container
        gitStatus = ""
        matches = [ordered]@{}
    }

    if (-not $RepositoryResult.exists) {
        $RepositoryResult.gitStatus = "repository-not-found"
        $Result.status = "unavailable"
        $Result.repositories += $RepositoryResult
        continue
    }

    $GitOutput = & git -C $Repo status --porcelain 2>&1
    $RepositoryResult.gitStatus = (($GitOutput | ForEach-Object { "$_" }) -join "`n").Trim()

    foreach ($PatternName in $Patterns.Keys) {
        $SearchOutput = Get-ChildItem -LiteralPath $Repo -Recurse -File -ErrorAction SilentlyContinue |
            Where-Object {
                $_.Extension -in @(".py", ".ts", ".tsx", ".js", ".cs", ".go", ".java", ".ps1", ".md")
            } |
            Select-String -Pattern $Patterns[$PatternName] -ErrorAction SilentlyContinue |
            Select-Object -First 20

        $Hits = @(
            $SearchOutput | ForEach-Object {
                [ordered]@{
                    path = $_.Path
                    line = $_.LineNumber
                    text = $_.Line.Trim()
                }
            }
        )

        $RepositoryResult.matches[$PatternName] = $Hits
    }

    $Result.repositories += $RepositoryResult
}

$Result | ConvertTo-Json -Depth 8
