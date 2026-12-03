# 一键启动：本机推理服务 + 反向隧道（默认两个都起）
# 用法：
#   powershell -ExecutionPolicy Bypass -File start_all.ps1              # 服务 + 隧道
#   powershell -ExecutionPolicy Bypass -File start_all.ps1 -SshHost ""  # 只起服务
#   powershell -ExecutionPolicy Bypass -File start_all.ps1 -NoPreload   # 不预加载模型（省显存）
# 设计成幂等：已经在跑就跳过，不会起第二份（避免端口冲突）。

param(
    # 留空就从 tools/ops/local.config.json 读；再没有就跳过（-SshHost "" 表示只起服务）
    [string]$SshHost  = "",
    [string]$KeyFile  = "",
    [int]$Port        = 8010,
    [string]$Password = "",          # 留空则读 local.config.json 的 password
    [switch]$NoPreload
)

$ErrorActionPreference = "Continue"

# ---------- 本机私有配置（local.config.json 不进 git，见 local.config.example.json）
$cfgPath = Join-Path $PSScriptRoot "local.config.json"
$cfg = @{}
if (Test-Path $cfgPath) {
    try { $cfg = Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $cfg = @{} }
}
if (-not $PSBoundParameters.ContainsKey("Password") -and $cfg.password) { $Password = $cfg.password }
if (-not $PSBoundParameters.ContainsKey("SshHost")  -and $cfg.sshHost)  { $SshHost  = $cfg.sshHost }
if (-not $PSBoundParameters.ContainsKey("KeyFile")  -and $cfg.keyFile)  { $KeyFile  = $cfg.keyFile }
$Password = "$Password"; $SshHost = "$SshHost"; $KeyFile = "$KeyFile"

# 项目根 = 本脚本往上两级（tools\ops → 项目根），不写死盘符
$root = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
# python 解释器：优先配置里的 pythonExe，其次同名解释器，最后退回 PATH 里的 python
$py = "$($cfg.pythonExe)"
if ($py -eq "" -or -not (Test-Path $py)) {
    $cand = Get-Command python -ErrorAction SilentlyContinue
    if ($cand) { $py = $cand.Source }
}
$ffmpeg = "$($cfg.ffmpegBin)"      # 留空就不改 PATH
$logDir = Join-Path $root "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

function Test-Health {
    param([int]$p)
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$p/api/health" -TimeoutSec 3 -UseBasicParsing
        return ($r.StatusCode -eq 200)
    } catch { return $false }
}

# ---------- 1) 推理服务
if (Test-Health $Port) {
    Write-Host "[start] 服务已在运行 (127.0.0.1:$Port)，跳过"
} else {
    Write-Host "[start] 启动 serve_web.py …"
    if ($ffmpeg -ne "" -and (Test-Path $ffmpeg)) { $env:PATH = "$ffmpeg;$env:PATH" }
    if ($py -eq "") { Write-Host "[start] ⚠ 找不到 python，请在 local.config.json 里配 pythonExe"; exit 1 }
    # 口令用环境变量传，命令行里不出现明文
    $env:ACCESS_PASSWORD = $Password
    $args_ = @("tools\serve_web.py", "--port", "$Port", "--backend", "local")
    if (-not $NoPreload) { $args_ += "--preload" }
    Start-Process -FilePath $py -ArgumentList $args_ -WorkingDirectory $root -WindowStyle Hidden
    $ok = $false
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Seconds 2
        if (Test-Health $Port) { $ok = $true; break }
    }
    if ($ok) { Write-Host "[start] 服务就绪" } else { Write-Host "[start] ⚠ 60 秒内没起来，看 logs\serve-*.log" }
}

# ---------- 2) 反向隧道（可选）
if ($SshHost -ne "") {
    $running = Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -like "*laptop_reverse_tunnel.ps1*" -or
        ($_.Name -eq "ssh.exe" -and $_.CommandLine -like "*-R 127.0.0.1:*")
    }
    if ($running) {
        Write-Host "[start] 反向隧道已在运行，跳过"
    } else {
        Write-Host "[start] 启动反向隧道 → $SshHost"
        $ps1 = Join-Path $root "tools\tunnel\laptop_reverse_tunnel.ps1"
        Start-Process -FilePath "powershell.exe" `
            -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                            "-File", $ps1, "-SshHost", $SshHost, "-KeyFile", $KeyFile) `
            -WindowStyle Hidden
    }
}
