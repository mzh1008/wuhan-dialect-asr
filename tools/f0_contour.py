# -*- coding: utf-8 -*-
"""从音频**实测**每个音节的调型（确定性，不看标注、不训模型）。

为什么需要这个（2026-11-26 讨论结论，详见 reports/archive/tone_contour_decision.md）：
  · 标注里的 90 种调值**不可复现**（同人+同字+同上下文，复现率只有 33.6%），
    所以它不能当训练目标 —— 这是已关闭的结论，别再拿它训模型。
  · 但 F0 曲线是音频的**确定性函数**：同一段音频量两次必然一样。
  · 于是「调型」可以从音频直接测出来，且这份实测结果可以作为模型的监督信号，
    完全绕开「标注不可复现」这个天花板。

方法（全过程说话人内归一化，**不看绝对音高**）：
  1. 能量包络 + DP 把整句切成 N 个音节（N 由汉字规则的音节数给出，只当切分先验）
  2. 每音节取浊音帧 F0 → 半音（相对该说话人的中位 F0）
  3. 在音节内 20% / 50% / 80% 三点取样 → 归一化到 5 度 T 值
  4. 形状 → 5 类：平 / 升 / 降 / 降升 / 弱（轻声）

用法：
    # 单文件（打印轮廓，肉眼验）
    python tools/f0_contour.py --audio Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0001.wav \
        --text "北京的旧书市场在哪儿" --debug

    # 试点：3 位说话人 × 60 句，出一张「调类 × 实测形状」混淆表
    python tools/f0_contour.py --pilot --speakers G0579,G0580,G0006 --per-speaker 60 \
        --out reports/tone_contour_pilot.json
"""
import argparse
import collections
import json
import os
import statistics as st
import sys
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

WAV_ROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
UTTRANS = os.path.join(ROOT, "UTTRANSINFO.txt")

# 调类 → 期望调型（武汉话：阴平 55 / 阳平 212 / 上声 42 / 去声 35）
EXPECTED_SHAPE = {"阴平": "平", "阳平": "降升", "上声": "降", "去声": "升", "轻声": "弱"}
SHAPES = ["平", "升", "降", "降升", "弱"]


# ---------------------------------------------------------------- 音频 IO
def read_wav(path):
    with wave.open(path, "rb") as w:
        fs, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        raw = w.readframes(n)
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x / 32768.0, fs


def energy_series(x, fs, win=0.025, hop=0.010):
    """短时对数能量（dB），帧移 10 ms —— 和数据集的音节切分用同一套时间栅格。"""
    N, H = int(win * fs), int(hop * fs)
    n = 1 + (len(x) - N) // H
    idx = np.arange(N)[None, :] + H * np.arange(n)[:, None]
    fr = x[idx]
    e = 10.0 * np.log10((fr**2).mean(axis=1) + 1e-10)
    return np.convolve(e, np.ones(5) / 5, mode="same"), hop


