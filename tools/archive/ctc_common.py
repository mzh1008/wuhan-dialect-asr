# -*- coding: utf-8 -*-
"""CTC 两条线共用的纯 numpy 工具：音节拆解、mel 特征、CTC 解码/对齐。

为什么单独一层：
  · 拆解与 mel 不需要 torch —— 本机（Windows，隔离 venv）只有 numpy，
    写完能立刻跑 G1 拆解验收，不必等 GPU 实例开机；
  · CTC 的 Viterbi 强制对齐、贪心解码也用 numpy 手写，配 tools/archive/test_ctc_utils.py 自检，
    避免「训练脚本只有上了 GPU 才知道对不对」。

单位定义（Job A，~60 类）：
  每个**音节** = 声母 token（可省，零声母不加）+ 韵母 token。
  声母 16 个（v2-1 已定 n/l 合流、r→l，所以没有 n/ʐ）+ 零声母；韵母 ~45 个。
  CTC 只吃序列顺序，所以「声母+韵母」这种内部结构对 CTC 是透明的，
  boundary 由 ctc_align.py 在还原音节时用「韵母结束」当边界。
"""
import re

import numpy as np

FS = 16000
N_FFT = 512
WIN = 400          # 25 ms
HOP = 160          # 10 ms
N_MELS = 80
BLANK = 0

# ---------------------------------------------------------------- 拆分音表
# 声母：必须按长度降序试，否则 tɕʰ 会被 t 吃掉、tsʰ 会被 t 吃掉
INITIALS = ["tɕʰ", "tsʰ", "pʰ", "tʰ", "kʰ", "tɕ", "ts", "ɕ", "p", "t", "k",
            "x", "m", "f", "l", "s"]

# 韵母白名单：只收语料里 ≥15 次的写法（自动从数据统计得来，见 build_ctc_data.py 报告）。
# 长尾（多为粘连 token、漏空格、噪声符号）不进词表 —— 它们会污染 CTC 目标。
VOWELS = set("aeiouyɛɤɯɿəɚ")
CODA = set("nŋ")
# 成音节鼻音（呣 m / 嗯 n / 嗯 ŋ 一类真音节，零声母）
SYLLABIC = {"m", "n", "ŋ"}


def split_syllable(syl):
    """'tɕʰiɛn' -> ('tɕʰ', 'iɛn')；'i' -> ('', 'i')；拆不出来返回 None。

    只做一件确定的事：**最长前缀匹配声母**，剩下的全算韵母。
    合法性与否交给 final_ok() 判，别在这里塞规则 —— 否则错在哪儿看不出来。
    """
    for ini in INITIALS:                      # INITIALS 已按长度降序
        if syl.startswith(ini) and len(syl) > len(ini):
            return ini, syl[len(ini):]
    return "", syl


def final_ok(fin, whitelist):
    """韵母是否在词表内；另外做一条结构检查（首字符必须是元音或成音节鼻音）。"""
    if not fin:
        return False
    if fin in SYLLABIC:
        return fin in whitelist
    if fin[0] not in VOWELS:
        return False
    return fin in whitelist


def final_inventory(syl_freq, min_count=15, alias=None):
    """从音节频次表里推韵母词表（只保留下限以上的）。

    为什么不直接写死：我们改过一次音系（uo→o、儿化 ɚ），写死会和标签脱节。
    但也不全信数据 —— 长尾全是噪声（见报告里的 rejected 列表），必须有下限。
    alias：纯记法变体归一（ao→au 之类），不影响音位对立。
    """
    alias = alias or {}
    cnt = {}
    for s, n in syl_freq.items():
        ini, fin = split_syllable(s)
        if not fin:
            continue
        fin = alias.get(fin, fin)
        if fin[0] not in VOWELS and fin not in SYLLABIC:
            continue
        cnt[fin] = cnt.get(fin, 0) + n
    return {f: c for f, c in cnt.items() if c >= min_count}, cnt


