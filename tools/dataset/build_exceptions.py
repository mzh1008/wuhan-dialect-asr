# -*- coding: utf-8 -*-
"""从现有标注里自动挖出"规则管不住的字"，生成例外字表。

思路：
规则引擎（wuhan_g2p）负责通用对应关系，但轻声字、口语白读、多音字它盖不住
（如 的 ti、么 mə、有 io）。这些字恰好都是高频字，标注里已经被读过几十次，
取众数读音即可，不需要重新听音。

产出 reports/char_exception.csv：
  字 / 众数读音 / 观测次数 / 主写法占比 / 规则给出的读音 / 是否建议入例外表

最终的 G2P 顺序应当是：**例外字表优先 -> 规则兜底**。
"""
import argparse
import collections
import csv
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块在 tools/ 根下

import openpyxl

from ipa_norm import normalize_syllable
from wuhan_g2p import han_to_ipa

HANZI = re.compile(r"[\u4e00-\u9fff]")
STRIP = re.compile(r"[¹²³⁴⁵]+$")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default=r"D:\projects\AI_usage_dialect\20261103：语料标注.xlsx")
    ap.add_argument("--outdir", default=r"D:\projects\AI_usage_dialect\reports")
    ap.add_argument("--min-obs", type=int, default=3)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    ws = openpyxl.load_workbook(args.xlsx, read_only=True, data_only=True).worksheets[0]
    idx = collections.defaultdict(collections.Counter)
    obs = collections.Counter()
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r or not r[2]:
            continue
        chs = HANZI.findall(r[5] or "")
        sy = [s for s in (r[6] or "").split() if s]
        if len(chs) != len(sy):
            continue
        for c, s in zip(chs, sy):
            n = normalize_syllable(s)
            if not n["phone"]:
                continue
            idx[c][n["phone"]] += 1
            obs[c] += 1

    rows = []
    need = 0
    covered_tokens = 0
    total_tokens = 0
    for c, ctr in idx.items():
        total_tokens += obs[c]
        if obs[c] < args.min_obs:
            continue
        mode, cnt = ctr.most_common(1)[0]
        share = cnt / obs[c]
        rule = STRIP.sub("", han_to_ipa(c)[0][1]) if han_to_ipa(c) else ""
        diff = mode != rule
        if diff:
            need += 1
            covered_tokens += obs[c]
        rows.append(
            {
                "字": c,
                "众数读音": mode,
                "观测次数": obs[c],
                "主写法占比": round(share, 3),
                "规则读音": rule,
                "建议入例外表": "是" if diff else "",
                "其他写法": " | ".join(f"{k}({v})" for k, v in ctr.most_common()[1:4]),
            }
        )

    rows.sort(key=lambda x: (-x["观测次数"], x["字"]))
    out = os.path.join(args.outdir, "char_exception.csv")
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    print("=== 例外字表挖掘 ===")
    print(f"有标注的字型            {len(idx)}")
    print(f"满足观测阈值(>={args.min_obs})的字 {len(rows)}")
    print(f"规则与众数不一致、需入例外表 {need}（{100*need/len(rows):.1f}%）")
    print(f"这些字覆盖的 token 比例  {100*covered_tokens/total_tokens:.1f}%")
    print(f"\n输出: {out}")
    print("\n最该先补的高频例外字:")
    for r in rows:
        if r["建议入例外表"] == "是":
            print(f"  {r['字']}  标注 {r['众数读音']:<8} 规则 {r['规则读音']:<8} 次数 {r['观测次数']}")
        if sum(1 for x in rows if x["建议入例外表"] == "是") > 12 and rows.index(r) > 20:
            break


if __name__ == "__main__":
    main()