def f0_series(x, fs, frame=0.040, hop=0.010, fmin=70.0, fmax=350.0, thresh=0.15):
    """逐帧 F0（Hz，清音帧 nan）—— YIN（CMNDF），不是自相关峰值。

    为什么换算法：自相关在手机录音上大量倍频错误（116 Hz 的人测出 249/318/336 Hz），
    一条句子的轮廓被这些点毁掉。YIN 的累积均值归一化差分对倍频几乎免疫，
    实测同一批文件倍频点基本消失。算法见 de Cheveigné & Kawahara (2002)。
    """
    N, H = int(frame * fs), int(hop * fs)
    n = 1 + (len(x) - N) // H
    idx = np.arange(N)[None, :] + H * np.arange(n)[:, None]
    fr = x[idx]
    fr = fr - fr.mean(axis=1, keepdims=True)

    e0 = (fr**2).sum(axis=1)                       # 每帧总能量
    sp = np.abs(np.fft.rfft(fr, 2 * N, axis=1)) ** 2
    ac = np.fft.irfft(sp, axis=1)[:, :N]           # 未归一化自相关（循环卷积）
    c = np.concatenate([np.zeros((n, 1)), np.cumsum(fr**2, axis=1)], axis=1)

    tau = np.arange(N)
    cm = c[:, ::-1][:, :N]                         # cm[:, tau] = sum_{j<N-tau} y_j^2
    d = cm + e0[:, None] - c[:, :N] - 2 * ac   # ac 未归一化：就是 sum y_j y_{j+tau}
    d = np.maximum(d, 0.0)
    d[:, 0] = 0.0

    cum = np.cumsum(d[:, 1:], axis=1)
    cmnd = np.ones_like(d)
    with np.errstate(divide="ignore", invalid="ignore"):
        cmnd[:, 1:] = np.where(cum > 1e-12, d[:, 1:] * tau[1:] / cum, 1.0)

    lag_min, lag_max = int(fs / fmax), min(int(fs / fmin), N - 2)
    band = cmnd[:, lag_min:lag_max]
    below = band < thresh
    first = np.where(below.any(axis=1), np.argmax(below, axis=1), np.argmin(band, axis=1))
    k = first
    rows = np.arange(n)
    kmax = band.shape[1] - 1
    a = band[rows, np.clip(k - 1, 0, kmax)]
    b = band[rows, k]
    cc = band[rows, np.clip(k + 1, 0, kmax)]
    denom = a - 2 * b + cc
    ok = (k > 0) & (k < kmax) & (np.abs(denom) > 1e-9)
    adj = np.where(ok, 0.5 * (a - cc) / np.where(ok, denom, 1.0), 0.0)
    tau_best = lag_min + k + adj
    f0 = fs / tau_best
    voiced = band[rows, k] < 0.35                  # 峰不够深 → 判清音
    f0 = np.where(voiced, f0, np.nan)
    return _clean_f0(f0)


def _fix_octave(f0, thr_st=6.0):
    """按帧间连续性纠正八度错误（×2 / ÷2），返回 (新序列, 纠正帧数)。

    为什么不能用「离全局中位多远」判：说话人真实音域本身就有近一个八度
    （男声 90–180 Hz），高平调离中位也能到 +7 半音，用中位判会把真高调砍半。
    但**相邻 10 ms 帧之间不可能跳 6 个半音以上**，所以只能用连续性判。
    成片的八度错误（连续几十帧）用局部中位也判不出来 —— 邻域里全是错的那一片。
    """
    out = f0.copy()
    fixed = 0
    last = None
    for i in range(len(out)):
        x = out[i]
        if not np.isfinite(x) or x <= 0:
            continue
        if last is not None:
            for _ in range(2):                      # 最多纠两级（1/4×或 4×）
                st = 12.0 * np.log2(x / last)
                if st > thr_st:
                    x /= 2.0
                    fixed += 1
                elif st < -thr_st:
                    x *= 2.0
                    fixed += 1
                else:
                    break
        out[i] = x
        last = x
    return out, fixed


def _clean_f0(f0, win=5, jump_oct=0.6):
    """八度纠正 → 去掉孤立跳变 → 3 帧中值平滑。"""
    out, n_fix = _fix_octave(f0)
    n = len(out)
    for i in range(n):
        w = out[max(0, i - win):i + win + 1]
        w = w[np.isfinite(w)]
        if w.size < 3 or not np.isfinite(out[i]) or np.median(w) <= 0:
            continue
        with np.errstate(invalid="ignore", divide="ignore"):
            jump = abs(np.log2(out[i] / np.median(w)))
        if np.isfinite(jump) and jump > jump_oct:
            out[i] = np.nan
    sm = out.copy()
    for i in range(1, n - 1):
        w = out[i - 1:i + 2]
        w = w[np.isfinite(w)]
        if w.size:
            sm[i] = np.median(w)
    return sm


def f0_series_praat(path, time_step=0.01, fmin=70.0, fmax=350.0):
    """Praat 的 F0（自相关 + 八度跳变惩罚）。返回与 f0_series 同栅格（10 ms）的数组。

    为什么要换：自研 YIN 没有 Viterbi/跳变惩罚，成片的八度错误清不掉
    （实测一段 0.4 s 里有 40 帧停在半频上，局部中位也判不出来，因为邻域全是错的）。
    Praat 的 octave_jump_cost 就是为这件事设计的，是声调研究的通行工具。
    """
    import parselmouth
    snd = parselmouth.Sound(path)
    pitch = snd.to_pitch_ac(time_step=time_step, pitch_floor=fmin, pitch_ceiling=fmax,
                            octave_cost=0.05, octave_jump_cost=0.35,
                            voiced_unvoiced_cost=0.14)
    f = pitch.selected_array["frequency"]
    return np.where(f > 0, f, np.nan)


