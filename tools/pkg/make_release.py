#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""打一个能提交的源码包（≤50 MB）。

模型权重、语料音频、Edge 测试 profile、用户上传的音频都不进包——这些要么太大，
要么有版权/隐私问题。打包后会在包内生成 MANIFEST.txt 和 交付说明.md，
写清楚"包里有什么、没有什么、缺的东西怎么补"。

用法：
    python tools/pkg/make_release.py                 # 生成 releases/AI_usage_dialect_src_<日期>.zip
    python tools/pkg/make_release.py --max-mb 50     # 超过上限直接报错
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
PKG_NAME = "AI_usage_dialect_src"

# 明确要进包的（目录 → 允许的扩展名，None 表示全部）
INCLUDE = {
    "tools": None,          # 脚本本体（下面会排掉 __pycache__ / cloudflared 二进制）
    "web": None,
    "reports": {".md", ".png", ".csv", ".json", ".txt"},
    "outputs": {".jsonl"},
    "data": {".csv", ".json", ".jsonl", ".wav", ".txt", ".md"},
}
INCLUDE_FILES = [
    "requirements.txt",
    "交付说明.md",
    "交付清单.md",
    "AI使用说明.md",
    "安全合规说明.md",
    "README.md",
    "现场演示脚本.md",
    "验收自查报告.md",
]

# 任何层级里命中就跳过
EXCLUDE_DIRS = {
    "__pycache__", ".git", ".idea", ".vscode", ".workbuddy",
    "cloudflared",       # 25 MB 的二进制，服务器上单独装
    "ctc",               # 240 MB 的中间产物
    "uploads",           # 用户上传的音频（隐私）
    "pdf_text",
    # ↓ 语料派生数据：转写文本来自 Magic Data 语料（仅个人非商用），
    #   不能随交付物分发，否则和 README / 安全合规说明里的声明矛盾
    "swift", "swift_norm", "swift_text", "swift_ipa_syl", "ctc_labels",
    "_ep2", "_ep3", "_ep4", "_ep5", "_ep6", "_ep7", "_edgeprof",
}
EXCLUDE_EXT = {".pyc", ".pyo", ".log", ".zip", ".tar", ".gz", ".safetensors", ".bin", ".pt", ".pth"}

# 文件名命中就跳过（本机私有配置，含口令/服务器地址/密钥路径，绝不能进交付包）
EXCLUDE_FILES = {
    "local.config.json",
    "dsw_config.toml",
    ".gitignore.tmp",
}


def want(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    if any(p in EXCLUDE_DIRS for p in parts):
        return False
    if os.path.basename(rel) in EXCLUDE_FILES:
        return False
    if os.path.splitext(rel)[1].lower() in EXCLUDE_EXT:
        return False
    top = parts[0]
    if len(parts) == 1:
        return top in INCLUDE_FILES
    exts = INCLUDE.get(top, "deny")
    if exts is None:
        return True
    if exts == "deny":
        return False
    return os.path.splitext(rel)[1].lower() in exts


def collect():
    out = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
        for f in filenames:
            rel = os.path.relpath(os.path.join(dirpath, f), ROOT)
            if want(rel):
                out.append(rel)
    return sorted(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-mb", type=float, default=50.0)
    ap.add_argument("--out", default=os.path.join(ROOT, "releases"))
    a = ap.parse_args()

    files = collect()
    total = sum(os.path.getsize(os.path.join(ROOT, f)) for f in files)
    print("待打包 %d 个文件，原始体积 %.2f MB" % (len(files), total / 2 ** 20))

    os.makedirs(a.out, exist_ok=True)
    name = "%s_%s.zip" % (PKG_NAME, time.strftime("%Y%m%d"))
    zpath = os.path.join(a.out, name)

    manifest = ["%s 打包清单  %s" % (PKG_NAME, time.strftime("%Y-%m-%d %H:%M:%S")),
                "文件数 %d，压缩前 %.2f MB" % (len(files), total / 2 ** 20), ""]
    for f in files:
        manifest.append("%9d  %s" % (os.path.getsize(os.path.join(ROOT, f)), f.replace("\\", "/")))

    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in files:
            z.write(os.path.join(ROOT, f), PKG_NAME + "/" + f.replace("\\", "/"))
        z.writestr(PKG_NAME + "/MANIFEST.txt", "\n".join(manifest))

    size = os.path.getsize(zpath) / 2 ** 20
    print("生成：%s" % zpath)
    print("压缩后：%.2f MB（上限 %.0f MB）" % (size, a.max_mb))
    if size > a.max_mb:
        print("!! 超过上限，需要再精简（先看 MANIFEST.txt 里的大文件）")
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
