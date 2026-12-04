# -*- coding: utf-8 -*-
"""生成"普通话归一化"训练集，支持 A / C 两套目标，用于横向比对。

三个数据集家族（同一批音频、同一套说话人切分）：
  data/swift_text/      目标 = 武汉方言汉字（原始语料，零依赖）
  data/swift_norm/A/    目标 = A 模式归一化后的普通话（只换方言词）
  data/swift_norm/C/    目标 = C 模式归一化后的普通话（换词 + 理顺搭配 + 清口语噪声）

为什么拆成单任务而不是一次输出两样：
  一次性输出「汉字+普通话」需要额外分隔符，tokenizer 行为未验证；
  拆成单任务后，A 与 C 的差异可以直接用同一套评测框架对比，结论干净。
  （推理时两次调用或后续做双头融合，见 `reports/普通话归一化_混合模式C.md`）

用法：
  python tools/dataset/build_norm_dataset.py                 # 同时生成 A 与 C
  python tools/dataset/build_norm_dataset.py --mode A
"""
import argparse
import csv
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

from dialect_norm import normalize  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus"))
    ap.add_argument("--outdir", default=os.path.join(ROOT, "data", "swift_norm"))
    ap.add_argument("--dialect", default="hubei")
    ap.add_argument("--test-speaker", default="G0580")
    ap.add_argument("--dev-speaker", default="G0579")
    ap.add_argument("--mode", default="ALL", choices=["A", "C", "P", "ALL"])
    args = ap.parse_args()

    # P = 目标直接用书面 PROMPT。用于和 C（口语普通话）做真正有区分度的对照实验。
    modes = ["A", "C", "P"] if args.mode == "ALL" else [args.mode]
    rows = list(csv.DictReader(open(os.path.join(args.corpus, "UTTRANSINFO.txt"), encoding="utf-8"), delimiter="\t"))
    wav_root = os.path.join(args.corpus, "WAV")

    for mode in modes:
        buckets = {"train": [], "dev": [], "test": []}
        skipped = 0
        changed = 0
        drift_bad = 0
        for r in rows:
            uid, spk = r["UTTRANS_ID"], r["SPEAKER_ID"]
            text = (r["TRANSCRIPTION"] or "").strip()
            wav = os.path.join(wav_root, spk, uid)
            if not text or not os.path.exists(wav):
                skipped += 1
                continue
            if mode == "P":
                # 书面目标：直接取 PROMPT，不做规则归一化
                prompt = (r["PROMPT"] or "").strip()
                if not prompt:
                    skipped += 1
                    continue
                res = {"普通话": prompt, "改动": [], "校验": []}
            else:
                res = normalize(text, mode=mode)
            if res["改动"]:
                changed += 1
            if res["校验"]:
                drift_bad += 1
                continue  # 守恒校验不通过的不进训练集
            split = "test" if spk == args.test_speaker else ("dev" if spk == args.dev_speaker else "train")
            buckets[split].append(
                {
                    "messages": [
                        {"role": "user", "content": ""},
                        {"role": "assistant", "content": f"language Chinese {args.dialect}{res['普通话']}"},
                    ],
                    "audios": [wav],
                    "utt_id": uid,
                    "speaker": spk,
                }
            )

        outdir = os.path.join(args.outdir, mode)
        os.makedirs(outdir, exist_ok=True)
        print(f"=== 模式 {mode} ===")
        for split, items in buckets.items():
            with open(os.path.join(outdir, f"{split}.jsonl"), "w", encoding="utf-8") as f:
                for it in items:
                    f.write(json.dumps(it, ensure_ascii=False) + "\n")
            spks = sorted({i["speaker"] for i in items})
            print(f"  {split:5s} {len(items):5d} 条  说话人 {len(spks)}")
        print(f"  触发改动 {changed} 行 / 跳过 {skipped} 条缺音频 / 守恒不通过 {drift_bad} 行")
        print(f"  输出 {outdir}")
        if buckets["train"]:
            print(f"  样例: {buckets['train'][0]['messages'][1]['content']}")


if __name__ == "__main__":
    main()
