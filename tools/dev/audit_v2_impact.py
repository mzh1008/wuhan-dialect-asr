# -*- coding: utf-8 -*-
"""规范 v2 落地前的两项审计（只读，不改任何标注）。

产出：
  reports/v2_rule_impact.csv       每条规则会改动多少标注 token
  reports/v2_chars_for_review.csv  需要人工裁定的字（频次×分歧度分级）

用法：
  python tools/dev/audit_v2_impact.py
"""
import collections
import csv
import os
import re
import sys

import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")

SUP = "⁰¹²³⁴⁵"
VOWEL_START = set("aieuoɤəɛyɿɚ")


def strip_tone(s):
    return "".join(c for c in s if c not in SUP)


def fold_spelling(t):
    """折叠「拼写变体」——同一个音的不同写法，不改音值判断。"""
    t = re.sub(r"^j", "i", t)
    t = t.replace("ien", "iɛn").replace("ian", "iɛn")
    t = t.replace("ɕyan", "ɕyɛn").replace("yan", "yɛn")
    t = re.sub(r"^ȵ", "n", t)
    t = re.sub(r"^n(?=[aieuoɤəɛyɿ])", "l", t)
    t = t.replace("ĩ", "in").replace("ã", "an").replace("ẽ", "en")
    t = t.replace("õ", "oŋ").replace("ũ", "un")
    t = t.replace("uəŋ", "uən").replace("uə", "uɤ")
    t = re.sub(r"^ue$", "uei", t)
    return t


# ---------------- 各条规则的「纯符号」映射（不动音值判断） ----------------
def r1_n_to_l(s):
    return "l" + s[1:] if s[:1] in ("n", "ȵ") and len(s) > 1 and s[1] in VOWEL_START else s


def r9_e_to_ɤ(s):
    # e → ɤ，但不动 ei / ie / ue 这类有别的音值判断的组合
    return re.sub(r"(?<![iuy])e(?!i)", "ɤ", s)


def r3_dental_u_to_palatal(s):
    # zh/ch/sh + u → 舌面 + y（在标注里表现为 ts/tsʰ/s + u/y）
    t = re.sub(r"^ts(?=[uy])", "tɕ", s)
    t = re.sub(r"^tsʰ(?=[uy])", "tɕʰ", t)
    t = re.sub(r"^s(?=[uy])", "ɕ", t)
    if t != s and "y" not in t and re.search(r"[uy]", t):
        t = re.sub(r"u", "y", t)
    return t


def r7_drop_eng_onset(s):
    # 零声母不加 ŋ
    return re.sub(r"^ŋ(?=[aoe])", "", s)


def r12_tone_213_to_212(syl_with_tone):
    return syl_with_tone.replace("²¹³", "²¹²")


RULES = [
    ("1  n/l → l", r1_n_to_l),
    ("3  舌尖音+u → 舌面+y", r3_dental_u_to_palatal),
    ("7  零声母不加 ŋ", r7_drop_eng_onset),
    ("9  e → ɤ", r9_e_to_ɤ),
]


def load():
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    rows = list(ws.iter_rows(values_only=True))
    hdr = [str(x) for x in rows[0]]
    iH, iI = hdr.index("TRANSCRIPTION"), hdr.index("IPA")
    utt = hdr.index("UTTRANS_ID") if "UTTRANS_ID" in hdr else None
    out = []
    for r in rows[1:]:
        han = [c for c in str(r[iH] or "") if "\u4e00" <= c <= "\u9fff"]
        raw = [s for s in str(r[iI] or "").split() if s]
        syl = [strip_tone(s) for s in raw]
        if not syl:
            continue
        out.append(
            {
                "uid": r[utt] if utt is not None else "",
                "han": "".join(han),
                "raw": raw,
                "syl": syl,
                "aligned": len(han) == len(syl),
            }
        )
    return out


