#!/bin/bash
# ============================================================
# Job B：CTC 本调识别器（6 类：阴/阳/上/去/轻声/合音）
#   标签来自 wuhan_g2p.han_to_ipa_detail 的调类（确定性规则，100% 可复现）
#   CTC 只吃序列顺序、不需要时间戳 → 不依赖 Job A，可与 A 同时训
#
# 用法（在实例上跑）：
#   bash tools/archive/train_ctc_tone.sh
#   bash tools/archive/train_ctc_tone.sh --max-steps 20        # dry-run
# ============================================================
set -uo pipefail

ROOT=${ROOT:-/mnt/workspace/wuhan}
PY=${PY:-/mnt/workspace/venv/bin/python}
DATA=${DATA:-$ROOT/data/ctc}
OUT=${OUT:-$ROOT/output/ctc_b}
LOG=${LOG:-$ROOT/logs/ctc_b.log}

echo "=========== Job B · CTC 本调器 ==========="
echo "python : $PY"
echo "data   : $DATA"
echo "output : $OUT"
echo "=========================================="

[ -x "$PY" ] || { echo "[FAIL] python 不存在: $PY"; exit 1; }
for f in train.npz dev.npz vocab.json; do
  [ -f "$DATA/$f" ] || { echo "[FAIL] 缺 $DATA/$f：先跑 python tools/archive/build_ctc_data.py"; exit 1; }
done

mkdir -p "$OUT" "$(dirname "$LOG")"
"$PY" tools/archive/train_ctc.py --task tone --data "$DATA" --out "$OUT" --epochs "${EPOCHS:-25}" "$@" \
  2>&1 | tee "$LOG"
CODE=${PIPESTATUS[0]}

echo "=========================================="
echo "EXIT=$CODE  日志 $LOG"
[ "$CODE" -eq 0 ] && echo "下一步：python tools/archive/ctc_align.py --ckpt $OUT/best.pt --tone-ckpt 用于 sandhi_table.py"
exit "$CODE"
