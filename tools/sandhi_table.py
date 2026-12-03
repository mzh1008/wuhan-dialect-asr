# -*- coding: utf-8 -*-
"""汇合层（阶段 3）：有了音节边界，重测逐音节调型并按两字组统计变调转移表。

为什么现在才有意义（reports/tone_feasibility_20261127.md）：
  之前用能量 DP 切音节，43% 的反馈是「曲线降升 + 判平」，根因是边界错位 1–2 个音节。
  边界由 CTC 强制对齐给出后，曲线才对应到正确的音节，才谈得上判调型。

三件事：
  1. **G4**：逐音节调型准确率（实测形状 vs 规范调类期望形状），4 类 ≥55% 才留下逐音节输出
  2. **转移表**：(本调1, 本调2) → (实现1, 实现2)，用相邻两字组统计
  3. **G5**：留一说话人复现 —— 用 9 人建表、第 10 人验证，看模式是不是个人习惯

红线（都是踩过的）：
  · 监督信号只用 F0 实测，**绝不用标注调值**（同人同字同上下文复现率仅 33.6%）
  · 归一化按**说话人**中位，不按音节自身（那等于把调域抹平）
  · 八度纠正按帧间连续性，不按"离全局中位多远"

用法：
  python tools/sandhi_table.py --align data/align/test.jsonl
  python tools/sandhi_table.py --align data/align/dev.jsonl --min-cell 10
"""
import argparse
import collections
import csv
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from f0_contour import (  # noqa: E402
    EXPECTED_SHAPE, contour_points, energy_series, f0_from_file, read_wav,
)

UTTRANS = os.path.join(ROOT, "UTTRANSINFO.txt")
AUDIO_ROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
HOP = 0.010
CLASSES4 = ("阴平", "阳平", "上声", "去声")


def load_trans(path=UTTRANS):
    out = {}
    with open(path, encoding="utf-8-sig") as f:
        next(f, None)
        for line in f:
            p = line.rstrip("\r\n").split("\t")
            if len(p) >= 5:
                out[p[1]] = p[4]
    return out


def shape_of(T, dur, rel_db):
    """与 make_tone_qa_page / f0_contour 完全同一套阈值（不要另起一套，否则数字不可比）。"""
    if rel_db < -9.0 and dur < 0.14:
        return "弱"
    d = T[2] - T[0]
    dip = T[1] - min(T[0], T[2])
    if dip < -0.9:
        return "降升"
    if d >= 1.0:
        return "升"
    if d <= -1.0:
        return "降"
    return "平"


def measure_utt(wav_path, rec):
    """按 align 给的边界测每个音节的半音轮廓 → list[dict]。

    调类直接取 align 记录里的 `tone`（由 ctc_align 从 npz 的规则标签带出来）。
    为什么不再查 pypinyin：远端 venv 没有这个包，而调类本来就在建数据时算好了，
    再算一遍只会多一处可能漂移的重复实现。
    """
    x, fs = read_wav(wav_path)
    e, hop = energy_series(x, fs)
    f0, _backend = f0_from_file(wav_path, x, fs)
    v = f0[np.isfinite(f0)]
    ref = float(np.median(v)) if v.size >= 20 else 200.0
    db_med = float(np.median(e)) if e.size else -60.0

    rows = []
    for s in rec["syllables"]:
        a = int(round(s["t0"] / hop))
        b = int(round(s["t1"] / hop))
        if b - a < 3:
            rows.append(None)
            continue
        seg_e = e[a:b]
        pts = contour_points(f0, a, b)
        r = {"syl": s["syl"], "字": s["syl"], "调类": s.get("tone", ""),
             "dur": round((b - a) * hop, 3),
             "rel_db": round(float(np.max(seg_e) - db_med) if seg_e.size else -99.0, 1)}
        r["st"] = [float(t) for t in 12.0 * np.log2(pts / ref)] if pts is not None else None
        rows.append(r)
    return rows


