# 隧道看门狗：公网打不开就自动重建隧道
#
# 为什么需要：笔记本睡眠 / 网络切换后，本机 ssh 进程常常"假活"——
#   进程还在，但服务器 9000 转发已经不通，公网就是 502。
#   这种情况守护脚本不会自己重连（它以为还连着），只能外部踢一脚。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File tools\ops\watchdog.ps1            # 一直跑（每 120 秒一次）
#   powershell -ExecutionPolicy Bypass -File tools\ops\watchdog.ps1 -Once      # 只检查一次（自测用）
#   powershell -ExecutionPolicy Bypass -File tools\ops\watchdog.ps1 -Interval 60
#
# 判据：公网 /api/health 连续 -Fail 次不通 → 重建隧道；重建后仍不通 → 释放服务器 9000 再重建。

param(
    [int]$Interval = 120,
    [int]$Fail = 2,
    [switch]$Once,
    [switch]$Stop
)

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ("watchdog-{0}.log" -f (Get-Date -Format "yyyyMMdd"))

# -Stop：把已在跑的看门狗关掉（默认只杀带 watchdog.ps1 的 powershell，不动别的）
if ($Stop) {
    $n = 0
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like "powershell*" -and $_.CommandLine -like "*watchdog.ps1*" -and $_.ProcessId -ne $PID
    } | ForEach-Object {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $n++ } catch {}
    }
    Write-Host ("[watchdog] 已停止 {0} 个看门狗进程" -f $n)
    exit 0
}

function Say($msg) {
    $line = "[{0:HH:mm:ss}] {1}" -f (Get-Date), $msg
    Write-Host $line
    Add-Content -LiteralPath $log -Value $line -Encoding UTF8
}

# ---------- 读取本机配置
$cfg = @{}
$cfgPath = Join-Path $PSScriptRoot "local.config.json"
if (Test-Path $cfgPath) {
    try { $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $cfg = @{} }
}
$pub  = "$($cfg.publicUrl)"
$srv  = "$($cfg.sshHost)"
$key  = "$($cfg.keyFile)"

if ($pub -eq "") { Say "没配 publicUrl，无法监测公网；退出"; exit 1 }
$health = ($pub.TrimEnd("/") + "/api/health")

function Test-Public {
    try {
        $r = Invoke-WebRequest -Uri $health -TimeoutSec 15 -UseBasicParsing
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

function Stop-Tunnel {
    Get-CimInstance Win32_Process | Where-Object {
        ($_.Name -eq "ssh.exe" -and $_.CommandLine -like "*-R 127.0.0.1:*") -or
        ($_.Name -like "powershell*" -and $_.CommandLine -like "*laptop_reverse_tunnel.ps1*")
    } | ForEach-Object {
        try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; Say ("  停止 " + $_.Name + " PID " + $_.ProcessId) } catch {}
    }
}

function Start-Tunnel {
    $script = Join-Path $root "tools\tunnel\laptop_reverse_tunnel.ps1"
    if (-not (Test-Path $script)) { Say "  找不到隧道脚本"; return }
    $args = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $script, "-SshHost", $srv)
    if ($key -ne "") { $args += @("-KeyFile", $key) }
    Start-Process -FilePath "powershell.exe" -ArgumentList $args -WindowStyle Hidden
    Say "  已重新拉起隧道守护"
}

function Free-RemotePort {
    if ($srv -eq "" -or -not (Test-Path $key)) { Say "  缺 sshHost/keyFile，跳过释放端口"; return }
    $cmd = 'P=$(ss -lntp 2>/dev/null | grep "127.0.0.1:9000" | grep -o "pid=[0-9]*" | head -1 | cut -d= -f2); ' +
           'if [ -n "$P" ]; then kill $P && echo killed-$P; else echo free; fi'
    $r = & ssh -i $key -o BatchMode=yes -o ConnectTimeout=10 $srv $cmd 2>&1
    Say ("  远端 9000 处理：" + (($r | Out-String).Trim()))
}

Say ("看门狗启动：每 {0}s 检查 {1}" -f $Interval, $health)

$fails = 0
while ($true) {
    if (Test-Public) {
        if ($fails -gt 0) { Say "公网恢复" }
        $fails = 0
        if ($Once) { Say "公网正常（单次检查结束）"; break }
    } else {
        $fails++
        Say ("公网不通（连续第 {0} 次）" -f $fails)
        if ($fails -ge $Fail) {
            Say "达到阈值 → 重建隧道"
            Stop-Tunnel
            Start-Sleep -Seconds 3
            Start-Tunnel
            Start-Sleep -Seconds 12
            if (-not (Test-Public)) {
                Say "重建后仍不通 → 释放服务器 9000 再试一次"
                Stop-Tunnel
                Free-RemotePort
                Start-Sleep -Seconds 2
                Start-Tunnel
                Start-Sleep -Seconds 15
                if (Test-Public) { Say "已恢复" } else { Say "仍未恢复，下一轮继续重试" }
            } else {
                Say "已恢复"
            }
            $fails = 0
            if ($Once) { break }
        } elseif ($Once) {
            break
        }
    }
    if ($Once) { break }
    Start-Sleep -Seconds $Interval
}
