# -*- coding: utf-8 -*-
"""ASR 评测：字符错误率 CER（模型无关，可直接算）。

输入是一个 jsonl，每行至少包含：
    {"ref": "洛阳四院的紧急电话是多少", "pred": "洛阳四院的紧急电话是多少", "speaker": "G0006"}

用法：
    # 1) 先零样本跑一遍推理，得到 pred.jsonl（在 GPU 机器上跑，见 reports/web_acceptance.md）
    # 2) 再算分
    python tools/eval/eval_cer.py --pred outputs/zeroshot_test.jsonll

设计要点：
  · 归一化：去标点/空格、全角转半角、繁转简（可选），再算 CER
  · 按说话人分别统计，避免一个人拉高整体
  · 同时输出 SER（句错误率），单句全对的比例，避免只被长句掩盖
"""
import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict

sys.stdout.reconfigure(encoding="utf-8")

PUNCT = re.compile(r"[\s，。、；：？！“”‘’（）《》〈〉【】…—\-·,.!?;:\"'()\[\]]+")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = PUNCT.sub("", s)
    return s


def edit_distance(a, b):
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", required=True, help="含 ref 与 pred 字段的 jsonl")
    ap.add_argument("--ref-field", default="ref")
    ap.add_argument("--pred-field", default="pred")
    ap.add_argument("--speaker-field", default="speaker")
    args = ap.parse_args()

    tot_d = tot_n = tot_sent = sent_ok = 0
    by_spk = defaultdict(lambda: [0, 0, 0, 0])  # dist, len, sent, sent_ok
    bad = []

    with open(args.pred, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            ref, pred = norm(o.get(args.ref_field, "")), norm(o.get(args.pred_field, ""))
            if not ref:
                continue
            spk = str(o.get(args.speaker_field, "unk"))
            d = edit_distance(ref, pred)
            tot_d += d
            tot_n += len(ref)
            tot_sent += 1
            ok = int(d == 0)
            sent_ok += ok
            b = by_spk[spk]
            b[0] += d
            b[1] += len(ref)
            b[2] += 1
            b[3] += ok
            if d and len(bad) < 10:
                bad.append((spk, ref, pred, d))

    if not tot_n:
        print("没有有效样本")
        return
    print(f"样本数 {tot_sent}，参考总字数 {tot_n}")
    print(f"CER  {100*tot_d/tot_n:.2f}%")
    print(f"SER  {100*(tot_sent-sent_ok)/tot_sent:.2f}%   （整句全对率 {100*sent_ok/tot_sent:.1f}%）")
    print("\n按说话人：")
    for spk, (d, n, s, ok) in sorted(by_spk.items()):
        print(f"  {spk}   CER {100*d/n:6.2f}%   句数 {s:4d}   全对 {100*ok/s:5.1f}%")
    if bad:
        print("\n错误样例（最多 10 条）：")
        for spk, ref, pred, d in bad:
            print(f"  [{spk}] 距{d}  参考: {ref}")
            print(f"            预测: {pred}")


if __name__ == "__main__":
    main()
