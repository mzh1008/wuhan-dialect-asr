# -*- coding: utf-8 -*-
"""A0 声调修正（T0–T4）验收测试。

跑法：python tools/dev/test_g2p_tone.py
通过则 exit 0；任一断言失败 exit 1。

覆盖 tone_spec.md §5 验收标准：
  1. 4 个现存 bug 全消
  2. 妈/麻/马/骂 不受影响
  3. 20 个固定词逐条比
  4. 虚词：含「的」的句子 0 例被标成阳平
  5. 入声覆盖率 ≥17%
  6. 全语料整句取音对齐率 100%
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from wuhan_g2p import (  # noqa: E402
    HANZI, RU_SHENG, TONE_VALUE, han_to_ipa_detail,
)

FAILS = []
NCHECK = 0


def chk(cond, msg):
    global NCHECK
    NCHECK += 1
    if not cond:
        FAILS.append(msg)
        print(f"  FAIL  {msg}")


def syl(text):
    """整句 -> [(字, IPA, 调类, 调值, tone_source)]"""
    return [(d["字"], d["IPA"], d["调类"], d["调值"], d["tone_source"]) for d in han_to_ipa_detail(text)]


def seg(text):
    return " ".join(d["IPA"] for d in han_to_ipa_detail(text))


def main():
    sys.stdout.reconfigure(encoding="utf-8")

    print("=" * 62)
    print("1. 四个现存 bug（必须全消）")
    print("=" * 62)
    cases = [
        # (句子, 待查字, 期望调类, 期望调值, 说明)
        ("子女", "子", "上声", "42", "整句取音：子女 的子是全调，不是轻声"),
        ("石头", "头", "轻声", "", "整句取音：石头 的头是后缀轻声"),
        ("跑得快", "得", "轻声", "", "X得Y 补语标记 → 轻声"),
        ("我的书", "的", "轻声", "", "虚词优先于入声表"),
    ]
    for sent, ch, cls, val, note in cases:
        rows = han_to_ipa_detail(sent)
        hit = [r for r in rows if r["字"] == ch]
        ok = bool(hit) and hit[0]["调类"] == cls and hit[0]["调值"] == val
        print(f"  {'ok  ' if ok else 'FAIL'} {sent:6s} {ch} → {hit[0]['调类'] if hit else '?'} "
              f"{hit[0]['调值'] if hit else '?'}   [{note}]")
        chk(ok, f"{sent} 的「{ch}」应为 {cls} / '{val}'，实为 "
                f"{hit[0]['调类'] if hit else '?'} / '{hit[0]['调值'] if hit else '?'}'")
    # 附加：石头 的头不能被标成阳平（旧 bug 的另一面）
    h = [r for r in han_to_ipa_detail("石头") if r["字"] == "头"][0]
    chk(h["调类"] == "轻声" and "²¹²" not in h["IPA"], "石头 的「头」不得带阳平上标")

    print()
    print("=" * 62)
    print("2. 妈/麻/马/骂 不受影响（四声映射）")
    print("=" * 62)
    want = {"妈": ("阴平", "55"), "麻": ("阳平", "212"),
            "马": ("上声", "42"), "骂": ("去声", "35")}
    for ch, (cls, val) in want.items():
        r = han_to_ipa_detail(ch)[0]
        ok = r["调类"] == cls and r["调值"] == val
        print(f"  {'ok  ' if ok else 'FAIL'} {ch} → {r['调类']} {r['调值'] or '(空)'}  {r['IPA']}")
        chk(ok, f"{ch} 应为 {cls}/{val}，实为 {r['调类']}/{r['调值']}")

    print()
    print("=" * 62)
    print("3. 固定词回归（20 条，期望 = 规范 v2：55/212/42/35 + n→l、无 ŋ、e→ɤ）")
    print("=" * 62)
    expect = {
        "妈妈": "ma⁵⁵ ma⁵⁵",
        "我的书": "uo⁴² tɤ ɕy⁵⁵",
        "他来了": "tʰa⁵⁵ lai²¹² lɤ",
        "明白": "min²¹² pɤ²¹²",
        "学习": "ɕio²¹² ɕi²¹²",
        "一个": "i²¹² ko³⁵",
        "石头": "sɿ²¹² tʰou",
        "桌子": "tso⁵⁵ tsɿ",
        "孩子": "xai²¹² tsɿ",
        "苦头": "kʰu⁴² tʰou²¹²",
        "尾巴": "uei⁴² pa",
        "了解": "liau⁴² kai⁴²",
        "经过": "tɕin⁵⁵ ko³⁵",
        "白菜": "pɤ²¹² tsʰai³⁵",
        "黑白": "xɤ²¹² pɤ²¹²",
        "十个": "sɿ²¹² ko³⁵",
        "国家": "ko²¹² tɕia⁵⁵",
        "跑得快": "pʰau⁴² tɤ kʰuai³⁵",
        "走了": "tsou⁴² lɤ",
        "热水": "lɤ²¹² suei⁴²",
    }
    for w, exp in expect.items():
        got = seg(w)
        ok = got == exp
        print(f"  {'ok  ' if ok else 'FAIL'} {w:4s} {got:26s} {'(期望 ' + exp + ')' if not ok else ''}")
        chk(ok, f"{w} 期望「{exp}」，实际「{got}」")

    print()
    print("  已知缺口（不属 A0，留给 A1，不计入失败）：")
    for w, note in [("觉得", "-ue 韵入声白读未 io 化：觉 tɕye → 应 tɕio；e→ɤ 未做"),
                    ("的确", "同上：确 tɕʰye → 应 tɕʰio")]:
        rows = han_to_ipa_detail(w)
        print(f"    {w:4s} {' '.join(r['IPA'] for r in rows):26s} {note}")

    print()
    print("=" * 62)
    print("4. 虚词：含「的」的句子 0 例被标成阳平（词义/入声用法除外）")
    print("=" * 62)
    # 这些词里的「的」是入声实语素（目的/的确）或音译（打的），归阳平是**正确**的
    LEGIT_RUSHENG = {"目的", "的确", "打的"}
    sents = [
        "我的书", "他的东西", "今天的天气", "不知道的", "说话的", "是的",
        "最大的问题", "去年的", "很好的", "新的", "别的", "真的",
        "有的", "买的", "卖的", "看的", "想的",
        "剩下的", "来的时候", "去的地方", "做的事情", "说的问题", "写的字",
        "我们的", "你们的", "他们的", "大家的", "自己的", "别人的",
        "慢慢的", "紧紧的", "高高的", "长长的", "红红的", "大大的",
        "要的", "给的", "拿的", "送的",
    ]
    bad = []
    for s in sents:
        for r in han_to_ipa_detail(s):
            if r["字"] == "的" and r["调类"] == "阳平":
                bad.append(f"{s}->{r['IPA']}")
    print(f"  检查 {len(sents)} 句（另单列 {len(LEGIT_RUSHENG)} 个入声实语素词）")
    print(f"  「的」被标阳平：{len(bad)} 例")
    if bad:
        print("   ", bad[:10])
    chk(not bad, f"虚词「的」被标成阳平 {len(bad)} 例")
    # 反向：入声实语素不能被误改成轻声/去声
    for w in sorted(LEGIT_RUSHENG):
        r = [x for x in han_to_ipa_detail(w) if x["字"] == "的"][0]
        ok = r["调类"] == "阳平"
        print(f"  {'ok  ' if ok else 'FAIL'} {w} 的「的」→ {r['调类']}（入声实语素，应为阳平）")
        chk(ok, f"{w} 的「的」应阳平（入声），实为 {r['调类']}")

    print()
    print("=" * 62)
    print("5. 入声：归阳平 + 覆盖率")
    print("=" * 62)
    for ch in "白黑学十百出国石":
        r = han_to_ipa_detail(ch)[0]
        ok = r["调类"] == "阳平" and r["调值"] == "212" and r["tone_source"] == "入声表"
        print(f"  {'ok  ' if ok else 'FAIL'} {ch} → {r['调类']} {r['调值'] or '(空)'} ({r['tone_source']})")
        chk(ok, f"入声字 {ch} 应为 阳平/212（入声表）")

    import json
    tot_h = tot_t = 0
    per = {}
    for split in ("train", "dev", "test"):
        p = os.path.join(ROOT, "data", "swift_text", f"{split}.jsonl")
        if not os.path.exists(p):
            chk(False, f"缺少 {split}.jsonl，无法算入声覆盖率")
            continue
        h = n = 0
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                text = ""
                for m in o.get("messages", []):
                    if m.get("role") == "assistant":
                        text = m.get("content", "")
                for ch in HANZI.findall(text):
                    n += 1
                    if ch in RU_SHENG:
                        h += 1
        per[split] = (h, n)
        tot_h += h
        tot_t += n
        print(f"  {split:5s} {h}/{n} = {h / n:.2%}")
    cov = tot_h / tot_t if tot_t else 0
    print(f"  入声表 size = {len(RU_SHENG)}；全语料覆盖 {tot_h}/{tot_t} = {cov:.2%}（目标 ≥17%）")
    chk(cov >= 0.17, f"全语料入声覆盖 {cov:.2%} < 17%")

    print()
    print("=" * 62)
    print("6. 整句取音对齐（全语料 5082 句，合音 / 儿化 各按 -1 计）")
    print("=" * 62)
    import openpyxl
    wb = openpyxl.load_workbook(os.path.join(ROOT, "20261103：语料标注.xlsx"), data_only=True)
    ws = wb["UTF转写清单"]
    nrow = 0
    mis = []
    empty = 0
    for r in ws.iter_rows(min_row=2, values_only=True):
        t = str(r[5] or "")
        if not t.strip():
            continue
        nrow += 1
        rows = han_to_ipa_detail(t)
        # 合音（么昂→muaŋ）与儿化（花儿→xuaɚ）都是 2 个字并成 1 个音节，
        # 所以预期音节数 = 汉字数 - 合并次数（按 flags 数，别按字符串数，避免重复计数）
        n_merge = sum(1 for d in rows if d.get("合音") or d.get("儿化"))
        if len(rows) != len(HANZI.findall(t)) - n_merge:
            mis.append(t)
        if not rows:
            empty += 1
    print(f"  句数 {nrow}，对齐失败 {len(mis)}，空输出 {empty}")
    chk(not mis, f"{len(mis)} 句整句取音与汉字数不齐：{mis[:3]}")

    print()
    print("=" * 62)
    if FAILS:
        print(f"结论：{len(FAILS)} / {NCHECK} 项未通过")
        for f in FAILS[:20]:
            print("  -", f)
        return 1
    print(f"结论：全部 {NCHECK} 项通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
