# -*- coding: utf-8 -*-
"""把 IPA 误差按「标注稳定度」分桶，看错误到底来自模型还是来自标注。

思路：同一个字在**训练集**里 折叠后主写法占比 越高，说明标注员对这个音越有一致意见。
   · 若模型在高稳定桶上准、低稳定桶上差  → 错在标注，不在模型
   · 若高稳定桶也差                      → 错在模型/音系规则

用法：python tools/dev/analyze_ipa_by_bucket.py
"""
import collections
import json
import os
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from build_fold_map import fold, strip_tone      # noqa: E402
from wuhan_g2p import HANZI, han_to_ipa_detail   # noqa: E402

import argparse
PRED_DEFAULT = os.path.join(ROOT, "outputs", "ipa_v1b_test.jsonl")
BUCKETS = [(0.8, "稳定 ≥80%"), (0.5, "中等 50–80%"), (-1, "混乱 <50%")]


def bucket_of(share):
    for lo, name in BUCKETS:
        if share >= lo:
            return name
    return BUCKETS[-1][1]


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", default=PRED_DEFAULT, help="含 name/pred 的 jsonl（默认旧权重）")
    PRED = ap.parse_args().pred
    print("预测文件:", os.path.relpath(PRED, ROOT))
    print()
    wb = openpyxl.load_workbook(os.path.join(ROOT, "20261103：语料标注.xlsx"), read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    rows = list(ws.iter_rows(min_row=2, values_only=True))

    # 训练集的字 → 折叠后写法分布
    train_spk = set()
    with open(os.path.join(ROOT, "data", "swift_text", "train.jsonl"), encoding="utf-8") as f:
        for line in f:
            o = json.loads(line)
            train_spk.add(o["speaker"])
    per_char = collections.defaultdict(collections.Counter)
    for r in rows:
        if str(r[3] or "") not in train_spk:
            continue
        han = [c for c in str(r[5] or "") if HANZI.match(c)]
        syl = [strip_tone(s) for s in str(r[6] or "").split() if s]
        if len(han) != len(syl):
            continue
        for c, s in zip(han, syl):
            per_char[c][fold(s)[0]] += 1

    def share_of(c):
        cnt = per_char.get(c)
        if not cnt:
            return None
        n = sum(cnt.values())
        return cnt.most_common(1)[0][1] / n

    pred = {}
    for line in open(PRED, encoding="utf-8"):
        o = json.loads(line)
        pred[o["name"]] = [fold(x)[0] for x in o["pred"].split()]

    stat = collections.defaultdict(lambda: [0, 0, 0])   # bucket -> [模型对, 规则对, 总数]
    for r in rows:
        uid = str(r[2] or "").strip()
        if not uid or uid not in pred:
            continue
        han = [c for c in str(r[5] or "") if HANZI.match(c)]
        ref = [fold(strip_tone(s))[0] for s in str(r[6] or "").split() if s]
        if len(han) != len(ref):
            continue                      # 只用字-音对齐的行，才能把音节归到字
        rule = [fold(d["音段"])[0] for d in han_to_ipa_detail(str(r[5] or ""))]
        p = pred[uid]
        # 两侧都用「按位置比较」：长度一致才比，否则整句跳过（只有 105 句）
        if len(p) != len(ref) or len(rule) != len(ref):
            continue
        for i, c in enumerate(han):
            sh = share_of(c)
            if sh is None:
                continue
            b = bucket_of(sh)
            stat[b][2] += 1
            if p[i] == ref[i]:
                stat[b][0] += 1
            if rule[i] == ref[i]:
                stat[b][1] += 1

    print("按「字在训练集里主写法占比」分桶（折叠后、按位置严格比较）\n")
    print(f"{'桶':14s} {'音节数':>6s} {'模型':>7s} {'规则':>7s} {'模型-规则':>9s}")
    tot = [0, 0, 0]
    for _, name in BUCKETS:
        m, ru, n = stat[name]
        if not n:
            continue
        print(f"{name:14s} {n:6d} {m / n:7.1%} {ru / n:7.1%} {(m - ru) / n:+9.1%}")
        for i in range(3):
            tot[i] += (m, ru, n)[i]
    if tot[2]:
        print(f"{'合计':14s} {tot[2]:6d} {tot[0] / tot[2]:7.1%} {tot[1] / tot[2]:7.1%} {(tot[0] - tot[1]) / tot[2]:+9.1%}")


if __name__ == "__main__":
    main()
