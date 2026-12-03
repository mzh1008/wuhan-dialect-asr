#!/bin/bash
# 释放服务器上被"上一次隧道残留"占住的回环端口。
#
# 背景：本机 ssh -R 异常断线后，服务器上的 sshd 会话可能还挂着监听（TCP 还没超时），
#       新隧道就会 bind failed → 网站 502。这个脚本只杀"持有该端口的那个 sshd 进程"。
#
# 用法（在服务器上执行）：
#   bash tools/tunnel/free_remote_port.sh          # 默认端口 9000
#   bash tools/tunnel/free_remote_port.sh 9000
#
# 安全说明：只匹配 `ss -lntp` 里绑定在 127.0.0.1:<port> 且进程名为 sshd 的那一个 pid，
#          不会碰 nginx / mysql / 其他项目的进程。

PORT="${1:-9000}"

echo "[free] 查找占用 127.0.0.1:${PORT} 的进程…"
LINE=$(ss -lntp 2>/dev/null | grep "127.0.0.1:${PORT}")
if [ -z "$LINE" ]; then
  echo "[free] 端口 ${PORT} 本来就空闲，无需处理"
  exit 0
fi
echo "  $LINE"

PID=$(echo "$LINE" | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2)
if [ -z "$PID" ]; then
  echo "[free] 没解析到 pid（可能不是本容器可见的进程），请手动确认"
  exit 1
fi

NAME=$(ps -o comm= -p "$PID" 2>/dev/null)
if [ "$NAME" != "sshd" ]; then
  echo "[free] 端口被 '$NAME'(pid=$PID) 占用，不是 sshd，脚本不动它。请人工判断。"
  exit 1
fi

echo "[free] 结束残留隧道会话 pid=$PID（sshd）"
kill "$PID" 2>/dev/null || kill -9 "$PID" 2>/dev/null
sleep 1
if ss -lntp 2>/dev/null | grep -q "127.0.0.1:${PORT}"; then
  echo "[free] 仍在监听，可能需要结束父会话：ps -o ppid= -p $PID"
  exit 1
fi
echo "[free] 端口 ${PORT} 已释放，现在可以在本机重新起隧道"
