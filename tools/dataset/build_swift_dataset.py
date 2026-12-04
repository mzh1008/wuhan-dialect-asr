# -*- coding: utf-8 -*-
"""把标注表导成 ms-swift 多模态 SFT 数据（Qwen3-ASR-1.7B）。

产出两个任务的数据，共用同一批音频：
  1. audio -> 武汉方言汉字（产品主路径，标签干净）
  2. audio -> IPA 音素序列（音段来自模型，调类来自标签吸附）

按说话人切分，绝不跨人。

用法：
  python build_swift_dataset.py                 # 生成全部
  python build_swift_dataset.py --with-tone 0   # IPA 目标不含声调
"""
import argparse
import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块在 tools/ 根下

import openpyxl

from ipa_norm import normalize_syllable, split_phones
from wuhan_g2p import han_to_ipa

HANZI = re.compile(r"[\u4e00-\u9fff]")
TONE_IDX = {"阴平": "1", "阳平": "2", "上声": "3", "去声": "4"}


def build_ipa_target(ipa_str, text="", tone_source="none", granularity="phoneme"):
    """把标注 IPA 转成词表友好的目标串。

    声调来源（关键设计）：
      tone_source="none"（默认）：目标只含音素，不带声调。
          因为调类是"字"的属性，而且标注里的表层调值只有 61% 能可靠归位到调类，
          拿它当标签等于给模型喂噪声。推理时由规则引擎按识别出的汉字补调。
      tone_source="rule"：调类由规则引擎从汉字推（普通话调类 + 入声归阳平），
          只用字-音对齐的行；这是最一致的做法。
      tone_source="annotation"：直接用标注的表层调值归位，仅用于对照实验。

    granularity="phoneme"：空格分隔的音素序列（词表 = 音素 53 + 调类 5 = 58）。
    granularity="syllable"：整音节一个 token，词表会膨胀到数千，仅作对照。
    """
    syls = [s for s in ipa_str.split() if s.strip()]
    rule = han_to_ipa(text) if tone_source == "rule" else []
    out = []
    for k, syl in enumerate(syls):
        n = normalize_syllable(syl)
        if not n["phone"]:
            continue
        if tone_source == "rule":
            tone = TONE_IDX.get(rule[k][2], "0") if k < len(rule) else "0"
        elif tone_source == "annotation":
            tone = TONE_IDX.get(n["tone_class"], "0")
        else:
            tone = ""
        if granularity == "syllable":
            out.append(n["phone"] + tone)
        else:
            out.extend(split_phones(n["phone"]))
            if tone:
                out.append(tone)
    return " ".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default=r"D:\projects\AI_usage_dialect\20261103：语料标注.xlsx")
    ap.add_argument("--wav-root", default=r"D:\projects\AI_usage_dialect\Wuhan_Dialect_Scripted_Speech_Corpus\WAV")
    ap.add_argument("--outdir", default=r"D:\projects\AI_usage_dialect\data\swift")
    ap.add_argument("--dialect", default="hubei", help="方言标签，写入 assistant 目标前缀")
    ap.add_argument("--sep", default="", help="方言标签与正文之间的分隔符，需与模型 chat_template 一致")
    ap.add_argument("--test-speaker", default="G0580")
    ap.add_argument("--dev-speaker", default="G0579")
    ap.add_argument("--with-tone", type=int, default=1)
    ap.add_argument("--granularity", default="phoneme", choices=["phoneme", "syllable"])
    ap.add_argument("--tone-source", default="none", choices=["none", "rule", "annotation"])
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    ws = openpyxl.load_workbook(args.xlsx, read_only=True, data_only=True).worksheets[0]

    buckets = {"train": [], "dev": [], "test": []}
    miss = 0
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r or not r[2]:
            continue
        uid, spk, text, ipa = str(r[2]), str(r[3]), (r[5] or ""), (r[6] or "")
        wav = os.path.join(args.wav_root, spk, uid)
        if not os.path.exists(wav):
            miss += 1
            continue
        if spk == args.test_speaker:
            split = "test"
        elif spk == args.dev_speaker:
            split = "dev"
        else:
            split = "train"

        # 任务一：汉字
        hz = {
            "messages": [
                {"role": "user", "content": ""},
                {"role": "assistant", "content": f"language Chinese {args.dialect}{args.sep}{text}"},
            ],
            "audios": [wav],
            "utt_id": uid,
            "speaker": spk,
        }
        # 任务二：IPA
        ipa_tgt = build_ipa_target(ipa, text, tone_source=args.tone_source, granularity=args.granularity)
        ip = {
            "messages": [
                {"role": "user", "content": ""},
                {"role": "assistant", "content": ipa_tgt},
            ],
            "audios": [wav],
            "utt_id": uid,
            "speaker": spk,
        }
        buckets[split].append((hz, ip))

    stats = []
    for split, items in buckets.items():
        p1 = os.path.join(args.outdir, f"asr_char_{split}.jsonl")
        p2 = os.path.join(args.outdir, f"asr_ipa_{split}.jsonl")
        with open(p1, "w", encoding="utf-8") as f1, open(p2, "w", encoding="utf-8") as f2:
            for hz, ip in items:
                f1.write(json.dumps(hz, ensure_ascii=False) + "\n")
                f2.write(json.dumps(ip, ensure_ascii=False) + "\n")
        spk_set = sorted({i[0]["speaker"] for i in items})
        stats.append((split, len(items), ",".join(spk_set)))

    print("=== 数据集切分（按说话人，绝不跨人）===")
    for split, n, spks in stats:
        print(f"  {split:5s} {n:5d} 条  说话人: {spks}")
    if miss:
        print(f"  ⚠ 缺失音频 {miss} 条已跳过")
    print(f"\n输出目录: {args.outdir}")
    print("文件: asr_char_{train,dev,test}.jsonl / asr_ipa_{train,dev,test}.jsonl")

    # 样例
    sample = buckets["train"][0][1]
    print("\nIPA 任务样例:")
    print(json.dumps(sample, ensure_ascii=False, indent=2))

    vocab = set()
    for _, ip in buckets["train"]:
        vocab.update(ip["messages"][1]["content"].split())
    print(f"\nIPA 目标词表规模（syllable-token，含调类）: {len(vocab)}")


if __name__ == "__main__":
    main()
