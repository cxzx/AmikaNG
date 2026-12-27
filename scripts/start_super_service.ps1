# Amika 超模独立推理服务（按开源模型的部署方式）
#
# 用法等价于 llama.cpp / vLLM / Ollama：给一个模型目录，指定端口与上下文，起来就加载权重，
# 对外只有 OpenAI 兼容接口；只服务自研权重，第三方模型名一律 404。
#
#   .\scripts\start_super_service.ps1 -ModelPath D:\AmikaNG\data\supermodel -Port 5801
#
param(
    [string]$ModelPath = "D:\AmikaNG\data\supermodel",
    [int]$Port = 5801,
    [string]$ModelId = "amika-super-1",
    [int]$CtxSize = 1024,
    [string]$Repo = "D:\AmikaNG"
)
$py = "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
if (-not (Test-Path -LiteralPath (Join-Path $ModelPath "model.npz"))) {
    throw "模型目录里没有 model.npz：$ModelPath（先训练，再启动服务）"
}
$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening) { "已在运行：$Port pid=$($listening[0].OwningProcess)"; return }
$out = Join-Path $Repo "data\super_serve.out.log"
$err = Join-Path $Repo "data\super_serve.err.log"
Start-Process -FilePath $py `
    -ArgumentList '-m','amika_ng','serve-super','--model-path',$ModelPath,'--model-id',$ModelId,
                  '--port',"$Port",'--ctx-size',"$CtxSize" `
    -WorkingDirectory $Repo -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 2
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($c) {
        "已启动：$Port pid=$($c[0].OwningProcess)"
        Get-Content $out -ErrorAction SilentlyContinue | Select-Object -First 4
        return
    }
}
throw "启动失败：$Port 未监听，看 $err"