# -*- coding: utf-8 -*-
"""方言 → 普通话 归一化层。三种模式，共用一套规则引擎。

  mode="A"  保守对照：只换方言词，保留一切口语痕迹（口吃、重复、敬语差异都不动）
  mode="C"  混合（推荐）：换方言词 + 清理口语噪声 + 方言搭配/句式，但**不书面化**
  mode="B"  不提供：整句改写为规范书面语，需要改写模型，不可规则化

C 与 B 的分界：
  C 只做"一个普通话母语者在口语里也会这么说"的调整。
  例：`我粑粑的时候有血` → C：`我拉粑粑的时候有血`（保留口语） / B：`排便时带血`（书面化）
  因此 C 不做：删主语、加"的时候"、消灭语气词、改成书面词（大便/排便/诸多/予以）。

硬约束（内容守恒）：
  改动只允许发生在虚词/词形层。数字、专名、实词不得增删。
  check_content() 会在改动后做校验，漂移超阈值即报警。

用法：
  python tools/dialect_norm.py --text "你觉得么昂过七夕" --mode C
  python tools/dialect_norm.py --eval --mode C
"""
import argparse
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

# ---------------------------------------------------------------- 词汇层
# (id, 方言侧, 普通话侧, 置信, 说明)
LEX = [
    # 疑问
    ("LEX01", "为么斯", "为什么", 1.0, "疑问代词"),
    ("LEX02", "为么事", "为什么", 1.0, "疑问代词"),
    ("LEX03", "么斯", "什么", 1.0, "疑问代词"),
    ("LEX04", "么事", "什么", 1.0, "疑问代词"),
    ("LEX05", "么昂", "怎么", 1.0, "疑问代词，合音 [maŋ]"),
    ("LEX06", "么样", "怎么样", 1.0, "疑问代词"),
    ("LEX07", "么办", "怎么办", 1.0, "疑问代词"),
    ("LEX08", "么时候", "什么时候", 1.0, "疑问代词"),
    ("LEX09", "咋个", "怎么", 1.0, "疑问代词"),
    ("LEX10", "几多", "多少", 1.0, "数量疑问"),
    ("LEX11", "搞么事", "做什么", 1.0, "动宾疑问"),
    ("LEX12", "做么事", "做什么", 1.0, "动宾疑问"),
    # 否定
    ("LEX20", "冇得", "没有", 1.0, "否定兼领有"),
    ("LEX21", "冇", "没", 1.0, "否定"),
    # 动词 / 代词
    ("LEX30", "晓得", "知道", 1.0, "动词"),
    ("LEX31", "别个", "别人", 1.0, "代词"),
    # 程度 / 范围
    ("LEX40", "蛮", "很", 1.0, "程度副词"),
    ("LEX41", "哈是", "都是", 1.0, "范围副词"),
    # 方位 / 处所
    ("LEX50", "高头", "上面", 1.0, "方位词"),
    ("LEX51", "里头", "里面", 1.0, "方位词"),
    ("LEX52", "外头", "外面", 1.0, "方位词"),
    ("LEX53", "底下", "下面", 1.0, "方位词"),
    ("LEX54", "屋里", "家里", 1.0, "处所词"),
    # 名物（复合词须在前，避免被单字规则拆开）
    ("LEX60", "姑娘伢", "女孩", 1.0, "复合词"),
    ("LEX61", "男伢", "男孩", 1.0, "复合词"),
    ("LEX62", "伢", "孩子", 1.0, "名词"),
    ("LEX63", "圆子", "丸子", 1.0, "名词"),
    ("LEX64", "盐蛋", "咸鸭蛋", 1.0, "名词"),
    ("LEX65", "腐乳", "豆腐乳", 1.0, "名词"),
    ("LEX66", "现饭", "剩饭", 1.0, "名词"),
    ("LEX67", "过早", "吃早饭", 1.0, "动宾短语"),
    # 语气
    ("LEX70", "嘞", "呢", 1.0, "语气词"),
    ("LEX71", "呐", "啊", 1.0, "语气词"),
    # 量词性短语（C 模式启用：属于搭配习惯，不是书面化）
    ("LEX80", "问下子", "问一下", 1.0, "敬语降级为日常口语"),
    ("LEX81", "问哈子", "问一下", 1.0, "同上"),
    ("LEX82", "一哈", "一下", 1.0, "同"),
    # 持续体：封闭动词表，逐个列出，避免正则误伤「放倒」这类多义
    ("LEX90", "坐倒", "坐着", 1.0, "持续体"),
    ("LEX91", "站倒", "站着", 1.0, "持续体"),
    ("LEX92", "躺倒", "躺着", 1.0, "持续体"),
    ("LEX93", "睡倒", "睡着", 1.0, "持续体"),
    ("LEX94", "拿倒", "拿着", 1.0, "持续体"),
    ("LEX95", "抱倒", "抱着", 1.0, "持续体"),
    ("LEX96", "扶倒", "扶着", 1.0, "持续体"),
    ("LEX97", "挂倒", "挂着", 1.0, "持续体"),
    ("LEX98", "守倒", "守着", 1.0, "持续体"),
    ("LEX99", "等倒", "等着", 1.0, "持续体"),
    # 需语境，默认关
    ("LEXX1", "哪个", "谁", 0.7, "仅指人"),
    ("LEXX2", "莫", "别", 0.7, "「莫非」会误伤"),
    ("LEXX3", "苕", "傻", 0.7, "也可能是植物名"),
    ("LEXX4", "哒", "了", 0.9, "完成体，但「汗哒」会误伤"),
]

