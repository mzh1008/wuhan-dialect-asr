# 公网架构：本机推理 + 云服务器做入口

目标：网址**不再随本机 cloudflared 重启而变化**，同时模型仍然跑在本机（云服务器 2C/3.5G 跑不了）。

## 链路

```
同学浏览器
   │ https
   ▼
Cloudflare 边缘  ──►  云服务器 cloudflared（常驻，systemd）
                          │ http 127.0.0.1:9000
                          ▼
                     云服务器 sshd  ──(反向隧道 ssh -R)──►  本机 127.0.0.1:8010
                                                              │
                                                              ▼
                                                       serve_web.py + 模型
```

- **反向隧道（ssh -R）** 负责「服务器 → 本机」这一段：服务器上的 `127.0.0.1:9000` 被转发到本机 `8010`。
  本机是主动连接方，所以不需要公网 IP、不需要路由器端口映射。
- **服务器上的 cloudflared** 负责「公网 → 服务器」这一段，提供 https（**必须 https，否则浏览器禁止录音**）。
  它是常驻进程，只有在服务器重启/进程重启时 URL 才变；配上 systemd 后基本不动。

## 三份文件

| 文件 | 放在哪 | 作用 |
|---|---|---|
| `laptop_reverse_tunnel.ps1` | 本机 | 断线自动重连的反向隧道 |
| `server_nginx.conf` | 服务器 `/etc/nginx/conf.d/wh.conf` | （可选）有公网 IP 且能上证书时直接用 nginx 收口 |
| `server_cloudflared.service` | 服务器 `/etc/systemd/system/` | 让服务器上的 cloudflared 常驻、开机自启 |

## 本机侧（Windows）

```powershell
# 一次性确认能免密登录（反向隧道要跑很久，不能每次输密码）
ssh -o BatchMode=yes root@<服务器IP> "echo ok"

# 跑起来（挂后台）
powershell -ExecutionPolicy Bypass -File D:\projects\AI_usage_dialect\tools\tunnel\laptop_reverse_tunnel.ps1 -SshHost root@<服务器IP>
```

开机自启：任务计划程序 → 新建任务 → 触发器「登录时」→ 操作 `powershell -ExecutionPolicy Bypass -WindowStyle Hidden -File ...`

## 服务器侧

```bash
# 1) 确认反向隧道通了（本机脚本跑起来之后）
ss -lntp | grep 9000
curl -s http://127.0.0.1:9000/api/health     # 应返回 {"ok": true, ...}

# 2) 起 cloudflared（有域名就用 named tunnel，地址永久固定）
cloudflared tunnel --url http://127.0.0.1:9000      # 快速隧道，URL 每次重启变
# 或者 named tunnel（推荐，需域名托管在 Cloudflare）：
# cloudflared tunnel create wh
# cloudflared tunnel route dns wh asr.example.com
# cloudflared tunnel run --url http://127.0.0.1:9000 wh
```

## 四个必须注意的坑

1. **必须 https**。浏览器只在 https / localhost 下给麦克风。服务器上直接 `http://IP` 收口 → 同学能看页面、**录不了音**。
2. **本机不能睡眠**。合盖睡眠 = 网站 502。电源设置改成「从不睡眠」，或至少插电时不睡。
3. **反向隧道要自动重连**。`ssh -R` 断了自己不会重连，`laptop_reverse_tunnel.ps1` 里是 `while` 循环 + `ServerAliveInterval`。
4. **安全**：`-R 127.0.0.1:9000:...` 只绑服务器回环，**不要**开 `GatewayPorts`，否则等于把本机服务暴露到公网；
   页面口令仍然保留，别设成 123456。
