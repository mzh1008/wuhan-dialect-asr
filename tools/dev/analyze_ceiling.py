# -*- coding: utf-8 -*-
"""回答两个问题：数据量够不够 / 天花板到底多高。

三项计算：
  1. 标注自一致性上限：同一个字两次标注「写法相同」的概率（折叠后）。
     任何确定性系统与**下一次**标注的期望一致率都不会超过它。
  2. 模型准确率 × 参考音节的训练频次：若低频音节并不更差，说明不缺数据；
     若高频音节也上不去，说明错在标注而不是样本量。
  3. 语料规模盘点（小时 / 音节 / 说话人）。

用法：python tools/dev/analyze_ceiling.py
"""
import collections
import json
import os
import sys
import wave

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from build_fold_map import fold, strip_tone      # noqa: E402
from wuhan_g2p import HANZI                      # noqa: E402

PRED = os.path.join(ROOT, "outputs", "ipa_v1b_test.jsonl")
WAV = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")


def main():
    sys.stdout.reconfigure(encoding="utf-8")

    # ---------- 0. 语料规模 ----------
    total_sec, n_wav, spk = 0.0, 0, set()
    for s in sorted(os.listdir(WAV)):
        d = os.path.join(WAV, s)
        if not os.path.isdir(d):
            continue
        spk.add(s)
        for f in os.listdir(d):
            if not f.endswith(".wav"):
                continue
            n_wav += 1
            try:
                with wave.open(os.path.join(d, f), "rb") as w:
                    total_sec += w.getnframes() / w.getframerate()
            except Exception:
                pass
    print("=== 语料规模 ===")
    print(f"  {n_wav} 条 / {total_sec / 3600:.2f} 小时 / {len(spk)} 位说话人")

    # ---------- 读标注 ----------
    wb = openpyxl.load_workbook(os.path.join(ROOT, "20261103：语料标注.xlsx"), read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))

    train_spk, test_rows = set(), []
    with open(os.path.join(ROOT, "data", "swift_text", "train.jsonl"), encoding="utf-8") as f:
        for line in f:
            train_spk.add(json.loads(line)["speaker"])

    per_char = collections.defaultdict(collections.Counter)      # 训练集里每字的写法分布
    train_syl = collections.Counter()                            # 训练集音节频次
    same_pair = agree_pairs = 0                                  # 自一致性（全库，按字）
    for r in rows:
        uid = str(r[2] or "").strip()
        text = str(r[5] or "")
        han = [c for c in text if HANZI.match(c)]
        syl = [fold(strip_tone(s))[0] for s in str(r[6] or "").split() if s]
        if not syl or len(han) != len(syl):
            continue
        for c, s in zip(han, syl):
            per_char[c][s] += 1
        if str(r[3] or "") not in train_spk:
            test_rows.append((uid, han, syl))
        else:
            for s in syl:
                train_syl[s] += 1

    # ---------- 1. 自一致性上限 ----------
    num = den = 0
    for c, cnt in per_char.items():
        n = sum(cnt.values())
        if n < 2:
            continue
        den += n * (n - 1)
        num += sum(v * (v - 1) for v in cnt.values())
    print("\n=== 标注自一致性上限（同一个字，两次标注写法相同的概率）===")
    print(f"  {num / den:.1%}   （这才是任何系统与「下一次标注」的期望上限）")
    chars_ge5 = sum(1 for c, v in per_char.items() if sum(v.values()) >= 5)
    print(f"  参与统计：{len(per_char)} 字（≥5 次的 {chars_ge5} 字）")

    # ---------- 2. 模型准确率 × 参考音节训练频次 ----------
    pred = {}
    for line in open(PRED, encoding="utf-8"):
        o = json.loads(line)
        pred[o["name"]] = [fold(x)[0] for x in o["pred"].split()]

    BUCKETS = [(100, "≥100 次"), (20, "20–99"), (5, "5–19"), (1, "1–4"), (0, "0（未见过）")]

    def bucket(n):
        for lo, name in BUCKETS:
            if n >= lo and not (lo == 0 and n > 0):
                return name
        return BUCKETS[-1][1]

    stat = collections.defaultdict(lambda: [0, 0])
    for uid, han, ref in test_rows:
        p = pred.get(uid)
        if not p or len(p) != len(ref):
            continue
        for i, rs in enumerate(ref):
            b = bucket(train_syl.get(rs, 0))
            stat[b][1] += 1
            if p[i] == rs:
                stat[b][0] += 1

    print("\n=== 模型准确率 × 该音节在训练集出现次数 ===")
    print(f"{'桶':12s} {'音节数':>6s} {'模型准确率':>10s}")
    for _, name in BUCKETS:
        ok, n = stat[name]
        if n:
            print(f"{name:12s} {n:6d} {ok / n:10.1%}")
    tot_ok = sum(v[0] for v in stat.values())
    tot_n = sum(v[1] for v in stat.values())
    if tot_n:
        print(f"{'合计':12s} {tot_n:6d} {tot_ok / tot_n:10.1%}")


if __name__ == "__main__":
    main()
