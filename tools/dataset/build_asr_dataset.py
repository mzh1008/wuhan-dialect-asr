# -*- coding: utf-8 -*-
"""只用原始语料（UTTRANSINFO.txt + WAV）构建 ASR 训练数据。

为什么单独写一个：
  原始语料的 TRANSCRIPTION 与标注表里的完全一致（5082/5082 逐字核验过），
  所以"audio -> 武汉方言汉字"这条训练线**不依赖任何外部标注工作**，现在就能跑。

输入：Wuhan_Dialect_Scripted_Speech_Corpus/{UTTRANSINFO.txt, WAV/<SPK>/*.wav}
输出：data/swift_text/{train,dev,test}.jsonl（ms-swift 多模态 SFT 格式）
"""
import argparse
import csv
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default=r"D:\projects\AI_usage_dialect\Wuhan_Dialect_Scripted_Speech_Corpus")
    ap.add_argument("--outdir", default=r"D:\projects\AI_usage_dialect\data\swift_text")
    ap.add_argument("--dialect", default="hubei")
    ap.add_argument("--test-speaker", default="G0580")
    ap.add_argument("--dev-speaker", default="G0579")
    args = ap.parse_args()

    os.makedirs(args.outdir, exist_ok=True)
    info = os.path.join(args.corpus, "UTTRANSINFO.txt")
    wav_root = os.path.join(args.corpus, "WAV")

    buckets = {"train": [], "dev": [], "test": []}
    miss = 0
    with open(info, encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            uid, spk = r["UTTRANS_ID"], r["SPEAKER_ID"]
            text = (r["TRANSCRIPTION"] or "").strip()
            wav = os.path.join(wav_root, spk, uid)
            if not text or not os.path.exists(wav):
                miss += 1
                continue
            split = "test" if spk == args.test_speaker else ("dev" if spk == args.dev_speaker else "train")
            buckets[split].append(
                {
                    "messages": [
                        {"role": "user", "content": ""},
                        {"role": "assistant", "content": f"language Chinese {args.dialect}{text}"},
                    ],
                    "audios": [wav],
                    "utt_id": uid,
                    "speaker": spk,
                }
            )

    print("=== audio -> 武汉方言汉字 数据集（仅依赖原始语料）===")
    for split, items in buckets.items():
        path = os.path.join(args.outdir, f"{split}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
        spks = sorted({i["speaker"] for i in items})
        print(f"  {split:5s} {len(items):5d} 条  说话人 {len(spks)}: {','.join(spks)}")
    if miss:
        print(f"  ⚠ 跳过 {miss} 条（缺音频或空文本）")
    print(f"\n输出目录: {args.outdir}")


if __name__ == "__main__":
    main()
