# -*- coding: utf-8 -*-
"""武汉话规则音系引擎：普通话汉字 -> 武汉话 IPA（底层/字典层）。

规则来源：《武汉方言与普通话发音差异分析》（2025）
  表1  调值：普通话 55/35/214/51 : 武汉话 55/212/42/35，调类一一对应
  表3  古入声字武汉话一律归阳平（212）
  表4  声母：平翘舌合流、zh/ch/sh+u -> tɕ/tɕʰ/ɕ、r->n、n-l 不分、
        零声母开口呼加 ŋ、见系二等不颚化、送气偏多
  表5  韵母：无 ʅ、o 韵母范围大、入声白读 ɤ、前后鼻音合流、
        舌尖音后 u->ou、撮口特殊对应、mu->moŋ、无儿化
  表7  45 条饮食词目对照 —— 作为回归测试集（validate_g2p.py）

边界（务必写清）：
  · 本引擎只产**底层读音**（字典音），调值固定 4 个。
  · 连读变调（32 种格式）、轻声失去本调、吞音都是**表层现象**，
    本引擎不预测；apply_sandhi() 只给保守近似，精确表层读音应交给声学模型。
  · 输出契约：调值是**规范读音的调值**（citation form），不是某段音频里的实测音高；
    变调、轻声弱化、个人音域偏移**一律不反映**。
"""
import csv
import os
import re
import sys

from pypinyin import Style, lazy_pinyin

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RU_SHENG_CSV = os.path.join(ROOT, "data", "ru_sheng.csv")

# 调值（规范常量，非测量值）。轻声不标调值 → ""（音节无上标）
TONE_VALUE = {"阴平": "55", "阳平": "212", "上声": "42", "去声": "35", "轻声": ""}
MANDARIN_TONE_NAME = {1: "阴平", 2: "阳平", 3: "上声", 4: "去声", 5: "轻声"}
SUP = {"0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵"}
HANZI = re.compile(r"[\u4e00-\u9fff]")

# ---- 调类规则 1：虚词 / 后缀 → 轻声（必须先于入声表） ----
# 的(1783 次)/得/什 都在入声表里，顺序反了「我的书」的「的」会被标成阳平
VIRTUAL_WORD = set("的了着过们呢吧啊嘛吗么得")
SUFFIX_WORD = set("子头巴")          # 轻声由整句 pypinyin 词库给出（桌子/石头/尾巴）
# pypinyin 把补语「得」读 de2（跑得快/说得好），需补规则。
# 保守闭集，宁可漏标不可错标
DE_COMPLEMENT_FOLLOWERS = set("很不太真多少快慢好坏完死要早晚")

TONE_SOURCE_NAMES = {
    "虚词表", "后缀轻声", "普通话轻声", "入声表", "词表", "普通话调类", "合音表",
}

# 合音词：两个字读成**一个**音节。来源：标注实测（tools/dev/audit_heyin.py）
#   么昂 274 行里 157 行少一个音节，实现集中在 muaŋ³³(20)/maŋ³³(15)/muaŋ⁵⁵(6)
#   么样 356 行里 131 行少一个音节，实现同样集中
#   么斯 660 行里只有 88 行少音节，且塌成 sɿ —— 那是丢了「么」，不是合音，故不做
#
# 调值：标注里高度分散（么样 33×34 / 44×19 / 55×14 / 53×13），没有稳定的 citation form，
# 所以**不标调值**（调类="合音"、调值=""）。比随手挑一个 55 更诚实，也符合
# 「宁可漏标，不可错标」。若日后《标注规范》定死合音调值，改这张表即可。
# ✅ 2026-11-26 用户定案 A：合音**不标调值**，保持本表不动。
HE_YIN = {
    "么昂": ("muaŋ", ""),
    "么样": ("muaŋ", ""),
}

# ✅ 2026-11-26 用户定案 C：儿化**不单独记音，拼进前一个音节**。
# 写法：在前一音节韵母后加 ɚ（如 花儿 xuaɚ、哪儿 laɚ），音节数减 1，调值沿用前字。
# 下面这些词里的「儿」是独立音节（儿子 ɯ tsɿ / 女儿 ly ɯ），不能并：
ER_FULL_WORD = {
    "儿子", "女儿", "婴儿", "孤儿", "患儿", "胎儿", "幼儿", "少儿", "男儿",
    "儿媳", "儿孙", "儿童", "儿科", "儿歌", "儿戏",
}

