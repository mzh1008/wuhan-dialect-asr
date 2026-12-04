"""测每位说话人的基频（F0），用于检验「调值是相对音高还是绝对音高」。

用法：
    python tools/archive/measure_f0.py --wav-root Wuhan_Dialect_Scripted_Speech_Corpus/WAV \
        --per-speaker 25 --out .workbuddy/tmp/f0_by_speaker.json

方法：40 ms 汉宁窗、20 ms 帧移，FFT 自相关，搜索 70–350 Hz，
归一化自相关峰值 >0.45 判为浊音，取浊音帧中位数。无需 librosa。

判读：
· 若标注调值是「按每个人音域归一化」的相对值，则 F0 与标注均值应无关；
· 若二者显著正相关，说明标注跟着绝对音高走（声音高 → 数字大）。
"""

import argparse
import glob
import json
import os
import statistics as st
import wave

import numpy as np


def read_wav(path):
    with wave.open(path, "rb") as w:
        fs = w.getframerate()
        n = w.getnframes()
        raw = w.readframes(n)
        ch = w.getnchannels()
    x = np.frombuffer(raw, dtype="<i2").astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x / 32768.0, fs


def f0_track(x, fs, fmin=70.0, fmax=350.0, frame=0.040, hop=0.020, voicing=0.45):
    N = int(frame * fs)
    H = int(hop * fs)
    lag_min, lag_max = int(fs / fmax), int(fs / fmin)
    win = np.hanning(N).astype(np.float32)
    out = []
    for s in range(0, len(x) - N, H):
        seg = x[s : s + N] * win
        if float(np.sqrt(np.mean(seg**2))) < 1e-3:
            continue
        sp = np.abs(np.fft.rfft(seg, 2 * N)) ** 2
        r = np.fft.irfft(sp)[:N]
        if r[0] <= 0:
            continue
        r = r / r[0]
        seg_r = r[lag_min:lag_max]
        if seg_r.size == 0:
            continue
        k = int(np.argmax(seg_r))
        if seg_r[k] < voicing:
            continue
        lag = lag_min + k
        if 0 < lag < N - 1 and r[lag - 1] > 0 and r[lag + 1] > 0:
            a, b, c = r[lag - 1], r[lag], r[lag + 1]
            denom = a - 2 * b + c
            if abs(denom) > 1e-9:
                lag = lag + 0.5 * (a - c) / denom
        out.append(fs / lag)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wav-root", required=True)
    ap.add_argument("--per-speaker", type=int, default=25)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    res = {}
    for spk_dir in sorted(glob.glob(os.path.join(a.wav_root, "*"))):
        if not os.path.isdir(spk_dir):
            continue
        spk = os.path.basename(spk_dir)
        files = sorted(glob.glob(os.path.join(spk_dir, "*.wav")))[: a.per_speaker]
        vals = []
        for f in files:
            x, fs = read_wav(f)
            vals += f0_track(x, fs)
        if not vals:
            continue
        vals = sorted(float(v) for v in vals)
        res[spk] = {
            "n_frames": len(vals),
            "f0_median": round(st.median(vals), 1),
            "f0_p10": round(vals[int(0.10 * len(vals))], 1),
            "f0_p90": round(vals[int(0.90 * len(vals))], 1),
            "n_files": len(files),
        }
        print(f"{spk}  F0 中位 {res[spk]['f0_median']:6.1f} Hz   "
              f"p10-p90 {res[spk]['f0_p10']:.0f}-{res[spk]['f0_p90']:.0f}  "
              f"({len(files)} 文件 / {len(vals)} 浊音帧)")

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump(res, open(a.out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("written", a.out)


if __name__ == "__main__":
    main()