def f0_from_file(path, x=None, fs=None, max_dev_st=10.0):
    """优先 Praat，缺 parselmouth 时退回自研 YIN；再按「偏离本句中位 ±10 半音」清野值。

    10 半音的依据：单人单句的音域一般不超过一个八度；±14 那类值必然是半频/倍频。
    """
    try:
        f0 = f0_series_praat(path)
        backend = "praat"
    except Exception:
        if x is None:
            x, fs = read_wav(path)
        f0 = f0_series(x, fs)
        backend = "yin"
    v = f0[np.isfinite(f0)]
    if v.size >= 20:
        med = float(np.median(v))
        with np.errstate(invalid="ignore", divide="ignore"):
            dev = np.abs(12.0 * np.log2(np.maximum(f0, 1e-6) / med))
        f0 = np.where(dev <= max_dev_st, f0, np.nan)
    return f0, backend


# ---------------------------------------------------------------- 音节切分
def voiced_span(f0, e):
    """语音跨度 = 第一个到最后一个浊音帧。

    比用能量阈值稳：静音/呼吸噪声没有周期性，F0 是 nan；
    手机录音的底噪能到 -50 dB 但能量阈值一压低就把静音算进音节（实测第一版就这样错）。
    """
    v = np.where(np.isfinite(f0))[0]
    if v.size < 10:
        idx = np.where(e > e.max() - 25.0)[0]
        return (int(idx[0]), int(idx[-1]) + 1) if idx.size > 10 else (0, len(e))
    return int(v[0]), int(v[-1]) + 1


def segment_energy(e, n_seg, hop, span=None, min_dur=0.10, max_dur=0.55, lam=2.0):
    """把能量包络切成 n_seg 段（边界落在能量极小处，时长接近均分）。

    DP：dp[k][j] = 前 j 帧分 k 段的最小代价；边界代价 = 该帧能量（越高越贵），
    另加时长偏离均分的平方惩罚。返回每段的 [start, end) 帧下标。
    先掐掉首尾静音 —— 否则 DP 会把一段静音也算成一个音节（实测第一版就这样错）。
    """
    a0, a1 = span if span else (0, len(e))
    e = e[a0:a1]
    T = len(e)
    if n_seg <= 0:
        return []
    if T < n_seg * 3:
        edges = np.linspace(0, T, n_seg + 1).astype(int)
        return [(a0 + edges[i], a0 + edges[i + 1]) for i in range(n_seg)]

    lo = int(min_dur / hop)
    hi = int(max_dur / hop)
    mu = T / n_seg

    cb = e / 10.0                                  # 边界代价（能量越高越贵）
    pos = np.arange(T + 1)
    INF = 1e9
    dp = np.full((n_seg + 1, T + 1), INF)
    par = np.zeros((n_seg + 1, T + 1), dtype=int)
    dp[0, 0] = 0.0
    for k in range(1, n_seg + 1):
        prev = dp[k - 1]
        for j in range(1, T + 1):
            i0, i1 = max(0, j - hi), j - lo
            if i1 < i0:
                continue
            ii = np.arange(i0, i1 + 1)
            L = j - ii
            cost = prev[ii] + cb[ii] + lam * ((L - mu) / mu) ** 2
            m = int(np.argmin(cost))
            if cost[m] < INF:
                dp[k, j] = cost[m]
                par[k, j] = ii[m]

    if dp[n_seg, T] >= INF:                        # 时长约束过紧 → 退回均分
        edges = np.linspace(0, T, n_seg + 1).astype(int)
        return [(a0 + edges[i], a0 + edges[i + 1]) for i in range(n_seg)]

    edges = [T]
    j = T
    for k in range(n_seg, 0, -1):
        j = int(par[k, j])
        edges.append(j)
    edges.reverse()
    out = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            b = a + 1
        out.append((a0 + a, a0 + b))
    return out


