# -*- coding: utf-8 -*-
"""不用音频、只用标注：两字组「本调→表层调值」统计表可行性实测。

思路：标注里的调值不可复现（同人同字同上下文复现率 33.6%），
但**按调类组合聚合**后分布可能很集中（例如上声+上声 → 44）。
若集中，就能直接查表给"这一段读什么调值"，不需要 F0、不需要对齐。

产出：
  data/sandhi_from_anno.csv   每个 (调类1,调类2) 格：n、最常见调值对、占比
  控制台：单元分布、格内集中度、留一说话人复现

用法：python tools/dev/analyze_sandhi_from_annotation.py
"""
import collections
import csv
import os
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
from wuhan_g2p import han_to_ipa_detail  # noqa: E402

XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")
SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5"}
EMPTY = "∅"


def split_tone(syl):
    """'tsʰaŋ⁴²' -> ('tsʰaŋ', '42')"""
    val = "".join(SUP.get(c, "") for c in syl)
    seg = "".join(c for c in syl if c not in SUP)
    return seg, val


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    rows = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        uid = str(r[2] or "").strip()
        spk = str(r[3] or "").strip()
        text, ipa = str(r[5] or ""), str(r[6] or "")
        if uid and ipa.strip():
            rows.append((uid, spk, text, ipa))

    pair = collections.defaultdict(collections.Counter)
    single = collections.defaultdict(collections.Counter)
    per_spk_pair = collections.defaultdict(list)
    n_used = n_syl = 0

    for uid, spk, text, ipa in rows:
        det = han_to_ipa_detail(text)
        syls = [s for s in ipa.split() if s.strip()]
        if not det or len(det) != len(syls):
            continue
        vals = [split_tone(s) for s in syls]
        cls = [d["调类"] for d in det]
        n_used += 1
        for c, (_seg, v) in zip(cls, vals):
            n_syl += 1
            single[c][v] += 1
        for i in range(len(cls) - 1):
            if "合音" in (cls[i], cls[i + 1]):
                continue
            key = (cls[i], cls[i + 1])
            vv = (vals[i][1], vals[i + 1][1])
            pair[key][vv] += 1
            per_spk_pair[spk].append((key, vv))

    print(f"可用句 {n_used} / 音节 {n_syl}")
    print("\n1) 单字（不分上下文）调值分布，前 3：")
    for c in ("阴平", "阳平", "上声", "去声", "轻声"):
        tot = sum(single[c].values()) or 1
        top = single[c].most_common(3)
        print(f"   {c:4s} n={tot:5d}  " +
              "  ".join(f"{(v or EMPTY)}:{n} ({n / tot:.0%})" for v, n in top))

    cells = [(k, c) for k, c in pair.items() if sum(c.values()) >= 30]
    print(f"\n2) 两字组：共 {len(pair)} 格，n≥30 的 {len(cells)} 格")
    out, shares = [], []
    for k, c in sorted(cells, key=lambda kv: -sum(kv[1].values())):
        n = sum(c.values())
        (v1, v2), cnt = c.most_common(1)[0]
        shares.append(cnt / n)
        out.append({"调类1": k[0], "调类2": k[1], "n": n,
                    "最常见": f"{v1 or EMPTY}+{v2 or EMPTY}", "占比": round(cnt / n, 3),
                    "不同实现数": len(c)})
    if shares:
        print(f"   格内最常见实现占比：中位 {sorted(shares)[len(shares) // 2]:.2f}  "
              f"均值 {sum(shares) / len(shares):.2f}")
        print("   TOP 12：")
        for r in out[:12]:
            print(f"   {r['调类1']}+{r['调类2']:4s} n={r['n']:4d}  {r['最常见']:9s} {r['占比']:.0%}")

    hit = tot = 0
    for spk in sorted(per_spk_pair):
        train = collections.defaultdict(collections.Counter)
        for s2, lst in per_spk_pair.items():
            if s2 == spk:
                continue
            for key, vv in lst:
                train[key][vv] += 1
        for key, vv in per_spk_pair[spk]:
            if key in train and sum(train[key].values()) >= 30:
                tot += 1
                hit += int(train[key].most_common(1)[0][0] == vv)
    print(f"\n3) 留一说话人复现 {hit}/{tot} = {hit / max(tot, 1):.1%}（训练侧 n≥30 的格）")

    if out:
        path = os.path.join(ROOT, "data", "sandhi_from_anno.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
            w.writeheader()
            w.writerows(out)
        print(f"\n写出 {path}")


if __name__ == "__main__":
    main()
