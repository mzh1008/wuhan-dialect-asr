# -*- coding: utf-8 -*-
"""IPA 归一化工具：把"每次实际音高"的上标语料，收敛成武汉话 4 调类 + 宽式音位符号。

设计原则：
1. 不改动原始数据，只做确定性映射，映射表可回滚、可人工覆盖。
2. 声调：按调理曲线距离吸附到武汉话 4 个调类的固定调值（阴平55/阳平213/上声42/去声35）。
3. 音素：只做高置信度的近音合并（同一音位的不同书写），低频噪声符号单独列出交人工裁定。
"""
import re
import unicodedata

SUP = {"¹": "1", "²": "2", "³": "3", "⁴": "4", "⁵": "5"}
SUP_REV = {v: k for k, v in SUP.items()}

# 武汉话 4 调类固定调值（可整体替换为你选定的体系）
TONE_CANON = {"阴平": "55", "阳平": "213", "上声": "42", "去声": "35"}

# 高置信度音素合并：把同一音位的不同书写折成一个
PHONE_MERGE = {
    # 舌尖元音（武汉话无卷舌，ʅ/ʮ 一律并入 ɿ）
    "ʅ": "ɿ", "ʮ": "ɿ", "ɨ": "ɿ", "ʯ": "ɿ",
    # 松紧元音
    "ɪ": "i", "ʊ": "u", "ʏ": "y",
    # 低元音
    "ɑ": "a", "æ": "a", "ɐ": "a", "ɒ": "ɔ",
    # 中元音
    "ɘ": "ə", "ɤ": "ə", "ɵ": "ə", "œ": "ə", "ʌ": "ə",
    # 卷舌
    "ɻ": "ɚ", "˞": "ɚ", "ɹ": "ɚ",
    # 塞音清浊混写
    "ɡ": "k", "d": "t", "b": "p",
    # 擦音近音
    "ʃ": "s", "ʂ": "s", "ɣ": "x", "ɦ": "x",
}

# 明确判定为脏数据的字符（标点、ASCII 数字、异常符号）
NOISE_CHARS = set(",，.。、;；:：()（）[]【】/\\|-_=+*&#@%$!！?？\"'“”‘’ \t\r\n")
RARE_NOISE = set("θɭɾɲʋ")

TONE_TAIL = re.compile(r"([¹²³⁴⁵]{1,3}|[0-9]{2})$")

# 武汉话音素表（长符号在前，供贪心最长匹配切分音节）
PHONE_LIST = [
    "tɕʰ", "tsʰ", "tʂʰ", "tɕ", "ts", "tʂ", "pʰ", "tʰ", "kʰ",
    "a", "o", "e", "i", "u", "y", "ə", "ɛ", "ɿ", "ɑ", "ɔ", "ɤ", "æ", "ɯ",
    "ø", "ɪ", "ʊ", "ʏ", "ɐ", "ʌ", "ɵ", "ɘ", "œ", "ɨ", "ɒ", "ɚ",
    "s", "ɕ", "x", "f", "h", "l", "m", "n", "ŋ", "ȵ", "z", "ʔ", "t", "k", "p",
    "j", "w", "ʐ", "ʂ", "ʃ", "ʒ", "ɣ", "ɦ", "ɡ", "b", "d", "v", "r",
    "̃", "ː", "ʰ",
]
PHONE_LIST.sort(key=len, reverse=True)


def split_phones(seg: str):
    """把音节音段贪心切分成音素序列（粗切，用于统计符号表规模）。"""
    out, i = [], 0
    while i < len(seg):
        for p in PHONE_LIST:
            if seg.startswith(p, i):
                out.append(p)
                i += len(p)
                break
        else:
            out.append(seg[i])
            i += 1
    return out


def to_ascii_digits(s: str) -> str:
    return "".join(SUP.get(c, c) for c in s)


