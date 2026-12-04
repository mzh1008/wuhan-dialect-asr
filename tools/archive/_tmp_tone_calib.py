# -*- coding: utf-8 -*-
"""临时诊断：Praat F0 之后，调型还能不能从音频判出来（4 类一致率 + 最优阈值）。

注意归一化的方向：**必须按说话人中位 F0 归一，不能按音节自己的中位**。
按音节归一等于把每个音节的调域都抹平到 0，调型信息也被抹平（第一版就错在这）。
"""
import collections
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from f0_contour import (energy_series, f0_from_file, read_wav,  # noqa: E402
                        segment_energy, voiced_span)
from wuhan_g2p import han_to_ipa_detail  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
WAV = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
EXPECT = {"阴平": "平", "阳平": "降升", "上声": "降", "去声": "升"}


def load_trans():
    out = {}
    with open(os.path.join(ROOT, "UTTRANSINFO.txt"), encoding="utf-8-sig") as f:
        next(f, None)
        for line in f:
            p = line.rstrip("\r\n").split("\t")
            if len(p) >= 5:
                out[p[1]] = p[4]
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    trans = load_trans()
    per_spk = collections.defaultdict(list)      # spk -> [(f0, segs, detail, e, hop)]

    for spk in sorted(os.listdir(WAV)):
        d = os.path.join(WAV, spk)
        if not os.path.isdir(d):
            continue
        files = [x for x in sorted(os.listdir(d)) if x.endswith(".wav") and x in trans][:20]
        for f in files:
            detail = han_to_ipa_detail(trans[f])
            x, fs = read_wav(os.path.join(d, f))
            e, hop = energy_series(x, fs)
            f0, _ = f0_from_file(os.path.join(d, f), x, fs)
            segs = segment_energy(e, len(detail), hop, span=voiced_span(f0, e))
            per_spk[spk].append((f0, segs, detail, e, hop))
        print(".", end="", flush=True)
    print()

    tokens = []
    for spk, utts in per_spk.items():
        allv = np.concatenate([u[0][np.isfinite(u[0])] for u in utts]) if utts else np.array([])
        if allv.size < 50:
            continue
        ref = float(np.median(allv))                      # 说话人参照
        rows = []
        for f0, segs, detail, e, hop in utts:
            db = float(np.median(e))
            for (a, b), det in zip(segs, detail):
                v = np.array([f0[i] for i in range(a, min(b, len(f0))) if np.isfinite(f0[i])])
                rec = {"spk": spk, "cls": det["调类"], "字": det["字"], "dur": (b - a) * hop,
                       "db": float(np.max(e[a:b]) - db) if b > a else -99.0, "st": None}
                if v.size >= 4:
                    rec["st"] = 12.0 * np.log2(v / ref)
                rows.append(rec)
        vals = [float(np.mean(r["st"])) for r in rows if r["st"] is not None]
        if len(vals) < 20:
            continue
        lo, hi = float(np.percentile(vals, 5)), float(np.percentile(vals, 95))
        for r in rows:
            if r["st"] is None:
                continue
            s = r["st"]
            idx = np.linspace(0, len(s) - 1, 5).astype(int)          # 5 点采样
            T = [5.0 * float(np.clip((s[i] - lo) / (hi - lo + 1e-9), 0, 1)) for i in idx]
            r["T"] = T
            tokens.append(r)

    print(f"token 总数 {len(tokens)}，可用（有浊音）{sum(1 for t in tokens if t.get('T'))}")
    ok = [t for t in tokens if t.get("T")]
    by = collections.defaultdict(list)
    for t in ok:
        by[t["cls"]].append(t)
    print(f"{'调类':6s} {'n':>5s} {'T1':>5s} {'T2':>5s} {'T3':>5s} {'T4':>5s} {'T5':>5s} {'首末Δ':>7s}")
    for c in ("阴平", "阳平", "上声", "去声", "轻声"):
        rs = by.get(c) or []
        if not rs:
            continue
        m = [float(np.mean([r["T"][k] for r in rs])) for k in range(5)]
        print(f"{c:6s} {len(rs):5d} " + " ".join(f"{v:5.2f}" for v in m) + f" {m[4]-m[0]:+7.2f}")

    print("\n阈值网格（flat=平的半宽, dip=判降升的谷深, mid=取第 2..4 点）：")
    rows = []
    for flat in (0.4, 0.6, 0.8, 1.0, 1.3):
        for dip_th in (0.2, 0.4, 0.6, 0.9):
            hit = tot = 0
            for t in ok:
                if t["cls"] not in EXPECT:
                    continue
                T = t["T"]
                d, dip = T[4] - T[0], min(T[1:4]) - min(T[0], T[4])
                s = "降升" if dip < -dip_th else ("升" if d >= flat else ("降" if d <= -flat else "平"))
                tot += 1
                hit += (s == EXPECT[t["cls"]])
            rows.append((hit / max(tot, 1), flat, dip_th))
    for acc, flat, dip in sorted(rows, reverse=True)[:6]:
        print(f"  flat={flat:<4} dip={dip:<4} → {acc:.1%}")

    # 上界参考：只判「升/降/平」三类（阳平并入平），看阴平/上声/去声能不能分出来
    best = 0
    for flat in (0.4, 0.6, 0.8, 1.0, 1.3):
        hit = tot = 0
        for t in ok:
            c = t["cls"]
            if c not in ("阴平", "上声", "去声"):
                continue
            d = t["T"][4] - t["T"][0]
            s = "升" if d >= flat else ("降" if d <= -flat else "平")
            tot += 1
            hit += (s == EXPECT[c])
        best = max(best, hit / max(tot, 1))
    print(f"\n三类（阴平平/上声降/去声升）最佳一致率：{best:.1%}")


if __name__ == "__main__":
    main()
