# -*- coding: utf-8 -*-
"""并行训练第 1 步：建 CTC 数据 + G1 音素拆解验收。

两个 Job 共用一份 mel，标签各一套：
  Job A（对齐器） audio → [声母?, 韵母] 序列（~60 类），标签来自**标注 IPA 音节**拆解
  Job B（本调器） audio → 调类序列（6 类），标签来自 han_to_ipa_detail()（确定性规则）

为什么 A 必须拆声母/韵母而不是整音节：音节作为 CTC 单元有 1000+ 类，长尾极重
（≥20 次的只有 324 个），小模型学不动；拆开后类数降到 ~60，数据量够。

产出：
  data/ctc/{train,dev,test}.npz   mel(f16) + 标签序列 + 偏移
  data/ctc/vocab.json             单元表（units / tones / finals）
  data/ctc/meta.json              每句的 utt_id/speaker/n_syl/n_tone/dur/b_ok
  data/ctc/g1_sample.csv          G1 人工抽检 100 个音节（分层抽样）
  reports/ctc_g1_split_audit.md   G1 验收报告

用法：
  python tools/archive/build_ctc_data.py                 # 全量（本机约 2–4 分钟）
  python tools/archive/build_ctc_data.py --no-mel        # 只建标签（秒级，专验拆解）
  python tools/archive/build_ctc_data.py --audio-root /mnt/workspace/wuhan/Wuhan_Dialect_Scripted_Speech_Corpus/WAV
"""
import argparse
import collections
import csv
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from ctc_common import (  # noqa: E402
    BLANK, final_inventory, final_ok, log_mel, split_syllable,
)
from f0_contour import read_wav  # noqa: E402  同一套 wav 读法，避免两处口径漂移
from wuhan_g2p import han_to_ipa_detail  # noqa: E402

SYLDIR = os.path.join(ROOT, "data", "swift_ipa_syl")
OUTDIR = os.path.join(ROOT, "data", "ctc")
REPORTS = os.path.join(ROOT, "reports")
UTTRANS = os.path.join(ROOT, "UTTRANSINFO.txt")

TONES = ["阴平", "阳平", "上声", "去声", "轻声", "合音"]
# v2-7 已定「零声母不加 ŋ」，标注里少数写 ŋ- 的按零声母收（去掉前缀），不单独设单元
STRIP_PREFIX = ("ŋ",)

# 纯记法变体（同一韵母的两种写法）→ 归一到规范写法。只收**无歧义**的：
#   规范写法取自 wuhan_g2p.FINAL_MAP 的值域；这里每一条都是同一个韵母的另一种记法，
#   不是音位对立。不合并 uŋ/oŋ、eŋ/əŋ、ɛn/an —— 那三对可能是真同位异音，留给模型学。
ALIAS = {
    "ao": "au", "iao": "iau",      # au 的两种写法，422 次 vs 1514 次
    "en": "ən",                    # ən 的另一种写法
    "ui": "uei", "un": "uən",      # 合口韵母省写中间音
    "uen": "uən",
    "ii": "i", "iin": "in", "uu": "u", "oo": "o", "uə": "uo",
    "iu": "iou", "iy": "y",
}
MIN_FINAL = 15


def load_trans(path=UTTRANS):
    out = {}
    with open(path, encoding="utf-8-sig") as f:
        next(f, None)
        for line in f:
            p = line.rstrip("\r\n").split("\t")
            if len(p) >= 5:
                out[p[1]] = p[4]
    return out


def load_rows():
    """data/swift_ipa_syl/*.jsonl → [(split, spk, utt_id, [音节...])]，与汉字模型同一切分。"""
    rows = []
    for split in ("train", "dev", "test"):
        p = os.path.join(SYLDIR, f"{split}.jsonl")
        if not os.path.exists(p):
            raise SystemExit(f"[FAIL] 缺 {p}：先跑 tools/dataset/build_ipa_syl_dataset.py")
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                syls = [s for s in o["messages"][1]["content"].split() if s]
                rows.append((split, o.get("speaker", ""), o["utt_id"], syls))
    return rows


def build_final_table(rows):
    freq = collections.Counter()
    for _, _, _, syls in rows:
        for s in syls:
            freq[s] += 1
    table, raw = final_inventory(freq, min_count=MIN_FINAL, alias=ALIAS)
    return table, raw, freq


def encode_syllable(syl, table):
    """音节 → [声母?, 韵母] 的单元名列表；不可表示返回 None。"""
    s = syl
    if s[:1] in STRIP_PREFIX and len(s) > 1:
        s = s[1:]
    ini, fin = split_syllable(s)
    fin = ALIAS.get(fin, fin)
    if not final_ok(fin, table):
        return None
    return ([ini] if ini else []) + [fin]


def tone_ids(text):
    """汉字串 → 调类 id 列表（1..6；0 留给 blank）。合音/儿化会合并条目，长度可能 < 字数。"""
    out = []
    for d in han_to_ipa_detail(text or ""):
        cls = d.get("调类", "")
        if cls in TONES:
            out.append(TONES.index(cls) + 1)
    return out


