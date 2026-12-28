param([switch]$Off)
$pipe = "verge-mihomo-production-c96b4b1fe2ee38ca697a70bce25abc2b8a56f446d58e44d38963bd3fa994330d"
$secret = "set-your-secret"

function ApiFull([string]$method, [string]$path, [string]$json = "") {
    $bytes = if ($json) { [Text.Encoding]::UTF8.GetBytes($json) } else { [byte[]]@() }
    $p = New-Object System.IO.Pipes.NamedPipeClientStream(".", $pipe, [System.IO.Pipes.PipeDirection]::InOut)
    $p.Connect(5000)
    $head = "$method $path HTTP/1.1`r`nHost: localhost`r`nAuthorization: Bearer $secret`r`nContent-Type: application/json`r`nContent-Length: $($bytes.Length)`r`nConnection: close`r`n`r`n"
    $hb = [Text.Encoding]::UTF8.GetBytes($head)
    $p.Write($hb, 0, $hb.Length)
    if ($bytes.Length) { $p.Write($bytes, 0, $bytes.Length) }
    $p.Flush()
    $ms = New-Object System.IO.MemoryStream
    $buf = New-Object byte[] 65536
    while (($n = $p.Read($buf, 0, $buf.Length)) -gt 0) { $ms.Write($buf, 0, $n) }
    $p.Dispose()
    $raw = $ms.ToArray()
    $he = -1
    for ($i = 0; $i -lt $raw.Length - 3; $i++) {
        if ($raw[$i] -eq 13 -and $raw[$i+1] -eq 10 -and $raw[$i+2] -eq 13 -and $raw[$i+3] -eq 10) { $he = $i; break }
    }
    if ($he -lt 0) { return "" }
    $ht = [Text.Encoding]::UTF8.GetString($raw, 0, $he)
    $pos = $he + 4
    $o = New-Object System.IO.MemoryStream
    if ($ht -match 'chunked') {
        while ($pos -lt $raw.Length) {
            $le = -1
            for ($i = $pos; $i -lt $raw.Length - 1; $i++) { if ($raw[$i] -eq 13 -and $raw[$i+1] -eq 10) { $le = $i; break } }
            if ($le -lt 0) { break }
            $ls = [Text.Encoding]::ASCII.GetString($raw, $pos, $le - $pos).Trim()
            if (-not $ls) { $pos = $le + 2; continue }
            $len = [Convert]::ToInt32($ls, 16)
            if ($len -eq 0) { break }
            $o.Write($raw, $le + 2, $len)
            $pos = $le + 2 + $len + 2
        }
    } else {
        $o.Write($raw, $pos, $raw.Length - $pos)
    }
    return [Text.Encoding]::UTF8.GetString($o.ToArray())
}

if ($Off) {
    ApiFull "PATCH" "/configs" '{"mode":"rule"}' | Out-Null
    Write-Host "[OK] 已恢复规则模式：按分流规则走，俄本地站点恢复直连/本地出口"
} else {
    $px = ApiFull "GET" "/proxies" | ConvertFrom-Json
    $target = $px.proxies.PSObject.Properties.Name | Where-Object { $_ -match '日本 01' } | Select-Object -First 1
    if (-not $target) { Write-Host "[X] 没找到日本节点，未切换"; exit 1 }
    $body = @{ name = $target } | ConvertTo-Json -Compress
    ApiFull "PUT" ("/proxies/" + [uri]::EscapeDataString("GLOBAL")) $body | Out-Null
    ApiFull "PATCH" "/configs" '{"mode":"global"}' | Out-Null
    Start-Sleep -Seconds 2
    Write-Host "[OK] Copilot 模式已开启，全局出口 = $target"
    $ip = "?"
    try {
        $j = Invoke-RestMethod "http://ip-api.com/json/?fields=country,city,query" -Proxy "http://127.0.0.1:7897" -TimeoutSec 20
        $ip = "$($j.country)/$($j.city) [$($j.query)]"
    } catch { }
    Write-Host "     当前出口 IP：$ip（应为 Japan/Tokyo）"
    Write-Host "     用完双击桌面「恢复常规模式.bat」"
}