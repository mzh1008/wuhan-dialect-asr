#!/bin/bash
# ============================================================
# A5 评测：合并 LoRA → 推理 test(G0580) 591 条 → eval_ipa 双轨出数
#
# 用法：
#   bash eval_ipa_syl.sh --ckpt /mnt/workspace/wuhan/output/ipa_syl_1ep/v0-xxx/checkpoint-200
#   bash eval_ipa_syl.sh --base        # 零样本对照（锚点：模型没见过武汉话 → 会低到没法看，仅作参照）
#
# 口径固定：data/swift_ipa_syl/test.jsonl（= G0580，591 条）
# ============================================================
set -uo pipefail

ROOT=${ROOT:-/mnt/workspace/wuhan}
SWIFT=${SWIFT:-/mnt/workspace/venv/bin/swift}
PY_EVAL=${PY_EVAL:-/mnt/workspace/venv/bin/python}
PY_ASR=${PY_ASR:-/mnt/workspace/venv_asr/bin/python}
BASE_MODEL=${BASE_MODEL:-/mnt/workspace/models/Qwen3-ASR-1.7B}
AUDIO_ROOT=${AUDIO_ROOT:-$ROOT/Wuhan_Dialect_Scripted_Speech_Corpus/WAV}
SYLDIR=${SYLDIR:-$ROOT/data/swift_ipa_syl}

CKPT=""
MODE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ckpt) CKPT="$2"; shift 2 ;;
    --base) MODE="base"; shift ;;
    *) echo "未知参数: $1"; exit 2 ;;
  esac
done

if [ -z "$CKPT" ] && [ "$MODE" != "base" ]; then
  echo "用法: bash eval_ipa_syl.sh --ckpt <checkpoint>  |  bash eval_ipa_syl.sh --base"; exit 2
fi

cd "$ROOT" || exit 1

if [ "$MODE" = "base" ]; then
  TAG=${TAG:-ipa_baseline}
  MODEL_DIR="$BASE_MODEL"
else
  [ -d "$CKPT" ] || { echo "[FAIL] checkpoint 不存在: $CKPT"; exit 1; }
  TAG=${TAG:-ipa-$(basename "$(dirname "$CKPT")")-$(basename "$CKPT")}
  MODEL_DIR="$ROOT/output/merged/$TAG"
  echo "=========== 合并 LoRA ==========="
  rm -rf "$MODEL_DIR"
  "$SWIFT" export --adapters "$CKPT" --merge_lora true \
    --output_dir "$MODEL_DIR" --torch_dtype bfloat16
  [ -f "$MODEL_DIR/config.json" ] || { echo "[FAIL] 合并失败"; exit 1; }
  echo "[ok] 合并完成 → $MODEL_DIR"
fi

PRED="$ROOT/outputs/${TAG}.jsonl"
echo "=========== 推理 test 591 条（音节目标）==========="
rm -f "$PRED"        # 绝不用 --resume：会追加导致行数翻倍
"$PY_ASR" tools/run_baseline.py \
  --model "$MODEL_DIR" \
  --split test \
  --data-dir "$SYLDIR" \
  --audio-root "$AUDIO_ROOT" \
  --out "$PRED" \
  --batch-size 8 \
  --max-new-tokens 128
CODE=$?
[ $CODE -eq 0 ] || { echo "[FAIL] 推理失败 EXIT=$CODE"; exit $CODE; }

# 按 name 去重（run_baseline 理论上不会重复，保险）
"$PY_EVAL" - "$PRED" <<'PY'
import json, sys
p = sys.argv[1]
rows = [json.loads(l) for l in open(p, encoding='utf-8') if l.strip()]
by = {}
for r in rows:
    by.setdefault(r['name'], r)
print(f"推理条数 {len(rows)}  去重后 {len(by)}")
with open(p, 'w', encoding='utf-8') as f:
    for r in by.values():
        f.write(json.dumps(r, ensure_ascii=False) + '\n')
PY

echo "=========== 音节级评测（三口径）==========="
"$PY_EVAL" tools/eval/eval_ipa.py --pred "$PRED" --split test --out "$ROOT/reports/ipa_${TAG}.md"

echo "======================================"
echo "预期区间：折叠后音节准确率 60–70%、PER 12–18%"
echo "明细：$PRED"
