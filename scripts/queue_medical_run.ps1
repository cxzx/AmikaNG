# 等现役两阶段训练（正文）跑完，再跑「正文 + 医学」这一组，避免两个训练抢同一台 4.8GB 内存的机器。
# 用法：Start-Process pwsh -ArgumentList '-NoProfile','-File','D:\AmikaNG\scripts\queue_medical_run.ps1' -WindowStyle Hidden
$ErrorActionPreference = 'Stop'
Set-Location 'D:\AmikaNG'
$py = 'C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'

$running = Get-Process python -ErrorAction SilentlyContinue | Where-Object { $_.Id -eq 2272 }
if ($running) {
    Write-Output "[queue] 等待 PID 2272 结束 $(Get-Date -Format s)"
    $running | Wait-Process -Timeout 14400 -ErrorAction SilentlyContinue
}
Write-Output "[queue] 上一组结束，启动医学组 $(Get-Date -Format s)"

& $py scripts\train_staged_super.py `
    --store data\stage_medical `
    --passages data\corpus_pt_medical\passages.jsonl `
    --steps-pt 400 --steps-sft 400 `
    --out eval\reports\staged_medical.json *>> data\staged_medical.log

Write-Output "[queue] 医学组结束 $(Get-Date -Format s)"