# ---------------------------------------------------------------- 轮廓特征
def contour_points(f0, a, b, points=(0.2, 0.5, 0.8)):
    """音节 [a,b) 内的浊音 F0 → 在相对位置 20/50/80% 处插值取值（Hz）。"""
    seg = f0[a:b]
    v = np.where(np.isfinite(seg))[0]
    if v.size < 4:
        return None
    ys = seg[v]
    xs = v.astype(float)
    if xs[-1] - xs[0] < 3:
        return None
    return np.array([np.interp(p * (xs[-1] - xs[0]) + xs[0], xs, ys) for p in points])


def classify(t20, t50, t80, dur, rel_db):
    """T 值轮廓 → 调型 5 类。顺序有意义：先判弱，再判有没有「低谷」（降升），最后看斜率。"""
    if rel_db < -9.0 and dur < 0.14:
        return "弱"
    d = t80 - t20
    dip = t50 - min(t20, t80)
    if dip < -0.9:
        return "降升"
    if d >= 1.0:
        return "升"
    if d <= -1.0:
        return "降"
    return "平"


# ---------------------------------------------------------------- 主流程
def load_trans(path=UTTRANS):
    out = {}
    with open(path, encoding="utf-8-sig") as f:
        next(f, None)
        for line in f:
            p = line.rstrip("\r\n").split("\t")
            if len(p) < 5:
                continue
            out[p[1]] = (p[2], p[4])
    return out


def measure_file(path, text, detail, f0_ref, debug=False, segs=None):
    """一条音频 → 每音节的半音轮廓（相对该说话人中位 F0）。

    segs：外部给的音节边界（10 ms 帧下标对），来自 CTC 强制对齐。
          给了就不再跑能量 DP —— 这是 2026-11-27 起的主通路，
          能量 DP 会错位 1–2 个音节（43% 的人工反馈是「曲线降升+判平」，根因就在这）。
    返回 [{字, 调类, st20, st50, st80, dur, rel_db}]；
    T 值与调型要等全体说话人分布出来后再算（见 finalize），单文件时用默认刻度。
    """
    x, fs = read_wav(path)
    e, hop = energy_series(x, fs)
    f0, f0_backend = f0_from_file(path, x, fs)
    if segs is None:
        segs = segment_energy(e, len(detail), hop, span=voiced_span(f0, e))

    db_med = float(np.median(e)) if e.size else -60.0
    rows = []
    for (a, b), d in zip(segs, detail):
        seg_e = e[a:b]
        rel_db = float(np.max(seg_e) - db_med) if seg_e.size else -99.0
        dur = (b - a) * hop
        pts = contour_points(f0, a, b)
        rec = {"字": d["字"], "调类": d["调类"], "调值": d.get("调值", ""),
               "dur": round(dur, 3), "rel_db": round(rel_db, 1)}
        if pts is None:
            rec.update({"st20": None, "st50": None, "st80": None})
        else:
            st_ = 12.0 * np.log2(pts / f0_ref)          # 半音，说话人内归一化
            rec.update({"st20": round(float(st_[0]), 2), "st50": round(float(st_[1]), 2),
                        "st80": round(float(st_[2]), 2)})
        rows.append(rec)
    if debug:
        print(f"  {'字':4s} {'调类':4s} {'st20':>6s} {'st50':>6s} {'st80':>6s} {'dur':>5s} {'dB':>5s}")
        for r in rows:
            print(f"  {r['字']:4s} {r['调类']:4s} {str(r['st20']):>6s} {str(r['st50']):>6s} "
                  f"{str(r['st80']):>6s} {r['dur']:5.2f} {r['rel_db']:5.1f}")
    return rows


