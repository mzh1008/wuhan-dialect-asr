# 一键停止：推理服务 + 反向隧道
#   powershell -ExecutionPolicy Bypass -File stop_all.ps1
# 注意：只按"进程名 + 命令行"精确匹配，绝不动 bash/shell 之类的父进程。

$ErrorActionPreference = "Continue"

$killed = 0

# 1) 推理服务主进程（python 跑 serve_web.py）
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like "python*" -and $_.CommandLine -like "*serve_web.py*"
} | ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $killed++
          Write-Host ("[stop] serve_web  PID {0}" -f $_.ProcessId) } catch {}
}

# 2) 推理子进程（模型跑在这里，杀掉才会真正释放显存）
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like "python*" -and $_.CommandLine -like "*infer_worker.py*"
} | ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $killed++
          Write-Host ("[stop] infer_worker PID {0}" -f $_.ProcessId) } catch {}
}

# 3) 反向隧道（ssh -R）
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -eq "ssh.exe" -and $_.CommandLine -like "*-R 127.0.0.1:*"
} | ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $killed++
          Write-Host ("[stop] ssh -R   PID {0}" -f $_.ProcessId) } catch {}
}

# 4) 隧道守护脚本本身
Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like "powershell*" -and $_.CommandLine -like "*laptop_reverse_tunnel.ps1*"
} | ForEach-Object {
    try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; $killed++
          Write-Host ("[stop] 隧道守护 PID {0}" -f $_.ProcessId) } catch {}
}

if ($killed -eq 0) { Write-Host "[stop] 没在跑" }
else { Write-Host "[stop] 完成（显存应在几秒内回落到 ~1.3 GB）" }
