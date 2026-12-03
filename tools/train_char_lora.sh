#!/bin/bash
# ============================================================
# 汉字 LoRA 训练：audio → 方言汉字（assistant 目标 = "language Chinese hubei" + 文本）
#
# 用法（在实例上跑，cwd 任意）：
#   bash train_char_lora.sh                 # 全量训练（默认 3 epoch）
#   MAX_STEPS=5 bash train_char_lora.sh     # 5 步 dry-run，先验证能加载数据
#   MAX_LEN=8192 bash train_char_lora.sh    # 加大上下文（音频 token 超长时）
#   TRUNC=left bash train_char_lora.sh   # 万一超长：left 保尾部，right 保头部
#
# 关键：max_length 必须够大。Qwen3-ASR 会把音频展开成一长串 token，
#      2048 不够时 ms-swift 直接丢样本 → ValueError: Failed to retrieve the dataset
# ============================================================
set -uo pipefail

ROOT=${ROOT:-/mnt/workspace/wuhan}
SWIFT=${SWIFT:-/mnt/workspace/venv/bin/swift}
MODEL=${MODEL:-/mnt/workspace/models/Qwen3-ASR-1.7B}

MAX_LEN=${MAX_LEN:-8192}          # 单条最大 token 数（音频+文本）
TRUNC=${TRUNC:-left}              # delete | left | right | split（swift 4.6.1 就这么写）
EPOCHS=${EPOCHS:-3}
MAX_STEPS=${MAX_STEPS:-}           # 非空则只跑这么多步（dry-run 用）
BS=${BS:-2}
GA=${GA:-8}
LR=${LR:-1e-4}
LORA_R=${LORA_R:-8}
LORA_A=${LORA_ALPHA:-32}
NUM_WORKERS=${NUM_WORKERS:-2}
OUT=${OUT:-$ROOT/output/char}

TRAIN=$ROOT/data/swift_text/train.jsonl
DEV=$ROOT/data/swift_text/dev.jsonl

echo "=========== 汉字 LoRA 训练 ==========="
echo "model      : $MODEL"
echo "train/dev  : $TRAIN / $DEV"
echo "max_length : $MAX_LEN   truncation: $TRUNC"
echo "epochs     : $EPOCHS   max_steps: ${MAX_STEPS:-<全量>}"
echo "bs/ga/lr   : $BS / $GA / $LR   lora r/a: $LORA_R / $LORA_A"
echo "output     : $OUT"
echo "======================================"

# --- 前置检查：早失败好过跑一半 ---
fail=0
[ -x "$SWIFT" ] || { echo "[FAIL] swift 不存在: $SWIFT"; fail=1; }
[ -d "$MODEL" ] || { echo "[FAIL] 模型目录不存在: $MODEL"; fail=1; }
[ -f "$TRAIN" ] || { echo "[FAIL] 训练集不存在: $TRAIN"; fail=1; }
[ -f "$DEV" ]   || { echo "[FAIL] 验证集不存在: $DEV"; fail=1; }
[ "$fail" -eq 0 ] || exit 1

# 数据里第一条的音频是否存在（路径被 remap_paths.py 改写过，抽查一条）
FIRST_AUDIO=$(python3 -c "
import json,sys
line=open('$TRAIN',encoding='utf-8').readline()
print(json.loads(line)['audios'][0])
" 2>/dev/null)
if [ -n "$FIRST_AUDIO" ] && [ ! -f "$FIRST_AUDIO" ]; then
  echo "[FAIL] 数据里的音频路径不存在: $FIRST_AUDIO"
  echo "       先跑 python3 tools/remap_paths.py"
  exit 1
fi
echo "[ok] 前置检查通过（样例音频: ${FIRST_AUDIO:-无}）"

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

# 截断策略：ms-swift 4.6.1 只认 delete / left / right / split（注意不是 truncate_left）
[ -n "$TRUNC" ] && ARGS+=(--truncation_strategy "$TRUNC")

# dry-run：只跑几步
if [ -n "$MAX_STEPS" ]; then
  ARGS+=(--max_steps "$MAX_STEPS")
fi

echo "[run] $SWIFT sft ${ARGS[*]}"
"$SWIFT" sft "${ARGS[@]}"
CODE=$?

echo "======================================"
echo "EXIT=$CODE"
if [ "$CODE" -eq 0 ]; then
  echo "[DONE] checkpoint: $OUT"
  ls -d "$OUT"/v*/ 2>/dev/null | tail -3
  echo "下一步：bash eval_lora.sh --ckpt \$(ls -d $OUT/v*/ | tail -1)"
else
  echo "[FAIL] 看最后 40 行错误。常见原因："
  echo "  1) Failed to retrieve the dataset → 调大 MAX_LEN（8192/16384）或换 TRUNC"
  echo "  2) ModuleNotFoundError: qwen_asr   → venv 里 transformers 必须是 4.57.6"
  echo "  3) CUDA OOM                        → BS=1 GA=16 MAX_LEN=4096"
fi
exit $CODE
