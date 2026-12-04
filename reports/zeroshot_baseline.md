# 零样本 baseline · Qwen3-ASR-1.7B on 武汉话 test

> 跑于 2026-11-19 22:06，DSW `dsw-0r76voe90my3ta9930`（A10 24G）
> 模型未做任何微调，直接 `qwen_asr.Qwen3ASRModel.transcribe()`，`language=None`（自动）
> 数据：`data/swift*/test.jsonll` 591 条 = **说话人 G0580**（未进训练，单人留出）
> 预测：`outputs/zeroshot_test.jsonll`（591 条，0 条空输出）

---

## 1. 主结果

| 指标 | 数值 |
|---|---|
| **CER** | **7.29%**（443 / 6080 字） |
| **SER** | **39.59%** |
| **整句全对率** | **60.41%**（357 / 591） |
| 失败条数 | 0 |
| 语言判定 | 591/591 全判成 `Chinese`，**无一条判成方言** |

对外可比口径：ChinaVoices 公开评测 Qwen3-ASR-1.7B 武汉话零样本 **WER 6.41%**。
本次 7.29% CER 是**单说话人、手机录音、朗读语料**，量级一致（CER 通常略高于 WER 因不含分词边界）。

---

## 2. 错误构成：八成不是"听错"，是"写法不对"

用 `tools/dev/analyze_zeroshot_err.py` 把 443 个编辑操作按拼音拆开：

| 类型 | 数量 | 占比 |
|---|---|---|
| 近音替换（同声母） | 181 | 40.9% |
| 同音替换（拼音全同） | 164 | 37.0% |
| 异音替换 | 76 | 17.2% |
| 漏字 | 12 | 2.7% |
| 多字 | 10 | 2.3% |

**同音 + 近音 = 77.9%**。也就是说模型基本听对了音，只是选了另一个同音字。

高频混淆对（前 8）：

| 参考 | 预测 | 次数 |
|---|---|---|
| 斯 | 事 | 48 |
| 斯 | 是 | 43 |
| 斯 | 子 | 10 |
| 么 | 莫 | 6 |
| 嘞 | 呢 | 6 |
| 斯 | 式 | 5 |
| 么 | 模 | 5 |
| 斯 | ∅ | 2 |

### 单点放大：`么斯`

- test 里含 `么斯` 的句子 **118 条**，模型写对 `么斯` 的只有 **5 条**（4.2%）。
- 仅这一族（么→莫/模/魔 + 斯→事/是/子/式/什）贡献 **约 135 个错误字**，占总错误 30%。
- 把预测里 `么事/么是/么子/么式/么什` 一律改回 `么斯`（纯字符串替换，不动声学），
  **CER 7.29% → 5.84%**。

**结论**：现有 CER 里有 ~1.45 个百分点的"方言正字法税"。
模型不知道这个语料的记音约定是「么斯」而不是「么事」。

### 参考本身可疑的（拉高了 CER）

- `冰心忆图书选自哪儿` → 预测 `冰心忆读书`。冰心原文是《忆读书》，**模型对，参考错**。
- `南京哪里瑜珈学习班` → 预测 `瑜伽`。两种写法都成立，参考用了异体。
- 同类（珈/伽 等）零散若干，量级 < 0.2 个百分点，**不改变结论**。

---

## 3. 对下一步的直接含义

1. **#2 汉字 LoRA 的收益点已经量化**：目标空间不是"提升声学"，而是"对齐方言正字法"。
   训练集里 `么斯` 出现频次足够（方言俗字高频词），应该能把 4.2% 的写对率拉到 90%+。
   预期 CER 落点 **5.5–6.5%**；如果 LoRA 连异音替换（76 个）也能修一部分，可到 5% 附近。
2. **`language=None` 全判成 Chinese**，印证此前"不能用它做方言识别"（武汉分类准确率 17.5%）。
   → 方言判定必须靠外挂（文本侧关键词 + 声学置信度），不能指望模型自报。
3. **零样本已足够做 mock 替换**：7.29% CER 意味着管道可以用真模型跑端到端 demo 了，
   `wuhan_asr.py` 的 ASR 位可以接 `--pred` 走真实预测，不再依赖参考文本。
4. **评测口径固定**：后续所有微调实验一律对 test=G0580、591 条、同一 `eval_cer.py`，
   基线锚点 **7.29 / 39.59 / 60.41**。

---

## 4. 复现

```bash
# 推理（远端，venv_asr）
cd /mnt/workspace/wuhan
/mnt/workspace/venv_asr/bin/python tools/run_baseline.py \
  --model /mnt/workspace/models/Qwen3-ASR-1.7B --split test \
  --audio-root /mnt/workspace/wuhan/Wuhan_Dialect_Scripted_Speech_Corpus/WAV \
  --out outputs/zeroshot_test.jsonll --batch-size 8 --resume

# 评测（远端任一 env）
/mnt/workspace/venv/bin/python tools/eval/eval_cer.py --pred outputs/zeroshot_test.jsonll

# 错误分类（本地）
python tools/dev/analyze_zeroshot_err.py --pred outputs/zeroshot_test.jsonll
```

⚠️ `run_baseline.py --resume` 有个坑：它会先把已完成的条目**追加**回文件，再写新条目。
对同一个 `--out` 重复跑会翻倍行数（本次出现过 1182 行 / 591 unique）。
→ 用前先删除或改用新文件名；`eval_cer.py` 会重复计入，必须先按 `name` 去重（本次已生成
`outputs/zeroshot_test.jsonl` 并落到本地 `outputs/zeroshot_test.jsonll`）。
