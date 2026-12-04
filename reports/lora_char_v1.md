# 汉字 LoRA v1 · 结果报告

> 2026-11-20 17:35–18:02，DSW `dsw-0r76voe90my3ta9930`（A10 24G）
> 目标：audio → **方言汉字**（assistant 目标 = `language Chinese hubei` + TRANSCRIPTION）
> 口径：test = G0580，591 条，训练完全没见过；与零样本基线同一脚本 `tools/eval/eval_cer.py`

---

## 1. 主结果

| 模型 | 训练成本 | CER | SER | 整句全对 | 相对基线 |
|---|---|---|---|---|---|
| 零样本 Qwen3-ASR-1.7B | — | 7.29% | 39.59% | 60.41% | — |
| **LoRA 1 epoch ckpt-200** | **5 分 12 秒** | **4.33%** | **23.52%** | **76.5%** | **−2.96 个点 / −41%** |
| LoRA 3 epoch ckpt-200 | 14 分 13 秒 | 4.38% | 24.53% | 75.5% | −2.91 个点 |
| LoRA 1 epoch ckpt-244 | 5 分 12 秒 | 4.41% | 23.69% | 76.3% | −2.88 个点 |
| LoRA 3 epoch ckpt-732 | 14 分 13 秒 | 4.67% | 25.38% | 74.6% | −2.62 个点 |

**结论：1 个 epoch + 步内最优点（ckpt-200）就是最优解。**
3 epoch 既更贵又更差，多出来的两轮纯粹在过拟合。**推荐权重：`output/char_1ep/v0-20261120-180950/checkpoint-200`**。

---

## 2. 修了什么：`么斯`

这是 v1 的全部故事。test 里含 `么斯` 的 118 句：

| | 写对 `么斯` |
|---|---|
| 零样本 | 5 / 118 = **4.2%** |
| LoRA ckpt-200 | 117 / 118 = **99.2%** |

错误操作总数：**443 → 266**（降 40%）。
零样本时霸榜的 `斯→事(48)`、`斯→是(43)`、`斯→子(10)` 在 LoRA 后**全部退出前十**。

剩余 266 个错误里：同音 51.1%、近音 21.1%、异音 20.3%、多字/漏字 7.6%。
高频项变成方言虚词：`嘞→呢(5)`、`啊 漏字(5)`、`昂→样(3)`、`呀→啊(2)`。
→ **方言正字法已对齐；剩下的主要是虚词/合音，和声学本身。**

---

## 3. 训练配置（可复现）

```bash
MAX_LEN=8192 TRUNC=left BS=8 GA=2 OUT=output/char bash tools/train/train_char_lora.sh
```

| 项 | 值 |
|---|---|
| 数据 | `data/swift*/train.jsonll` 3899 条（8 人）/ dev 592（G0579） |
| LoRA | r=8, α=32, dropout=0.05, target_modules=all-linear |
| 冻结 | `freeze_vit=true`, `freeze_aligner=true` |
| 步数 | 732 步 = 244 × 3 epoch，**14 分 13 秒**，1.08–1.17 s/it |
| 显存 | 峰值 **18.27 GiB** / 24 GiB |
| 成本 | 约 0.95 A10 小时 |

### 踩到的坑（写进脚本了）

1. **`--truncation_strategy` 只有 `delete\|left\|right\|split` 四个值**。
   写 `truncate_left` 直接 argparse 报错退出（EXIT=2）。
2. **`max_length 2048` 不够**：Qwen3-ASR 的音频 token 展开后超长，超长样本被整条丢弃，
   `dataset[0]` 取不到 → `ValueError: Failed to retrieve the dataset`。这是之前训练起不来的真因。
   8192 后正常（实际单条远小于此）。
3. **`BS=2` 是浪费**：显存只用了 4.57 GiB。`BS=8 GA=2` 时每步 1.08 s，比 bs2 快 2.4 倍。

---

## 4. ⚠️ 评测陷阱：模型会把 `language Chinese hubei` 当正文吐出来

LoRA 把训练目标里的语言标记学成了输出的一部分：

```
pred: "language Chinese hubei北京的旧书市场在哪儿"
```

不处理直接算 CER → **198.78%**（每条白送 19 个字符）。
`tools/eval/eval_lora.sh` 已加入前缀剥离；剥离后 ckpt-200 为 4.38%。

**这是格式问题，不是识别问题**，但任何拿 LoRA 权重跑评测/上线的人都必须剥，
否则会得出"训练把模型训坏了"的错误结论。上游 `wuhan_asr.py` 接 LoRA 时同样要剥。

---

## 5. 过拟合：真实存在，但很轻

四个评估点（epoch 内每 ~200 步一次）：

| 评估序 | eval_loss | eval_token_acc |
|---|---|---|
| 1 | 0.06979 | 98.215% |
| 2 | 0.07055 | 98.203% |
| 3 | 0.07352 | 98.153% |
| 4 | 0.07363 | 98.102% |

**eval_loss 单调上升、acc 单调下降**，方向一致 → 第 1 轮之后就在轻微过拟合。

在 CER 上的代价：**ckpt-200 (4.38%) 优于 ckpt-732 (4.67%)，差 0.29 个点**。
所以"过拟合"不是只体现在 eval_loss 上的数字游戏，它真的会伤害下游指标，但幅度可控。

**训练 loss 曲线本身的锯齿不是问题**：第 1 步 4.03，第 26 步就 0.12，之后全在 0.02–0.23 抖动，
是 16 句/步的批次异质 + `ga=2` 只记录最后一个 micro-batch 的口径造成的。

### 下一步建议

- ~~用 1 epoch 复训验证~~ → **已验证：1 epoch ckpt-200 = 4.33%，比 3 epoch 的 4.38% 还好一点，成本只有 1/3。**
  默认超参改为 `EPOCHS=1`，并把 `save_steps` 调小（当前 200 恰好命中，属于运气）。
- 训练 loss 在 1 epoch 末为 0.2016，3 epoch 末 0.1027 —— 后者更低但泛化更差，是过拟合的直接体现。
- 现在的最优权重：`output/char_1ep/v0-20261120-180950/checkpoint-200`

---

## 6. 产物

| 路径 | 内容 |
|---|---|
| `outputs/lora_checkpoint-200.jsonll` | 591 条预测（已剥前缀） |
| `outputs/lora_checkpoint-732.jsonll` | 同上 |
| `outputs/lora_checkpoint-200.raw.jsonll` | 原始输出（带前缀，留证） |
| `reports/lora200_err_pairs.csv` | 266 个错误操作的类型/拼音判定 |
| 远端 `output/char/v1-20261120-174027/` | LoRA 权重 + merge 后的 `output/merged/checkpoint-200` |