SYN = [
    ("SYN01", re.compile(r"哒冇$"), "了吗", 1.0, "完成体+反复问"),
    ("SYN02", re.compile(r"了冇$"), "了吗", 1.0, "反复问"),
    ("SYN03", re.compile(r"冇$"), "没有", 1.0, "句末否定"),
    ("SYN04", re.compile(r"(?<![怎什这那多要])么(?=意思|问题|东西|地方|时候|原因|区别|关系)"), "什么", 1.0, "么+名词"),
]

# 边界保护：这些字后面的「么」已在普通话词里
BLOCK_BEFORE = set("怎什这那多要")

# 只有这些字出现在句首且重复时，才判为口吃。
# 反例：妈妈/爸爸/奶奶/笔笔（昵称）、滋滋滋（拟声）都不能合并。
STUTTER_START = set("地这那就是在我你他它")

# 内容守恒：不参与漂移计算的虚词/高频功能字
FUNC = set("的了着过是在有和与就都也还又很太被把给对从向于为以及么什怎哪几多个没不要会能可以这那我们你他她它啊呀吧呢吗哦嘛")


def _rules(aggressive=False):
    words = [(i, a, b, c, n) for i, a, b, c, n in LEX if c >= 1.0 or aggressive]
    words.sort(key=lambda x: -len(x[1]))
    syns = [(i, p, r, c, n) for i, p, r, c, n in SYN if c >= 1.0 or aggressive]
    return words, syns


def clean_disfluency(text):
    """只清理确定的句首口吃与语气词堆叠，不动正常重叠与拟声。

    · 句首口吃：地地球 → 地球（仅限 STUTTER_START 里的字）
    · 语气词堆叠：啊呀啊 → 啊
    不做：妈妈→妈、笔笔→笔、滋滋滋→滋（这些都是正常写法/昵称/拟声）
    """
    changes = []
    m = re.match(r"^([一-鿿])\1", text)
    if m and m.group(1) in STUTTER_START:
        changes.append({"规则": "CLN01", "原": m.group(0), "新": m.group(1),
                        "类型": "口语清理", "置信": 0.9, "位置": 0, "说明": "句首口吃"})
        text = m.group(1) + text[2:]

    def repy(mm):
        changes.append({"规则": "CLN03", "原": mm.group(0), "新": mm.group(1),
                        "类型": "口语清理", "置信": 0.9, "位置": mm.start(), "说明": "语气词堆叠"})
        return mm.group(1)

    text = re.sub(r"([啊呀啦吧呢嘛])\1+", repy, text)
    return text, changes


def normalize(text, mode="C", aggressive=False):
    """返回 {原文, 普通话, 改动, 有信息损失的改动数, 内容漂移, 校验}。"""
    words, syns = _rules(aggressive)
    orig = text
    changes = []

    # 阶段 0（仅 C）：口语噪声清理
    if mode == "C":
        text, c0 = clean_disfluency(text)
        changes += c0

    # 阶段 1：句式（顺序敏感）
    out = text
    for rid, pat, rep, conf, note in syns:
        for m in pat.finditer(out):
            changes.append({"规则": rid, "原": m.group(0), "新": rep, "类型": "句式", "置信": conf, "位置": m.start(), "说明": note})
        out = pat.sub(rep, out)

    # 阶段 2：词汇（长词优先、逐字扫描、边界保护）
    pieces, k = [], 0
    while k < len(out):
        prev = out[k - 1] if k > 0 else ""
        hit = None
        for rid, src, rep, conf, note in words:
            if prev in BLOCK_BEFORE and src.startswith("么"):
                continue
            if out.startswith(src, k):
                hit = (rid, src, rep, conf, note, k)
                break
        if hit:
            pieces.append(hit[2])
            changes.append({"规则": hit[0], "原": hit[1], "新": hit[2], "类型": "词汇", "置信": hit[3], "位置": hit[5], "说明": hit[4]})
            k += len(hit[1])
        else:
            pieces.append(out[k])
            k += 1
    out = "".join(pieces)

    # 多对一：反向无法唯一恢复
    from collections import Counter

    tgt = Counter(r[2] for r in LEX)
    lossy = sum(1 for c in changes if tgt.get(c["新"], 0) > 1)

    drift, viol = check_content(orig, out, changes)
    return {
        "原文": text,
        "普通话": out,
        "改动": sorted(changes, key=lambda c: c["位置"]),
        "有信息损失的改动数": lossy,
        "内容漂移": round(drift, 3),
        "校验": viol,
    }


