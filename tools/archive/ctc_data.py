# -*- coding: utf-8 -*-
"""CTC 数据读取（**只用 numpy**，不 import torch）。

为什么单独一个文件：本机（Windows 隔离 venv）没有 torch，
但标签偏移、mel 切片这些事必须在本地就能验证 —— 否则只有上 GPU 才知道读错了。
"""
import json
import os

import numpy as np


def load_split(npz_path, key="a"):
    """读 build_ctc_data.py 的 npz → dict（mel 用 mmap，避免整份读进内存）。

    key='a' 取 Job A 的声母/韵母标签，key='b' 取 Job B 的调类标签。
    """
    z = np.load(npz_path, mmap_mode="r", allow_pickle=False)
    recs = []
    rp = npz_path.replace(".npz", "_rec.jsonl")
    if os.path.exists(rp):
        with open(rp, encoding="utf-8") as f:
            recs = [json.loads(l) for l in f if l.strip()]
    flen = np.asarray(z["flen"], dtype=np.int64)
    starts = np.zeros(len(flen) + 1, dtype=np.int64)
    np.cumsum(flen, out=starts[1:])
    return {
        "mel": z["mel"] if "mel" in z.files else None,
        "flen": flen,
        "starts": starts,
        "lab": z[f"lab_{key}"],
        "off": z[f"off_{key}"],
        "lab_a": z["lab_a"] if "lab_a" in z.files else None,
        "off_a": z["off_a"] if "off_a" in z.files else None,
        "lab_b": z["lab_b"] if "lab_b" in z.files else None,
        "off_b": z["off_b"] if "off_b" in z.files else None,
        "b_ok": z["b_ok"] if "b_ok" in z.files else None,
        "recs": recs,
    }


def mel_of(split, i):
    """第 i 条句子的 mel (T, 80)。"""
    a, b = int(split["starts"][i]), int(split["starts"][i + 1])
    return np.asarray(split["mel"][a:b])


def labels_of(split, i):
    a, b = int(split["off"][i]), int(split["off"][i + 1])
    return [int(x) for x in split["lab"][a:b]]


def edit_distance(a, b):
    """token 序列编辑距离（numpy 版，短序列够用）。"""
    n, m = len(a), len(b)
    if n == 0:
        return m
    if m == 0:
        return n
    prev = np.arange(m + 1)
    for i in range(1, n + 1):
        cur = np.empty(m + 1, dtype=np.int64)
        cur[0] = i
        ai = a[i - 1]
        for j in range(1, m + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ai != b[j - 1]))
        prev = cur
    return int(prev[m])
