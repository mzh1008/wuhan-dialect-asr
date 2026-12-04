# -*- coding: utf-8 -*-
"""A2：建拼写折叠表 data/fold_map.csv。

只折叠「同一个音的不同写法」，**不改音值判断**。字级裁定（data/char_ruling.csv）
不在这里做——那是逐字的、按位置应用，放在 A3 建数据集时合并。

输入：`20261103：语料标注.xlsx` 的 IPA 列（只读）
输出：`data/fold_map.csv`（原写法, 规范写法, 类型, 依据, 例数）

用法：python tools/build_fold_map.py
"""
import collections
import csv
import os
import re
import sys

# 注意：openpyxl 只在 main() 读 xlsx 时才需要，放在函数内导入。
# fold() 会被 eval_ipa.py 复用，而远端评测环境没装 openpyxl —— 硬导入会让评测直接崩。

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")
OUT = os.path.join(ROOT, "data", "fold_map.csv")

SUP = "⁰¹²³⁴⁵"


def _pal(m):
    return {"ts": "tɕy", "tsʰ": "tɕʰy", "s": "ɕy"}[m.group(1)]


def _apical(m):
    return m.group(1) + "ɿ"


def _uo_to_o(m):
    return m.group(1) + "o"


# (规则名, 正则, 替换, 依据)
# 顺序即语义：先并鼻化（保住鼻音信息），再去噪声符号，再符号归一，最后结构折叠
FOLD_RULES = [
    # ---------- 1. 鼻化：必须在去掉 ̃ 之前处理 ----------
    ("鼻化 yɛ̃", r"yɛ̃", "yɛn", "表5：鼻化并入 -n（元 yɛ̃→yɛn）"),
    ("鼻化 iɛ̃", r"iɛ̃", "iɛn", "表5"),
    ("鼻化 ɛ̃", r"ɛ̃", "ɛn", "表5"),
    ("鼻化 ĩ", r"ĩ", "in", "表5"),
    ("鼻化 ã", r"ã", "an", "表5"),
    ("鼻化 ẽ", r"ẽ", "en", "表5"),
    ("鼻化 õ", r"õ", "oŋ", "表5"),
    ("鼻化 ũ", r"ũ", "un", "表5"),
    # ---------- 2. 去噪声符号（不承载音值） ----------
    # 注意：˞（儿化钩）**不再当噪声删**（2026-11-26 定案 C），见下面「儿化」一节
    ("清噪声符号", r"[̃ːʔˑˌˈ,0-9ᵗˢᵏᵖ]",
     "", "剔除标注噪声：鼻化残留/长音/喉塞/重音/逗号/调号数字"),
    # ---------- 3. 符号归一（同一音素的异体写法） ----------
    ("ɑ→a", r"ɑ", "a", "α 是 a 的异体写法"),
    ("ɐ→a", r"ɐ", "a", "ɐ 并入 a"),
    ("æ→ɛ", r"æ", "ɛ", "æ 并入 ɛ（咸山摄）"),
    ("ɔ→o", r"ɔ", "o", "ɔ 并入 o"),
    ("ɵ→o", r"ɵ", "o", "ɵ 并入 o"),
    ("ɘ→ɤ", r"ɘ", "ɤ", "ɘ 并入 ɤ"),
    # 儿化（2026-11-26 定案 C）：不单独记音，ɚ 作为韵尾并入前音节。
    # 所以「附着在别的音后」的 ɚ / ˞ 一律保留成 ɚ；只有独立成音节的 ɚ 才走 v2-10 读 ɯ。
    ("˞→ɚ", r"˞", "ɚ", "C 定案：儿化钩改写成 ɚ（原当噪声删除）"),
    ("ɚ→ɯ（独立音节）", r"^ɚ(?![aeiouɛɤɯɿy])", "ɯ",
     "v2-10：er → ɯ；仅限独立音节，韵母后的 ɚ 是儿化（C 定案）"),
    ("ɪ→i", r"ɪ", "i", "ɪ 并入 i"),
    ("ʊ→u", r"ʊ", "u", "ʊ 并入 u"),
    ("ʏ→y", r"ʏ", "y", "ʏ 并入 y"),
    ("ɡ→k", r"ɡ", "k", "武汉话无浊塞音，ɡ 实为不送气 k"),
    ("d→t", r"d", "t", "同上：d 实为不送气 t"),
    ("b→p", r"b", "p", "同上：b 实为不送气 p"),
    ("h→x", r"h", "x", "声母统一写 x（晓匣）"),
    ("ɣ→x", r"ɣ", "x", "同上"),
    ("ɦ→x", r"ɦ", "x", "同上"),
    ("ʂ→s", r"ʂ", "s", "表4：平翘舌合流"),
    ("ʃ→s", r"ʃ", "s", "同上"),
    ("ʑ→ɕ", r"ʑ", "ɕ", "ʑ 并入 ɕ"),
    ("ʒ→l", r"ʒ", "l", "表4：r→l"),
    ("ɻ→l", r"ɻ", "l", "表4：r→l"),
    ("ɲ→l", r"ɲ", "l", "v2-1：n/l 不分"),
    ("ȵ→l", r"ȵ", "l", "v2-1：n/l 不分，统一写 l"),
    ("ʯ→ɿ", r"ʯ", "ɿ", "表5：武汉话无 ʅ 类"),
    ("ʅ→ɿ", r"ʅ", "ɿ", "表5：武汉话无 ʅ"),
    # 残余生僻符号（合计 < 200 token，逐个并入最近的标准符号，避免词表被噪声撑大）
    ("ʐ→l", r"ʐ", "l", "表4：r→l（全部位置）"),
    ("v→u", r"v", "u", "微母字（无/为/万）标注写 v，实为零声母合口"),
    ("r→l", r"r", "l", "表4：r→l"),
    ("ɾ→l", r"ɾ", "l", "闪音写法并入 l"),
    ("ɭ→l", r"ɭ", "l", "卷舌边音并入 l"),
    ("ɹ→l", r"ɹ", "l", "近音写法并入 l"),
    ("ʋ→u", r"ʋ", "u", "同上 v"),
    ("ɨ→ɯ", r"ɨ", "ɯ", "央高元音并入 ɯ"),
    ("ʌ→ɤ", r"ʌ", "ɤ", "ʌ 并入 ɤ"),
    ("ɒ→o", r"ɒ", "o", "ɒ 并入 o"),
    ("œ→ɛ", r"œ", "ɛ", "œ 并入 ɛ"),
    ("ø→ɛ", r"ø", "ɛ", "ø 并入 ɛ（业/觉/缺 的零星写法）"),
    ("θ→s", r"θ", "s", "θ 并入 s"),
    ("ʮ→ɿ", r"ʮ", "ɿ", "ʮ 并入 ɿ"),
    ("清上标", r"[ˡˣⁿ]", "", "上标除阻/鼻化符号去掉"),
    # ---------- 4. 结构折叠 ----------
    ("ian→iɛn", r"i(?:an|en)", "iɛn",
     "v2-5：ian → iɛn（必须限定 an|en，否则会把 in、yn 一起吃掉）"),
    ("yan→yɛn", r"y(?:an|en)", "yɛn", "v2-4：撮口 yɛn"),
    ("iɛ→ie", r"iɛ(?!n)", "ie", "裁定：些 ɕiɛ→ɕie、别 piɛ→pie"),
    ("yɛ→ye", r"yɛ(?!n)", "ye", "同上，撮口写法统一"),
    ("uəŋ→uən", r"uəŋ", "uən", "表5"),
    # 2026-11-26：非零声母 uo 并入 o（武汉话果摄没有 uo 韵）。必须在 ə→ɤ 之前：
    # 标注里同一批字既写 kuo 又写 kuə（国/多/火），先并 uo/uə 才不会先被折成 uɤ。
    # 只认辅音起头，零声母 uo（我/窝）保留；多音节前缀（iauo 这类误写）不碰。
    ("非零声母 uo→o", r"^((?:tɕʰ|tɕ|tsʰ|ts|pʰ|tʰ|kʰ|[ptkfmlnsxɕ]))u[oə]$", _uo_to_o,
     "武汉话无 uo 韵：多 to / 国 ko / 火 xo（零声母 uo 例外，保留）"),
    ("iəu→iou", r"iəu", "iou", "v2-9 例外：iəu 是 iou 的异写，ə 不参与 ə→ɤ"),
    ("uəi→uei", r"uəi", "uei", "同上：uəi 是 uei 的异写"),
    ("ə→ɤ", r"(?<![iu])ə(?!n|ŋ)", "ɤ", "v2-9：e/ə/ɤ 统一写 ɤ（-ən 韵 / iəu / uəi 不动）"),
    ("e→ɤ", r"(?<![iu])e(?![inŋ])", "ɤ", "v2-9：e → ɤ（ei/ie/ue/-en 不动）"),
    ("^ue$→uei", r"^ue$", "uei", "表5：ue 是 uei 的省写"),
    ("n→l", r"^n(?=[aeiouɤəɛyɿ])", "l", "v2-1：n/l 不分"),
    ("ʐ→l", r"^ʐ", "l", "v2-1 / 表4：r→l（裁定 人 ʐən→lən）"),
    ("z→l", r"^z(?=ən|en|ɤn)", "l", "同 ʐ 的浊擦写法变体（人 zen）"),
    ("^j→i", r"^j", "i", "i 介音被写成 j（jau/jou）"),
    ("^w→u", r"^w", "u", "u 介音被写成 w（wo→uo）"),
    ("精组+u→撮口", r"^(ts|tsʰ|s)u$", _pal,
     "v2-3/v2-8：书 ɕy、租 tɕy、粗 tɕʰy（标注里与 z/c/s 已合流）"),
    ("舌尖音+i→ɿ", r"^(ts|tsʰ|s)i$", _apical, "表5：舌尖后 i → ɿ"),
]


