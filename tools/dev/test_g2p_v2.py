# -*- coding: utf-8 -*-
"""规范 v2 的音段规则验收（A1）。

只验 A1 的 6 条：1 n/l→l、7 删零声母 ŋ、9 e→ɤ、2 敲/鞋/咸、3 zh/ch/sh+u、8 舌尖音+u
（v2-4/5/6/10/11/13/14/17 属"已符合"，v2-12/15/16 已在 A0 验收）

跑法：python tools/dev/test_g2p_v2.py
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from wuhan_g2p import han_to_ipa_detail  # noqa: E402

FAILS = []
N = 0


def seg(text):
    return " ".join(d["音段"] for d in han_to_ipa_detail(text))


def chk(word, expect, note):
    global N
    N += 1
    got = seg(word)
    ok = got == expect
    print(f"  {'ok  ' if ok else 'FAIL'} {word:5s} {got:16s} {'期望 ' + expect if not ok else ''}  {note}")
    if not ok:
        FAILS.append(f"{word}: 期望 {expect} 实得 {got}（{note}）")


def chk_tone(word, expect_cls, expect_val, note, idx=0):
    """验「字」上挂的调类 / 调值（定案 A、C、D 要看这个）。"""
    global N
    N += 1
    d = han_to_ipa_detail(word)[idx]
    got = (d["调类"], d["调值"])
    ok = got == (expect_cls, expect_val)
    print(f"  {'ok  ' if ok else 'FAIL'} {word:5s} {got[0]}/{got[1] or '—':6s} "
          f"{'期望 ' + expect_cls + '/' + (expect_val or '—') if not ok else ''}  {note}")
    if not ok:
        FAILS.append(f"{word} 调类/调值：期望 {expect_cls}/{expect_val} 实得 {got}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")

    print("=" * 66)
    print("v2-1  n/l 不分，统一写 l")
    print("=" * 66)
    chk("你", "li", "n→l")
    chk("路", "lou", "l 保持 l")
    chk("男", "lan", "n→l")
    chk("兰", "lan", "l 保持 l（与 男 同形）")
    chk("人", "lən", "r→l（v2-1 一并）")

    print()
    print("=" * 66)
    print("v2-7  零声母不加 ŋ")
    print("=" * 66)
    chk("藕", "ou", "原 ŋou")
    chk("爱", "ai", "原 ŋai")
    chk("我", "uo", "零声母 uo 不并成 o")
    chk("安", "an", "原 ŋan")

    print()
    print("=" * 66)
    print("v2-9  e → ɤ（果摄例外读 o）")
    print("=" * 66)
    chk("色", "sɤ", "入声 e → ɤ")
    chk("得", "tɤ", "e → ɤ")
    chk("河", "xo", "果摄一等例外：论文/裁定都是 o")
    chk("可", "kʰo", "同上（裁定 kʰo）")
    chk("个", "ko", "同上")
    chk("爷", "ie", "ie 不参与 e→ɤ")

    print()
    print("=" * 66)
    print("v2-2  见系二等不颚化（敲/鞋/咸）")
    print("=" * 66)
    chk("敲", "kʰau", "j/q/x → k/kʰ/x")
    chk("鞋", "xai", "")
    chk("咸", "xan", "")
    chk("街", "kai", "")
    chk("下", "xa", "")

    print()
    print("=" * 66)
    print("v2-3  zh/ch/sh + u → 舌面 + y")
    print("=" * 66)
    chk("书", "ɕy", "sh+u")
    chk("猪", "tɕy", "zh+u")
    chk("出", "tɕʰy", "ch+u")
    chk("专", "tɕyɛn", "zh+uan → yɛn（不是 yn，那是 军）")
    chk("准", "tɕyn", "zh+uen → yn")
    chk("装", "tɕyaŋ", "zh+uang → yaŋ")
    chk("水", "suei", "uei 仍走平舌，不撮口")
    chk("桌", "tso", "uo 不撮口")

    print()
    print("=" * 66)
    print("v2-8  舌尖音 + u：端组 → ou，精组 → 舌面 + y")
    print("=" * 66)
    chk("堵", "tou", "d+u → ou")
    chk("图", "tʰou", "t+u → ou")
    chk("路", "lou", "l+u → ou")
    chk("怒", "lou", "n+u → ou（n/l 已合流）")
    chk("苏", "ɕy", "s+u → ɕy（精组撮口）")
    chk("租", "tɕy", "z+u → tɕy")
    chk("粗", "tɕʰy", "c+u → tɕʰy")
    chk("醋", "kʰou", "单字例外：表4 送气")

    print()
    print("=" * 66)
    print("v2-4/5/6/10  已符合项回归（防止改坏）")
    print("=" * 66)
    chk("捐", "tɕyɛn", "撮口 tɕyɛn")
    chk("天", "tʰiɛn", "ian → iɛn")
    chk("朋", "pʰən", "v2-6：eng → ən（前后鼻音合流）")
    chk("儿", "ɯ", "er → ɯ")

    # ---------------- 2026-11-26 用户四项定案 ----------------
    print()
    print("=" * 66)
    print("定案 A  合音不标调值（么昂/么样 → muaŋ，无上标）")
    print("=" * 66)
    chk("么昂", "muaŋ", "两字合一个音节")
    chk("么样", "muaŋ", "同上")
    chk_tone("么昂", "合音", "", "调类=合音、调值留空（标注 33/44/55/53 分散，无 citation form）")
    N_ = len(han_to_ipa_detail("么昂"))
    print(f"  {'ok  ' if N_ == 1 else 'FAIL'} 音节数 {N_}（应为 1）")
    if N_ != 1:
        FAILS.append(f"么昂 音节数 {N_}，应为 1")

    print()
    print("=" * 66)
    print("定案 B  -ue 白读不类推（觉/确 保持客观描写 ye，学/雪 保留证据写法）")
    print("=" * 66)
    chk("觉", "tɕye", "查不到武汉读法 → 不类推 io")
    chk("确", "tɕʰye", "同上，保持 tɕʰye")
    chk("学", "ɕio", "有标注支撑（ɕio 62 次）")
    chk("雪", "ɕie", "论文表5：入声 üe → ie")

    print()
    print("=" * 66)
    print("定案 C  儿化不单独记音，ɚ 并入前音节")
    print("=" * 66)
    chk("花儿", "xuaɚ", "两字一音节，儿化作韵尾")
    chk("哪儿", "laɚ", "同上")
    chk("儿子", "ɯ tsɿ", "白名单：儿 是独立音节，不并")
    chk("女儿", "ly ɯ", "同上")
    chk("儿童", "ɯ tʰoŋ", "句首「儿」不并")
    chk_tone("花儿", "阴平", "55", "儿化不另带调，调值沿用前字")
    for w, want in (("花儿", 1), ("哪儿", 1), ("儿子", 2), ("女儿", 2)):
        n = len(han_to_ipa_detail(w))
        ok = n == want
        print(f"  {'ok  ' if ok else 'FAIL'} {w} 音节数 {n}（应为 {want}）")
        if not ok:
            FAILS.append(f"{w} 音节数 {n}，应为 {want}")

    print()
    print("=" * 66)
    print("定案 D  轻声按主元音记（不写弱化 ə）")
    print("=" * 66)
    chk("这个", "tsɤ ko", "个 读 ko，不是 kə")
    chk("什么", "sən mo", "么 读 mo，不是 mə")
    chk("跑得快", "pʰau tɤ kʰuai", "得 读 tɤ，不是 tə")
    chk_tone("什么", "轻声", "", "「么」调类=轻声、无上标（D 只定音值，不定调值）", idx=1)
    chk_tone("跑得快", "轻声", "", "「得」同上（补语轻声由 X得Y 规则给出）", idx=1)

    print()
    print("=" * 66)
    if FAILS:
        print(f"结论：{len(FAILS)}/{N} 项未通过")
        for f in FAILS:
            print("  -", f)
        return 1
    print(f"结论：全部 {N} 项通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
