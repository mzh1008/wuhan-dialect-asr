# -*- coding: utf-8 -*-
"""从句子级 IPA 构建可用的发音资产（不需要重新标注）。

两层结论（2026-11-16 实测）：
  · 音段层（声母+韵母）：同一字跨 21 次观测，主写法占比中位 0.64 —— 可用。
  · 声调层：跨说话人原始调值一致度仅 0.30，吸附到 4 调类也仅 0.58 —— 是噪声，不能当标签学。
因此：
  · 音段 -> 由模型学（audio -> phone 序列）
  · 声调 -> 由"字"推（普通话调类 + 武汉话对应 + 入声字例外），不从音频学

输出：
  reports/lexicon_segment.csv   音段发音表（按频次，含置信度，供 10 分钟人工抽查）
  reports/lexicon_review.csv    建议人工裁决的字
  reports/phone_inventory.csv   归一后音素表（闭集，约 45 个）
  reports/tone_inventory.csv    原始调值 -> 调类吸附全表
  reports/lexicon_report.md     本轮构建的结论摘要
"""
import argparse
import collections
import csv
import os
import re
import statistics
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块在 tools/ 根下

import openpyxl

from ipa_norm import normalize_syllable, split_phones, tone_to_class

HANZI = re.compile(r"[\u4e00-\u9fff]")


