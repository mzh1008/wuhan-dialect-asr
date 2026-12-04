# -*- coding: utf-8 -*-
"""零样本 CER 的错误分层：把"错"拆成「听感错」和「用字差异」。

读 tools/run_baseline.py 产出的 jsonl，对每处替换比较拼音（去声调）：
  · 拼音相同  → 同音异写（模型听对了，只是选字不同；对产品影响小）
  · 拼音不同  → 真错（听错/漏字/多字）

用法：
    python tools/dev/analyze_zeroshot.py --pred outputs/zeroshot_test.jsonll
"""
import argparse
import difflib
import json
import re
import sys
import unicodedata
from collections import Counter

from pypinyin import Style, lazy_pinyin

sys.stdout.reconfigure(encoding="utf-8")

PUNCT = re.compile(r"[\s，。、；：？！“”‘’（）《》〈〉【】…—\-·,.!?;:\"'()\[\]]+")


def norm(s):
    return PUNCT.sub("", unicodedata.normalize("NFKC", s or ""))


def py(ch):
    """单字拼音（不带声调）。非汉字原样返回。"""
    if not ("\u4e00" <= ch <= "\u9fff"):
        return ch
    try:
        return lazy_pinyin(ch, style=Style.NORMAL)[0]
    except Exception:
        return ch


def classify(ref, pred):
    sm = difflib.SequenceMatcher(None, ref, pred)
    same_sound = 0
    diff_sound = 0
    examples = {"同音": [], "真错": []}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        a, b = ref[i1:i2], pred[j1:j2]
        if tag == "replace":
            pa, pb = "".join(py(c) for c in a), "".join(py(c) for c in b)
            n = max(len(a), len(b))
            if pa == pb:
                same_sound += n
                if len(examples["同音"]) < 5:
                    examples["同音"].append((a, b))
            else:
                diff_sound += n
                if len(examples["真错"]) < 8:
                    examples["真错"].append((a, b, ref, pred))
        else:  # delete / insert
            n = max(len(a), len(b))
            diff_sound += n
            if len(examples["真错"]) < 8:
                examples["真错"].append((a or "∅", b or "∅", ref, pred))
    return same_sound, diff_sound, examples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", default="outputs/zeroshot_test.jsonll")
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.pred, encoding="utf-8")]
    tot_chars = same = diff = 0
    perfect = 0
    ex_all = {"同音": [], "真错": []}
    pair_cnt = Counter()

    for r in rows:
        ref, pred = norm(r["ref"]), norm(r["pred"])
        tot_chars += len(ref)
        if ref == pred:
            perfect += 1
            continue
        s, d, ex = classify(ref, pred)
        same += s
        diff += d
        for k in ex:
            ex_all[k].extend(ex[k][:2])
        # 记录高频替换对
        sm = difflib.SequenceMatcher(None, ref, pred)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "replace":
                pair_cnt[(ref[i1:i2], pred[j1:j2])] += 1

    n = len(rows)
    print(f"样本 {n} 条，参考总字数 {tot_chars}")
    print(f"整句全对 {perfect} ({100*perfect/n:.1f}%)")
    print()
    print(f"CER 总错误字数        {same+diff}  ({100*(same+diff)/tot_chars:.2f}%)")
    print(f"  ├ 同音异写（听对了）  {same}  ({100*same/tot_chars:.2f}%)  ← 用字选择差异，非识别错误")
    print(f"  └ 真错（听错/漏多字） {diff}  ({100*diff/tot_chars:.2f}%)")
    print()
    print("同音异写样例（参考 → 预测）：")
    for a, b in ex_all["同音"][:8]:
        print(f"   {a} → {b}")
    print()
    print("真错样例：")
    for a, b, ref, pred in ex_all["真错"][:8]:
        print(f"   {a} → {b}   | {ref}  ⇒  {pred}")
    print()
    print("高频替换对（参考 → 预测，≥3 次）：")
    for (a, b), c in pair_cnt.most_common(15):
        if c >= 3:
            ps = "".join(py(x) for x in a) == "".join(py(x) for x in b)
            print(f"   {a:6s} → {b:6s} {c:3d} 次  {'同音' if ps else '异音'}")


if __name__ == "__main__":
    main()
