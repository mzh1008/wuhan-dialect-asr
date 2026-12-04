# -*- coding: utf-8 -*-
"""ctc_common 自检（纯 numpy，本机就能跑；torch 那层要在远端验）。

覆盖：
  1. 声母最长前缀匹配（tɕʰ/tsʰ/pʰ/tʰ/kʰ 不被单字符吃掉）
  2. 韵母词表抽取（别名合并、长尾剔除）
  3. mel 特征形状与数值健全性
  4. CTC 贪心解码（去 blank、去连续重复）
  5. CTC Viterbi 强制对齐：人工构造「每 token 占固定帧」的后验，检查 span 还原

用法：python tools/archive/test_ctc_utils.py
"""
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from ctc_common import (  # noqa: E402
    BLANK, ctc_viterbi_align, final_inventory, final_ok, greedy_decode, log_mel,
    log_softmax, split_syllable, unit_confidence,
)

PASS = FAIL = 0


def ck(name, cond, info=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  \u2713 {name}")
    else:
        FAIL += 1
        print(f"  \u2717 {name}  {info}")


def t_split():
    print("1. 声母拆分")
    cases = {
        "tɕʰiɛn": ("tɕʰ", "iɛn"), "tsʰən": ("tsʰ", "ən"), "pʰa": ("pʰ", "a"),
        "tʰi": ("tʰ", "i"), "kʰo": ("kʰ", "o"), "tɕi": ("tɕ", "i"),
        "tsɿ": ("ts", "ɿ"), "ɕie": ("ɕ", "ie"), "pa": ("p", "a"),
        "ta": ("t", "a"), "ka": ("k", "a"), "xo": ("x", "o"),
        "mo": ("m", "o"), "fən": ("f", "ən"), "lən": ("l", "ən"), "sɿ": ("s", "ɿ"),
        "i": ("", "i"), "iou": ("", "iou"), "uaŋ": ("", "uaŋ"), "m": ("", "m"),
    }
    for syl, want in cases.items():
        got = split_syllable(syl)
        ck(f"{syl} → {want}", got == want, f"got {got}")


def t_inventory():
    print("2. 韵母词表")
    freq = {"tɕʰiɛn": 50, "tsʰən": 40, "pa": 30, "ao1": 1, "zuo": 200, "ao": 20}
    tbl, raw = final_inventory(freq, min_count=15, alias={"ao": "au"})
    ck("au 由 ao 合并而来", "au" in tbl and "ao" not in tbl, str(tbl))
    ck("长尾 1 次的不入表", all(c >= 15 for c in tbl.values()), str(tbl))
    ck("final_ok 拒空", not final_ok("", tbl))
    ck("final_ok 拒辅音开头", not final_ok("ka", tbl))
    ck("final_ok 认成音节鼻音", final_ok("m", {"m": 1}))


def t_mel():
    print("3. mel 特征")
    fs = 16000
    t = np.arange(int(0.5 * fs)) / fs
    x = np.sin(2 * np.pi * 200 * t).astype(np.float32) * 0.3
    m = log_mel(x, fs)
    ck(f"形状 ({m.shape[0]}, {m.shape[1]})", m.shape[1] == 80 and abs(m.shape[0] - 49) <= 2, str(m.shape))
    ck("全部有限", np.isfinite(m).all())
    ck("句内归一化后均值≈0", abs(float(m.mean())) < 1e-3, f"mean={m.mean():.4f}")
    # 200 Hz 的能量应落在低频段
    prof = m.mean(axis=0)
    ck("200 Hz 能量集中在低 mel 频带", int(prof[:20].max()) >= int(prof[40:].max()), "低频应更高")


def t_greedy():
    print("4. 贪心解码")
    C = 4
    seq = [0, 1, 1, 0, 2, 0, 0, 3, 3, 3]
    logp = np.full((len(seq), C), -10.0)
    for t, k in enumerate(seq):
        logp[t, k] = 0.0
    ck("去 blank 去重复 → [1,2,3]", greedy_decode(logp) == [1, 2, 3], str(greedy_decode(logp)))


def t_align():
    print("5. CTC 强制对齐")
    # 标签 [1,2,3]，每 token 独占 4 帧，中间 1 帧 blank
    labs = [1, 2, 3]
    frames = [1] * 4 + [0, 0] + [2] * 4 + [0, 0] + [3] * 5
    C = 5
    logp = np.full((len(frames), C), -8.0)
    for t, k in enumerate(frames):
        logp[t, k] = 0.0
    logp = log_softmax(logp)
    spans = ctc_viterbi_align(logp, labs)
    ck("spans 数量 == 标签数", spans is not None and len(spans) == 3, str(spans))
    if spans:
        ck("token1 覆盖 0–4", spans[0] == (0, 4), str(spans[0]))
        ck("token2 起点不早于 token1 终点（单调）", spans[1][0] >= spans[0][1], str(spans))

    # 重复标签必须被 blank 分开，否则 skip 转移会把两个相同 token 粘在一起
    labs2 = [2, 2]
    frames2 = [2] * 3 + [0, 0] + [2] * 3
    logp2 = np.full((len(frames2), C), -8.0)
    for t, k in enumerate(frames2):
        logp2[t, k] = 0.0
    spans2 = ctc_viterbi_align(log_softmax(logp2), labs2)
    ck("重复标签被正确分开", spans2 is not None and spans2[0][1] <= spans2[1][0], str(spans2))

    conf = unit_confidence(log_softmax(logp), spans, labs)
    ck("置信度接近 1", all(c > 0.9 for c in conf), str(conf))


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    for f in (t_split, t_inventory, t_mel, t_greedy, t_align):
        f()
    print(f"\n{PASS} 通过 / {FAIL} 失败")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
