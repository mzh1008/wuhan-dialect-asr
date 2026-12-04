# -*- coding: utf-8 -*-
"""A3：重建**音节级** IPA 数据集 data/swift_ipa_syl/。

设计（见 `reports/定案_20261126_四项记音.md`）：
  · 目标从「音素摊平」改成「整音节」，空格分隔：`lo iaŋ sɿ yen`
  · 标签**只来自人工标注**（v2 归一 + 折叠 + 40 条字级裁定），绝不从字表反推
  · 不带声调（声调是规则层，见 reports/tone_spec.md）
  · 切分沿用 data/swift_text 的固定划分（train 8 人 / dev G0579 / test G0580）

归一顺序（每个音节）：
  1) 折叠拼写变体（tools/build_fold_map.py 的 fold）
  2) 果摄一等字（歌哥个可我河何…）的 ɤ → o（论文表7 + 人工裁定都是 o）
  3) 字级裁定 data/char_ruling.csv（40 条，逐字、按位置覆盖）

产出：
  data/swift_ipa_syl/{train,dev,test}.jsonl   3899/592/591
  data/ipa_syl_variants.csv                   评测用「多合法变体」表（全收）

用法：
  python tools/dataset/build_ipa_syl_dataset.py
  python tools/dataset/build_ipa_syl_dataset.py --wav-root /mnt/workspace/wuhan/Wuhan_Dialect_Scripted_Speech_Corpus/WAV
"""
import argparse
import collections
import csv
import json
import os
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from build_fold_map import attach_erhua, fold, strip_tone  # noqa: E402
from wuhan_g2p import GUO_SHE_O              # noqa: E402

XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")
RULING = os.path.join(ROOT, "data", "char_ruling.csv")
OUTDIR = os.path.join(ROOT, "data", "swift_ipa_syl")
VARIANTS = os.path.join(ROOT, "data", "ipa_syl_variants.csv")

HAN_OK = lambda c: "\u4e00" <= c <= "\u9fff"  # noqa: E731

# 这些字「同一个字两种读法」，裁定只覆盖了其中一种，逐字套用会改坏另一类：
#   了 —— 裁定取 liau（动词 / 了解），但助词「了」标注多写 la，不能一律改
# 保守做法：跳过，保留标注原写法（宁可留变体，不可改错）
RULING_SKIP = {"了"}


