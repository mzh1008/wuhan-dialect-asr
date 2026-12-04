# CTC 并行线：实现与验收状态（2026-11-27）

> 本文记录该路线已落地的实现与证据（执行方案不随交付物分发）。
> 一句话：脚本全部写完并自检通过，数据已建好，**只差 GPU 训练**（DSW 现在关闭，返回 404）。

---

## 1. 落地清单（11 个文件 / 1851 行）

| 文件 | 作用 | 状态 |
|---|---|---|
| `tools/archive/ctc_common.py` | 音节拆解、mel（手写，不依赖 librosa）、CTC 贪心解码 / Viterbi 对齐 | ✅ 自检 35/35 |
| `tools/archive/ctc_data.py` | npz 读取（**只依赖 numpy**，本机可验） | ✅ |
| `tools/archive/build_ctc_data.py` | 拆解 + 建 Job A/B 标签 + mel 预计算 + **G1 抽检报告** | ✅ 已跑全量 |
| `tools/archive/ctc_model.py` | 2×Conv2d + 4 层 BiGRU（torch） | ✅ 语法/形状自洽 |
| `tools/archive/train_ctc.py` | 统一训练器（`--task align\|tone`），含 dev UER / 位置准确率 | ✅ 待 GPU 首跑 |
| `tools/archive/train_ctc_align.sh` / `train_ctc_tone.sh` | 两个 Job 的薄封装（前置检查 + tee 日志） | ✅ `bash -n` 通过 |
| `tools/archive/ctc_align.py` | 强制对齐 → 音节边界；PCO / 置信度 / 边界能量代理指标；G3 本调准确率 | ✅ 待 GPU |
| `tools/sandhi_table.py` | G4 逐音节调型 + 两字组转移表 + **留一说话人复现（G5）** | ✅ 待对齐产物 |
| `tools/archive/make_align_qa_page.py` | **G2 执行工具**：边界核对页（音频 + 边界刻线 + 音节字） | ✅ 已用假数据渲染验证 |
| `tools/archive/test_ctc_utils.py` | 上面 numpy 层的单元测试 | ✅ 35/35 |
| `tools/f0_contour.py`（改） | `--use-align` 用对齐边界替代能量 DP；pilot 参考 F0 改 Praat | ✅ 向后兼容 |

## 2. 数据规模（`data/ctc/`，已建）

| 项 | train | dev | test |
|---|---|---|---|
| 句子 | 3727 | 588 | 586 |
| 帧（10 ms） | 1,335,901 | 241,790 | 208,665 |
| Job A 单元数 | 68,854 | 11,039 | 11,081 |

- **Job A 单元表 83 类**：blank + 声母 16 + 韵母 65 + `<unk>`
- 全语料音节 token 50,535 / 类型 1,618 → 拆解后类数降 **19 倍**
- npz 体积 242 MB（mel 存 float16）；mel 用 numpy 手写 80 维 log-mel（25 ms/10 ms）+ 句内 CMVN
- 丢弃 179 句（4.6%）：含 >3 个不可拆音节的粘连行（`fatsʰai`、`upanpunɯŋ…` 这类漏空格），
  这些句子的标签本身不可信，留着只会教模型输出噪声

## 3. 验收状态

| 闸门 | 状态 | 证据 |
|---|---|---|
| **G1 拆解** | 🟡 自动项通过，人工项待填 | `reports/ctc_g1_split_audit.md`：声母+韵母拼回原音节 100%；分层抽检 95 行待打勾 |
| G2 边界 | ⏸ 需 GPU | `ctc_align.py` 出 PCO / 边界能量代理；真值用 `make_align_qa_page.py` 生成的核对页人听 |
| G3 本调 | ⏸ 需 GPU | `ctc_align.py --tone-ckpt` 直接给「音节级调类准确率」 |
| G4 逐音节调型 | ⏸ 依赖 G2 产物 | `sandhi_table.py` |
| G5 变调模式 | ⏸ 依赖 G2 产物 | `sandhi_table.py` 的留一说话人 |

## 4. 与方案的三处偏离（都有理由，别当成 bug）

1. **单元数 83 而不是 ~60**：韵母在语料里出现 65 类（≥15 次）。设 15 次阈值是为了保住
   `yɤ / ɛɤ / ieŋ / yoŋ` 这类真白读；代价是 8 个 15–25 次的稀有类，模型对它们准不了，
   **但它们只影响 PCO 数值，不影响边界**（强制对齐用的是已知标签，不是预测）。
2. **输出帧 20 ms 而不是 40 ms**：G2 要求边界误差中位 <40 ms，若输出帧本身 40 ms，
   分辨率就不够、边界永远卡整帧。时间只降采样 2×，参数仍在 8 M 量级。
3. **不可拆音节用 `<unk>` 兜住而不是丢句**：只丢「>3 个或 >20%」的句子。
   一刀切丢句会损失 22% 数据（实测），因为长句里一个怪音节就废掉整条。

另外两件小事：
- 记法变体重合（`ao→au`、`en→ən`、`ui→uei`、`un/uen→uən`、`ii→i`、`oo→o`、`iu→iou`、`uə→uo`、`iy→y`）
  在 `build_ctc_data.py:ALIAS`，明确不合并 `uŋ/oŋ`、`eŋ/əŋ`、`ɛn/an`（可能是真同位异音）。
- mel 预计算进 npz，训练时不再读 wav：省掉 5.14 h 的重复解码，也保证训练/对齐**同一份特征**。

## 5. 接下来要跑的命令（都在实例上）

```bash
# 前置：本地已建好 data/ctc，只需上传（scp 必须 -O）
scp -O -r data/ctc dsw:/mnt/workspace/wuhan/data/
scp -O tools/{ctc_common.py,ctc_data.py,ctc_model.py,train_ctc.py,ctc_align.py,\
sandhi_table.py,build_ctc_data.py,make_align_qa_page.py,train_ctc_align.sh,train_ctc_tone.sh} \
      dsw:/mnt/workspace/wuhan/tools/

# 1) 两个 Job 并行（同卡，各 ~2 GB）
ssh dsw "cd /mnt/workspace/wuhan && nohup bash tools/archive/train_ctc_align.sh > logs/ctc_a.log 2>&1 &"
ssh dsw "cd /mnt/workspace/wuhan && nohup bash tools/archive/train_ctc_tone.sh  > logs/ctc_b.log 2>&1 &"

# 2) 对齐 + 本调（G2/G3）
ssh dsw "cd /mnt/workspace/wuhan && python tools/archive/ctc_align.py --ckpt output/ctc_a/best.pt \
   --tone-ckpt output/ctc_b/best.pt --split test"

# 3) 边界核对页（拉回本地看）
ssh dsw "cd /mnt/workspace/wuhan && python tools/archive/make_align_qa_page.py --align data/align/test.jsonl --n 100"
scp -O dsw:/mnt/workspace/wuhan/reports/边界核对页.html reports/

# 4) G4/G5
ssh dsw "cd /mnt/workspace/wuhan && python tools/sandhi_table.py --align data/align/test.jsonl"
```

> 训练前先 dry-run 20 步：`bash tools/archive/train_ctc_align.sh --max-steps 20`。
> 这一步能抓 90% 的接线错误（词表、偏移、CTC 输入长度、显存）。