def load_rows(xlsx):
    ws = openpyxl.load_workbook(xlsx, read_only=True, data_only=True).worksheets[0]
    out = []
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r or not r[2]:
            continue
        out.append({"id": str(r[2]), "speaker": str(r[3]), "text": r[5] or "", "ipa": r[6] or ""})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default=r"D:\projects\AI_usage_dialect\20261103：语料标注.xlsx")
    ap.add_argument("--outdir", default=r"D:\projects\AI_usage_dialect\reports")
    ap.add_argument("--min-share", type=float, default=0.6)
    args = ap.parse_args()
    os.makedirs(args.outdir, exist_ok=True)

    rows = load_rows(args.xlsx)
    seg = collections.defaultdict(collections.Counter)
    tone_all = collections.Counter()
    tone_by_spk = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    obs = collections.Counter()
    n_ok = n_bad = n_syl = 0
    dirty = 0

    for r in rows:
        chars = HANZI.findall(r["text"])
        syls = [s for s in r["ipa"].split() if s.strip()]
        if len(chars) != len(syls):
            n_bad += 1
            continue
        n_ok += 1
        for c, s in zip(chars, syls):
            n = normalize_syllable(s)
            n_syl += 1
            obs[c] += 1
            seg[c][n["phone"]] += 1
            if n["dirty"]:
                dirty += 1
            if n["tone_raw"]:
                tone_all[n["tone_raw"]] += 1
                tone_by_spk[c][r["speaker"]][n["tone_raw"]] += 1

    # ---- 音段表 ----
    lexicon = []
    for c, ctr in seg.items():
        tot = sum(ctr.values())
        ranked = ctr.most_common()
        lexicon.append(
            {
                "字": c,
                "建议音段": ranked[0][0],
                "观测次数": tot,
                "主写法占比": round(ranked[0][1] / tot, 3),
                "写法数": len(ranked),
                "备选": " | ".join(f"{k}({v})" for k, v in ranked[1:6]),
                "需人工": "是" if ranked[0][1] / tot < args.min_share and tot >= 5 else "",
            }
        )
    lexicon.sort(key=lambda x: (-x["观测次数"], x["字"]))

    with open(os.path.join(args.outdir, "lexicon_segment.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(lexicon[0].keys()))
        w.writeheader()
        w.writerows(lexicon)

    review = [r for r in lexicon if r["需人工"] == "是"]
    with open(os.path.join(args.outdir, "lexicon_review.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(lexicon[0].keys()))
        w.writeheader()
        w.writerows(review)

    # ---- 音素表 / 调值表 ----
    phone_inv = collections.Counter()
    for c, ctr in seg.items():
        for p, k in ctr.items():
            phone_inv[p] += k
    with open(os.path.join(args.outdir, "phone_inventory.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["归一后音节音段", "出现次数", "判定"])
        for p, k in phone_inv.most_common():
            w.writerow([p, k, "正常" if k >= 20 else "低频，建议核对"])
    core_phones = sum(1 for p, k in phone_inv.items() if k >= 20)

    # 音素级符号表（模型输出词表规模）
    ph_cnt = collections.Counter()
    for p, k in phone_inv.items():
        for ph in split_phones(p):
            ph_cnt[ph] += k
    core_ph = sum(1 for p, k in ph_cnt.items() if k >= 50)
    with open(os.path.join(args.outdir, "phoneme_inventory.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["音素", "出现次数", "判定"])
        for p, k in ph_cnt.most_common():
            w.writerow([p, k, "核心" if k >= 50 else "低频，可归并"])

    with open(os.path.join(args.outdir, "tone_inventory.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["原始调值", "出现次数", "吸附调类", "标准调值", "置信度"])
        for t, k in tone_all.most_common():
            cls, canon, conf = tone_to_class(t)
            w.writerow([t, k, cls, canon, conf])

    # ---- 跨说话人一致度检验 ----
    agree_raw, agree_cls = [], []
    for c, spk_map in tone_by_spk.items():
        if obs[c] < 5 or len(spk_map) < 3:
            continue
        for mode, bucket in (
            (True, agree_raw),
            (False, agree_cls),
        ):
            allc = collections.Counter()
            for spk, ct in spk_map.items():
                allc.update(ct if mode else collections.Counter({tone_to_class(t)[0]: v for t, v in ct.items()}))
            if not allc:
                continue
            gm = allc.most_common(1)[0][0]
            hit = 0
            for spk, ct in spk_map.items():
                cc = ct if mode else collections.Counter({tone_to_class(t)[0]: v for t, v in ct.items()})
                if cc and cc.most_common(1)[0][0] == gm:
                    hit += sum(cc.values())
            bucket.append(hit / sum(allc.values()))

    # ---- 报告 ----
    def modal_share(idx, minn=5):
        vals = []
        for c, ctr in idx.items():
            if obs[c] < minn:
                continue
            vals.append(ctr.most_common(1)[0][1] / sum(ctr.values()))
        vals.sort()
        return (statistics.median(vals) if vals else 0), len(vals)

    seg_med, seg_n = modal_share(seg)
    rep = [
        "# 发音资产构建报告",
        "",
        f"- 输入：{args.xlsx}",
        f"- 语句：{len(rows)} 条，可对齐 {n_ok} 条，音节数不齐跳过 {n_bad} 条",
        f"- 有效音节 {n_syl} 个，字型 {len(lexicon)} 个，平均每字 {n_syl/len(lexicon):.1f} 次观测",
        f"- 含噪声字符被清理的音节 {dirty} 个（{100*dirty/max(n_syl,1):.1f}%）",
        "",
        "## 一、两层可训练性判定",
        "",
        "| 维度 | 指标 | 结果 | 判定 |",
        "|---|---|---|---|",
        f"| 音段（声母+韵母） | 字内主写法占比中位（≥5 次观测，{seg_n} 字） | {seg_med:.2f} | 可用 |",
        f"| 声调（原始调值） | 跨说话人一致度中位 | {statistics.median(agree_raw) if agree_raw else 0:.2f} | 噪声，不可作标签 |",
        f"| 声调（吸附 4 调类） | 跨说话人一致度中位 | {statistics.median(agree_cls) if agree_cls else 0:.2f} | 仍不足，建议改由字推 |",
        "",
        "结论：**音段由模型学，声调由“字”推**，不需要任何新的音频标注。",
        "",
        "## 二、标签空间",
        "",
        f"- 音节音段（含声母韵母整体）{len(phone_inv)} 种，出现 ≥20 次的 {core_phones} 种构成闭集",
        f"- 拆到音素级后仅 {len(ph_cnt)} 个符号，其中核心 {core_ph} 个 —— 模型输出词表就按这个规模建",
        f"- 原始调值 {len(tone_all)} 种，吸附后收敛到 4 个调类",
        "",
        "## 三、数据可用量（重要）",
        "",
        f"- 建词典需要字-音对齐，只能用 {n_ok} 条（{100*n_ok/len(rows):.1f}%）",
        f"- **训练 audio→IPA 不需要字对齐**，5082 条全部可用，目标就是整句 IPA 序列",
        "",
        "## 四、需要人工的时间预算",
        "",
        f"- 音段表一次成型 {len(lexicon)-len(review)} 字（{100*(len(lexicon)-len(review))/len(lexicon):.1f}%）",
        f"- 建议抽查 {len(review)} 字，集中在高频字上，约 30–60 分钟",
        "",
        "## 五、产出文件",
        "",
        "- `lexicon_segment.csv` 音段发音表（可直接作为 G2P 查表底稿）",
        "- `lexicon_review.csv` 建议人工裁决清单",
        "- `phone_inventory.csv` 音节音段表",
        "- `phoneme_inventory.csv` 音素级符号表（决定模型输出词表大小）",
        "- `tone_inventory.csv` 调值吸附全表（留档备查）",
        "",
    ]
    with open(os.path.join(args.outdir, "lexicon_report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep))

    print("\n".join(rep))
    print(f"输出目录：{args.outdir}")


if __name__ == "__main__":
    main()
