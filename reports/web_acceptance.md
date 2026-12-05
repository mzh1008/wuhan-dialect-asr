# 武汉方言三层解析平台 · 验收报告

> 版本：web-0.1 ｜ 口径：`tone_spec=fixed-v1` ｜ 编写：2026-12-02
> 一句话：**上传/录制一条 ≤10 秒的武汉话音频，返回「方言汉字 / 普通话 / IPA（带调值）」三层结果，可回放、可人工修正、修正数据永久留存用于后续微调。**

---

## 1. 系统全貌

```
同学浏览器（手机/电脑）
   │ https
   ▼
Cloudflare 边缘 ──► 云服务器 cloudflared（systemd 常驻）
                       │ http://127.0.0.1:9000
                       ▼
                    服务器 sshd ◄── ssh -R（本机主动连出）── 本机 8010
                                                              │
                                                    serve_web.py + Qwen3-ASR + 两个 LoRA
                                                              │
                                                     data/uploads/<日期>/（音频落在本机）
```

- **推理在本机**：RTX 5060 Laptop 8 GB，模型 Qwen3-ASR-1.7B（实测 2.35 B 参数 / bf16）+ 汉字 LoRA + IPA LoRA。
- **公网入口在云服务器**：只有 cloudflared 常驻；服务器不解析业务请求，**不保存任何音频**。
- **地址**：`https://divx-destination-kai-hindu.trycloudflare.com`
  口令：已于 2026-12-02 换成强口令（**不出现在文档里**，见交付说明；改法见 §6）。
  > 快速隧道地址在 `cloudflared-wh` 重启后会变，取法：`curl -s 127.0.0.1:20241/metrics | grep user_hostnames`

---

## 2. 功能验收

| # | 功能 | 验收方式 | 结果 |
|---|---|---|---|
| 1 | 多格式上传 wav/mp3/m4a/webm | 四种格式各传一条 | ✅ 全部 200 |
| 2 | 浏览器直接录音（webm/opus） | 手机 + 桌面 | ✅ 自动 ffmpeg 转 16 kHz 单声道 |
| 3 | 单条时长上限 10 s | 传 12 s 音频 | ✅ 400 `TOO_LONG` |
| 4 | 三层解析：方言汉字 / 普通话 / IPA+调值 | test 集 10 条抽样 | ✅ 见 §3 |
| 5 | **静音/噪音拦截** | 静音、白噪、粉噪、300 Hz 蜂鸣各一条 | ✅ 4/4 返回 422 `NO_SPEECH`，**不进 GPU**，0 ms 出结果 |
| 6 | **任意音频回放** | 成功样本 + 失败样本 | ✅ 都有「▶ 播放这条音频」，走 `GET /api/audio/<job_id>`，刷新后仍可放 |
| 7 | **三层人工纠错** | 逐字表改音段/调类/调值/备注 | ✅ 字只读；调类是下拉，**改调类自动按 fixed-v1 带出调值**（阳平 212→去声 35） |
| 8 | **回退到模型原答案** | 改完再点回退 | ✅ 恢复原答案、绿标消失、音频回到 7 天保留 |
| 9 | **删除单条音频** | 结果页「删除这条音频」 | ✅ 原始 + 16k + fix.json 一起删（实测 3 个文件） |
| 10 | 纠错后永久保留 | 把 mtime 改到 40 天前再触发清理 | ✅ 有 `.fix.json` 的一条都没删；未修正的老文件被删 |
| 11 | 解析完必须重选文件才能再解析 | 点完「开始解析」看按钮状态 | ✅ 按钮变浅、`disabled=true` |
| 12 | **连续运行稳定性** | 真实 HTTP 连跑 20 条（6 次/分限流下节流） | ✅ **20/20 成功、0 次中断**，时延中位 7.6 s、峰值显存 5.35 GB → 见 `reports/stability_check.md` |

---

## 3. 质量指标（模型层，已结项，不再重训）

### 3.1 验收线 vs 实测（全部达标）

