# Amika 超模专供服务（amika-only）
# 只提供自研权重 amika-super-*，不兼容第三方模型接入（glm/kimi/gpt/copilot/本地 Qwen 一律 404）。
# 与 5800 的“助手/团队网关”是两套部署：5800 供龙女助手与团队用，5801 只给超模测评/训练/DSH 直连。
param(
    [int]$Port = 5801,
    [string]$Config = "$env:USERPROFILE\DoubaoWork\AmikaTest\runtime\amika_cp\config_super.json",
    [string]$Repo = "D:\AmikaNG"
)
$py = "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
if (-not (Test-Path -LiteralPath $Config)) { throw "缺少超模专供配置：$Config" }
$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening) { "已在运行：$Port pid=$($listening[0].OwningProcess)"; return }
Start-Process -FilePath $py -ArgumentList '-m','amika_ng','serve','--port',"$Port",'--config',$Config `
    -WorkingDirectory $Repo -WindowStyle Hidden
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 2
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) { "已启动：$Port pid=$($c[0].OwningProcess)"; return }
}
throw "启动失败：$Port 未监听，查 $Repo 下日志"