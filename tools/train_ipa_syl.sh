#!/bin/bash
# ============================================================
# IPA 音节级训练（A4）：audio → 音节序列（无声调）
#   target 形如：lo iaŋ sɿ yen（v2 符号、折叠后、音节空格分隔）
#
# 用法（在实例上跑）：
#   MAX_STEPS=5 bash train_ipa_syl.sh      # 5 步 dry-run，先验证能加载数据
#   bash train_ipa_syl.sh                  # 1 epoch 全量（约 10–15 分钟）
#
# 与 train_char_lora.sh 的差异只有三处：
#   数据换成 data/swift_ipa_syl/、默认 1 epoch、输出目录单列
# 其余超参完全一致，保证「汉字 vs IPA」两侧可比。
# ============================================================
set -uo pipefail

ROOT=${ROOT:-/mnt/workspace/wuhan}
SWIFT=${SWIFT:-/mnt/workspace/venv/bin/swift}
MODEL=${MODEL:-/mnt/workspace/models/Qwen3-ASR-1.7B}

MAX_LEN=${MAX_LEN:-8192}
TRUNC=${TRUNC:-left}
EPOCHS=${EPOCHS:-1}
MAX_STEPS=${MAX_STEPS:-}
BS=${BS:-2}
GA=${GA:-8}
LR=${LR:-1e-4}
LORA_R=${LORA_R:-8}
LORA_A=${LORA_ALPHA:-32}
NUM_WORKERS=${NUM_WORKERS:-2}
OUT=${OUT:-$ROOT/output/ipa_syl_1ep}

TRAIN=$ROOT/data/swift_ipa_syl/train.jsonl
DEV=$ROOT/data/swift_ipa_syl/dev.jsonl

echo "=========== IPA 音节级训练 ==========="
echo "model      : $MODEL"
echo "train/dev  : $TRAIN / $DEV"
echo "max_length : $MAX_LEN   truncation: $TRUNC"
echo "epochs     : $EPOCHS   max_steps: ${MAX_STEPS:-<全量>}"
echo "bs/ga/lr   : $BS / $GA / $LR   lora r/a: $LORA_R / $LORA_A"
echo "output     : $OUT"
echo "======================================"

fail=0
[ -x "$SWIFT" ] || { echo "[FAIL] swift 不存在: $SWIFT"; fail=1; }
[ -d "$MODEL" ] || { echo "[FAIL] 模型目录不存在: $MODEL"; fail=1; }
[ -f "$TRAIN" ] || { echo "[FAIL] 训练集不存在: $TRAIN"; fail=1; }
[ -f "$DEV" ]   || { echo "[FAIL] 验证集不存在: $DEV"; fail=1; }
[ "$fail" -eq 0 ] || exit 1

FIRST_AUDIO=$(python3 -c "
import json
line=open('$TRAIN',encoding='utf-8').readline()
print(json.loads(line)['audios'][0])
" 2>/dev/null)
if [ -n "$FIRST_AUDIO" ] && [ ! -f "$FIRST_AUDIO" ]; then
  echo "[FAIL] 数据里的音频路径不存在: $FIRST_AUDIO"
  echo "       先跑 python3 tools/remap_paths.py data/swift_ipa_syl"
  exit 1
fi
echo "[ok] 前置检查通过（样例音频: ${FIRST_AUDIO:-无}）"
echo "[ok] 训练集 $(wc -l < "$TRAIN") 行 / 验证集 $(wc -l < "$DEV") 行"

mkdir -p "$OUT"

ARGS=(
  --model "$MODEL"
  --tuner_type lora
  --dataset "$TRAIN"
  --val_dataset "$DEV"
  --torch_dtype bfloat16
  --num_train_epochs "$EPOCHS"
  --per_device_train_batch_size "$BS"
  --gradient_accumulation_steps "$GA"
  --learning_rate "$LR"
  --lora_rank "$LORA_R"
  --lora_alpha "$LORA_A"
  --lora_dropout 0.05
  --target_modules all-linear
  --freeze_vit true
  --freeze_aligner true
  --max_length "$MAX_LEN"
  --gradient_checkpointing true
  --dataloader_num_workers "$NUM_WORKERS"
  --logging_steps 1
  --save_steps 200
  --save_total_limit 2
  --output_dir "$OUT"
)

[ -n "$TRUNC" ] && ARGS+=(--truncation_strategy "$TRUNC")
[ -n "$MAX_STEPS" ] && ARGS+=(--max_steps "$MAX_STEPS")

echo "[run] $SWIFT sft ${ARGS[*]}"
"$SWIFT" sft "${ARGS[@]}"
CODE=$?

echo "======================================"
echo "EXIT=$CODE"
if [ "$CODE" -eq 0 ]; then
  echo "[DONE] checkpoint: $OUT"
  ls -d "$OUT"/v*/ 2>/dev/null | tail -3
  echo "下一步：bash eval_ipa_syl.sh --ckpt \$(ls -d $OUT/v*/ | tail -1)"
else
  echo "[FAIL] 看最后 40 行错误："
  echo "  1) Failed to retrieve the dataset → MAX_LEN=16384 或 TRUNC=delete"
  echo "  2) CUDA OOM                        → BS=1 GA=16 MAX_LEN=4096"
fi
exit $CODE