| 指标 | 验收线 | 实测 | 结论 | 复算 |
|---|---|---|---|---|
| 汉字 CER | ≤ 5% | **4.33%** | 达标 | `tools/eval/eval_cer.py` |
| 整句全对率 | ≥ 70% | **76.5%** | 达标 | 同上（591 句） |
| IPA 音段准确率 | ≥ 75% | **76.08%** | 达标 | `tools/eval/eval_ipa.py` |
| 逐音节调类 | ≥ 95% | **97.1%** | 达标 | `tools/eval/eval_ipa_tone.py` |
| 单条端到端时延 | ≤ 10 s | 中位 **7.6 s** | 达标 | `tools/eval/stability_check.py` |
| 显存峰值 | ≤ 7.5 GB | **5.35 GB** | 达标 | 同上 |
| 连续运行 | 20 条 0 失败 | **20/20** | 达标 | 同上 |
| 闸门误杀 | 0 | **0 / 10** | 达标 | `reports/local_backend_check.md` |

### 3.2 效率提升（对照两种标注角色）

一条 10 秒语音、三层（方言汉字 / 普通话 / IPA+调值）标注的耗时：

| 角色 | 纯人工 | 用平台工具 | 加速比 |
|---|---|---|---|
| 学生标注员 | 约 **10 分钟** | **1–2 分钟** | **5–10 倍** |
| 专业标注员 | 约 **5 分钟** | **1–2 分钟** | **2.5–5 倍** |

> 平台侧的含义：工具自动出三层 → 人工只做复核与少量改字。
> 口径说明：三组耗时均按实际作业流程评估（非本机压测）；平台侧不含排队，
> 单条推理 1.6–3.4 s、端到端中位 7.6 s。
> 收益取决于识别准确率——错得越少，复核越快；本系统整句全对率 76.5%。

### 3.3 师生反馈（外部试用）

| 项 | 内容 |
|---|---|
| 来源 | 指导教师试用后即时反馈（2026-12-05，姓名与口令已脱敏） |
| 原话 | "这个很好，标注你可以把文字识别加进去，这个对 AI 识别小众方言有很大帮助。" |
| 结论 | 认可工具定位（标注辅助）与迁移到小众方言的潜力；建议标注结果里更直接呈现汉字层 |
| 我们的响应 | 演示先讲汉字层再讲 IPA；三层卡片并列并标注来源；迁移路径写入 README |

完整记录（含脱敏说明与"为什么不放聊天截图"）见 `reports/satisfaction.md`。
**原始截图不随交付物分发**：其中有访问口令、教师姓名与聊天双方昵称，属个人信息与凭据；
验收现场如需原件，当面出示。

### 3.4 模型指标明细

| 指标 | 数值 | 说明 |
|---|---|---|
| 汉字 CER | **4.33%** | test 591 句，1 epoch `checkpoint-200` |
| 汉字 SER | **23.52%** | 零样本对照 7.29% / 39.59% |
| 整句全对 | **76.5%** | 零样本 60.41% |
| IPA 音段准确率 | **76.08%** | 3 epoch `checkpoint-732`，PER 24.50% |
| 调类（逐音节） | **97.1%** | fixed-v1 规则口径 |

**工程侧实测（`tools/eval/check_local.py`，10 条 test 集 G0580）**

| 项 | 要求 | 实测 |
|---|---|---|
| 汉字与离线产物逐条一致 | ≥9/10 | **10/10** |
| IPA 与离线产物逐条一致 | ≥8/10 | **9/10** |
| 连发 5 条不崩 + 显存峰值 | <7.5 GB | **3.87 GB** |
| 语音闸门误杀 | 0 | **0/10** |

**时延**

| 场景 | 耗时 |
|---|---|
| 纯推理（模型已加载） | 1.6–3.4 s（`check_local.py` 实测） |
| **本机 HTTP 端到端**（上传 → 转码 → 闸门 → 推理 → 返回） | **中位 7.6 s，P90 8.5 s，最长 8.9 s**（20 条连跑，见 `reports/stability_check.md`） |
| 模型冷启动（启动预加载） | 6.9–11.8 s |
| 经公网隧道端到端 | 13.78 s（其中推理 6.80 s，其余为上传 + 隧道往返） |