def check_content(orig, new, changes):
    """内容守恒校验：只看"规则没碰过的地方"有没有被动到。

    规则明确替换的片段（晓得→知道）不算漂移；只有未被规则覆盖的实词发生变化才算。
    另检查数字与英文片段是否被改动。
    """
    from collections import Counter

    a_text, b_text = orig, new
    for c in changes:
        a_text = a_text.replace(c["原"], "", 1)
        b_text = b_text.replace(c["新"], "", 1)

    def solid(s):
        return Counter(c for c in s if "一" <= c <= "鿿" and c not in FUNC)

    a, b = solid(a_text), solid(b_text)
    denom = max(sum(a.values()) + sum(b.values()), 1)
    drift = (sum((a - b).values()) + sum((b - a).values())) / denom

    viol = []
    na = re.findall(r"\d+|[A-Za-z]+", orig)
    nb = re.findall(r"\d+|[A-Za-z]+", new)
    if Counter(na) != Counter(nb):
        viol.append(f"数字/英文被改动：{na} → {nb}")
    if drift > 0.10:
        viol.append(f"未覆盖部分漂移 {drift:.0%} 超过 10%")
    return drift, viol


def evaluate(corpus, mode="C", aggressive=False):
    import csv

    rows = list(csv.DictReader(open(corpus, encoding="utf-8"), delimiter="\t"))

    def ed(a, b):
        prev = list(range(len(b) + 1))
        for i, ca in enumerate(a, 1):
            cur = [i]
            for j, cb in enumerate(b, 1):
                cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
            prev = cur
        return prev[-1]

    n = touched = n_chg = better = worse = same = lossy = 0
    drift_sum = 0.0
    viols = []
    hit = {}
    for r in rows:
        t = (r["TRANSCRIPTION"] or "").strip()
        p = (r["PROMPT"] or "").strip()
        if not t or not p:
            continue
        n += 1
        res = normalize(t, mode, aggressive)
        drift_sum += res["内容漂移"]
        if res["校验"]:
            viols.append((t, res["普通话"], res["校验"]))
        if not res["改动"]:
            continue
        touched += 1
        n_chg += len(res["改动"])
        lossy += res["有信息损失的改动数"]
        for c in res["改动"]:
            hit[c["规则"]] = hit.get(c["规则"], 0) + 1
        db, da = ed(p, t), ed(p, res["普通话"])
        if da < db:
            better += 1
        elif da > db:
            worse += 1
        else:
            same += 1

    print(f"=== 模式 {mode} 全语料评估 ===")
    print(f"有效行 {n}")
    print(f"触发改动 {touched} 行 ({100*touched/n:.1f}%)，{n_chg} 处，平均 {n_chg/max(touched,1):.2f} 处/行")
    print(f"更接近书面 prompt {better} ({100*better/max(touched,1):.1f}%) / 偏离 {worse} ({100*worse/max(touched,1):.1f}%) / 持平 {same}")
    print(f"多对一（信息有损）{lossy} 处 ({100*lossy/max(n_chg,1):.1f}%)")
    print(f"平均内容漂移 {drift_sum/n:.1%}")
    print(f"内容守恒违规 {len(viols)} 行")
    print("\n规则命中（前 12）：")
    for k, v in sorted(hit.items(), key=lambda x: -x[1])[:12]:
        print(f"  {k}  {v}")
    if viols:
        print("\n违规样例：")
        for t, o, v in viols[:5]:
            print(f"  原: {t}\n  改: {o}\n  {v}\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--text")
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--mode", default="C", choices=["A", "C"])
    ap.add_argument("--aggressive", action="store_true")
    ap.add_argument("--corpus", default=r"D:\projects\AI_usage_dialect\Wuhan_Dialect_Scripted_Speech_Corpus\UTTRANSINFO.txt")
    args = ap.parse_args()
    if args.eval:
        evaluate(args.corpus, args.mode, args.aggressive)
    elif args.text:
        r = normalize(args.text, args.mode, args.aggressive)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        for s in [
            "你觉得么昂过七夕才是最棒的",
            "地地球高头有几多人",
            "问下子法语莲花么昂说",
            "坐倒吃哒冇",
            "理科姑娘伢可以报语言类专业吗",
            "我粑粑的时候有鲜血滴出",
            "为么斯百度贴吧经常冇得一楼",
        ]:
            for m in ("A", "C"):
                print(f"[{m}] {s}  →  {normalize(s, m)['普通话']}")
            print()