def main():
    data = load()
    n_sent = len(data)
    tok = sum(len(d["syl"]) for d in data)
    aligned = [d for d in data if d["aligned"]]
    print(f"句子 {n_sent}，音节 {tok}，其中音节数=汉字数 {len(aligned)} 句")

    # ---------- 1. 逐条规则影响 ----------
    impact = []
    for name, fn in RULES:
        changed_tok = changed_type = 0
        tot_tok = tot_type = 0
        examples = collections.Counter()
        for d in data:
            for s in d["syl"]:
                tot_tok += 1
                new = fn(s)
                if new != s:
                    changed_tok += 1
                    examples[f"{s}→{new}"] += 1
            for s in set(d["syl"]):
                tot_type += 1
        # 类型级：按唯一音节算
        types = {s for d in data for s in d["syl"]}
        for s in types:
            if fn(s) != s:
                changed_type += 1
        impact.append(
            {
                "规则": name,
                "改动音节token": changed_tok,
                "token占比": f"{100*changed_tok/max(tot_tok,1):.2f}%",
                "改动音节类型": changed_type,
                "类型数": len(types),
                "top例": ", ".join(f"{k}({v})" for k, v in examples.most_common(3)),
            }
        )

    # 调值规则单独算
    t213 = sum(1 for d in data for s in d["raw"] if "²¹³" in s)
    impact.append(
        {
            "规则": "12 阳平 213 → 212",
            "改动音节token": t213,
            "token占比": f"{100*t213/max(tok,1):.2f}%",
            "改动音节类型": "-",
            "类型数": "-",
            "top例": "只改调值符号，音段不动",
        }
    )

    with open(os.path.join(ROOT, "reports", "v2_rule_impact.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(impact[0].keys()))
        w.writeheader()
        w.writerows(impact)

    print("\n=== 每条规则会改动多少 ===")
    for x in impact:
        print(f"  {x['规则']:<24} token {x['改动音节token']:>6} ({x['token占比']:>7})  类型 {x['改动音节类型']}/{x['类型数']}")

    # ---------- 2. 需人工裁定的字 ----------
    per_char = collections.defaultdict(collections.Counter)
    examples_of = collections.defaultdict(list)
    for d in aligned:
        for c, s in zip(d["han"], d["syl"]):
            per_char[c][fold_spelling(s)] += 1
            if len(examples_of[c]) < 3:
                examples_of[c].append((d["uid"], d["han"], s))

    total_tok = sum(sum(v.values()) for v in per_char.values())
    rows_out = []
    for c, cnt in per_char.items():
        n = sum(cnt.values())
        p = cnt.most_common(1)[0][1] / n
        if n >= 100 and p < 0.40:
            tier = "A 必须裁定"
        elif n >= 20 and p < 0.35:
            tier = "B 建议裁定"
        elif n >= 5 and p < 0.50:
            tier = "C 抽样看"
        elif p < 0.50:
            tier = "D 忽略"
        else:
            tier = "稳定"
        if tier == "稳定":
            continue
        rows_out.append(
            {
                "字": c,
                "分级": tier,
                "次数": n,
                "主写法占比": f"{p:.0%}",
                "写法明细": "; ".join(f"{k}×{v}" for k, v in cnt.most_common(6)),
                "例句": " ｜ ".join(f"[{u}] {h} → {s}" for u, h, s in examples_of[c]),
            }
        )

    rows_out.sort(key=lambda x: (x["分级"], -x["次数"]))
    path = os.path.join(ROOT, "reports", "v2_chars_for_review.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["字", "分级", "次数", "主写法占比", "写法明细", "例句"])
        w.writeheader()
        w.writerows(rows_out)

    tier_stat = collections.Counter()
    tier_tok = collections.Counter()
    for r in rows_out:
        tier_stat[r["分级"]] += 1
        tier_tok[r["分级"]] += r["次数"]
    print("\n=== 需要人工看的字 ===")
    for t in sorted(tier_stat):
        print(f"  {t:<10} {tier_stat[t]:>4} 字  {tier_tok[t]:>6} token  ({100*tier_tok[t]/total_tok:.1f}%)")
    print(f"\n明细 → {path}")


if __name__ == "__main__":
    main()
