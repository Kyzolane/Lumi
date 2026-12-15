$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$configPath = Join-Path $repoRoot '.local\server.json'
$tunnelScript = Join-Path $PSScriptRoot 'tunnel.py'

try {
    if (-not (Test-Path -LiteralPath $configPath)) {
        throw "找不到本地配置：$configPath（请参考 scripts\server.example.json 创建）"
    }
    $cfg = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $pythonExe = if ($cfg.python_exe) { $cfg.python_exe } else { 'python' }
    if ($pythonExe -ne 'python' -and -not (Test-Path -LiteralPath $pythonExe)) {
        throw "找不到 Python：$pythonExe"
    }

    $order = @('llbot', 'astrbot', 'snowluma', 'snowluma_webui')
    foreach ($key in $order) {
        $spec = $cfg.tunnels.$key
        if (-not $spec) { continue }
        $label = if ($spec.label) { $spec.label } else { $key }
        $port = [int]$spec.local_port

        $listener = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
        if ($listener.Count -gt 0) {
            $processId = $listener[0].OwningProcess
            $owner = Get-CimInstance Win32_Process -Filter "ProcessId = $processId" -ErrorAction SilentlyContinue
            if ($owner -and $owner.CommandLine -like "*tunnel.py*$key*") {
                Write-Host "[$label] 转接程序已在运行（端口 $port，进程 $processId），不重复启动。" -ForegroundColor Yellow
            } else {
                Write-Host "[$label] 端口 $port 已被进程 $processId 占用，跳过启动。" -ForegroundColor Yellow
            }
            continue
        }

        $existing = @(Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like "*tunnel.py*$key*" })
        if ($existing.Count -gt 0) {
            Write-Host "[$label] 检测到转接进程，但端口尚未监听，请查看原窗口；不重复启动。" -ForegroundColor Yellow
            continue
        }

        $argList = "`"$tunnelScript`" $key"
        $started = Start-Process -FilePath $pythonExe -ArgumentList $argList -WorkingDirectory $repoRoot -WindowStyle Normal -PassThru
        Write-Host "[$label] 已启动转接窗口（进程 $($started.Id)）。请等待窗口出现 SSH connected。" -ForegroundColor Green
    }

    Write-Host ""
    foreach ($key in $order) {
        $spec = $cfg.tunnels.$key
        if ($spec) {
            $label = if ($spec.label) { $spec.label } else { $key }
            Write-Host "$label：http://$($spec.local_host):$($spec.local_port)/"
        }
    }
    Write-Host "请保留转接窗口。端口正在监听不代表服务器已连通；本脚本不会重启服务器或 QQ。"
} catch {
    Write-Host "启动失败：$($_.Exception.Message)" -ForegroundColor Red
}
Read-Host '按回车关闭此提示窗口（不会关闭已打开的转接窗口）'
