# -*- coding: utf-8 -*-
"""用论文表 7 的 45 条饮食词目做回归测试，量化规则引擎的覆盖率。

参考值来自《武汉方言与普通话发音差异分析》表 7（武汉老城区记音，轻声不标调）。
用法：python validate_g2p.py
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.stdout.reconfigure(encoding="utf-8")

from wuhan_g2p import han_to_ipa

# (词目, 论文给的武汉话读音)
GOLD = [
    ("吃饭", ["tɕʰi²¹³", "fan³⁵"]),
    ("喝茶", ["xo²¹³", "tsʰa²¹³"]),
    ("喝水", ["xo²¹³", "suei⁴²"]),
    ("喝酒", ["xo²¹³", "tɕiou⁴²"]),
    ("喝汤", ["xo²¹³", "tʰaŋ⁵⁵"]),
    ("稀饭", ["ɕi⁵⁵", "fan³⁵"]),
    ("干饭", ["kan⁵⁵", "fan³⁵"]),
    ("米饭", ["mi⁴²", "fan³⁵"]),
    ("面条", ["miɛn⁵⁵", "tʰiau²¹³"]),
    ("米粉", ["mi⁴²", "fən⁴²"]),
    ("包子", ["pau⁵⁵", "tsɿ"]),
    ("馍馍", ["mo²¹³", "mo²¹³"]),
    ("饺子", ["tɕiau⁴²", "tsɿ"]),
    ("水饺", ["suei⁴²", "tɕiau⁴²"]),
    ("油条", ["iou²¹³", "tʰiau²¹³"]),
    ("面窝", ["miɛn⁵⁵", "uo⁵⁵"]),
    ("热干面", ["nɤ²¹³", "kan⁵⁵", "miɛn⁵⁵"]),
    ("豆皮", ["tou³⁵", "pʰi²¹³"]),
    ("汤包", ["tʰaŋ⁵⁵", "pau⁵⁵"]),
    ("烧梅", ["sau⁵⁵", "mei²¹³"]),
    ("糯米", ["no³⁵", "mi⁴²"]),
    ("排骨", ["pʰai²¹³", "ku²¹³"]),
    ("藕汤", ["ŋou⁴²", "tʰaŋ⁵⁵"]),
    ("白菜", ["pɤ²¹³", "tsʰai³⁵"]),
    ("萝卜", ["no²¹³", "pu²¹³"]),
    ("辣椒", ["na²¹³", "tɕiau⁵⁵"]),
    ("茄子", ["tɕʰie²¹³", "tsɿ"]),
    ("黄瓜", ["xuaŋ²¹³", "kua⁵⁵"]),
    ("番茄", ["fan⁵⁵", "tɕʰie²¹³"]),
    ("土豆", ["tʰou⁴²", "tou³⁵"]),
    ("豆腐", ["tou³⁵", "fu⁴²"]),
    ("鸡蛋", ["tɕi⁵⁵", "tan³⁵"]),
    ("鸭蛋", ["ia²¹³", "tan³⁵"]),
    ("鱼", ["y²¹³"]),
    ("猪肉", ["tɕy⁵⁵", "nou²¹³"]),
    ("牛肉", ["niou²¹³", "nou²¹³"]),
    ("鸡肉", ["tɕi⁵⁵", "nou²¹³"]),
    ("香肠", ["ɕiaŋ⁵⁵", "tsʰaŋ²¹³"]),
    ("腊肉", ["na²¹³", "nou²¹³"]),
    ("咸菜", ["xan²¹³", "tsʰai³⁵"]),
    ("糖", ["tʰaŋ²¹³"]),
    ("盐", ["iɛn²¹³"]),
    ("醋", ["kʰou³⁵"]),
    ("酱油", ["tɕiaŋ³⁵", "iou²¹³"]),
    ("猪油", ["tɕy⁵⁵", "iou²¹³"]),
]

SUP = "¹²³⁴⁵"
STRIP = re.compile(r"[¹²³⁴⁵]+$")


def strip_tone(s):
    return STRIP.sub("", s)


def v2_tone(gold):
    """把论文表7 的记音转成规范 v2 口径，再与引擎比较。

    论文（2025）与规范 v2（2026-11，用户 17 条定案）有 3 处系统性差异，
    都是**同一音素的不同写法**，不是读音分歧：

      · 阳平调值     论文 213 → v2 212          （v2-12 / A0-T1）
      · n/l 不分     论文写 n  → v2 统一写 l    （v2-1  / A1）
      · 零声母加 ŋ   论文写 ŋV → v2 不加 ŋ      （v2-7  / A1）

    原始 GOLD 不改动，两条口径分别报告，便于回溯。
    """
    out = []
    for s in gold:
        t = s.replace("²¹³", "²¹²")
        t = re.sub(r"^n(?=[aieuoɤəɛyɿ])", "l", t)
        t = re.sub(r"^ŋ", "", t)
        out.append(t)
    return out


def main():
    n_syl = ok_syl = ok_seg = 0
    n_syl_paper = ok_syl_paper = 0
    fails = []
    for word, gold in GOLD:
        pred = [x[1] for x in han_to_ipa(word)]
        if len(pred) != len(gold):
            fails.append((word, gold, pred, "音节数不符"))
            n_syl += len(gold)
            n_syl_paper += len(gold)
            continue
        gold_v2 = v2_tone(gold)
        w_ok = True
        for g, p, gp in zip(gold_v2, pred, gold):
            n_syl += 1
            n_syl_paper += 1
            if g == p:
                ok_syl += 1
                ok_seg += 1
            elif strip_tone(g) == strip_tone(p):
                ok_seg += 1
                w_ok = False
            else:
                w_ok = False
            if gp == p:
                ok_syl_paper += 1
        if not w_ok:
            fails.append((word, gold, pred, ""))

    total_words = len(GOLD)
    print("=== 规则引擎回归测试（论文表 7，%d 词 / %d 音节）===" % (total_words, n_syl))
    print("整音节正确率（v2 口径，阳平 212）: %.1f%% (%d/%d)" % (100 * ok_syl / n_syl, ok_syl, n_syl))
    print("整音节正确率（论文原口径 213）:   %.1f%% (%d/%d)"
          % (100 * ok_syl_paper / n_syl_paper, ok_syl_paper, n_syl_paper))
    print("其中声母韵母正确率:               %.1f%% (%d/%d)" % (100 * ok_seg / n_syl, ok_seg, n_syl))
    print("完全正确的词:                     %d/%d" % (total_words - len(fails), total_words))
    print()
    if fails:
        print("未通过的词（说明规则或例外字表还缺什么）：")
        for word, gold, pred, note in fails:
            print("  %-4s 期望 %s | 实得 %s %s" % (word, " ".join(gold), " ".join(pred), note))


if __name__ == "__main__":
    main()