def finalize(rows, lo, hi):
    for r in rows:
        if r is None or r.get("st") is None:
            if r is not None:
                r["shape"] = "无浊音"
                r["T"] = None
            continue
        T = [5.0 * float(np.clip((v - lo) / max(hi - lo, 1e-6), 0.0, 1.0)) for v in r["st"]]
        r["T"] = T
        r["shape"] = shape_of(T, r["dur"], r["rel_db"])
    return rows


def loso(seqs, speakers):
    """留一说话人：用其余人统计的转移表预测这个人，返回 (命中, 总数)。"""
    hit = tot = 0
    for spk in speakers:
        train = collections.defaultdict(collections.Counter)
        for s2, pairs in seqs.items():
            if s2 == spk:
                continue
            for key, val in pairs:
                train[key][val] += 1
        for key, val in seqs.get(spk, []):
            if tot >= 0 and key in train and sum(train[key].values()) >= 5:
                tot += 1
                hit += int(train[key].most_common(1)[0][0] == val)
    return hit, tot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--align", default=os.path.join(ROOT, "data", "align", "test.jsonl"))
    ap.add_argument("--audio-root", default=AUDIO_ROOT)
    ap.add_argument("--min-cell", type=int, default=10)
    ap.add_argument("--out-csv", default=os.path.join(ROOT, "data", "sandhi_transitions.csv"))
    ap.add_argument("--out-md", default=os.path.join(ROOT, "reports", "sandhi_table.md"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    recs = [json.loads(l) for l in open(a.align, encoding="utf-8") if l.strip()]
    if a.limit:
        recs = recs[: a.limit]

    raw = collections.defaultdict(list)      # spk -> rows
    skipped = collections.Counter()
    for rec in recs:
        uid, spk = rec.get("utt_id", ""), rec.get("speaker", "")
        if not rec["syllables"] or any("tone" not in s for s in rec["syllables"]):
            # ctc_align 只在「规则调类数 == 音节数」时写 tone；合音/吞音/错位行不进两字组统计
            skipped["无调类标签"] += 1
            continue
        wav = os.path.join(a.audio_root, spk, uid)
        if not os.path.exists(wav):
            skipped["缺 wav"] += 1
            continue
        rows = measure_utt(wav, rec)
        for r in rows:
            if r is not None:
                r["spk"] = spk
                raw[spk].append(r)

    # 说话人内归一化（p5–p95 拉伸成 0–5）→ 判形状
    for spk, rows in raw.items():
        v = [r["st"][0] for r in rows if r.get("st")]
        if not v:
            continue
        lo, hi = float(np.percentile(v, 5)), float(np.percentile(v, 95))
        if hi <= lo:
            hi = lo + 1.0
        finalize(rows, lo, hi)

    allrows = [r for rows in raw.values() for r in rows if r.get("shape") not in (None, "无浊音")]
    print(f"句 {len(recs)}（跳过 {dict(skipped)}）音节 {len(allrows)}")

    # ---------------- G4：逐音节调型 vs 期望 ----------------
    hit = tot = 0
    conf = collections.defaultdict(collections.Counter)
    for r in allrows:
        cls = r["调类"]
        if cls not in EXPECTED_SHAPE:
            continue
        conf[cls][r["shape"]] += 1
        tot += 1
        hit += int(r["shape"] == EXPECTED_SHAPE[cls])
    g4 = hit / tot if tot else None
    print(f"\nG4 逐音节调型（4 类）{hit}/{tot} = {g4:.1%}" if tot else "\nG4 无数据")
    for cls in CLASSES4 + ("轻声",):
        c = conf.get(cls)
        if not c:
            continue
        top = " ".join(f"{k}{v}" for k, v in c.most_common(4))
        print(f"  {cls:4s} n={sum(c.values()):5d}  {top}")

    # ---------------- 转移表：相邻两字组 ----------------
    pairs_by_spk = collections.defaultdict(list)
    table = collections.defaultdict(collections.Counter)
    dropped = 0
    for spk, rows in raw.items():
        for i in range(len(rows) - 1):
            r1, r2 = rows[i], rows[i + 1]
            if not r1 or not r2:
                continue
            if r1.get("shape") in (None, "无浊音") or r2.get("shape") in (None, "无浊音"):
                continue
            if r1["调类"] not in EXPECTED_SHAPE or r2["调类"] not in EXPECTED_SHAPE:
                dropped += 1
                continue
            key = (r1["调类"], r2["调类"])
            val = (r1["shape"], r2["shape"])
            table[key][val] += 1
            pairs_by_spk[spk].append((key, val))

    rows_csv = []
    for key in sorted(table, key=lambda k: -sum(table[k].values())):
        c = table[key]
        n = sum(c.values())
        top, topn = c.most_common(1)[0]
        rows_csv.append({"本调1": key[0], "本调2": key[1], "n": n,
                         "最常见实现": f"{top[0]}→{top[1]}", "占比": round(topn / n, 3),
                         "种类": len(c)})
    os.makedirs(os.path.dirname(a.out_csv), exist_ok=True)
    with open(a.out_csv, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_csv[0].keys()))
        w.writeheader()
        w.writerows(rows_csv)

    stable = [r for r in rows_csv if r["n"] >= a.min_cell]
    n_pairs = sum(sum(c.values()) for c in table.values())
    mean_top = float(np.average([r["占比"] for r in stable], weights=[r["n"] for r in stable])) \
        if stable else None
    hit_l, tot_l = loso(pairs_by_spk, sorted(raw))

    print(f"\n两字组 {n_pairs} 对；格 {len(table)}，其中 n≥{a.min_cell} 的 {len(stable)}")
    print(f"  格内最常见实现占比（加权）{mean_top:.1%}" if mean_top else "")
    print(f"G5 留一说话人复现 {hit_l}/{tot_l} = {hit_l / tot_l:.1%}" if tot_l else "G5 数据不足")
    print(f"\nTOP 转移（n≥{a.min_cell}）:")
    for r in stable[:15]:
        print(f"  {r['本调1']}+{r['本调2']:4s} n={r['n']:4d}  {r['最常见实现']:8s} {r['占比']:.0%}")

    # ---------------- 报告 ----------------
    L = ["# 变调转移表（sandhi_table.py 自动生成）\n",
         f"- 对齐文件：`{a.align}`  句 {len(recs)}，可用音节 {len(allrows)}",
         f"- 跳过：{dict(skipped)}；两字组丢弃（调类不在 4 类内）{dropped}\n",
         "## G4 逐音节调型（闸门 ≥55%）\n",
         f"**{g4:.1%}**（{hit}/{tot}）\n" if g4 is not None else "无数据\n",
         "| 调类 | n | 实测形状分布（前 4） |", "|---|---|---|"]
    for cls in CLASSES4 + ("轻声",):
        c = conf.get(cls)
        if c:
            L.append(f"| {cls} | {sum(c.values())} | " +
                     " ".join(f"{k} {v}" for k, v in c.most_common(4)) + " |")
    L += ["\n## G5 转移表稳定性\n",
          f"- 两字组 {n_pairs} 对，格 {len(table)}，n≥{a.min_cell} 的 {len(stable)} 格",
          f"- 格内最常见实现占比（按 n 加权）：**{mean_top:.1%}**" if mean_top else "",
          f"- 留一说话人复现：**{hit_l / tot_l:.1%}**（{hit_l}/{tot_l}）" if tot_l else "",
          "\n| 本调1 | 本调2 | n | 最常见实现 | 占比 | 实现种类 |", "|---|---|---|---|---|---|"]
    for r in stable[:25]:
        L.append(f"| {r['本调1']} | {r['本调2']} | {r['n']} | {r['最常见实现']} | "
                 f"{r['占比']:.0%} | {r['种类']} |")
    L += ["\n> 判读：若「格内占比」与「留一说话人复现」都低（<60%），说明数据量撑不起模式层，"
          "照方案 §4 只出「本调 + 实测调型」两路，不做变调模式头。\n"]
    with open(a.out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"\n写出 {a.out_csv}\n报告 {a.out_md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