def strip_tone(s):
    return "".join(c for c in s if c not in SUP)


def fold(syl):
    """单个音节（无声调）→ 规范写法。返回 (规范, 命中的规则名列表)。"""
    out = syl
    hits = []
    for name, pat, rep, _ in FOLD_RULES:
        fn = rep if callable(rep) else (lambda m, r=rep: r)
        new = re.sub(pat, fn, out)
        if new != out:
            hits.append(name)
            out = new
    return out, hits


# 2026-11-26 定案 C：儿化不单独成音节，ɚ 并入前一个音节。
# 这些词里的「儿」是独立音节（儿子 ɯ tsɿ / 女儿 ly ɯ），不能并。
ER_FULL_WORD = {
    "儿子", "女儿", "婴儿", "孤儿", "患儿", "胎儿", "幼儿", "少儿", "男儿",
    "儿媳", "儿孙", "儿童", "儿科", "儿歌", "儿戏",
}


def attach_erhua(syls, chars):
    """把「儿」的音节并进前一个音节（定案 C）。返回 (新序列, 合并次数)。

    只在 len(syls) == len(chars) 的 1:1 行上调用；长度不等就原样返回
    （宁可漏并，不可错并 —— 音节被切分器拆过之后位置就对不上了）。
    """
    if len(syls) != len(chars):
        return list(syls), 0
    out, n = [], 0
    for k, s in enumerate(syls):
        if (
            k > 0
            and chars[k] == "儿"
            and out
            and (chars[k - 1] + "儿") not in ER_FULL_WORD
        ):
            out[-1] = out[-1] + "ɚ"
            n += 1
        else:
            out.append(s)
    return out, n


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    import openpyxl  # 延迟导入：只有真正读 xlsx 时才需要

    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    cnt = collections.Counter()
    for r in ws.iter_rows(min_row=2, values_only=True):
        for s in str(r[6] or "").split():
            t = strip_tone(s)
            if t:
                cnt[t] += 1

    cite = {name: why for name, _, _, why in FOLD_RULES}
    rows, changers = [], collections.Counter()
    changed_tok = 0
    tot_tok = sum(cnt.values())
    for syl, n in cnt.most_common():
        new, hits = fold(syl)
        if new == syl:
            continue
        changed_tok += n
        for h in hits:
            changers[h] += n
        rows.append({"原写法": syl, "规范写法": new, "类型": "+".join(hits),
                     "依据": "；".join(cite[h] for h in hits), "例数": n})

    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["原写法", "规范写法", "类型", "依据", "例数"])
        w.writeheader()
        w.writerows(rows)

    print("音节类型总数      :", len(cnt))
    print("被折叠的类型      :", len(rows))
    print(f"被折叠 token      : {changed_tok}/{tot_tok} = {changed_tok/tot_tok:.2%}")
    print("输出              :", OUT)
    print()
    print("各规则影响（token）:")
    for name, n in changers.most_common():
        print(f"  {name:14s} {n:>6}")
    print()
    print("折叠后剩余音节类型:", len({fold(s)[0] for s in cnt}))
    print()
    print("抽样（前 15 条）:")
    for r in rows[:15]:
        print(f"  {r['原写法']:12s} → {r['规范写法']:12s} ({r['例数']})")


if __name__ == "__main__":
    main()