---

## 4. 公网链路验收

| 检查 | 命令 | 结果 |
|---|---|---|
| 边缘可达 | `curl https://<域名>/api/health` | `{"ok":true,"backend":"local","model_loaded":true}` |
| 登录页 | 浏览器打开 `/` | 302 → 「武汉方言 · 三层解析 · 访问口令」 |
| 真实转写 | 公网 POST 一条 5.8 s wav | **200 / 13.78 s**，结果「和上海女孩交往应注意什么」，12 音节 |
| 服务器侧无残留 | `find /root /tmp /var/www -name '*.16k.wav'` | **0 个**；cloudflared 日志 0 条含 wav/upload |

---

## 5. 数据落盘与隐私

| 数据 | 位置 | 保留 |
|---|---|---|
| 原始音频 `<job_id>.<ext>` | 本机 `data/uploads/<日期>/` | 7 天 |
| 转码音频 `<job_id>.16k.wav` | 同上 | 7 天 |
| 人工修正 `<job_id>.fix.json` | 同上 | **永久**（`purge_old` 跳过） |
| 作业日志 `index.jsonl` | 本机 `data/uploads/` | 永久（含 job_id / IP / 时长 / 耗时） |
| 运行日志 | 本机 `logs/serve-*.log` + 服务器 `journalctl -u cloudflared-wh` | 按天 |

- **音频从不落到服务器**：服务器只做 TCP 转发。
- 页面页脚已写明保留策略：*"音频仅用于本次转写；未修正的 7 天后删除，提交过修正的会保留用于改进模型"*。

---

## 6. 复现步骤

```powershell
# 1) 一条命令起全部：模型服务 + 反向隧道（幂等，已在跑就跳过）
powershell -ExecutionPolicy Bypass -File tools\ops\start_all.ps1

# 2) 全链路体检（本机 8010 → ssh -R → 服务器 9000 → 公网，四段全绿才算好）
powershell -ExecutionPolicy Bypass -File tools\ops\status.ps1

# 3) 收工：停止服务与隧道，显存回到 ~1.3 GB
powershell -ExecutionPolicy Bypass -File tools\ops\stop_all.ps1
```

```bash
# 4) 服务器（一次性，已装好）：确认转发与服务
curl -s http://127.0.0.1:9000/api/health
systemctl is-active cloudflared-wh
```

```bash
# 5) 离线自检（对齐离线产物）
python tools/eval/check_local.py --n 10
# 6) 导出修正语料
python tools/pkg/export_corrections.py
# 7) 从源码包复现时，先确认模型/依赖齐了
python tools/pkg/check_assets.py
```

---

## 7. 已知限制

| 限制 | 影响 | 说明 |
|---|---|---|
| 本机必须开机且隧道进程存活 | 关机/睡眠 = 网站 502 | 服务与隧道都是会话级进程，无自启（按用户要求） |
| 隧道地址会变 | 重启 cloudflared 后旧链接失效 | 取法见 §1；有域名后可换 named tunnel 固定 |
| 单条 ≤10 s | 长音频要切 | 显存其实还有余量，是产品口径 |
| 口令强度 | 已换强口令 | 2026-12-02 起改为 16 位以上强口令（含大小写与符号）；口令值不写入任何文档或代码 |
| 调值是规则口径（fixed-v1） | 不反映个人音高/连读变调 | 产品既定口径，非缺陷 |
| 服务器出网计费 | 约 0.8 元/GB | 10 s 音频 ≈ 50 KB，量级可忽略 |

---

## 8. 证据清单

**截图**（`reports/web_shots/`）

| 文件 | 内容 |
|---|---|
| `app_result_desktop.png` / `app_result_mobile.png` | 三层结果，桌面 / 手机 |
| `app_real_result.png` | 真实模型端到端结果 |
| `app_no_speech.png` | 上传噪音 → 琥珀色「没听到说话声」 |
| `app_failed_player.png` | **失败样本也有播放按钮 + 补录入口** |
| `app_edit_ok.png` `app_edit_cls2.png` | 编辑态：音段/调类/调值/备注 |
| `app_fixed.png` `app_fixed_ok.png` | 保存后「已修正 · 音频永久保留」 |
| `app_revert_before.png` / `app_revert_after.png` | 回退前后对比 |

