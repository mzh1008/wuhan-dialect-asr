# 全链路体检：本机服务 → 反向隧道 → 服务器 9000 → 公网 https
#   powershell -ExecutionPolicy Bypass -File status.ps1

$ErrorActionPreference = "Continue"
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent

# 私有配置（local.config.json 不进 git；字段见 local.config.example.json）
$cfgPath = Join-Path $PSScriptRoot "local.config.json"
$cfg = @{}
if (Test-Path $cfgPath) {
    try { $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $cfg = @{} }
}
$key = "$($cfg.keyFile)"
$srv = "$($cfg.sshHost)"
$pub = "$($cfg.publicUrl)"

function Try-Get($url, $timeout = 5) {
    try {
        $r = Invoke-WebRequest -Uri $url -TimeoutSec $timeout -UseBasicParsing
        return $r.Content.Trim()
    } catch { return $null }
}

Write-Host "=== 1) 本机服务 8010 ==="
$h = Try-Get "http://127.0.0.1:8010/api/health"
if ($h) { Write-Host "  [OK]   $h" } else { Write-Host "  [FAIL] 没响应 → 跑 tools\ops\start_all.ps1" }

Write-Host "=== 2) 反向隧道进程 ==="
$tun = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq "ssh.exe" -and $_.CommandLine -like "*-R 127.0.0.1:*"
}
if ($tun) { $tun | ForEach-Object { Write-Host ("  [OK]   ssh -R  PID " + $_.ProcessId) } }
else { Write-Host "  [FAIL] 没有 ssh -R 进程 → 跑 tools\tunnel\laptop_reverse_tunnel.ps1" }

Write-Host "=== 3) 服务器侧（9000 / cloudflared）==="
if ($srv -ne "" -and (Test-Path $key)) {
    $r = & ssh -i $key -o BatchMode=yes -o ConnectTimeout=8 $srv "curl -s -m 4 http://127.0.0.1:9000/api/health; echo; systemctl is-active cloudflared-wh" 2>&1
    ($r | Out-String).Trim().Split("`n") | ForEach-Object { Write-Host ("  " + $_.Trim()) }
} else {
    Write-Host "  (没配 local.config.json，跳过；见 local.config.example.json)"
}

Write-Host "=== 4) 公网地址 ==="
if ($pub -ne "") {
    $p = Try-Get "$pub/api/health" 8
    if ($p) { Write-Host "  [OK]   $p" } else { Write-Host "  [FAIL] 公网打不开（多半是第 2 步挂了）" }
} else {
    Write-Host "  (没配 publicUrl，跳过)"
}

Write-Host "=== 5) 显存 / 最近日志 ==="
$smi = & nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader 2>$null
if ($smi) { Write-Host ("  " + $smi) }
$log = Get-ChildItem (Join-Path $root "logs\serve-*.log") -ErrorAction SilentlyContinue |
       Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($log) { Get-Content $log.FullName -Tail 5 | ForEach-Object { Write-Host ("  " + $_) } }