def finalize(rows, lo, hi):
    """半音 → T 值（0–5，按该说话人 p5–p95 拉伸）→ 调型。原地改 rows。"""
    for r in rows:
        if r.get("st20") is None:
            r["shape"] = "无浊音"
            r["T20"] = r["T50"] = r["T80"] = None
            continue
        T = [5.0 * float(np.clip((r[k] - lo) / max(hi - lo, 1e-6), 0.0, 1.0))
             for k in ("st20", "st50", "st80")]
        r["T20"], r["T50"], r["T80"] = (round(t, 2) for t in T)
        r["shape"] = classify(T[0], T[1], T[2], r["dur"], r["rel_db"])
    return rows



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio")
    ap.add_argument("--text")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--pilot", action="store_true")
    ap.add_argument("--use-align", default=None,
                    help="CTC 强制对齐产物（data/align/*.jsonl）：用它给的音节边界替代能量 DP")
    ap.add_argument("--speakers", default="G0579,G0580,G0006")
    ap.add_argument("--per-speaker", type=int, default=60)
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "tone_contour_pilot.json"))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    from wuhan_g2p import han_to_ipa_detail

    if a.audio:
        detail = han_to_ipa_detail(a.text or "")
        x, fs = read_wav(a.audio)
        f0, _ = f0_from_file(a.audio, x, fs)      # 与实测同后端（Praat 优先）
        ref = float(np.nanmedian(f0)) if np.isfinite(f0).any() else 200.0
        print(f"{os.path.basename(a.audio)}  F0 中位 {ref:.1f} Hz，{len(detail)} 个音节")
        rows = measure_file(a.audio, a.text, detail, ref, debug=True)
        finalize(rows, -3.0, 3.0)          # 单文件用默认刻度（±3 半音 → 0–5）
        print(f"\n  {'字':4s} {'调类':4s}  实测调型")
        for r in rows:
            print(f"  {r['字']:4s} {r['调类']:4s}  {r.get('shape')}")
        return 0

    if not a.pilot and not a.use_align:
        ap.print_help()
        return 1

    trans = load_trans()
    spks = [s.strip() for s in a.speakers.split(",") if s.strip()]

    al = {}
    if a.use_align:
        for line in open(a.use_align, encoding="utf-8"):
            if line.strip():
                r = json.loads(line)
                al[r["utt_id"]] = r
        spks = sorted({r["speaker"] for r in al.values()})
        print(f"对齐文件 {a.use_align}：{len(al)} 句 / {len(spks)} 人")

    # 第一遍：每人取 F0 中位（说话人参照），句子数受 --per-speaker 限制
    jobs = []
    refs = {}
    for spk in spks:
        if al:
            files = [u for u, r in al.items() if r["speaker"] == spk][: a.per_speaker]
        else:
            files = sorted(f for f in os.listdir(os.path.join(WAV_ROOT, spk))
                           if f.endswith(".wav"))
            files = [f for f in files if f in trans][: a.per_speaker]
        vals = []
        for f in files:
            p = os.path.join(WAV_ROOT, spk, f)
            if not os.path.exists(p):
                continue
            x, fs = read_wav(p)
            # 参照必须用 Praat（和实测同一后端），否则 T 值刻度会双重偏差
            f0, _ = f0_from_file(p, x, fs)
            v = f0[np.isfinite(f0)]
            if v.size >= 20:
                vals.append(float(np.median(v)))
                jobs.append((spk, f))
        refs[spk] = float(np.median(vals)) if vals else 200.0
        print(f"{spk}  F0 中位 {refs[spk]:.1f} Hz，{len(files)} 句")

    # 第二遍：逐句实测（只存半音轮廓，T 值等分布出来再算）
    raw = []
    n_skip = 0
    for spk, f in jobs:
        _, text = trans.get(f, ("", ""))
        detail = han_to_ipa_detail(text)
        if not detail:
            continue
        segs = None
        if al:
            rec = al.get(f)
            if not rec or len(rec["syllables"]) != len(detail):
                n_skip += 1          # 边界数与规则音节数不一致（合音/吞音），不硬凑
                continue
            segs = [(int(round(s["t0"] / 0.01)), max(int(round(s["t1"] / 0.01)),
                                                     int(round(s["t0"] / 0.01)) + 1))
                    for s in rec["syllables"]]
        rows = measure_file(os.path.join(WAV_ROOT, spk, f), text, detail, refs[spk], segs=segs)
        for r in rows:
            r["spk"] = spk
        raw.extend(rows)
    if al:
        print(f"边界与规则音节数不一致而跳过 {n_skip} 句")
    # 每位说话人用自己的 p5–p95 半音范围拉伸成 0–5 的 T 值 → 判调型
    per_spk = collections.defaultdict(list)
    for r in raw:
        per_spk[r["spk"]].append(r)
    for spk, rows in per_spk.items():
        v = [r["st20"] for r in rows if r.get("st20") is not None]
        if not v:
            continue
        lo, hi = float(np.percentile(v, 5)), float(np.percentile(v, 95))
        if hi <= lo:
            hi = lo + 1.0
        finalize(rows, lo, hi)

    # ---------------- 报表 ----------------
    ok = [r for r in raw if r.get("T20") is not None]
    print(f"\n总音节 {len(raw)}，可用（有浊音）{len(ok)} = {len(ok)/len(raw):.1%}")

    print("\n1. 每个调类的实测平均轮廓（T 值 0–5，说话人内归一化）")
    print(f"   {'调类':6s} {'n':>5s} {'T20':>6s} {'T50':>6s} {'T80':>6s} {'dur':>5s} {'dB':>5s}   期望形状")
    by = collections.defaultdict(list)
    for r in ok:
        by[r["调类"]].append(r)
    for cls in ("阴平", "阳平", "上声", "去声", "轻声", "合音"):
        rs = by.get(cls)
        if not rs:
            continue
        print(f"   {cls:6s} {len(rs):5d} {np.mean([r['T20'] for r in rs]):6.2f} "
              f"{np.mean([r['T50'] for r in rs]):6.2f} {np.mean([r['T80'] for r in rs]):6.2f} "
              f"{np.mean([r['dur'] for r in rs]):5.2f} {np.mean([r['rel_db'] for r in rs]):5.1f}"
              f"   {EXPECTED_SHAPE.get(cls, '—')}")

    print("\n2. 混淆表：行=标注调类，列=音频实测形状")
    print("   " + "".join(f"{s:>6s}" for s in SHAPES) + "    一致率")
    hit = tot = 0
    for cls in ("阴平", "阳平", "上声", "去声", "轻声"):
        rs = by.get(cls)
        if not rs:
            continue
        cnt = collections.Counter(r["shape"] for r in rs)
        want = EXPECTED_SHAPE[cls]
        h = cnt.get(want, 0)
        hit += h
        tot += len(rs)
        print(f"   {cls:6s}" + "".join(f"{cnt.get(s, 0):6d}" for s in SHAPES) + f"   {h/len(rs):6.1%}")

    print(f"\n3. 总体一致率 {hit}/{tot} = {hit/tot:.1%}（标注调类 vs 实测形状）")
    print("   注意：连读变调会让一部分音节「本调≠实现调」，所以这不是模型上限，是现象本身。")

    print("\n4. 每位说话人的平均轮廓（跨人一致性 —— 这是最关键的证据）")
    print(f"   {'说话人':8s} {'调类':5s} {'n':>4s} {'T20':>6s} {'T50':>6s} {'T80':>6s} {'Δ80-20':>8s} {'dip':>6s}")
    for spk in spks:
        for cls in ("阴平", "阳平", "上声", "去声"):
            rs = [r for r in ok if r["spk"] == spk and r["调类"] == cls]
            if not rs:
                continue
            t20 = float(np.mean([r["T20"] for r in rs]))
            t50 = float(np.mean([r["T50"] for r in rs]))
            t80 = float(np.mean([r["T80"] for r in rs]))
            dip = float(np.mean([r["T50"] - min(r["T20"], r["T80"]) for r in rs]))
            print(f"   {spk:8s} {cls:5s} {len(rs):4d} {t20:6.2f} {t50:6.2f} {t80:6.2f} "
                  f"{t80 - t20:+8.2f} {dip:+6.2f}")

    print("\n5. 每位说话人的一致率（检验是否只对某几个人成立）")
    for spk in spks:
        rs = [r for r in ok if r["spk"] == spk and r["调类"] in EXPECTED_SHAPE]
        if not rs:
            continue
        h = sum(1 for r in rs if r["shape"] == EXPECTED_SHAPE[r["调类"]])
        print(f"   {spk}  {h}/{len(rs)} = {h/len(rs):.1%}")

    out = {
        "speakers": spks, "per_speaker": a.per_speaker, "f0_ref": refs,
        "n_tokens": len(raw), "n_voiced": len(ok),
        "agreement": round(hit / tot, 4) if tot else None,
        "rows": raw,
    }
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump(out, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"\nwritten {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
