# -*- coding: utf-8 -*-
"""标注质量审计：把每个问题定位到具体行，输出可逐条处理的清单。

输出：
  reports/audit_report.md     总体体检报告
  reports/suspect_rows.csv    逐行问题清单（含原因、可直接按行修）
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

from ipa_norm import clean_phone, split_phone_tone

HANZI = re.compile(r"[\u4e00-\u9fff]")
TONE = re.compile(r"[¹²³⁴⁵]")
BAD_SYM = set(",，.。、;；:：()（）/|θɭɾɲʋ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default=r"D:\projects\AI_usage_dialect\20261103：语料标注.xlsx")
    ap.add_argument("--outdir", default=r"D:\projects\AI_usage_dialect\reports")
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    ws = openpyxl.load_workbook(args.xlsx, read_only=True, data_only=True).worksheets[0]
    rows = [r for r in ws.iter_rows(min_row=2, values_only=True) if r and r[2]]

    suspect = []
    stats = collections.Counter()
    tone_vals = collections.Counter()
    syms = collections.Counter()

    for r in rows:
        uid, spk, text, ipa = str(r[2]), str(r[3]), (r[5] or ""), (r[6] or "")
        reasons = []
        if not ipa.strip():
            reasons.append("IPA为空")
            suspect.append((uid, spk, text, ipa, "|".join(reasons)))
            stats["empty"] += 1
            continue

        chars = HANZI.findall(text)
        syls = [s for s in ipa.split() if s.strip()]
        if " " not in ipa.strip():
            reasons.append("整句粘连无空格")
        if len(syls) != len(chars):
            reasons.append("音节数与字数不齐")
        if len(chars) == 0:
            reasons.append("转写无汉字")

        for s in syls:
            if any(ch in BAD_SYM for ch in s) or any(ch.isdigit() and ch not in "¹²³⁴⁵" for ch in s):
                reasons.append("含非音标字符")
            phone, tone = split_phone_tone(s)
            if not tone:
                stats["no_tone_syl"] += 1
            else:
                tone_vals[tone] += 1
            for ch in phone:
                syms[ch] += 1

        tone_in_row = found = len(TONE.findall(ipa))
        if syls and found == 0:
            reasons.append("全句无调符")

        if reasons:
            # 去重保序
            seen, uniq = set(), []
            for x in reasons:
                if x not in seen:
                    seen.add(x)
                    uniq.append(x)
            suspect.append((uid, spk, text, ipa, "|".join(uniq)))

    with open(os.path.join(args.outdir, "suspect_rows.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["UTTRANS_ID", "SPEAKER_ID", "TRANSCRIPTION", "IPA", "问题"])
        w.writerows(suspect)

    n = len(rows)
    reason_cnt = collections.Counter()
    for s in suspect:
        for x in s[4].split("|"):
            reason_cnt[x] += 1

    rep = [
        "# 标注审计报告",
        "",
        f"- 总行数 {n}，有问题行 {len(suspect)}（{100*len(suspect)/n:.1f}%）",
        f"- IPA 为空 {stats['empty']} 行",
        f"- 无调符音节 {stats['no_tone_syl']} 个",
        f"- 出现过的调值 {len(tone_vals)} 种（应为 4–5 种）",
        f"- 出现过的音标符号 {len(syms)} 个",
        "",
        "## 问题类型分布",
        "",
        "| 类型 | 行数 |",
        "|---|---|",
    ]
    for k, v in reason_cnt.most_common():
        rep.append(f"| {k} | {v} |")
    rep += [
        "",
        "## 处置建议",
        "",
        "1. `整句粘连无空格`：可用音素表做贪心切分自动修复，无需重听。",
        "2. `音节≠字数`：多数是儿化/合音，训练 audio→IPA 时不要求字对齐，可直接保留。",
        "3. `含非音标字符`：删除或替换，属于排版噪声，逐条确认即可。",
        "4. 调值种类收敛与声调由字推的方案见 `lexicon_report.md`。",
        "",
    ]
    with open(os.path.join(args.outdir, "audit_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep))
    print("\n".join(rep[:16]))
    print(f"\n明细: {os.path.join(args.outdir, 'suspect_rows.csv')}（{len(suspect)} 行）")


if __name__ == "__main__":
    main()
