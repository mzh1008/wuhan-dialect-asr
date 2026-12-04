# -*- coding: utf-8 -*-
"""验证用户提的「调类对级查表」是否成立：把 90 种表层调值**归并到 5 类**再看集中度。

做法：每个音节的表层调值（2–3 位数字）按「重采样到 3 点后的欧氏距离」
吸附到最近的规范调值 {55, 212, 42, 35, ∅}，于是每个两字组观测变成
(实现1∈5类, 实现2∈5类)。再看：
  · 每个调类对格里最常见那一类的占比（=查表能到的上限）
  · 覆盖 90% 样本需要几类（=用户说的"归并成 2–3 类"是否成立）
  · 留一说话人复现（换成别人还灵不灵）

用法：python tools/dev/analyze_sandhi_merged.py
产出：reports/sandhi_merged.md
"""
import collections
import os
import sys

import numpy as np
import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
from wuhan_g2p import han_to_ipa_detail  # noqa: E402

XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")
SUP = {"⁰": "0", "¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5"}
CANON = {"55": "55", "212": "212", "42": "42", "35": "35", "": "∅"}


def value_points(val, n=3):
    """'212' -> [2,1,2]；'24' -> 线性重采样成 3 点；'' -> 全 0（轻声/无调）"""
    if not val:
        return np.zeros(n)
    d = np.array([int(c) for c in val], dtype=float)
    if len(d) == 1:
        return np.repeat(d[0], n)
    x_old = np.linspace(0, 1, len(d))
    x_new = np.linspace(0, 1, n)
    return np.interp(x_new, x_old, d)


CANON_PTS = {k: value_points(k) for k in ("55", "212", "42", "35", "")}


def snap(val):
    """表层调值 → 最近的规范调值名（5 类）"""
    p = value_points(val)
    best, bd = None, 1e9
    for k, cp in CANON_PTS.items():
        d = float(np.linalg.norm(p - cp))
        if d < bd:
            best, bd = k, d
    return best


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    pair = collections.defaultdict(collections.Counter)
    per_spk = collections.defaultdict(list)
    n_used = 0

    for r in ws.iter_rows(min_row=2, values_only=True):
        uid = str(r[2] or "").strip()
        spk = str(r[3] or "").strip()
        text, ipa = str(r[5] or ""), str(r[6] or "")
        det = han_to_ipa_detail(text)
        syls = [s for s in ipa.split() if s.strip()]
        if not uid or not det or len(det) != len(syls):
            continue
        vals = ["".join(SUP.get(c, "") for c in s) for s in syls]
        cls = [d["调类"] for d in det]
        n_used += 1
        for i in range(len(cls) - 1):
            if "合音" in (cls[i], cls[i + 1]):
                continue
            key = (cls[i], cls[i + 1])
            merged = (snap(vals[i]), snap(vals[i + 1]))
            pair[key][merged] += 1
            per_spk[spk].append((key, merged))

    print(f"可用句 {n_used}")
    cells = sorted(pair.items(), key=lambda kv: -sum(kv[1].values()))
    print(f"调类对 {len(cells)} 格\n")
    print("| 调类对 | n | 最常见实现 | 占比 | 覆盖90%需几类 | 总类数 |")
    print("|---|---|---|---|---|---|")
    tops, ne90 = [], []
    for (a, b), c in cells:
        n = sum(c.values())
        if n < 30:
            continue
        (v1, v2), cnt = c.most_common(1)[0]
        acc, k = 0, 0
        for _vv, cc in c.most_common():
            acc += cc
            k += 1
            if acc / n >= 0.9:
                break
        tops.append(cnt / n)
        ne90.append(k)
        print(f"| {a}+{b} | {n} | {v1}+{v2} | {cnt / n:.0%} | {k} | {len(c)} |")

    tops = np.array(tops)
    ne90 = np.array(ne90)
    print(f"\n归并后：格内最常见占比 中位 {np.median(tops):.0%}  均值 {tops.mean():.0%}  "
          f"最低 {tops.min():.0%}")
    print(f"覆盖 90% 样本所需类别数：中位 {int(np.median(ne90))}  最多 {int(ne90.max())}")

    # 留一说话人：只看「最常见类」这一条规则能否迁移
    hit = tot = 0
    for spk in sorted(per_spk):
        train = collections.defaultdict(collections.Counter)
        for s2, lst in per_spk.items():
            if s2 == spk:
                continue
            for key, vv in lst:
                train[key][vv] += 1
        for key, vv in per_spk[spk]:
            if key in train and sum(train[key].values()) >= 30:
                tot += 1
                hit += int(train[key].most_common(1)[0][0] == vv)
    print(f"留一说话人（查表命中率）{hit}/{tot} = {hit / max(tot, 1):.1%}")

    # 基线：不分上下文，一律猜「保持本调」
    # 注意：调类的规范值分别是 阴平55 / 阳平212 / 上声42 / 去声35 / 轻声∅
    CANON_OF = {"阴平": "55", "阳平": "212", "上声": "42", "去声": "35", "轻声": ""}
    keep_syl = collections.Counter()
    keep_pair = collections.Counter()
    for (a, b), c in cells:
        for (v1, v2), cc in c.items():
            keep_syl[(v1 == CANON_OF.get(a, "?"))] += cc
            keep_syl[(v2 == CANON_OF.get(b, "?"))] += cc
            keep_pair[(v1 == CANON_OF.get(a)) and (v2 == CANON_OF.get(b))] += cc
    n_syl = sum(keep_syl.values())
    n_pair = sum(keep_pair.values())
    print(f"基线「一律保持本调」：单音节 {keep_syl[True] / max(n_syl,1):.1%}（n={n_syl}）  "
          f"两字组同时保持 {keep_pair[True] / max(n_pair,1):.1%}（n={n_pair}）")

    md = ["# 调类对级变调表（归并到 5 类后）\n",
          f"- 可用句 {n_used}；调类对 {len(cells)} 格\n",
          f"- 归并规则：表层调值重采样到 3 点后吸附最近规范值（55/212/42/35/∅）\n",
          f"- **格内最常见占比：中位 {np.median(tops):.0%}，均值 {tops.mean():.0%}**",
          f"- 覆盖 90% 样本所需类别数：中位 {int(np.median(ne90))}",
          f"- 留一说话人查表命中：{hit / max(tot, 1):.1%}",
          f"- 基线（一律保持本调）：单音节 {keep_syl[True] / max(n_syl, 1):.1%} / "
          f"两字组同时保持 {keep_pair[True] / max(n_pair, 1):.1%}\n",
          "| 调类对 | n | 最常见实现 | 占比 | 覆盖90%需几类 |", "|---|---|---|---|---|"]
    for (a, b), c in cells:
        n = sum(c.values())
        if n < 30:
            continue
        (v1, v2), cnt = c.most_common(1)[0]
        acc, k = 0, 0
        for _vv, cc in c.most_common():
            acc += cc
            k += 1
            if acc / n >= 0.9:
                break
        md.append(f"| {a}+{b} | {n} | {v1}+{v2} | {cnt / n:.0%} | {k} |")
    os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
    p = os.path.join(ROOT, "reports", "sandhi_merged.md")
    open(p, "w", encoding="utf-8").write("\n".join(md) + "\n")
    print(f"\n写出 {p}")


if __name__ == "__main__":
    main()
