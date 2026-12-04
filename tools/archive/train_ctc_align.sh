#!/bin/bash
# ============================================================
# Job A：CTC 声母/韵母识别器（~83 单元）→ 给强制对齐用
#
# 用法（在实例上跑）：
#   bash tools/archive/train_ctc_align.sh                      # 30 epoch，约 30–40 分钟
#   bash tools/archive/train_ctc_align.sh --max-steps 20       # dry-run，先验链路
#   EPOCHS=3 bash tools/archive/train_ctc_align.sh             # 短跑看趋势
#
# 显存：bs=16 时约 2 GB（和 Job B 同时训也够）
# ============================================================
set -uo pipefail

ROOT=${ROOT:-/mnt/workspace/wuhan}
PY=${PY:-/mnt/workspace/venv/bin/python}
DATA=${DATA:-$ROOT/data/ctc}
OUT=${OUT:-$ROOT/output/ctc_a}
LOG=${LOG:-$ROOT/logs/ctc_a.log}

echo "=========== Job A · CTC 对齐器 ==========="
echo "python : $PY"
echo "data   : $DATA"
echo "output : $OUT"
echo "=========================================="

[ -x "$PY" ] || { echo "[FAIL] python 不存在: $PY"; exit 1; }
for f in train.npz dev.npz vocab.json; do
  [ -f "$DATA/$f" ] || { echo "[FAIL] 缺 $DATA/$f：先跑 python tools/archive/build_ctc_data.py"; exit 1; }
done

mkdir -p "$OUT" "$(dirname "$LOG")"
"$PY" tools/archive/train_ctc.py --task align --data "$DATA" --out "$OUT" --epochs "${EPOCHS:-30}" "$@" \
  2>&1 | tee "$LOG"
CODE=${PIPESTATUS[0]}

echo "=========================================="
echo "EXIT=$CODE  日志 $LOG"
[ "$CODE" -eq 0 ] && echo "下一步：python tools/archive/ctc_align.py --ckpt $OUT/best.pt --split test"
exit "$CODE"
