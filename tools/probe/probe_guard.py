# -*- coding: utf-8 -*-
"""探针：静音/噪音/蜂鸣 到底被模型说成什么，顺便量音频特征（校准阈值用）。"""
import os
import sys
import time
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
T = "<用户目录>/AppData/Local/Temp/wh_guard"


def read_wav(p):
    with wave.open(p, "rb") as w:
        sr = w.getframerate()
        n = w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
    if w.getnchannels() == 2:
        x = x.reshape(-1, 2).mean(axis=1)
    return x, sr


def feats(x, sr, frame=400, hop=160):
    n = 1 + max(0, (len(x) - frame) // hop)
    rms = np.array([np.sqrt(np.mean(x[i * hop:i * hop + frame] ** 2) + 1e-12) for i in range(n)])
    rms_db = 20 * np.log10(np.mean(rms) + 1e-12)
    peak_db = 20 * np.log10(np.max(np.abs(x)) + 1e-12)
    # 相对能量波动：语音有明显的音节起伏，稳态噪声/蜂鸣几乎没有
    m = rms.mean()
    cv = float(rms.std() / (m + 1e-12))
    # top10% 帧与中位帧的能量差（dB）：语音 >12 dB
    db = 20 * np.log10(rms + 1e-12)
    loud = np.percentile(db, 90)
    mid = np.percentile(db, 50)
    # 谱平坦度（几何均值/算术均值）：白噪≈1，语音明显低
    win = np.hanning(frame)
    specs = []
    for i in range(0, min(n, 200)):
        seg = x[i * hop:i * hop + frame] * win
        p = np.abs(np.fft.rfft(seg)) ** 2 + 1e-12
        specs.append(np.exp(np.mean(np.log(p))) / np.mean(p))
    flat = float(np.mean(specs)) if specs else 0.0
    return {"rms_db": round(float(rms_db), 1), "peak_db": round(float(peak_db), 1),
            "cv": round(cv, 3), "loud_minus_mid_db": round(float(loud - mid), 1),
            "flatness": round(flat, 3), "dur": round(len(x) / sr, 2)}


def main():
    import torch
    from wuhan_asr import get_local_backend

    files = [os.path.join(T, f) for f in ["silence.wav", "noise.wav", "pink.wav", "tone.wav"]]
    files += [os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580", f)
              for f in ["G0580_1_S0001.wav", "G0580_1_S0006.wav"]]

    for p in files:
        x, sr = read_wav(p)
        f = feats(x, sr)
        print("%-12s %s" % (os.path.basename(p)[:12], f), flush=True)

    print("\n=== 模型说了什么 ===", flush=True)
    be = get_local_backend()
    for p in files[:4]:
        t = time.time()
        txt, meta = be.transcribe(p)
        ipa = be.ipa_syllables(p)
        d = feats(*read_wav(p))["dur"]
        print("%-12s %.1fs -> %r | IPA %d 个音节 | %d 字/%0.1fs" %
              (os.path.basename(p), time.time() - t, txt, len(ipa or []), len(txt), d), flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
