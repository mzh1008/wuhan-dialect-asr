# 武汉方言三层解析平台（wuhan-dialect-asr）

上传或现场录一段武汉话（≤10 秒），返回**三层结果**：

| 层 | 内容 | 例子 |
|---|---|---|
| ① 方言汉字 | 武汉话的字面 | 冰心译图书选自哪儿 |
| ② 普通话 | 按规则做文白映射后的普通话 | 冰心译图书选自哪儿 |
| ③ IPA | 逐字音段 + 调类 → 固定调值（55/212/42/35） | `pin⁵⁵ ɕin⁵⁵ i³⁵ tʰu²¹² ʂu⁵⁵ …` |

支持回放、逐字人工纠错（音段 / 调类 / 调值 / 备注）、回退到模型原答案、删除单条音频；
人工修正会永久保留，并可用一条命令导出成训练集。

## 文档导航（验收从这里进）

| 想知道 | 看这份 |
|---|---|
| 交付物 ↔ 评分表逐项对应 | [`交付清单.md`](交付清单.md) |
| 功能、指标、时延、复现、已知限制 | [`reports/web_acceptance.md`](reports/web_acceptance.md) |
| AI 用在哪、哪些判断由人做 | [`AI使用说明.md`](AI使用说明.md) |
| 认证/限流/隐私/脱敏/攻击面 | [`安全合规说明.md`](安全合规说明.md) |
| 验收当天怎么演示（6 分钟脚本） | [`现场演示脚本.md`](现场演示脚本.md) |
| 对照评分细则的自查与扣分点 | [`验收自查报告.md`](验收自查报告.md) |
| 师生反馈（教师试用意见，文字版） | [`reports/satisfaction.md`](reports/satisfaction.md) |
| 连跑稳定性实测（20 条） | [`reports/stability_check.md`](reports/stability_check.md) |
| 包里有什么、缺什么、怎么补模型 | [`交付说明.md`](交付说明.md) |
| 已放弃的路线与中间实验 | [`reports/archive/`](reports/archive/) |

---

## 效果（test 集 591 句，按说话人切分，绝不跨人）

| 指标 | 数值 |
|---|---|
| 汉字 CER | **4.33%** |
| 汉字 SER | **23.52%**（零样本 39.59%） |
| 整句全对 | **76.5%**（零样本 60.41%） |
| IPA 音段准确率 | **76.08%**（PER 24.50%） |
| 逐音节调类 | **97.1%** |
| 显存峰值 | **3.87 GB**（RTX 5060 Laptop 8 GB） |
| 单条推理 | 1.6–3.4 s |

静音 / 白噪 / 粉噪 / 蜂鸣 4/4 被语音闸门拦住（不进 GPU），10 条真实语音 0 误杀。

详见 [`reports/web_acceptance.md`](reports/web_acceptance.md)。

---

## 架构

```
浏览器（手机/电脑）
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

- **推理在本机**：Qwen3-ASR-1.7B + 汉字 LoRA + IPA LoRA，跑在独立子进程里（Windows 上才能真正释放显存）。
- **公网入口在云服务器**：只有 cloudflared 常驻，只做 TCP 转发，**不保存任何音频**。

---

## 快速开始

```bash
# 1) 环境（Python 3.12）
conda create -n wh_asr python=3.12 -y && conda activate wh_asr
pip install torch==2.8.0 --index-url https://mirrors.aliyun.com/pytorch-wheels/cu129
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple
# 系统依赖：ffmpeg

# 2) 放模型（仓库里没有，体积原因）
#    models/Qwen3-ASR-1.7B/     ← huggingface-cli download Qwen/Qwen3-ASR-1.7B
#    models/loras/char/         ← 汉字 LoRA（checkpoint-200）
#    models/loras/ipa/          ← IPA LoRA（checkpoint-732）

# 3) 体检：缺什么会直接说
python tools/pkg/check_assets.py

# 4) 起服务
powershell -ExecutionPolicy Bypass -File tools/ops/start_all.ps1
# 打开 http://127.0.0.1:8010
```

私有配置（访问口令、服务器地址、密钥路径）放 `local.config.json`，
参照 `tools/ops/local.config.example.json`，该文件已被 `.gitignore` 排除。

常用命令：

```powershell
tools\ops\start_all.ps1     # 起服务（+ 反向隧道，若有配置）
tools\ops\status.ps1        # 全链路体检：8010 → ssh -R → 服务器 9000 → 公网
tools\ops\watchdog.ps1      # 隧道看门狗：公网 502 时自动重建（演示前开着）
tools\ops\stop_all.ps1      # 停全部，显存回落
```

---

## 目录结构

```
tools/                     ← 运行时核心（12 个文件，一眼看完）
  serve_web.py               Web 服务：上传/录音、解析、回放、纠错、回退、删除
  serve_api.py               精简 API（只做转写）
  infer_worker.py            模型子进程（真正释放显存）
  speech_guard.py            语音闸门：静音/噪声/编造文本拦截
  wuhan_asr.py               推理整合层 run_one（Mock / Jsonl / Local 三种后端）
  wuhan_g2p.py               方言汉字 → IPA + 调值（fixed-v1）
  dialect_norm.py            方言 → 普通话（纯规则）
  ipa_norm.py                IPA 记音规范化
  sandhi_table.py            连读变调统计（研究用）
  build_fold_map.py          字音折合表（入声/果摄等）
  f0_contour.py              F0 轮廓与能量（研究用）
  finalize_tone_fixed_v1.py  调值定案（fixed-v1）

  dataset/   (8)  训练数据构建：语料 → jsonl（汉字 / IPA / 归一化）
  train/     (2)  LoRA 训练脚本（ms-swift）
  eval/      (7)  评测与体检：CER / IPA / 离线对齐 / 连跑稳定性
  dev/      (13)  分析与审计：上限分析、变调统计、G2P 回归测试、check_links 断链自检
  probe/    (10)  浏览器端到端验收（CDP 真上传 + 截图）
  pkg/       (3)  打包与资产：make_release · check_assets · export_corrections
  ops/       (4)  一键启停 + 四段自检 + 本机配置样例
  tunnel/    (5)  云服务器 cloudflared + 反向隧道 + 端口自救
  archive/  (14)  已放弃路线（CTC 对齐 / 调型实测），保留备查

web/             (3)  前端单页：app.html · login.html · mockup.html
reports/             验收报告、实验文档、界面与留痕截图；archive/ 存已放弃路线
data/                字音裁定表、闸门测试素材、语料导出样例
outputs/             离线预测（基线 / 微调后 / 自检），用于对齐验证
```

---

## 许可与致谢

- **代码**：MIT（见 `LICENSE`）。
- **基座模型**：[Qwen/Qwen3-ASR-1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B)，Apache-2.0，**未随仓库分发**。
- **训练语料**：Magic Data 武汉方言语料，**仅限个人非商用**，因此音频与转写标注**均未入库**；
  LoRA 权重同样未入库（4.5 GB 基座 + 66.7 MB 适配器）。
- 音系规则参考：《汉方言与普通话发音差异分析》。
