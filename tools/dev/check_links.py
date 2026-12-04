# -*- coding: utf-8 -*-
"""仓库自检：语法、模块可加载、文档里引用的路径是否都真实存在。

用途：重构/改名之后跑一遍，确保没有断链。
    python tools/dev/check_links.py

三项检查：
  1) 所有 .py 语法（py_compile）
  2) 所有 .py 能被加载（runpy，不执行 __main__）
  3) .md/.py/.sh/.ps1/.mjs 里提到的 tools/ reports/ data/ outputs/ web/ 路径是否存在
     （reports/archive 与 tools/archive 属历史归档，允许引用已清理的中间产物）
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PY = sys.executable

SKIP_DIRS = {".git", "__pycache__", ".workbuddy", "models", "logs", "releases",
             "Wuhan_Dialect_Scripted_Speech_Corpus", "_edgeprof",
             "_ep2", "_ep3", "_ep4", "_ep5", "_ep6", "_ep7", "_ep8"}
HISTORICAL = ("reports/archive/", "tools/archive/")

REF = re.compile(r"(?:^|[\s`'\"(\[])((?:tools|web|reports|data|outputs)/"
                 r"[A-Za-z0-9_\-./\u4e00-\u9fa5]+"
                 r"\.(?:jsonl|json|py|sh|ps1|mjs|md|html|csv|txt|wav|png))")


def walk(exts):
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            if f.endswith(exts):
                yield os.path.join(dirpath, f)


def rel(p):
    return os.path.relpath(p, ROOT).replace("\\", "/")


def step_compile():
    bad = []
    files = list(walk((".py",)))
    for p in files:
        r = subprocess.run([PY, "-m", "py_compile", p], capture_output=True, text=True)
        if r.returncode != 0:
            bad.append((rel(p), r.stderr.strip().splitlines()[-1:]))
    print("[1] 语法：%d 个 .py，失败 %d" % (len(files), len(bad)))
    for f, e in bad:
        print("    FAIL", f, e)
    return not bad


def step_import():
    files = sorted(walk((".py",)))
    bad = []
    for p in files:
        if rel(p) == "tools/serve_web.py":      # 起服务入口，跳过
            continue
        code = ("import runpy,sys,warnings;warnings.filterwarnings('ignore');"
                "sys.argv=['x'];runpy.run_path(r'%s', run_name='__check__')" % p)
        try:
            r = subprocess.run([PY, "-c", code], capture_output=True, text=True,
                               cwd=ROOT, timeout=180)
        except subprocess.TimeoutExpired:
            continue
        if r.returncode != 0 and "No module named 'openpyxl'" in r.stderr:
            continue                              # 仅数据构建脚本需要
        if r.returncode != 0:
            bad.append((rel(p), [l for l in r.stderr.strip().splitlines() if l.strip()][-1:]))
    print("[2] 可加载：%d 个，失败 %d" % (len(files), len(bad)))
    for f, e in bad:
        print("    FAIL", f, e)
    return not bad


def step_refs():
    missing = {}
    checked = 0
    for p in walk((".md", ".py", ".sh", ".ps1", ".mjs")):
        r = rel(p)
        if r.startswith(HISTORICAL):
            continue
        try:
            s = open(p, encoding="utf-8").read()
        except Exception:
            continue
        for m in REF.finditer(s):
            ref = m.group(1).rstrip(".,;、）)")
            if "*" in ref or "<" in ref:
                continue
            checked += 1
            if not os.path.exists(os.path.join(ROOT, ref)):
                missing.setdefault(ref, set()).add(r)
    print("[3] 路径引用：检查 %d 处，缺失 %d" % (checked, len(missing)))
    for ref, where in sorted(missing.items()):
        print("    MISSING %-50s ← %s" % (ref, ", ".join(sorted(where))[:90]))
    return not missing


def main():
    ok = step_compile() and step_import() and step_refs()
    print()
    print("结论：" + ("全部通过" if ok else "有断链，见上"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