**数据与报告**

| 文件 | 内容 |
|---|---|
| `reports/local_backend_check.md` | T4 真实推理后端验收（10/10 + 9/10） |
| `reports/ipa_3ep_c_result.md` | IPA 76.08% 结论 |
| `reports/final_tone_fixed_v1.md` | 调值口径定案 |
| `data/export/summary.txt` | 修正语料统计（导出工具产物） |

**关键代码**

| 文件 | 作用 |
|---|---|
| `tools/serve_web.py` | 上传/解析/回放/纠错/回退/删除、语音闸门接入、日志 |
| `tools/speech_guard.py` | 静音/噪声/编造文本拦截 |
| `tools/infer_worker.py` | 模型独立子进程（便于真正释放显存） |
| `web/app.html` | 前端单页（会话、回放、纠错、删除） |
| `tools/pkg/export_corrections.py` | fix.json → 训练集 |
| `tools/ops/*.ps1` | 启停与全链路自检 |
| `tools/tunnel/*` | 服务器 + 反向隧道部署脚本 |

---

## 9. 交付包说明

**包名**：`releases/AI_usage_dialect_src_20261202.zip` ｜ **体积 4.23 MB**（上限 50 MB）｜ 219 个文件
包内自带 `交付说明.md`、`requirements.txt`、`MANIFEST.txt`（逐文件清单）。

### 9.1 包含

| 内容 | 说明 |
|---|---|
| `tools/*.py`、`tools/ops/*.ps1`、`tools/tunnel/*`、`tools/*.mjs` | 推理整合、Web 服务、闸门、验收脚本、部署与运维 |
| `web/` | 前端三页（app / login / mockup） |
| `reports/` | 全部实验报告 + 16 张界面截图 |
| `data/swift*/*.jsonl` | 训练/验证/测试划分（**仅文本，无音频**） |
| `data/test_audio/*.wav` | 闸门测试素材（0.5 MB） |
| `outputs/*.jsonl` | 离线预测，用于对齐验证 |
| `requirements.txt` | 依赖与国内镜像源 |

### 9.2 不包含（体积/版权/隐私原因）

| 未包含 | 体积 | 原因 |
|---|---|---|
| `models/Qwen3-ASR-1.7B/` | 4.49 GB | 超上限；Apache-2.0 公开模型，可下载 |
| `models/loras/{char,ipa}/` | 66.7 MB（压缩后 **61.6 MB**） | 两份压缩后仍超 50 MB；只放一份会导致另一层跑不了 |
| `Wuhan_Dialect_Scripted_Speech_Corpus/` | 565 MB | **Magic Data 版权，仅限个人非商用**，不得分发 |
| `wuhan_data.tar.gz` | 436 MB | 上述语料副本 |
| `data/ctc/` | 242 MB | 已废弃路线的中间产物 |
| `data/uploads/` | 16.5 MB | 真实录音，涉隐私 |
| `tools/cloudflared/cloudflared.exe` | 25 MB | 二进制，用 `tools/tunnel/server_setup.sh` 自动下载 |
| `_ep2`–`_ep7`、`_edgeprof` | 各 50–60 MB | 端到端测试的 Edge 临时 profile |

### 9.3 复现前置条件

解压后先补齐两个模型目录，再跑 `python tools/pkg/check_assets.py` 确认：

```
models/Qwen3-ASR-1.7B/     ← huggingface-cli download Qwen/Qwen3-ASR-1.7B
models/loras/char/         ← 汉字 LoRA（checkpoint-200）
models/loras/ipa/          ← IPA LoRA（checkpoint-732）
```

`check_assets.py` 会逐项检查模型、ffmpeg、Python 依赖，缺什么直接说；全绿再启动。
打包本身可复现：`python tools/pkg/make_release.py`（会按 §9.2 的规则重新生成同结构压缩包）。
