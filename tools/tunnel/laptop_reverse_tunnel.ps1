# 本机 → 云服务器 反向隧道：服务器 127.0.0.1:<RemotePort> = 本机 127.0.0.1:<LocalPort>
# 断线自动重连；只绑服务器回环，不对外暴露（不要开 GatewayPorts）
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File laptop_reverse_tunnel.ps1 -SshHost root@1.2.3.4
#   powershell -ExecutionPolicy Bypass -File laptop_reverse_tunnel.ps1 -SshHost root@1.2.3.4 -RemotePort 9000

param(
    [Parameter(Mandatory = $true)][string]$SshHost,
    [int]$RemotePort = 9000,
    [int]$LocalPort  = 8010,
    [string]$KeyFile = "",
    [int]$RetrySec   = 5
)

$ErrorActionPreference = "Continue"
$fwd = "127.0.0.1:${RemotePort}:127.0.0.1:${LocalPort}"

$argList = @(
    "-N",
    "-o", "ExitOnForwardFailure=yes",
    "-o", "ServerAliveInterval=15",
    "-o", "ServerAliveCountMax=3",
    "-o", "TCPKeepAlive=yes",
    "-o", "StrictHostKeyChecking=accept-new",
    "-R", $fwd
)
if ($KeyFile -ne "") { $argList += @("-i", $KeyFile) }
$argList += $SshHost

Write-Host "[tunnel] 目标: $SshHost   转发: $fwd   (Ctrl+C 结束)"

while ($true) {
    $start = Get-Date
    Write-Host ("[tunnel] {0:HH:mm:ss} 连接…" -f $start)
    & ssh @argList
    $code = $LASTEXITCODE
    $lasted = ((Get-Date) - $start).TotalSeconds
    Write-Host ("[tunnel] {0:HH:mm:ss} 断开 (exit={1}, 持续 {2:N0}s)，{3}s 后重连" -f (Get-Date), $code, $lasted, $RetrySec)

    # 连上不到 3 秒就断，通常是服务器上的端口还被上一次的会话占着（bind failed）。
    # 解决：在服务器上找到占用端口的 sshd 会话并结束它（那条会话就是上一次隧道残留）。
    if ($lasted -lt 3) {
        Write-Host ("[tunnel] ⚠ 像是服务器 {0} 端口被残留会话占住。在服务器上执行：" -f $RemotePort)
        Write-Host ("         ss -lntp | grep ':{0}'      # 找到 pid" -f $RemotePort)
        Write-Host ("         kill <该 pid>              # 只杀那一条 sshd 会话")
        Write-Host ("         bash tools/tunnel/free_remote_port.sh {0}   # 或者用这个脚本自动清" -f $RemotePort)
    }
    Start-Sleep -Seconds $RetrySec
}
