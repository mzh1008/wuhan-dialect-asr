# -*- coding: utf-8 -*-
"""平水韵入声字表 -> data/ru_sheng.csv（繁体转简体，去重）。

输入：项目根目录 `平水韵入声字表.xlsx`（sheet「入声字表」，1805 条）
输出：`data/ru_sheng.csv` —— 列：简体, 繁体, 韵部名称, 韵目

用途：wuhan_g2p.py 的 T2（古入声一律归阳平 212）。
注意：本脚本只读 xlsx，不写回；输出是派生层，可随时重建。
"""
import csv
import os
import sys

import openpyxl
from opencc import OpenCC

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
SRC = os.path.join(ROOT, "平水韵入声字表.xlsx")
OUT = os.path.join(ROOT, "data", "ru_sheng.csv")

def is_han(ch: str) -> bool:
    """基本区 + 扩展 A/B…（入声表里 30 余个生僻字会被转成扩展区字符，保留但不影响语料）。"""
    o = ord(ch)
    return 0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF or 0x20000 <= o <= 0x3134F


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    cc = OpenCC("t2s")
    wb = openpyxl.load_workbook(SRC, data_only=True)
    ws = wb["入声字表"]

    rows, seen = [], {}
    n_raw = 0
    for r in ws.iter_rows(min_row=2, values_only=True):
        if not r or not r[4]:
            continue
        n_raw += 1
        trad = str(r[4]).strip()
        yun_name = str(r[2]).strip() if r[2] else ""
        yun = str(r[3]).strip() if r[3] else ""
        simp = cc.convert(trad)
        # 只保留转换后仍是单个汉字的条目
        if len(simp) != 1 or not is_han(simp):
            continue
        if simp in seen:
            # 同一字跨韵部重复出现，保留首见
            continue
        seen[simp] = True
        rows.append({"简体": simp, "繁体": trad, "韵部名称": yun_name, "韵目": yun})

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["简体", "繁体", "韵部名称", "韵目"])
        w.writeheader()
        w.writerows(rows)

    dup = n_raw - len(rows)
    print(f"xlsx 原始条目 : {n_raw}")
    print(f"去重+转简后   : {len(rows)}   （丢弃/重复 {dup}）")
    print(f"输出           : {OUT}")
    # 抽样自检
    probe = ["白", "黑", "学", "十", "百", "出", "国", "的", "得", "什", "石"]
    got = {r["简体"] for r in rows}
    for p in probe:
        print(f"  {p}: {'在表内' if p in got else '不在表内'}")


if __name__ == "__main__":
    main()