def clean_phone(p: str):
    """剥离噪声字符，返回 (清理后的音素, 是否含噪声)。"""
    dirty = False
    out = []
    for ch in p:
        if ch in NOISE_CHARS or ch in RARE_NOISE or ch.isdigit() and ch not in SUP:
            dirty = True
            continue
        out.append(ch)
    return "".join(out), dirty


def split_phone_tone(syl: str):
    """返回 (音素部分, 原始调值字符串或 '')。"""
    syl = syl.strip()
    m = TONE_TAIL.search(syl)
    if not m:
        return syl, ""
    tone = to_ascii_digits(m.group(1))
    if len(tone) == 1:
        # 单数字几乎都是漏写上标的残码，不作为调值使用
        return syl[: m.start()], ""
    return syl[: m.start()], tone


def _resample(contour: str, n: int = 3):
    """把任意长度调型曲线线性重采样到 n 点，便于和标准调值比较。"""
    pts = [int(c) for c in contour]
    if len(pts) == 1:
        return [float(pts[0])] * n
    out = []
    for i in range(n):
        pos = i * (len(pts) - 1) / (n - 1)
        lo = int(pos)
        hi = min(lo + 1, len(pts) - 1)
        frac = pos - lo
        out.append(pts[lo] * (1 - frac) + pts[hi] * frac)
    return out


def tone_to_class(tone: str):
    """【仅用于审计统计，不可用作训练标签变换】

    2026-11-16 修正：本函数曾把标注里的调值按调型"吸附"到 4 个标准调值，
    这是错误的。武汉话四声调值（55/213/42/35）与普通话（55/35/214/51）不同，
    且语流中存在 32 种连读变调与轻声失调，标注里的 33/44/23 有很大比例是
    **真实变调**，不是噪声，不能被改写成固定调值。
    正确的做法：调类由普通话调类 + 入声字归阳平推得（见 wuhan_g2p.py），
    表层变调交给声学模型。本函数只保留给统计面板用。

    按调型形状把任意调值吸附到 4 个调类之一，返回 (调类, 标准调值, 置信度)。

    先判形状（平 / 升 / 降 / 降升）再落调类，比纯欧氏距离稳健：
    33、44 这类"平调"不会被错吸到 42（降调）。
    置信度 1.0 = 典型调型，0.5 = 边界情况（交由字级多数表决纠正）。
    """
    if not tone or len(tone) == 1:
        return ("", "", 0.0)
    pts = [int(c) for c in tone]
    start, end = pts[0], pts[-1]
    diff = end - start
    interior_min = len(pts) >= 3 and min(pts) < start and min(pts) < end

    if interior_min:                      # 降升型 -> 阳平 213
        return ("阳平", TONE_CANON["阳平"], 1.0 if diff >= 1 else 0.7)
    if diff >= 1:                         # 升调 -> 去声 35
        return ("去声", TONE_CANON["去声"], 1.0 if diff >= 2 else 0.6)
    if diff <= -1:                        # 降调 -> 上声 42
        return ("上声", TONE_CANON["上声"], 1.0 if diff <= -2 else 0.6)
    # 平调：只有阴平是平调，但低平调（11/22）本身不合法，标记低置信
    return ("阴平", TONE_CANON["阴平"], 1.0 if start >= 4 else 0.5)


def normalize_syllable(syl: str):
    """归一化一个音节：音素折合 + 调类吸附。返回 dict。"""
    phone_raw, tone_raw = split_phone_tone(syl)
    phone, dirty = clean_phone(phone_raw)
    merged = "".join(PHONE_MERGE.get(c, c) for c in phone)
    tclass, tcanon, tdist = tone_to_class(tone_raw)
    norm = merged + "".join(SUP_REV[c] for c in tcanon)
    return {
        "raw": syl,
        "phone": merged,
        "tone_raw": tone_raw,
        "tone_class": tclass,
        "tone_canon": tcanon,
        "tone_dist": tdist,
        "dirty": dirty,
        "norm": norm,
    }
