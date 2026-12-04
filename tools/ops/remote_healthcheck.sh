#!/bin/bash
# ============================================================
# 开机自检：10 分钟内确认实例可用、环境没坏、没有第二个会话在跑
#
# 用法（本地 Git Bash，在项目根目录跑）：
#   bash tools/ops/remote_healthcheck.sh            # 默认走 ssh 别名 dsw
#   ALIAS=dsw2 bash tools/ops/remote_healthcheck.sh
#
# 输出：每行 ok / fail / warn，最后汇总；有 fail 则 exit 1
# ============================================================
set -uo pipefail

ALIAS=${ALIAS:-dsw}
ROOT=/mnt/workspace/wuhan
MODEL=/mnt/workspace/models/Qwen3-ASR-1.7B
VENV=/mnt/workspace/venv
VENV_ASR=/mnt/workspace/venv_asr

NFAIL=0
NWARN=0
pass() { echo "  ok    $*"; }
fail() { echo "  FAIL  $*"; NFAIL=$((NFAIL+1)); }
warn() { echo "  warn  $*"; NWARN=$((NWARN+1)); }

echo "=========== 1. SSH 连通 ==========="
if ! ssh -o ConnectTimeout=20 -o BatchMode=yes "$ALIAS" "true" 2>/dev/null; then
  echo "  FAIL  连不上 ($ALIAS)。检查 proxyclient 是否在跑、实例是否开机、TOML 是否过期"
  exit 1
fi
pass "ssh $ALIAS 可用"

echo "=========== 2. 远端状态 ==========="
OUT=$(ssh -o ConnectTimeout=20 "$ALIAS" 'bash -s' <<'REMOTE' 2>&1
ROOT=/mnt/workspace/wuhan
MODEL=/mnt/workspace/models/Qwen3-ASR-1.7B
VENV=/mnt/workspace/venv
VENV_ASR=/mnt/workspace/venv_asr

echo "HOST=$(hostname)"
echo "UP=$(uptime | sed 's/.*up //; s/,.*//')"
echo "LOAD=$(cut -d' ' -f1-3 /proc/loadavg)"

GPU=$(nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv,noheader 2>/dev/null | head -1)
echo "GPU=${GPU:-none}"

# 会话数（含本脚本自己这一条，正常应为 1）
SESS=$(ps -eo pid,etime,cmd | grep 'sshd-session: root@notty' | grep -v grep | wc -l)
echo "SESSIONS=$SESS"
echo "SESSION_DETAIL_BEGIN"
ps -eo pid,etime,cmd | grep 'sshd-session: root@notty' | grep -v grep | sed 's/^/  /'
echo "SESSION_DETAIL_END"

# 有没有正在跑的训练/推理
BUSY=$(ps -eo cmd | grep -E 'tools/(run_baseline|train)|swift sft' | grep -v grep | wc -l)
echo "BUSY=$BUSY"

# 环境
echo "VENV=$("$VENV/bin/python" -c 'import swift,transformers,torch;print(f"swift {swift.__version__} | tf {transformers.__version__} | cuda {torch.cuda.is_available()}")' 2>&1 | tail -1)"
echo "VENVASR=$("$VENV_ASR/bin/python" -c 'import qwen_asr,transformers;print("qwen_asr ok | tf", transformers.__version__)' 2>&1 | tail -1)"

# 模型分片字节数（期望 4220320824 / 478200688）
echo "MODEL=$(python3 -c "
import os
p='$MODEL'
if not os.path.isdir(p):
    print('MISSING'); raise SystemExit
want={'model-00001-of-00002.safetensors':4220320824,'model-00002-of-00002.safetensors':478200688}
bad=[]
for k,v in want.items():
    f=os.path.join(p,k)
    s=os.path.getsize(f) if os.path.exists(f) else -1
    if s!=v: bad.append(f'{k}={s}')
print('OK' if not bad else 'BAD ' + ','.join(bad))
" 2>&1 | tail -1)"

# 数据
echo "TRAIN=$(wc -l < $ROOT/data/swift_text/train.jsonll 2>/dev/null || echo 0)"
echo "DEV=$(wc -l < $ROOT/data/swift_text/dev.jsonl 2>/dev/null || echo 0)"
echo "TEST=$(wc -l < $ROOT/data/swift_text/test.jsonll 2>/dev/null || echo 0)"
echo "WAV=$(find $ROOT/Wuhan_Dialect_Scripted_Speech_Corpus/WAV -name '*.wav' 2>/dev/null | wc -l)"
REMOTE
)

get() { echo "$OUT" | grep "^$1=" | head -1 | cut -d= -f2-; }

HOST=$(get HOST); UP=$(get UP); LOAD=$(get LOAD); GPU=$(get GPU)
SESS=$(get SESSIONS); BUSY=$(get BUSY)
VENVV=$(get VENV); VENVASRV=$(get VENVASR); MODELCHK=$(get MODEL)
TR=$(get TRAIN); DV=$(get DEV); TS=$(get TEST); WV=$(get WAV)

[ -n "$HOST" ] && pass "hostname: $HOST   uptime: $UP   load: $LOAD" || fail "取不到远端信息（输出异常）"
[ "$GPU" != "none" ] && [ -n "$GPU" ] && pass "GPU: $GPU" || fail "GPU 不可见（驱动/cuda-compat 问题）"

case "$VENVV" in
  *"cuda True"*) pass "venv 训练环境: $VENVV" ;;
  *) fail "venv 训练环境异常: ${VENVV:-空}" ;;
esac
case "$VENVASRV" in
  *qwen_asr*) pass "venv_asr 推理环境: $VENVASRV" ;;
  *) fail "venv_asr 推理环境异常: ${VENVASRV:-空}" ;;
esac

[ "$MODELCHK" = "OK" ] && pass "模型两分片字节数与预期一致" || fail "模型文件不对: $MODELCHK"

[ "$TR" = "3899" ] && pass "训练集 3899 条" || fail "训练集行数=$TR（应为 3899）"
[ "$DV" = "592" ]  && pass "验证集 592 条"  || fail "验证集行数=$DV（应为 592）"
[ "$TS" = "591" ]  && pass "测试集 591 条"  || fail "测试集行数=$TS（应为 591）"
[ "$WV" = "5082" ] && pass "音频 5082 条"   || fail "音频数=$WV（应为 5082）"

# 会话：1 = 只有本脚本；>1 说明可能有第二个 agent 在跑
if [ "${SESS:-0}" -le 1 ]; then
  pass "只有本会话（无第二个 agent）"
else
  warn "检测到 $SESS 条 ssh 会话，可能有第二个会话在跑："
  echo "$OUT" | sed -n '/SESSION_DETAIL_BEGIN/,/SESSION_DETAIL_END/p' | grep -v SESSION_DETAIL | head -6
fi

if [ "${BUSY:-0}" -eq 0 ]; then
  pass "无正在跑的训练/推理进程（GPU 空闲）"
else
  warn "有 $BUSY 个训练/推理进程在跑，开训前先确认是谁的"
fi

echo "============================================"
if [ "$NFAIL" -eq 0 ]; then
  echo "自检通过（warn $NWARN 项）→ 可以进 P0-1 dry-run："
  echo "  ssh $ALIAS \"cd $ROOT && MAX_STEPS=5 bash train_char_lora.sh\""
  exit 0
else
  echo "自检未通过：$NFAIL 项 FAIL，$NWARN 项 warn → 先修，别开训"
  exit 1
fi
