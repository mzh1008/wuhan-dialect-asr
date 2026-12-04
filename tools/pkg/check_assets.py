#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""检查运行所需资产是否齐备（模型 / LoRA / ffmpeg / 关键依赖）。

只是"体检"，不改任何东西。缺文件时会打印应该放到哪。
    python tools/pkg/check_assets.py
"""
from __future__ import annotations

import os
import glob
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

MODELS = [
    ("基座 Qwen3-ASR-1.7B", os.path.join(ROOT, "models", "Qwen3-ASR-1.7B"),
     ["config.json"], 4000, "*.safetensors"),      # 权重是分片文件，按通配匹配
    ("汉字 LoRA (char)", os.path.join(ROOT, "models", "loras", "char"),
     ["adapter_config.json"], 10, "adapter_model.*"),
    ("IPA LoRA (ipa)", os.path.join(ROOT, "models", "loras", "ipa"),
     ["adapter_config.json"], 10, "adapter_model.*"),
]

PY_MODULES = ["torch", "transformers", "peft", "soundfile", "librosa", "numpy"]


def dir_mb(p):
    t = 0
    for r, _, fs in os.walk(p):
        for x in fs:
            try:
                t += os.path.getsize(os.path.join(r, x))
            except OSError:
                pass
    return t / 2 ** 20


def main():
    ok = True
    print("== 模型 ==")
    for name, path, need, min_mb, weight_glob in MODELS:
        if not os.path.isdir(path):
            print("  [缺] %-22s %s" % (name, os.path.relpath(path, ROOT)))
            ok = False
            continue
        miss = [f for f in need if not os.path.exists(os.path.join(path, f))]
        if not glob.glob(os.path.join(path, weight_glob)):
            miss.append(weight_glob)
        mb = dir_mb(path)
        if miss:
            print("  [缺] %-22s 目录在，但少文件：%s" % (name, ", ".join(miss)))
            ok = False
        elif mb < min_mb:
            print("  [疑] %-22s 只有 %.1f MB（预期 ≥ %d MB）" % (name, mb, min_mb))
            ok = False
        else:
            print("  [OK] %-22s %.1f MB" % (name, mb))

    print("== 系统依赖 ==")
    for exe in ("ffmpeg", "ffprobe"):
        p = shutil.which(exe)
        if p:
            print("  [OK] %-10s %s" % (exe, p))
        else:
            print("  [缺] %-10s 不在 PATH 里（Windows 记得把 ffmpeg\\bin 加进 PATH）" % exe)
            ok = False

    print("== Python 依赖 ==")
    for m in PY_MODULES:
        try:
            __import__(m)
            print("  [OK] %s" % m)
        except Exception:
            print("  [缺] %s  → pip install -r requirements.txt" % m)
            ok = False

    print("== 数据 ==")
    for rel, desc in [("data/char_ruling.csv", "字音裁定表"),
                      ("data/test_audio", "闸门测试素材")]:
        p = os.path.join(ROOT, rel)
        print("  [%s] %s" % ("OK" if os.path.exists(p) else "缺", desc))

    print()
    print("结论：" + ("全部就绪，可以直接 start_all.ps1" if ok else "还缺东西，按上面提示补齐"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
