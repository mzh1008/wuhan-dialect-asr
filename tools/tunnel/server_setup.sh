#!/usr/bin/env bash
# 云服务器（阿里云 + 宝塔）一键装 cloudflared，把本机反向隧道暴露成 https
#
# 前提：本机已经跑起来 `laptop_reverse_tunnel.ps1 -SshHost root@<这台服务器的IP>`，
#       且在服务器上 `curl -s http://127.0.0.1:9000/api/health` 能看到 JSON。
#
# 用法（宝塔「终端」里 root 执行）：
#   bash server_setup.sh            # 安装 + 启动，地址是快速隧道（重启会变）
#   bash server_setup.sh --print    # 只打印当前隧道地址
#
# 有域名后换成 named tunnel：把下面的 ORIGIN 和 ExecStart 改成
#   cloudflared tunnel run --url http://127.0.0.1:9000 <隧道名>

set -euo pipefail

ORIGIN="http://127.0.0.1:9000"     # = ssh -R 映射过来的端口
BIN=/usr/local/bin/cloudflared
UNIT=/etc/systemd/system/cloudflared-wh.service

print_url() {
  journalctl -u cloudflared-wh --no-pager -n 200 2>/dev/null \
    | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | tail -1
}

if [ "${1:-}" = "--print" ]; then
  url=$(print_url || true)
  if [ -n "$url" ]; then echo "$url"; else echo "还没拿到地址，看: journalctl -u cloudflared-wh -f"; fi
  exit 0
fi

echo "== 1/4 检查源头（本机反向隧道）=="
if ! curl -fsS -m 5 "$ORIGIN/api/health" >/dev/null 2>&1; then
  echo "!! $ORIGIN 不通。先在本机跑 laptop_reverse_tunnel.ps1，再回来执行本脚本。"
  echo "   （如果你明知道还没通，可以 SETUP_FORCE=1 bash server_setup.sh 继续装）"
  [ "${SETUP_FORCE:-0}" = "1" ] || exit 1
else
  echo "   OK: $(curl -s -m 5 "$ORIGIN/api/health")"
fi

echo "== 2/4 下载 cloudflared =="
if [ -x "$BIN" ]; then
  echo "   已存在: $($BIN --version 2>/dev/null || echo unknown)"
else
  arch=$(uname -m)
  case "$arch" in
    x86_64|amd64) f=cloudflared-linux-amd64 ;;
    aarch64|arm64) f=cloudflared-linux-arm64 ;;
    *) echo "!! 不支持的架构: $arch"; exit 1 ;;
  esac
  url="https://github.com/cloudflare/cloudflared/releases/latest/download/$f"
  # 国内服务器直连 GitHub 常常超时，先走镜像
  if ! curl -fL --retry 2 --max-time 120 -o "$BIN" "https://gh-proxy.com/$url"; then
    echo "   镜像失败，试直连…"
    curl -fL --retry 2 --max-time 180 -o "$BIN" "$url"
  fi
  chmod +x "$BIN"
  echo "   装好: $($BIN --version)"
fi

echo "== 3/4 写 systemd 单元 =="
cat > "$UNIT" <<EOF
[Unit]
Description=Cloudflare Tunnel -> local laptop (127.0.0.1:9000)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=$BIN tunnel --no-autoupdate --url $ORIGIN
Restart=always
RestartSec=5
Environment=HOME=/root

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now cloudflared-wh

echo "== 4/4 等地址（最多 30 秒）=="
for i in $(seq 1 15); do
  sleep 2
  url=$(print_url || true)
  [ -n "$url" ] && break
done

if [ -n "${url:-}" ]; then
  echo
  echo "======================================================"
  echo " 公网地址: $url"
  echo " 这条链接每次重启 cloudflared 才会变；平时不用动它。"
  echo " 随时用: bash server_setup.sh --print"
  echo "======================================================"
else
  echo "!! 没拿到地址，手动看: journalctl -u cloudflared-wh -f"
fi
