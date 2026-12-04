#!/bin/bash
# ============================================================
# LoRA 评测：合并权重 → 推理 test(G0580) 591 条 → eval_cer
# 口径固定，不许改：test=G0580、591 条、tools/eval/eval_cer.py
#
# 用法：
#   bash eval_lora.sh --ckpt /mnt/workspace/wuhan/output/char/v0-xxxx/checkpoint-500
#   bash eval_lora.sh --base            # 重跑零样本基线（对照用，锚点 7.29%）
#   TAG=mytag bash eval_lora.sh --base  # 自定义输出名
# ============================================================
set -uo pipefail

ROOT=${ROOT:-/mnt/workspace/wuhan}
SWIFT=${SWIFT:-/mnt/workspace/venv/bin/swift}
PY_EVAL=${PY_EVAL:-/mnt/workspace/venv/bin/python}
PY_ASR=${PY_ASR:-/mnt/workspace/venv_asr/bin/python}
BASE_MODEL=${BASE_MODEL:-/mnt/workspace/models/Qwen3-ASR-1.7B}
AUDIO_ROOT=${AUDIO_ROOT:-$ROOT/Wuhan_Dialect_Scripted_Speech_Corpus/WAV}

CKPT=""
MODE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ckpt) CKPT="$2"; shift 2 ;;
    --base) MODE="base"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

if [ -z "$CKPT" ] && [ "$MODE" != "base" ]; then
  echo "用法: bash eval_lora.sh --ckpt <checkpoint目录>  |  bash eval_lora.sh --base"
  exit 2
fi

cd "$ROOT" || exit 1

if [ "$MODE" = "base" ]; then
  TAG=${TAG:-baseline}
  MODEL_DIR="$BASE_MODEL"
else
  [ -d "$CKPT" ] || { echo "[FAIL] checkpoint 不存在: $CKPT"; exit 1; }
  TAG=${TAG:-$(basename "$(dirname "$CKPT")")-$(basename "$CKPT")}
  MODEL_DIR="$ROOT/output/merged/$TAG"
  echo "=========== 合并 LoRA ==========="
  echo "adapter : $CKPT"
  echo "merged  : $MODEL_DIR"
  rm -rf "$MODEL_DIR"
  "$SWIFT" export \
    --adapters "$CKPT" \
    --merge_lora true \
    --output_dir "$MODEL_DIR" \
    --torch_dtype bfloat16
  if [ $? -ne 0 ] || [ ! -f "$MODEL_DIR/config.json" ]; then
    echo "[FAIL] 合并失败（可用 --merge_lora true 手动重试，看报错）"
    exit 1
  fi
  echo "[ok] 合并完成"
fi

PRED="$ROOT/outputs/eval_${TAG}.jsonl"

echo "=========== 推理 test 591 条 ==========="
echo "model : $MODEL_DIR"
echo "out   : $PRED"
rm -f "$PRED"          # 绝不用 --resume：会追加导致行数翻倍
"$PY_ASR" tools/run_baseline.py \
  --model "$MODEL_DIR" \
  --split test \
  --audio-root "$AUDIO_ROOT" \
  --out "$PRED" \
  --batch-size 8
CODE=$?
if [ $CODE -ne 0 ]; then
  echo "[FAIL] 推理失败 EXIT=$CODE"
  exit $CODE
fi

# 后处理：① 剥掉模型吐出来的 "language Chinese hubei" 前缀
#         ② 按 name 去重   ③ 统计空预测
# 教训：LoRA 把训练目标里的语言标记学成了正文，不剥前缀 CER 会虚高到 199%
"$PY_EVAL" - "$PRED" <<'PY'
import json, re, sys
p = sys.argv[1]
rows = [json.loads(l) for l in open(p, encoding='utf-8') if l.strip()]

PRE = re.compile(r'^\s*(language)?\s*chinese\s*hubei\s*[:：,，]?\s*', re.I)
npre = 0
for r in rows:
    pred = r.get('pred') or ''
    new = PRE.sub('', pred)
    if new != pred:
        npre += 1
    r['pred'] = new

by = {}
for r in rows:
    by.setdefault(r['name'], r)
print(f"推理条数 {len(rows)}  去重后 {len(by)}  剥前缀 {npre}")

with open(p, 'w', encoding='utf-8') as f:
    for r in by.values():
        f.write(json.dumps(r, ensure_ascii=False) + '\n')

empty = sum(1 for r in by.values() if not (r.get('pred') or '').strip())
print(f"空预测 {empty} 条")
PY

echo "=========== CER ==========="
"$PY_EVAL" tools/eval/eval_cer.py --pred "$PRED"

echo "======================================"
echo "对照锚点（零样本）：CER 7.29% / SER 39.59% / 整句全对 60.41%"
echo "达标线：CER ≤5.8%  ；有效线：≤6.5%"
echo "明细：$PRED"