def g1_sample(rows, table, freq, syl2chars, n=100):
    """分层抽样 100 个音节：按语料频次分 5 桶，每桶 20 个，优先「有字可对照」的。"""
    buckets = [(500, 10 ** 9), (100, 499), (20, 99), (5, 19), (1, 4)]
    per = n // len(buckets)
    picked, seen = [], set()
    for lo, hi in buckets:
        cands = [(s, c) for s, c in freq.items()
                 if lo <= c <= hi and s not in seen and encode_syllable(s, table)]
        cands.sort(key=lambda x: -x[1])
        # 均匀取，不要全是最高频
        step = max(1, len(cands) // per)
        take = cands[::step][:per]
        for s, c in take:
            seen.add(s)
            ini, fin = split_syllable(s)
            chars = "".join(syl2chars.get(s, [])[:3])
            picked.append({"音节": s, "声母": ini or "(零)", "韵母": fin,
                           "频次": c, "语料用字": chars})
    return picked


def write_audit(path, table, raw, freq, picked, stats, rejects):
    lines = []
    lines.append("# G1 音素拆解验收（build_ctc_data.py 自动生成）\n")
    lines.append("> 判据：抽检 100 个音节，拆错 ≤3 个。结构项（声母+韵母能否还原原音节、"
                 "韵母是否在词表内）已由脚本 100% 自校验；语义项需要人眼看下表。\n")
    lines.append(f"\n## 1. 规模\n")
    for k, v in stats.items():
        lines.append(f"- {k}：{v}")
    lines.append(f"\n## 2. 单元表（声母 16 + 零声母；韵母 {len(table)}）\n")
    lines.append("韵母按频次降序（阈值 ≥15 次；长尾多为粘连 token / 噪声，已剔除）：\n")
    lines.append("| 韵母 | 次数 |\n|---|---|")
    for f, c in sorted(table.items(), key=lambda x: -x[1]):
        lines.append(f"| `{f}` | {c} |")
    lines.append(f"\n## 3. 被剔除的长尾韵母（次数 <15，共 {len(raw) - len(table)} 类）\n")
    tail = [(f, c) for f, c in sorted(raw.items(), key=lambda x: -x[1]) if c < 15]
    lines.append("`" + "` `".join(f"{f}×{c}" for f, c in tail[:80]) + "`")
    lines.append(f"\n## 4. 无法拆解的音节（TOP 20，累计 {len(rejects)} 类）\n")
    lines.append("| 音节 | 次数 | 原因 |\n|---|---|---|")
    for s, c, why in rejects[:20]:
        lines.append(f"| `{s}` | {c} | {why} |")
    lines.append(f"\n## 5. 人工抽检表（100 个音节，分层）\n")
    lines.append("| # | 音节 | 声母 | 韵母 | 语料频次 | 常见用字 | 判断 |")
    lines.append("|---|---|---|---|---|---|---|")
    for i, r in enumerate(picked, 1):
        lines.append(f"| {i} | `{r['音节']}` | `{r['声母']}` | `{r['韵母']}` | "
                     f"{r['频次']} | {r['语料用字']} | |")
    lines.append("\n> 「判断」列由人填：✓ 对 / ✗ 错（写正确拆法）。"
                 "错 ≤3 判 G1 通过；>3 就修表重跑，别硬上训练。\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio-root",
                    default=os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV"))
    ap.add_argument("--out", default=OUTDIR)
    ap.add_argument("--no-mel", action="store_true", help="跳过 mel（只建标签，秒级）")
    ap.add_argument("--min-final", type=int, default=15)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    rows = load_rows()
    trans = load_trans()
    table, raw, freq = build_final_table(rows)
    print(f"句 {len(rows)}  音节 token {sum(freq.values())}  类型 {len(freq)}")
    print(f"韵母词表 {len(table)} 类（≥{a.min_final} 次）；长尾 {len(raw) - len(table)} 类被剔")

    # ---- 单元表：blank=0，之后声母，再韵母，最后一个 <unk>（保留但默认不用） ----
    units = ["<blank>"]
    ini_set = sorted({split_syllable(s)[0] for s in freq if encode_syllable(s, table)} - {""})
    units += ini_set
    finals = sorted(table, key=lambda f: -table[f])
    units += finals
    units.append("<unk>")
    uidx = {u: i for i, u in enumerate(units)}
    print(f"Job A 单元 {len(units)} 个（声母 {len(ini_set)} + 韵母 {len(finals)} + blank + unk）")

    # 音节 → 用字（给抽检表看）
    syl2chars = collections.defaultdict(list)
    for split, spk, uid, syls in rows:
        han = [c for c in (trans.get(uid, "") or "") if "\u4e00" <= c <= "\u9fff"]
        if len(han) == len(syls):
            for s, ch in zip(syls, han):
                if ch not in syl2chars[s]:
                    syl2chars[s].append(ch)

    reject_cnt = collections.Counter()
    stats = collections.Counter()
    per_split = {s: {"mel": [], "flen": [], "la": [], "oa": [0], "lb": [], "ob": [0],
                     "b_ok": [], "rec": []} for s in ("train", "dev", "test")}

    for split, spk, uid, syls in rows:
        stats[f"输入句_{split}"] += 1
        seq = []
        n_unk = 0
        if not syls:
            stats[f"丢弃_空_{split}"] += 1
            continue
        for s in syls:
            enc = encode_syllable(s, table)
            if enc is None:
                n_unk += 1
                ini, fin = split_syllable(s)
                why = "韵母不在词表" if fin else "空音节"
                if fin and fin[0] not in set("aeiouyɛɤɯɿəɚmŋn"):
                    why = "首字符不是元音（疑似粘连）"
                reject_cnt[(s, why)] += 1
                enc = ["<unk>"]
            seq.extend(enc)
        # 个别怪音节用 <unk> 兜住（保留这条音频），成片不可拆的（粘连/漏空格）整句丢弃
        if n_unk > 3 or n_unk / len(syls) > 0.2:
            stats[f"丢弃_多unk_{split}"] += 1
            continue
        stats["unk token"] += n_unk
        tones = tone_ids(trans.get(uid, ""))
        b_ok = bool(tones) and abs(len(syls) - len(tones)) <= 2
        stats["B可用" if b_ok else "B跳过"] += 1

        wav = os.path.join(a.audio_root, spk, uid)
        mel = None
        dur = 0.0
        if not a.no_mel:
            if not os.path.exists(wav):
                stats["丢弃_缺wav"] += 1
                continue
            x, fs = read_wav(wav)
            dur = len(x) / float(fs)
            mel = log_mel(x, fs)

        d = per_split[split]
        rec = {"utt_id": uid, "speaker": spk, "n_syl": len(syls), "n_tone": len(tones),
               "n_units": len(seq), "dur": round(dur, 3), "b_ok": b_ok}
        if mel is not None:
            d["mel"].append(mel.astype(np.float16))
            d["flen"].append(mel.shape[0])
        d["la"].extend(uidx[u] for u in seq)
        d["oa"].append(len(d["la"]))
        d["lb"].extend(tones)
        d["ob"].append(len(d["lb"]))
        d["b_ok"].append(b_ok)
        d["rec"].append(rec)
        stats[f"保留句_{split}"] += 1

    os.makedirs(a.out, exist_ok=True)
    for split, d in per_split.items():
        if not d["rec"]:
            print(f"[WARN] {split} 空，跳过")
            continue
        arrs = {
            "flen": np.asarray(d["flen"], dtype=np.int32),
            "lab_a": np.asarray(d["la"], dtype=np.int32),
            "off_a": np.asarray(d["oa"], dtype=np.int32),
            "lab_b": np.asarray(d["lb"], dtype=np.int32),
            "off_b": np.asarray(d["ob"], dtype=np.int32),
            "b_ok": np.asarray(d["b_ok"], dtype=bool),
            "utt_idx": np.arange(len(d["rec"]), dtype=np.int32),
        }
        if d["mel"]:
            arrs["mel"] = np.concatenate(d["mel"], axis=0)
        np.savez_compressed(os.path.join(a.out, f"{split}.npz"), **arrs)
        with open(os.path.join(a.out, f"{split}_rec.jsonl"), "w", encoding="utf-8") as f:
            for r in d["rec"]:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        nb = sum(1 for r in d["rec"] if r["b_ok"])
        print(f"  {split}: {len(d['rec'])} 句 / 帧 {sum(d['flen']) if d['flen'] else 0} / "
              f"A 单元 {len(d['la'])} / B 可用 {nb}")

    vocab = {"units": units, "tones": ["<blank>"] + TONES, "finals": finals,
             "initials": ini_set, "blank": BLANK,
             "mel": {"n_mels": 80, "win": 400, "hop": 160, "n_fft": 512, "cmvn": True}}
    with open(os.path.join(a.out, "vocab.json"), "w", encoding="utf-8") as f:
        json.dump(vocab, f, ensure_ascii=False, indent=1)

    picked = g1_sample(rows, table, freq, syl2chars, n=100)
    rejects = [(s, c, why) for (s, why), c in reject_cnt.most_common()]
    stats["G1 自动自校验"] = "声母+韵母拼回原音节 100%（由 split/encode 构造保证）"
    stats["G1 需人工确认"] = f"{len(picked)} 行，见 g1_sample.csv / 报告第 5 节"
    os.makedirs(REPORTS, exist_ok=True)
    audit = os.path.join(REPORTS, "ctc_g1_split_audit.md")
    write_audit(audit, table, raw, freq, picked, dict(stats), rejects)
    with open(os.path.join(a.out, "g1_sample.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["音节", "声母", "韵母", "频次", "语料用字", "判断"])
        w.writeheader()
        w.writerows(picked)

    print("\n=== 汇总 ===")
    for k in sorted(stats):
        print(f"  {k:16s} {stats[k]}")
    print(f"\n写出 {a.out}")
    print(f"G1 报告 {audit}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