# ---------------------------------------------------------------- mel 特征
def mel_filterbank(n_mels=N_MELS, n_fft=N_FFT, fs=FS, fmin=20.0, fmax=7600.0):
    """HTK mel 三角滤波器组（n_mels, n_fft//2+1）。手写，不依赖 librosa。"""
    def hz2mel(f):
        return 2595.0 * np.log10(1.0 + f / 700.0)

    def mel2hz(m):
        return 700.0 * (10.0 ** (m / 2595.0) - 1.0)

    m_lo, m_hi = hz2mel(fmin), hz2mel(fmax)
    mpts = np.linspace(m_lo, m_hi, n_mels + 2)
    hz = mel2hz(mpts)
    bins = np.floor((n_fft + 1) * hz / fs).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(n_mels):
        a, b, c = bins[m], bins[m + 1], bins[m + 2]
        if b == a:
            b = a + 1
        if c <= b:
            c = b + 1
        for k in range(a, min(b, fb.shape[1])):
            fb[m, k] = (k - a) / float(b - a)
        for k in range(b, min(c, fb.shape[1])):
            fb[m, k] = (c - k) / float(c - b)
    return fb


_FB = None


def log_mel(x, fs=FS, cmvn=True):
    """波形（float32, [-1,1]）→ (T, 80) float32 log-mel，帧移 10 ms。

    cmvn：句内均值方差归一化。必须做（手机录音电平差异很大，
    不做的话模型先学「这句话录得响不响」）。
    """
    global _FB
    if _FB is None:
        _FB = mel_filterbank()
    x = np.asarray(x, dtype=np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if len(x) < WIN:
        x = np.pad(x, (0, WIN - len(x)))
    n = 1 + (len(x) - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    fr = x[idx] * np.hanning(WIN).astype(np.float32)[None, :]
    sp = np.abs(np.fft.rfft(fr, N_FFT, axis=1)) ** 2
    mel = sp @ _FB.T
    out = np.log(np.maximum(mel, 1e-10)).astype(np.float32)
    if cmvn and out.shape[0] > 1:
        # 用 float64 算均值方差：float32 下个别频带方差≈0（恒为 log 下限），
        # 相减会产生舍入残差，归一化后被放大成假的非零均值（实测 0.17）。
        # sd 地板给 1e-3：零方差频带（>fmax 的空滤波器）归零，不放大噪声。
        o64 = out.astype(np.float64)
        mu = o64.mean(axis=0, keepdims=True)
        sd = o64.std(axis=0, keepdims=True) + 1e-3
        out = ((o64 - mu) / sd).astype(np.float32)
    return out


# ---------------------------------------------------------------- CTC 数学
def log_softmax(logits, axis=-1):
    z = logits - logits.max(axis=axis, keepdims=True)
    return z - np.log(np.exp(z).sum(axis=axis, keepdims=True))


def greedy_decode(logp, blank=BLANK):
    """(T, C) log 概率 → token id 序列（去 blank、去连续重复）。"""
    best = logp.argmax(axis=-1)
    out, prev = [], -1
    for b in best:
        b = int(b)
        if b != prev and b != blank:
            out.append(b)
        prev = b
    return out


def collapse_ids(ids, blank=BLANK):
    out, prev = [], -1
    for b in ids:
        b = int(b)
        if b != prev and b != blank:
            out.append(b)
        prev = b
    return out


def ctc_viterbi_align(logp, labels, blank=BLANK, blank_penalty=0.0, min_dur=0):
    """CTC 强制对齐：给定 (T,C) log 概率与已知标签序列，求单调最优帧分配。

    返回 spans: list[(start, end)]，与 labels 等长，end 为开区间（帧下标，0 基）。
    标准 CTC 拓扑：S = 2L+1 个状态，blank 在偶数位；s→s（停留）、s→s+1、
    以及 s→s+2（跳过中间 blank，仅当 labels[k] != labels[k-1] 时允许）。

    blank_penalty：从 blank 的对数概率里减掉这个量。收敛的 CTC blank 先验极强，
                  不加惩罚会把每个 token 压成 1 帧（实测 18 token / 228 帧）。
    min_dur：token 最小驻留帧数（20 ms/帧，2 → 40 ms），对齐后再兜一次。
    """
    T = logp.shape[0]
    L = len(labels)
    if L == 0:
        return []
    if blank_penalty:
        logp = logp.copy()
        logp[:, blank] -= blank_penalty
    S = 2 * L + 1

    ext = np.full(S, blank, dtype=np.int64)
    ext[1::2] = np.asarray(labels, dtype=np.int64)

    NEG = -1e30
    dp = np.full((T, S), NEG, dtype=np.float64)
    bp = np.zeros((T, S), dtype=np.int8)

    dp[0, 0] = logp[0, blank]
    if S > 1:
        dp[0, 1] = logp[0, ext[1]]

    for t in range(1, T):
        prev = dp[t - 1]
        stay = prev
        step1 = np.concatenate([[NEG], prev[:-1]])
        step2 = np.full(S, NEG)
        if S > 2:
            cand = prev[:-2]
            allow = np.ones(S - 2, dtype=bool)
            # 允许 s-2 -> s 的条件：ext[s] != blank 且 ext[s] != ext[s-2]
            allow = (ext[2:] != blank) & (ext[2:] != ext[:-2])
            cand = np.where(allow, cand, NEG)
            step2[2:] = cand
        stack = np.stack([stay, step1, step2])
        k = stack.argmax(axis=0)
        dp[t] = stack[k, np.arange(S)] + logp[t, ext]
        bp[t] = k.astype(np.int8)

    # 收尾：末状态只能是 S-1 或 S-2
    if S == 1:
        s = 0
    else:
        s = S - 1 if dp[T - 1, S - 1] >= dp[T - 1, S - 2] else S - 2
    if not np.isfinite(dp[T - 1, s]):
        return None

    path = np.zeros(T, dtype=np.int64)
    for t in range(T - 1, -1, -1):
        path[t] = s
        if t:
            s -= int(bp[t, s])

    spans = []
    for k in range(L):
        st = 2 * k + 1
        fr = np.where(path == st)[0]
        if fr.size == 0:
            # 该 token 没有任何帧（极短/被并掉）→ 给一个零宽 span，落在这里说明对齐可疑
            near = np.where(path >= st)[0]
            p = int(near[0]) if near.size else T - 1
            spans.append((p, p))
        else:
            spans.append((int(fr[0]), int(fr[-1]) + 1))
    return expand_min_dur(spans, labels, T, min_dur, path)


def expand_min_dur(spans, labels, T, min_dur, path=None):
    """把过窄的 token 区间撑到 min_dur 帧，保持单调不重叠。

    为什么必须做：CTC 收敛后 blank 先验极强，实测把每个 token 压成 **1 帧**
    （228 帧里 18 个 token 只占 18 帧），音节边界就退化成"每 20 ms 一格"，
    后面拿边界去取 F0 只能取到 0–9 个浊音帧 —— 2026-11-27 就是这样翻车的。
    这不是 bug，是 CTC 的典型塌缩，对策之一就是最小驻留时长（手册 §8 也写了）。
    """
    if not min_dur or not spans:
        return spans
    out = [list(s) for s in spans]
    for i, s in enumerate(out):
        want = min_dur
        cur = s[1] - s[0]
        if cur >= want:
            continue
        need = want - cur
        left_lim = out[i - 1][1] if i > 0 else 0
        right_lim = out[i + 1][0] if i + 1 < len(out) else T
        add_l = min(need // 2 + need % 2, max(0, s[0] - left_lim))
        s[0] -= add_l
        need -= add_l
        add_r = min(need, max(0, right_lim - s[1]))
        s[1] += add_r
    return [tuple(s) for s in out]


def unit_confidence(logp, spans, labels):
    """每个 span 上「该 token」的平均后验 → 对齐置信度（0–1）。"""
    out = []
    for (a, b), lab in zip(spans, labels):
        if b <= a:
            out.append(0.0)
            continue
        out.append(float(np.exp(logp[a:b, lab]).mean()))
    return out


# ---------------------------------------------------------------- 杂项
HANZI = re.compile(r"[\u4e00-\u9fff]")


def syllables_of(text):
    return HANZI.findall(text or "")
