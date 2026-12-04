# -*- coding: utf-8 -*-
"""零样本 baseline 错误分析：把 CER 的编辑操作拆开，区分「同音字选择」与「真实听错」。

用法：
    python tools/dev/analyze_zeroshot_err.py --pred outputs/zeroshot_test.jsonll [--topn 25]

输出：
    reports/zeroshot_err_pairs.csv   每条错误的操作类型与判定
    终端摘要：各类占比、高频混淆对
"""
import argparse
import csv
import json
import re
import sys
import unicodedata
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

PUNCT = re.compile(r"[\s，。、；：？！“”‘’（）《》〈〉【】…—\-·,.!?;:\"'()\[\]]+")


def norm(s):
    return PUNCT.sub("", unicodedata.normalize("NFKC", s or ""))


def align(a, b):
    """返回编辑操作序列 [(op, ref_char, pred_char)]，op ∈ M/S/D/I。"""
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            dp[i][j] = min(dp[i - 1][j] + 1, dp[i][j - 1] + 1,
                           dp[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
    ops = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + (a[i - 1] != b[j - 1]):
            ops.append(("M" if a[i - 1] == b[j - 1] else "S", a[i - 1], b[j - 1]))
            i -= 1
            j -= 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            ops.append(("D", a[i - 1], ""))
            i -= 1
        else:
            ops.append(("I", "", b[j - 1]))
            j -= 1
    return list(reversed(ops))


def py_syl(ch):
    try:
        from pypinyin import lazy_pinyin, Style
        r = lazy_pinyin(ch, style=Style.NORMAL, errors="ignore")
        return r[0] if r else ""
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", default="outputs/zeroshot_test.jsonll")
    ap.add_argument("--out", default="reports/zeroshot_err_pairs.csv")
    ap.add_argument("--topn", type=int, default=25)
    args = ap.parse_args()

    # 方言俗字 ↔ 通用字：模型爱写的同音通用字
    pairs = Counter()
    kind = Counter()
    rows = []

    for line in open(args.pred, encoding="utf-8"):
        r = json.loads(line)
        ref, pred = norm(r["ref"]), norm(r["pred"])
        for op, rc, pc in align(ref, pred):
            if op == "M":
                continue
            if op == "S":
                a, b = py_syl(rc), py_syl(pc)
                if a and a == b:
                    k = "同音替换"
                elif a and b and a[:1] == b[:1]:
                    k = "近音替换(声母同)"
                else:
                    k = "异音替换"
                pairs[f"{rc}->{pc}"] += 1
                rows.append([r["name"], op, rc, pc, a, b, k])
            elif op == "D":
                k = "漏字"
                pairs[f"{rc}->∅"] += 1
                rows.append([r["name"], op, rc, "", py_syl(rc), "", k])
            else:
                k = "多字"
                pairs[f"∅->{pc}"] += 1
                rows.append([r["name"], op, "", pc, "", py_syl(pc), k])
            kind[k] += 1

    tot = sum(kind.values())
    print(f"错误操作总数 {tot}")
    for k, v in kind.most_common():
        print(f"  {k:<14} {v:>5}  {v / max(tot,1) * 100:5.1f}%")

    print(f"\n高频混淆对 top{args.topn}:")
    for p, v in pairs.most_common(args.topn):
        print(f"  {p:<10} {v}")

    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["utt", "op", "ref_char", "pred_char", "ref_py", "pred_py", "kind"])
        w.writerows(rows)
    print(f"\n明细 → {args.out}")


if __name__ == "__main__":
    main()