def load_ruling():
    out = {}
    if not os.path.exists(RULING):
        return out
    with open(RULING, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            ch, val = (r.get("字") or "").strip(), (r.get("采纳") or "").strip()
            if len(ch) == 1 and val:
                out[ch] = val
    return out


def build_splitter(freq, min_piece=20, rare=2, min_len=6, max_pieces=3):
    """给「粘连音节」用的最保守切分器。

    标注里有 `fatsʰai`(发财) / `titɕʰin` 这种漏空格的写法，会污染目标词表。
    保守条件（任一条不满足就原样保留）：
      · token 在语料里出现 ≤rare 次（高频的一定是真音节）
      · token 长度 ≥min_len（短 token 切了多半是错，如 miao→mi+ao）
      · 切出 2–max_pieces 段，每段长度 ≥2（排除 m / i / a 这种单符号）
      · 每段都必须是 ≥min_piece 次的高频音节
    """
    vocab = {s: n for s, n in freq.items() if n >= min_piece}
    VOWELS = set("aeiouyɛɤɯɿ")

    def ok_piece(p):
        return len(p) >= 2 and any(c in VOWELS for c in p)

    maxlen = max(len(s) for s in vocab) if vocab else 4

    def split(tok):
        if len(tok) < min_len or freq.get(tok, 0) > rare:
            return None
        best = {}

        def walk(i):
            if i == len(tok):
                return (0, [])
            if i in best:
                return best[i]
            best[i] = None
            cand = None
            for j in range(len(tok), i, -1):
                if j - i > maxlen:
                    continue
                piece = tok[i:j]
                if piece not in vocab or not ok_piece(piece):
                    continue
                rest = walk(j)
                if rest is None:
                    continue
                if len(rest[1]) + 1 > max_pieces:
                    continue
                score = rest[0] + freq[piece]
                if cand is None or score > cand[0]:
                    cand = (score, [piece] + rest[1])
            best[i] = cand
            return cand

        r = walk(0)
        if not r or len(r[1]) < 2:
            return None
        return r[1]

    return split


def normalize(syl, ch=None, ruling=None):
    """单个音节（可带调）→ 规范音节（无声调）。返回 (规范, 用了什么)。"""
    s, _ = fold(strip_tone(syl))
    used = "fold" if s != strip_tone(syl) else ""
    if ch and ch in GUO_SHE_O and s.endswith("ɤ"):
        s = s[:-1] + "o"
        used = (used + "+果摄o").lstrip("+")
    if ch and ruling and ch in ruling and ch not in RULING_SKIP:
        if ruling[ch] != s:
            s = ruling[ch]
            used = "裁定"
    return s, used


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav-root",
                    default=os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV"))
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    ruling = load_ruling()
    print(f"字级裁定载入 {len(ruling)} 条")

    # 标注表：utt_id -> (transcription, ipa)
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    ann = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        uid = str(r[2] or "").strip()
        if uid:
            ann[uid] = (str(r[5] or ""), str(r[6] or ""))

    # 切分与说话人：直接沿用 swift_text，保证与汉字模型完全同一套划分
    split_of = {}
    for split in ("train", "dev", "test"):
        p = os.path.join(ROOT, "data", "swift_text", f"{split}.jsonl")
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                uid = o["utt_id"]
                split_of[uid] = (split, o.get("speaker", ""))

    os.makedirs(OUTDIR, exist_ok=True)

    # ---- 第一遍：只做折叠，统计音节频次，用于建「粘连切分器」 ----
    freq = collections.Counter()
    for uid in split_of:
        text, ipa = ann.get(uid, ("", ""))
        for s in ipa.split():
            if not s.strip():
                continue
            norm, _ = normalize(s, None, None)
            if norm:
                freq[norm] += 1
    split_glued = build_splitter(freq)
    print(f"高频音节 {sum(1 for n in freq.values() if n >= 20)} 个（≥20 次），用于切分粘连 token")

    files = {s: open(os.path.join(OUTDIR, f"{s}.jsonl"), "w", encoding="utf-8") for s in ("train", "dev", "test")}

    stat = collections.Counter()
    n_changed_fold = n_ruling = n_guo = 0
    tok_all = collections.Counter()
    split_log = collections.Counter()
    per_char = collections.defaultdict(collections.Counter)

    for uid, (split, spk) in sorted(split_of.items()):
        text, ipa = ann.get(uid, ("", ""))
        raw = [s for s in ipa.split() if s.strip()]
        if not raw:
            stat["空IPA行"] += 1
            continue
        han = [c for c in text if HAN_OK(c)]
        aligned = len(han) == len(raw)
        stat["对齐行" if aligned else "非对齐行"] += 1

        syls, used_any = [], []
        for k, s in enumerate(raw):
            ch = han[k] if aligned and k < len(han) else None
            norm, used = normalize(s, ch, ruling)
            if not norm:
                # 纯喉塞（ʔ）音节折叠后没有任何音段，丢弃，避免目标里出现空 token
                stat["空音节丢弃"] += 1
                continue
            pieces = split_glued(norm)
            if pieces:
                split_log[f"{norm}→{'+'.join(pieces)}"] += 1
                syls.extend(pieces)
            else:
                syls.append(norm)
            if used:
                used_any.append(used)
                if "裁定" in used:
                    n_ruling += 1
                elif "果摄" in used:
                    n_guo += 1
                else:
                    n_changed_fold += 1
            if ch:
                per_char[ch][norm] += 1
                tok_all[norm] += 1

        # C 定案（2026-11-26）：儿化不单独成音节，ɚ 并入前一个音节。
        # 只在 1:1 对齐的行上做；被切分器拆过的行位置对不上，原样保留（宁可漏并）。
        if aligned and len(syls) == len(han):
            syls, n_er = attach_erhua(syls, han)
            if n_er:
                stat["儿化并入"] += n_er

        target = " ".join(syls)
        rec = {
            "messages": [
                {"role": "user", "content": ""},
                {"role": "assistant", "content": target},
            ],
            "audios": [os.path.join(args.wav_root, spk, uid)],
            "utt_id": uid,
            "speaker": spk,
            "n_syl": len(syls),
            "aligned": aligned,
        }
        files[split].write(json.dumps(rec, ensure_ascii=False) + "\n")
        stat[f"{split}_行"] += 1
        stat["音节总数"] += len(syls)

    for f in files.values():
        f.close()

    # 多合法变体表：同一个字上出现过 ≥2 次的两种写法，互相算对（评测「全收」）。
    #
    # ⚠️ 必须加「同字归属」条件，否则表会过松：
    #   的 在语料里既写 ti 又写 li，若只按音节对收录，(li,ti) 就会被当成通用等价对，
    #   于是模型把「里 li」写成「ti」也算对 —— 实测这一条就虚高 43 个音节。
    # 收紧办法：两种写法各自的「归属字」（出现最多的那个字）必须相同。
    owner = {}
    for s in {s for cnt in per_char.values() for s in cnt}:
        best_ch, best_n = None, -1
        for ch, cnt in per_char.items():
            n = cnt.get(s, 0)
            if n > best_n:
                best_ch, best_n = ch, n
        owner[s] = best_ch

    pairs = collections.Counter()
    ex = collections.defaultdict(list)
    for ch, cnt in per_char.items():
        common = [s for s, n in cnt.items() if n >= 2]
        for i in range(len(common)):
            for j in range(i + 1, len(common)):
                a, b = common[i], common[j]
                if owner.get(a) != owner.get(b):
                    continue          # 两种写法各自主要属于不同的字 → 不是同一个字的变体
                pairs[(a, b)] += 1
                if len(ex[(a, b)]) < 3:
                    ex[(a, b)].append(ch)

    with open(VARIANTS, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["音节A", "音节B", "共同字数", "例字"])
        for (a, b), n in pairs.most_common():
            w.writerow([a, b, n, "".join(ex[(a, b)])])

    print()
    print("=== 产出 ===")
    for k in ("train_行", "dev_行", "test_行", "对齐行", "非对齐行", "空IPA行", "音节总数"):
        print(f"  {k:10s} {stat[k]}")
    print(f"  标签被折叠改写音节   {n_changed_fold}")
    print(f"  字级裁定覆盖音节     {n_ruling}")
    print(f"  果摄 ɤ→o 改写        {n_guo}")
    print(f"  粘连 token 被拆开    {sum(split_log.values())}（{len(split_log)} 种，例：{'; '.join(k for k, _ in split_log.most_common(3))}）")
    print(f"  音节 token 类型      {len(tok_all)}（音素级旧集为 54）")
    print(f"  变体对               {len(pairs)}")
    print(f"  输出目录             {OUTDIR}")
    print(f"  变体表               {VARIANTS}")
    print()
    print("样例（test 前 3 条）：")
    with open(os.path.join(OUTDIR, "test.jsonl"), encoding="utf-8") as f:
        for i, line in enumerate(f):
            if i >= 3:
                break
            o = json.loads(line)
            print("  ", o["utt_id"], "→", o["messages"][1]["content"])


if __name__ == "__main__":
    main()
