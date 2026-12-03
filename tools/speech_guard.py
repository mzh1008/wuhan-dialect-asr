# -*- coding: utf-8 -*-
"""语音闸门：挡住"没人说话"的音频，别让模型瞎编。

背景（2026-11-28 实测）：Qwen3-ASR 遇到静音/纯噪声**不会返回空**，而是背一段模板句
（本例背的是「我怎么才能把一个文件夹里的文件全部删除」41 个字 / 3 秒 —— 13.7 字/秒，物理上不可能）。
所以必须自己判：

  ① **进模型前看音频**：静音 / 稳态噪声 / 蜂鸣 → 直接拒（省一次 GPU 推理）
  ② **出模型后看文本**：字数速率、单字重复、无汉字 → 判为幻觉，照样拒

阈值来自实测（3s 素材）：

    素材        rms_db   cv(能量起伏)  loud-mid(dB)  flatness
    silence     -120.0   0.00          0.0           1.000
    white_noise  -30.8   0.02          0.2           0.560
    pink_noise   -48.7   0.20          2.7           0.193
    tone(300Hz)  -47.1   0.02          0.2           0.000
    真实语音A    -24.4   0.91          8.7           0.036
    真实语音B    -26.0   0.84          7.4           0.027

语音的**能量起伏（cv）和 loud-mid 差距**远高于噪声，这是最稳的两条判别线。
"""
import os
import wave

import numpy as np

# 阈值（宁可漏判也别误杀真人说话：误杀=用户白录一次，漏判=输出一段胡话）
RMS_SILENT_DB = -55.0      # 比这还静 = 没录到声音
CV_MIN = 0.30              # 能量起伏系数下限（语音一般 >0.6）
LOUDMID_MIN = 4.0          # 最响 10% 帧比中位帧高多少 dB（语音一般 >6）
FLAT_MAX = 0.45            # 谱平坦度上限（白噪 ~0.56，语音 <0.05）
MIN_DUR_FOR_VAD = 0.8      # 短于这个时长不做起伏判断（帧太少，统计不稳）

# 文本幻觉阈值
MAX_CHAR_PER_SEC = 7.0     # 汉语最快也就 6–7 字/秒
RATE_SLACK = 4.0
MAX_SAME_RATIO = 0.5       # 同一个字占一半以上 = 复读
MAX_RUN = 6                # 连续同一个字 ≥6 次


def read_wav(path):
    """读 16 kHz 单声道 wav（服务里已经转好了）。"""
    with wave.open(path, "rb") as w:
        sr, n, ch = w.getframerate(), w.getnframes(), w.getnchannels()
        raw = w.readframes(n)
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 2:
        x = x.reshape(-1, 2).mean(axis=1)
    return x, sr


def analyze(path, frame=400, hop=160):
    """音频特征：能量、起伏、谱平坦度。失败返回 None（不影响主流程）。"""
    try:
        x, sr = read_wav(path)
        if x.size < frame * 2:
            return None
        n = 1 + (len(x) - frame) // hop
        rms = np.array([np.sqrt(np.mean(x[i * hop:i * hop + frame] ** 2) + 1e-12) for i in range(n)])
        db = 20 * np.log10(rms + 1e-12)
        win = np.hanning(frame)
        flats = []
        for i in range(0, min(n, 200)):
            seg = x[i * hop:i * hop + frame] * win
            p = np.abs(np.fft.rfft(seg)) ** 2 + 1e-12
            flats.append(np.exp(np.mean(np.log(p))) / np.mean(p))
        return {
            "dur": round(len(x) / sr, 2),
            "rms_db": round(float(20 * np.log10(np.mean(rms) + 1e-12)), 1),
            "peak_db": round(float(20 * np.log10(np.max(np.abs(x)) + 1e-12)), 1),
            "cv": round(float(rms.std() / (rms.mean() + 1e-12)), 3),
            "loud_minus_mid_db": round(float(np.percentile(db, 90) - np.percentile(db, 50)), 1),
            "flatness": round(float(np.mean(flats)), 3),
        }
    except Exception:
        return None


NO_SPEECH_MSG = "这段音频里没听到说话声（可能是静音或纯噪音），请重新录一段再试"
TOO_SHORT_MSG = "音频太短了，说一句完整的话再试（建议 1 秒以上）"
GARBAGE_MSG = "这段音频没听出可识别的人声，换一段清楚点的再试"


def check_audio(path):
    """进模型前的闸门。返回 (ok, code, msg, feats)。"""
    f = analyze(path)
    if f is None:
        return True, "", "", None          # 量不出来就不拦，交给文本检查兜底
    if f["dur"] < 0.5:
        return False, "TOO_SHORT", TOO_SHORT_MSG, f
    if f["peak_db"] < -45 or f["rms_db"] < RMS_SILENT_DB:
        return False, "NO_SPEECH", NO_SPEECH_MSG, f
    if f["dur"] >= MIN_DUR_FOR_VAD:
        # 稳态信号：噪声、蜂鸣、空调声 —— 没有音节起伏
        if f["cv"] < CV_MIN and f["loud_minus_mid_db"] < LOUDMID_MIN:
            return False, "NO_SPEECH", NO_SPEECH_MSG, f
        if f["flatness"] > FLAT_MAX:
            return False, "NO_SPEECH", NO_SPEECH_MSG, f
    return True, "", "", f


def check_text(text, dur):
    """出模型后的闸门：挡"音频有点声音但内容全是编的"。返回 (ok, code, msg)。"""
    t = (text or "").strip()
    han = [c for c in t if "\u4e00" <= c <= "\u9fff"]
    if not han:
        return False, "NO_SPEECH", NO_SPEECH_MSG
    limit = MAX_CHAR_PER_SEC * max(dur or 0, 0.5) + RATE_SLACK
    if len(han) > limit:
        return False, "HALLUCINATION", GARBAGE_MSG
    if len(han) >= 6:
        top = max(han.count(c) for c in set(han))
        if top / len(han) > MAX_SAME_RATIO:
            return False, "HALLUCINATION", GARBAGE_MSG
        run, best = 1, 1
        for i in range(1, len(han)):
            run = run + 1 if han[i] == han[i - 1] else 1
            best = max(best, run)
        if best >= MAX_RUN:
            return False, "HALLUCINATION", GARBAGE_MSG
    return True, "", ""


def check_pair(text, ipa_detail, dur):
    """双模型交叉校验：汉字数与 IPA 音节数必须对得上。

    这是最狠的一条 —— 编出来的句子是"整句背诵"，IPA 模型却只能吐出 1 个音节，
    两者数量对不上，一眼就是假的。真实语音两路基本一致（差异主要来自合音/儿化）。
    返回 (ok, code, msg)。
    """
    ok, code, msg = check_text(text, dur)
    if not ok:
        return ok, code, msg
    han = [c for c in (text or "") if "\u4e00" <= c <= "\u9fff"]
    n_ipa = sum(1 for d in (ipa_detail or []) if (d.get("音段") or "").strip())
    if n_ipa == 0 and han:
        return False, "NO_SPEECH", NO_SPEECH_MSG
    if han:
        tol = max(2, int(0.4 * len(han)))
        if abs(n_ipa - len(han)) > tol:
            return False, "HALLUCINATION", GARBAGE_MSG
    return True, "", ""
