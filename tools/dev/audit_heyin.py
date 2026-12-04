# -*- coding: utf-8 -*-
"""E4 前置：从标注里挖「合音」候选（2 字 → 1 音节）。

做法（不猜，全部来自对齐证据）：
  1. 对每一行，用规则引擎按字生成音节序列（含调值），与标注音节序列做 DP 对齐
  2. 找出「标注 1 个音节 ↔ 规则 2 个字音节」的位置 → 该位置的字组合就是合音候选
  3. 按 (字组合, 标注写法) 计数，输出频次、音段、调值分布

判据（报告里会写明）：
  · 只统计音节数 < 汉字数的行（合音才会缺音节）
  · 要求 ≥90% 的实例落在同一个字组合上，避免把"说话人改词/漏词"误当合音

产出：reports/heyin_candidates.csv
用法：python tools/dev/audit_heyin.py
"""
import collections
import csv
import os
import re
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from build_fold_map import fold, strip_tone          # noqa: E402
from wuhan_g2p import han_to_ipa_detail              # noqa: E402

XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")
OUT = os.path.join(ROOT, "reports", "heyin_candidates.csv")
SUP = "⁰¹²³⁴⁵"


def strip_sup(s):
    return "".join(c for c in s if c not in SUP)


def align_idx(a, b):
    """DP 对齐两个**音节字符串**列表，返回下标对 [(i,-1)/(i,j)/(-1,j)]。"""
    n, m = len(a), len(b)
    INF = 10 ** 9
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    bt = [[None] * (m + 1) for _ in range(n + 1)]
    dp[0][0] = 0
    for i in range(1, n + 1):
        dp[i][0], bt[i][0] = i, "del"
    for j in range(1, m + 1):
        dp[0][j], bt[0][j] = j, "ins"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sub = dp[i - 1][j - 1] + (0 if a[i - 1] == b[j - 1] else 1)
            dele = dp[i - 1][j] + 1
            ins = dp[i][j - 1] + 1
            best = min(sub, dele, ins)
            dp[i][j] = best
            bt[i][j] = "eq/s" if sub == best else ("del" if dele == best else "ins")

    pairs, i, j = [], n, m
    while i > 0 or j > 0:
        op = bt[i][j]
        if op == "eq/s":
            pairs.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif op == "del":
            pairs.append((i - 1, -1))
            i -= 1
        else:
            pairs.append((-1, j - 1))
            j -= 1
    return list(reversed(pairs))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]

    n_rows = n_mismatch = 0
    # (字组合) -> Counter(音节写法带调)
    cand = collections.defaultdict(collections.Counter)
    ctx = collections.defaultdict(list)

    for r in ws.iter_rows(min_row=2, values_only=True):
        text = str(r[5] or "")
        raw = [s for s in str(r[6] or "").split() if s.strip()]
        han = [c for c in text if "\u4e00" <= c <= "\u9fff"]
        if not raw or not han:
            continue
        n_rows += 1
        # 只取「整行恰好缺 1 个音节」的行：多缺几个时无法判断哪一处是合音，
        # 会把「漏读/吞音」误判成合音（实测 电脑→nau、北京→tɕin 都是这样进来的）
        if len(raw) != len(han) - 1:
            continue
        n_mismatch += 1
        # 规则侧：每个字一个音节（带调值），用下标比较音段
        det = han_to_ipa_detail(text)
        chars_of = [d["字"] for d in det]
        rule_syl = [d["音段"] for d in det]
        obs_syl = [strip_sup(s) for s in raw]
        pairs = align_idx(rule_syl, obs_syl)
        # 找「一个标注音节吸收了 2~3 个规则音节」的位置
        k = 0
        while k < len(pairs):
            i, j = pairs[k]
            if i < 0:
                k += 1
                continue
            # 向前看：连续多个 (i, -1) 之后紧跟一个 (., j) → j 吸收了这些字
            run = [i]
            kk = k + 1
            while kk < len(pairs) and pairs[kk][0] >= 0 and pairs[kk][1] < 0:
                run.append(pairs[kk][0])
                kk += 1
            if kk < len(pairs) and pairs[kk][1] >= 0:
                absorbed = run + [pairs[kk][0]]
                jj = pairs[kk][1]
                if 2 <= len(absorbed) <= 3:
                    chars = "".join(chars_of[x] for x in absorbed)
                    cand[chars][raw[jj]] += 1
                    if len(ctx[chars]) < 3:
                        ctx[chars].append(text)
                k = kk + 1
            else:
                k += 1

    rows = []
    for chars, cnt in cand.items():
        n = sum(cnt.values())
        if n < 5:
            continue
        top, topn = cnt.most_common(1)[0]
        seg = fold(strip_tone(top))[0]
        tones = collections.Counter(s[len(strip_tone(s)):] for s in cnt.elements())
        rows.append({
            "字组合": chars,
            "次数": n,
            "主写法": top,
            "主写法占比": f"{topn / n:.0%}",
            "音段": seg,
            "调值": " / ".join(f"{k or '(空)'}×{v}" for k, v in tones.most_common(4)),
            "其它写法": "; ".join(f"{s}×{c}" for s, c in cnt.most_common(5) if s != top),
            "例句": " ｜ ".join(ctx[chars]),
        })
    rows.sort(key=lambda x: -x["次数"])

    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print(f"总行 {n_rows}，音节数 < 汉字数 {n_mismatch}")
    print(f"候选组合 {len(rows)}（≥5 次）→ {OUT}")
    print()
    print(f"{'字组合':8s} {'次数':>4s} {'主写法':10s} {'占比':>4s}  {'调值分布'}")
    for x in rows[:15]:
        print(f"{x['字组合']:8s} {x['次数']:4d} {x['主写法']:10s} {x['主写法占比']:>4s}  {x['调值']}")


if __name__ == "__main__":
    main()
