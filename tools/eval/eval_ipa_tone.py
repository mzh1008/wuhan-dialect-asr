# -*- coding: utf-8 -*-
"""带调 IPA 的评测（声调 × 音段 整合后）。

三条口径：
  1. 音段准确率        —— 只看音段（已有口径，73% 左右）
  2. 带调严格一致率    —— 音段 + 调值符号都对
  3. 调类一致率        —— 把标注的**表层调值**按调形吸附到调类后，与我们的调类比
                          （标注 33.8% 是表层变调，所以这条天然不可能高，见 tone_analysis.md）

输出：pred = 模型音段 + 规则调值（走 wuhan_asr.ipa_from_model，与线上管道同一条路）
用法：python tools/eval/eval_ipa_tone.py [--pred outputs/ipa_v1b_test.jsonll]
"""
import argparse
import collections
import json
import os
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from build_fold_map import fold, strip_tone      # noqa: E402
from ipa_norm import to_ascii_digits, tone_to_class, _resample   # noqa: E402
from wuhan_asr import ipa_from_model             # noqa: E402
from wuhan_g2p import HANZI, to_ipa              # noqa: E402


def sup_of(ref_syl):
    """从标注音节里取出调号（如 '²¹³'）。"""
    return ref_syl[len(strip_tone(ref_syl)):]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", default=os.path.join(ROOT, "outputs", "ipa_v1b_test.jsonl"))
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    pred = {}
    for line in open(args.pred, encoding="utf-8"):
        o = json.loads(line)
        pred[o["name"]] = [x for x in o["pred"].split() if x]

    wb = openpyxl.load_workbook(os.path.join(ROOT, "20261103：语料标注.xlsx"), read_only=True, data_only=True)
    ws = wb["UTF转写清单"]

    n_seg = n_seg_ok = n_full = n_cls = n_cls_ok = 0
    n_seg_ok_tone_bad = 0
    dists = []                 # 音段对时，调值距离（5 度制，重采样到 3 点）
    shown = []

    for r in ws.iter_rows(min_row=2, values_only=True):
        uid = str(r[2] or "").strip()
        if uid not in pred:
            continue
        text = str(r[5] or "")
        han = [c for c in text if HANZI.match(c)]
        ref_raw = [s for s in str(r[6] or "").split() if s]
        if len(han) != len(ref_raw):
            continue

        det = ipa_from_model(text, pred[uid])["detail"]
        got = [d for d in det if d["IPA"]]
        ref = [s for s in ref_raw]
        if len(got) != len(ref):
            continue                      # 长度不齐的句子跳过（≈105 句）

        row_ok = True
        for d, rf in zip(got, ref):
            n_seg += 1
            g_seg = fold(strip_tone(d["IPA"]))[0]
            r_seg = fold(strip_tone(rf))[0]
            if g_seg == r_seg:
                n_seg_ok += 1
                # 调值距离：我方 vs 标注，都重采样到 3 点，算平均绝对差
                ga, ra = to_ascii_digits(gt), to_ascii_digits(rt)
                if ga and ra:
                    a3, b3 = _resample(ga), _resample(ra)
                    dists.append(sum(abs(x - y) for x, y in zip(a3, b3)) / 3)
            rt = sup_of(rf)
            gt = to_ipa(d["调值"])
            if g_seg == r_seg and gt == rt:
                n_full += 1
            elif g_seg == r_seg:
                n_seg_ok_tone_bad += 1
                row_ok = False
            # 调类：双方都按调形吸附
            rc, _, _ = tone_to_class(to_ascii_digits(rt)) if rt else ("", "", 0)
            gc = d["调类"]
            if rc:
                n_cls += 1
                if gc == rc:
                    n_cls_ok += 1
        if len(shown) < 6:
            shown.append((text, " ".join(ref), " ".join(d["IPA"] for d in got)))

    print("=== 带调 IPA 评测（591 句，按位置比较，只用字-音对齐且长度一致的句子）===")
    print(f"  音节数                     {n_seg}")
    print(f"  ① 音段准确率               {n_seg_ok/n_seg:.2%}")
    print(f"  ② 带调严格一致（音段+调值） {n_full/n_seg:.2%}")
    print(f"     音段对但调值不同         {n_seg_ok_tone_bad/n_seg:.2%}")
    if dists:
        ok1 = sum(1 for d in dists if d <= 1.0) / len(dists)
        ok05 = sum(1 for d in dists if d <= 0.5) / len(dists)
        print(f"  ③ 调值距离（音段对的 {len(dists)} 个音节，5 度制）")
        print(f"     平均 {sum(dists)/len(dists):.2f} 度 | ≤1 度 {ok1:.1%} | ≤0.5 度 {ok05:.1%}")
    print(f"  ④ 调类一致率               {n_cls_ok/max(n_cls,1):.2%}  （{n_cls} 个可比音节；"
          f"标注表层调值按调形吸附，33.8% 本身是变调）")
    print()
    print("=== 样例（参考 / 我们的输出）===")
    for t, a, b in shown:
        print(f"  {t}")
        print(f"    参考 : {a}")
        print(f"    输出 : {b}")

    # 调值分布：我们给 vs 标注给
    ours = collections.Counter()
    for r in ws.iter_rows(min_row=2, values_only=True):
        uid = str(r[2] or "").strip()
        if uid not in pred:
            continue
        for d in ipa_from_model(str(r[5] or ""), pred[uid])["detail"]:
            if d["调值"]:
                ours[d["调值"]] += 1
    print()
    print("我们输出的调值分布（只该有 4 个）：", dict(ours.most_common()))


if __name__ == "__main__":
    main()