# 古入声字（武汉话一律归阳平 212）。来源：平水韵入声表 → opencc 繁转简 → 1577 字
# 由 tools/dataset/build_ru_sheng.py 从 `平水韵入声字表.xlsx` 生成，派生层可重建。
_RU_SHENG_FALLBACK = set(
    "吃喝鸭八白杂熟国骨雪笔血热肉辣腊黑北墨摘一十百尺别答达得德的滴笛敌跌叠碟蝶督独读"
    "毒夺额恶发法罚佛福割格革隔各合盒褐赫忽滑划活击急吉即疾集籍夹甲颊脚接节结洁截局菊橘"
    "决绝觉掘壳渴克客刻哭酷阔蜡乐勒雷立粒力历栗列裂劣六陆录绿略落骆麦脉没秘密蜜灭蔑末沫"
)


def _load_ru_sheng(path=RU_SHENG_CSV):
    if not os.path.exists(path):
        return set(_RU_SHENG_FALLBACK)
    chars = set()
    with open(path, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            ch = (r.get("简体") or "").strip()
            if len(ch) == 1:
                chars.add(ch)
    return (chars | RU_SHENG_PATCH) if chars else set(_RU_SHENG_FALLBACK)


# 平水韵表补丁（5 字）。这 5 个中古入声字在 Wikisource 版平水韵表里以异体字列出或整条缺失，
# 繁转简后落不进 1577 字表；旧手写表里本来有，补回来避免回退（辣椒 na²¹² 等）。
# 旧手写表里另有一个「雷」——雷是平声灰韵，不是入声，属于旧表错误，此处不补。
RU_SHENG_PATCH = set("叠截碟秘辣")


RU_SHENG = _load_ru_sheng()

# 见系开口二等不颚化：普通话 j/q/x 齐齿 -> 武汉 g/k/h 开口（表4）
JIAN_XI_EXCEPTION = {
    "街": ("k", "ai"), "戒": ("k", "ai"), "解": ("k", "ai"), "介": ("k", "ai"),
    "芥": ("k", "ai"), "届": ("k", "ai"), "阶": ("k", "ai"), "皆": ("k", "ai"),
    "敲": ("kʰ", "au"), "嵌": ("kʰ", "an"),
    "鞋": ("x", "ai"), "咸": ("x", "an"), "衔": ("x", "an"), "陷": ("x", "an"),
    "馅": ("x", "an"), "蟹": ("x", "ai"), "项": ("x", "aŋ"), "巷": ("x", "aŋ"),
    "杏": ("x", "ən"), "瞎": ("x", "a"), "下": ("x", "a"), "虾": ("x", "a"),
}

# 送气偏多：古全浊仄声字（表4）
ASPIRATE_EXCEPTION = {"概": ("kʰ", "ai"), "造": ("tsʰ", "au")}

# 单字不规则音（表4、表5、表7）
WORD_EXCEPTION = {
    "醋": ("kʰ", "ou"),
    "容": ("", "ioŋ"),
    "吃": ("tɕʰ", "i"),
    "雪": ("ɕ", "ie"), "血": ("ɕ", "ie"),
    "学": ("ɕ", "io"), "略": ("l", "io"), "约": ("", "io"),
    # ⚠️ 2026-11-26 定案 B：-ue 白读**不类推**。
    #    这里只保留有证据的三个字（雪 ɕie 有论文表5 依据、学 ɕio / 略 ɕio 有标注支撑）。
    #    觉、确 查不到武汉话读法，**保持客观描写的 ye**，不许按「同韵类推」改成 io。
    #    回归测试在 tools/dev/test_g2p_v2.py 的「定案 B」一节。
    # 热 是入声 + e 韵，但读 ɤ 而非 o，属个别例外
    "热": ("l", "ɤ"),
    # 喝 是入声曷韵，但读 o 而非 ɤ（论文表7：xo；标注 xo 6/8）
    "喝": ("x", "o"),
    # 卜 读 pu，不随 o 韵并入
    "卜": ("p", "u"),
}

# 入声白读 ɤ：普通话读 ai/ei/o/e 的古入声字（表5）
RU_BAI_DU_FINALS = {"ai", "ei", "o"}

# v2-9（e→ɤ）的例外：果摄**一等**（歌韵）在武汉话读 o 而不是 ɤ。
# 三条独立证据：
#   ① 论文表7 把「喝」记作 xo；② 人工裁定 何→xo、可→kʰo；
#   ③ 标注实测：入声 e 韵 90.7% 写 ɤ/ə，而果摄一等 47% 写 o（其余多是 ə 弱化）——两类分布明显不同。
# 果摄**三等**（车/社/科/和/者）标注与裁定都偏 ɤ，故不进本表，走默认 e→ɤ。
GUO_SHE_O = set("歌哥个可我河何俄饿贺鹅么")

# 多音字按词定音（表1注：面 在面食词中读阴平；表7 热干面）
WORD_PINYIN_OVERRIDE = {
    "热干面": ["re4", "gan1", "mian1"],
    "面窝": ["mian1", "wo1"],
    # 表1注：面 在面食词中读阴平
    "面条": ["mian1", "tiao2"],
    "灰面": ["huei1", "mian1"],
    "干饭": ["gan1", "fan4"],
    # pypinyin 默认取 茄=jia1（雪茄），饮食词里应是 qie2
    "茄子": ["qie2", "zi5"],
    "番茄": ["fan1", "qie2"],
    # 萝卜 的 卜 是轻声，字音按 pu213 记
    "萝卜": ["luo2", "bu3"],
}

FINAL_MAP = {
    "a": "a", "o": "o", "e": "ɤ", "ê": "ɛ",          # v2-9：e→ɤ（原 e→o）
    "ai": "ai", "ei": "ei", "ao": "au", "ou": "ou",
    "an": "an", "en": "ən", "ang": "aŋ", "eng": "ən", "ong": "oŋ", "er": "ɯ",
    "i": "i", "ia": "ia", "ie": "ie", "iao": "iau", "iou": "iou",
    "ian": "iɛn", "in": "in", "iang": "iaŋ", "ing": "in", "iong": "ioŋ",
    "u": "u", "ua": "ua", "uo": "o", "uai": "uai", "uei": "uei",
    "uan": "uan", "uen": "uən", "uang": "uaŋ", "ueng": "oŋ",
    "v": "y", "ve": "ye", "van": "yɛn", "vn": "yn",
}

INITIAL_IPA = {
    "b": "p", "p": "pʰ", "m": "m", "f": "f",
    "d": "t", "t": "tʰ", "n": "l", "l": "l",          # v2-1：n/l 不分，统一写 l
    "g": "k", "k": "kʰ", "h": "x",
    "j": "tɕ", "q": "tɕʰ", "x": "ɕ",
    "zh": "ts", "ch": "tsʰ", "sh": "s", "r": "l",      # v2-1：r→l（原 r→n）
    "z": "ts", "c": "tsʰ", "s": "s",
    "": "",
}

# 舌尖/卷舌 + u → 舌面 + y（v2-3 zh/ch/sh+u、v2-8 精组 z/c/s+u 按字表兜底）
# 标注里 zh/ch/sh 已与 z/c/s 合流，两条规则在输出空间是同一个映射
U_TO_PALATAL = {
    "zh": ("tɕ", "y"), "ch": ("tɕʰ", "y"), "sh": ("ɕ", "y"),
    "z": ("tɕ", "y"), "c": ("tɕʰ", "y"), "s": ("ɕ", "y"),
}
# 舌尖中音 d/t/n/l + u → ou（表5：堵 tou；v2-8 的「按字表」例外走 WORD_EXCEPTION）
U_TO_OU = {"d", "t", "n", "l"}


def _split_pinyin(py: str):
    """手写解析拼音串（不要丢回 pypinyin，它会把拼音当汉字处理）。

    'zhuang1' -> ('zh', 'uang', 1)
    """
    py = py.strip().lower()
    m = re.search(r"([1-5])$", py)
    tone = int(m.group(1)) if m else 5
    body = py[: m.start()] if m else py
    if body.startswith(("zh", "ch", "sh")):
        ini, fin = body[:2], body[2:]
    elif body.startswith("w"):
        ini, fin = "", "u" + body[1:]      # wo->uo, wu->u, wen->uen
    elif body.startswith("y"):
        rest = body[1:]
        ini, fin = "", ("v" + rest[1:] if rest.startswith("u") else rest)
    elif body and body[0] in "bpmfdtnlgkhjqxrzcs":
        ini, fin = body[0], body[1:]
    else:
        ini, fin = "", body
    return ini, fin, tone


def _char_pinyin(ch: str):
    """逐字取音——只作整句取音失败时的兜底。

    ⚠️ 逐字查会同时造成两类错：把「子女」误标轻声（zi5）、把「石头」漏标轻声（tou2）。
    正常路径必须走 _sentence_pinyin。
    """
    ini = lazy_pinyin(ch, style=Style.INITIALS, strict=True)[0]
    fin = lazy_pinyin(ch, style=Style.FINALS, strict=True)[0]
    m = re.search(r"([1-5])$", lazy_pinyin(ch, style=Style.TONE3, neutral_tone_with_five=True)[0])
    return ini, fin, int(m.group(1)) if m else 5


def _sentence_pinyin(text: str):
    """整句取音（T0）：返回 [(字, 声母, 韵母, 调号)]，长度 == 句中汉字数。

    pypinyin 整句模式会先分词再取音，因此能免费拿到后缀轻声
    （桌子 zi5 / 石头 tou5）且能区分「苦头」（tou2 全调）。
    对齐方式：先抽出汉字串再取音，保证 1:1；仍不齐则逐字兜底。
    """
    chars = HANZI.findall(text)
    if not chars:
        return []
    han_only = "".join(chars)
    inis = lazy_pinyin(han_only, style=Style.INITIALS, strict=True)
    fins = lazy_pinyin(han_only, style=Style.FINALS, strict=True)
    t3s = lazy_pinyin(han_only, style=Style.TONE3, neutral_tone_with_five=True)
    if not (len(inis) == len(fins) == len(t3s) == len(chars)):
        return [(ch,) + _char_pinyin(ch) for ch in chars]
    out = []
    for ch, ini, fin, t3 in zip(chars, inis, fins, t3s):
        m = re.search(r"([1-5])$", t3)
        out.append((ch, ini, fin, int(m.group(1)) if m else 5))
    return out


def _complement_de_mask(chars):
    """「X得Y」里的补语标记「得」→ 轻声（pypinyin 给 de2，两边都错）。

    Y 取保守闭集（很/不/太/真/多/少/快/慢/好/坏/完/死/要/早/晚），且必须有前字 X。
    v1 不处理的：慢慢地(di4)、走过(guo4) —— 需要词性判断，见 tone_spec.md §1。
    """
    mask = [False] * len(chars)
    for i, ch in enumerate(chars):
        if ch == "得" and i >= 1 and i + 1 < len(chars) and chars[i + 1] in DE_COMPLEMENT_FOLLOWERS:
            mask[i] = True
    return mask


def _apply_overrides(text: str):
    """整句取音 + 多音字按词定音。返回 [(字, 声母, 韵母, 声调, 是否命中词表)]。"""
    base = [(ch, ini, fin, tone, False) for ch, ini, fin, tone in _sentence_pinyin(text)]

    for word, pys in WORD_PINYIN_OVERRIDE.items():
        start = 0
        while True:
            idx = text.find(word, start)
            if idx < 0:
                break
            pos = len(HANZI.findall(text[:idx]))
            if pos + len(pys) <= len(base):
                for k, py in enumerate(pys):
                    if base[pos + k][0] != HANZI.findall(word)[k]:
                        continue
                    ini, fin, tone = _split_pinyin(py)
                    base[pos + k] = (base[pos + k][0], ini, fin, tone, True)
            start = idx + 1
    return base


def _tone_class(han: str, tone: int, word_override: bool = False, is_complement_de: bool = False):
    """定调类：四条规则按序匹配，命中即停。返回 (调类, tone_source)。"""
    # 1 虚词 / 后缀 → 轻声（必须在入声之前：的/得/什 都是入声字）
    if is_complement_de:
        return "轻声", "虚词表"
    if tone == 5:
        if han in VIRTUAL_WORD:
            return "轻声", "虚词表"
        if han in SUFFIX_WORD:
            return "轻声", "后缀轻声"
        return "轻声", "普通话轻声"
    # 2 入声表 → 阳平
    if han in RU_SHENG:
        return "阳平", "入声表"
    # 3 多音字按词定音（词表已把声调写死，此处只做溯源）
    if word_override:
        return MANDARIN_TONE_NAME.get(tone, "阴平"), "词表"
    # 4 其余沿用普通话调类
    return MANDARIN_TONE_NAME.get(tone, "阴平"), "普通话调类"


def convert_one(han: str, ini: str, fin: str, tone_cls: str):
    """单字的 (声母, 韵母, 调类) -> 武汉话 (声母, 韵母, 调类, 调值)。

    调类由 _tone_class 决定，本函数只做音段映射 + 取调值。
    """
    val = TONE_VALUE.get(tone_cls, "")

    if han in WORD_EXCEPTION:
        i, f = WORD_EXCEPTION[han]
        return i, f, tone_cls, val
    if han in ASPIRATE_EXCEPTION:
        i, f = ASPIRATE_EXCEPTION[han]
        return i, f, tone_cls, val
    if han in RU_SHENG and fin in RU_BAI_DU_FINALS:
        return INITIAL_IPA.get(ini, ""), "ɤ", tone_cls, val
    if ini in {"j", "q", "x"} and han in JIAN_XI_EXCEPTION:
        i, f = JIAN_XI_EXCEPTION[han]
        return i, f, tone_cls, val

    ipa_ini = INITIAL_IPA.get(ini, "")
    ipa_fin = FINAL_MAP.get(fin, fin)

    # v2-9 例外：果摄一等 e 读 o（何 xo / 可 kʰo / 个 ko）
    if han in GUO_SHE_O and fin == "e":
        ipa_fin = "o"

    # zh/ch/sh 只在"纯 u 韵"类读舌面音，uei/uo/uai 仍走平舌（水 suei、桌 tso）
    if ini in {"zh", "ch", "sh"}:
        # v2-3：zh/ch/sh + u → tɕ/ɕ + y；撮口 uan 是 yɛn（专 tɕyɛn），不是 yn（军 tɕyn）
        SHE_KOU = {"u": "y", "uan": "yɛn", "uen": "yn", "uang": "yaŋ"}
        if fin in SHE_KOU:
            ipa_ini = {"zh": "tɕ", "ch": "tɕʰ", "sh": "ɕ"}[ini]
            ipa_fin = SHE_KOU[fin]
        else:
            ipa_ini = {"zh": "ts", "ch": "tsʰ", "sh": "s"}[ini]
            if fin == "i":
                ipa_fin = "ɿ"
    elif ini in {"z", "c", "s"} and fin == "i":
        ipa_fin = "ɿ"

    # j/q/x + üan → 舌面 + yɛn（v2-4：捐 tɕyɛn / 全 tɕʰyɛn / 选 ɕyɛn）
    # 原实现是 ts/tsʰ/s + uan，与标注不符（捐 tɕyɛn×2、卷 tɕyɛn×2、全 tɕʰyan×12）
    if ini in {"j", "q", "x"} and fin in {"van", "üan"}:
        ipa_ini = {"j": "tɕ", "q": "tɕʰ", "x": "ɕ"}[ini]
        ipa_fin = "yɛn"

    # v2-3 / v2-8：舌尖音 + u → 舌面 + y（书 ɕy / 猪 tɕy / 苏 ɕy / 租 tɕy）
    if fin == "u" and ini in U_TO_PALATAL:
        ipa_ini, ipa_fin = U_TO_PALATAL[ini]
    # 表5：舌尖中音 + u → ou（堵 tou / 图 tʰou / 路 lou）
    elif fin == "u" and ini in U_TO_OU:
        ipa_fin = "ou"

    if ini == "m" and fin == "u":
        ipa_fin = "oŋ"

    if ini == "" and fin == "uo":
        ipa_fin = "uo"          # 零声母 uo 保留（窝 uo），不并成 o

    # v2-7：零声母不再加 ŋ（标注员本来也只有 0.10% 写了 ŋ）

    return ipa_ini, ipa_fin, tone_cls, val


def to_ipa(tone_value: str) -> str:
    return "".join(SUP.get(c, c) for c in tone_value)


def han_to_ipa_detail(text: str):
    """整句转写（带溯源）。返回 list[dict]：
    {字, 音段, 调类, 调值, IPA, tone_source[, 合音][, 儿化]}

    tone_source ∈ 虚词表 / 后缀轻声 / 普通话轻声 / 入声表 / 词表 / 普通话调类 / 合音表
    合音词（么昂/么样）会把**两个字合成一条**输出，其「字」字段是两字串。
    儿化（C 定案）同样会合成一条：「花儿」→ 一条 `xuaɚ`，「字」字段是「花儿」。
    """
    chars = HANZI.findall(text)
    de_mask = _complement_de_mask(chars)
    base = _apply_overrides(text)
    out = []
    k = 0
    while k < len(base):
        # 优先匹配两字合音（必须相邻）
        if k + 1 < len(base):
            pair = base[k][0] + base[k + 1][0]
            if pair in HE_YIN:
                seg, val = HE_YIN[pair]
                out.append({"字": pair, "音段": seg, "调类": "合音", "调值": val,
                            "IPA": seg + to_ipa(val), "tone_source": "合音表",
                            "合音": True})
                k += 2
                continue
        han, ini, fin, tone, ov = base[k]
        cls, src = _tone_class(han, tone, ov, de_mask[k] if k < len(de_mask) else False)
        i, f, cls, val = convert_one(han, ini, fin, cls)
        out.append(
            {"字": han, "音段": i + f, "调类": cls, "调值": val,
             "IPA": i + f + to_ipa(val), "tone_source": src}
        )
        k += 1
    return _attach_erhua(out)


def _attach_erhua(items):
    """C 定案（2026-11-26）：儿化不单独成音节，ɚ 并入前一个音节。

    · 句首的「儿」不动（没有前字可并）
    · ER_FULL_WORD 里的「儿」是独立音节（儿子/女儿/婴儿…），不动
    · 调值/调类沿用前字，儿化本身不带调
    """
    merged = []
    for d in items:
        if (
            d["字"] == "儿"
            and merged
            and (merged[-1]["字"] + "儿") not in ER_FULL_WORD
        ):
            prev = merged[-1]
            prev["字"] = prev["字"] + "儿"
            prev["音段"] = prev["音段"] + "ɚ"
            prev["IPA"] = prev["音段"] + to_ipa(prev["调值"])
            prev["儿化"] = True
            continue
        merged.append(d)
    return merged



def han_to_ipa(text: str):
    """整句转写。返回 [(字, IPA音节, 调类, 调值)]（保持旧契约，不含溯源）。"""
    return [(d["字"], d["IPA"], d["调类"], d["调值"]) for d in han_to_ipa_detail(text)]


def apply_sandhi(syls, mode="conservative"):
    """表层变调保守近似：只处理较稳定的"上声+上声 -> 前字趋平 44"。

    论文指出完整两字组变调共 32 种格式且受重音位置影响，
    因此精确表层读音不要指望规则，交给声学模型。
    """
    if mode != "conservative":
        return syls
    res = list(syls)
    for k in range(len(res) - 1):
        if res[k][2] == "上声" and res[k + 1][2] == "上声":
            base = re.sub(r"[⁰¹²³⁴⁵]+$", "", res[k][1])
            res[k] = (res[k][0], base + to_ipa("44"), "上声(变调)", "44")
    return res


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for w in ["吃饭", "热干面", "莲藕", "棉鞋", "白菜", "醋", "水饺", "很好"]:
        print(w, [x[1] for x in han_to_ipa(w)])
