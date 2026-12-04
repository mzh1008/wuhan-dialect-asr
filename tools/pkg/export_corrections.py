#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把人工作出的修正（data/uploads/**/*.fix.json）汇总成可训练格式。

用法：
    python tools/pkg/export_corrections.py                 # 导出到 data/export/
    python tools/pkg/export_corrections.py --out D:/tmp/x  # 自定义目录

产物：
    corrections.jsonl   一行一条，字段见下，供微调/评测直接读
    corrections.csv     便于人工抽查（Excel 打开不会乱码）
    summary.txt         统计：多少条、音段/调类/调值各改了多少处

一条 jsonl 记录：
    {"id","audio","wav","duration","text","mandarin","ipa",
     "syllables":[{字,音段,调类,调值,备注}],"before":{...},"changed":{...}}

约定：
- 只认 .fix.json（用户保存的修正）；.fix.reverted.json（用户回退掉的）默认跳过，
  加 --include-reverted 可以一起导出来做"负面样本"分析。
- audio 用相对项目根的路径，换机器也能对上。
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UP = os.path.join(ROOT, "data", "uploads")


def load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print("  跳过（读不了）%s: %s" % (path, e))
        return None


def ipa_of(syls):
    return " ".join((s.get("音段", "") + s.get("调值", "")) for s in syls if s.get("音段"))


def diff_of(rec):
    """统计这条记录相对模型原答案改了哪些字段。"""
    before = rec.get("before") or {}
    b_syl = before.get("syllables") or []
    a_syl = rec.get("syllables") or []
    seg = cls = tone = note = 0
    for b, a in zip(b_syl, a_syl):
        if (b.get("音段") or "") != (a.get("音段") or ""):
            seg += 1
        if (b.get("调类") or "") != (a.get("调类") or ""):
            cls += 1
        if (b.get("调值") or "") != (a.get("调值") or ""):
            tone += 1
        if (b.get("备注") or "") != (a.get("备注") or ""):
            note += 1
    return {
        "dialect": (before.get("text_dialect") or "") != (rec.get("text_dialect") or ""),
        "mandarin": (before.get("text_mandarin") or "") != (rec.get("text_mandarin") or ""),
        "seg": seg, "cls": cls, "tone": tone, "note": note,
        "syllables": len(a_syl),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "export"))
    ap.add_argument("--include-reverted", action="store_true",
                    help="把用户回退掉的（.fix.reverted.json）也算进来")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    pats = ["*.fix.json"] + (["*.fix.reverted.json"] if a.include_reverted else [])
    files = []
    for p in pats:
        files += glob.glob(os.path.join(UP, "*", p))
    files.sort()
    print("扫到 %d 个修正文件" % len(files))

    rows, bad = [], 0
    tot = {"seg": 0, "cls": 0, "tone": 0, "note": 0, "dialect": 0, "mandarin": 0}
    for f in files:
        rec = load(f)
        if not rec:
            bad += 1
            continue
        jid = rec.get("job_id") or os.path.basename(f).split(".")[0]
        day = os.path.join(UP, jid[:8])
        wav = os.path.join(day, jid + ".16k.wav")
        raw = ""
        for cand in sorted(glob.glob(os.path.join(day, jid + ".*"))):
            if not cand.endswith(".16k.wav") and not cand.endswith(".json"):
                raw = cand
                break
        syls = rec.get("syllables") or []
        d = diff_of(rec)
        for k in ("seg", "cls", "tone", "note"):
            tot[k] += d[k]
        for k in ("dialect", "mandarin"):
            tot[k] += 1 if d[k] else 0

        rows.append({
            "id": jid,
            "audio": os.path.relpath(raw, ROOT).replace("\\", "/") if raw else "",
            "wav": os.path.relpath(wav, ROOT).replace("\\", "/") if os.path.exists(wav) else "",
            "duration": rec.get("duration_sec"),
            "text": rec.get("text_dialect") or "",
            "mandarin": rec.get("text_mandarin") or "",
            "ipa": ipa_of(syls),
            "syllables": syls,
            "before": rec.get("before") or {},
            "changed": d,
            "ts": rec.get("ts"),
            "reverted": f.endswith(".reverted.json"),
        })

    stamp = time.strftime("%Y%m%d-%H%M%S")
    jl = os.path.join(a.out, "corrections.jsonl")
    with open(jl, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    cs = os.path.join(a.out, "corrections_%s.csv" % stamp)
    with open(cs, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["job_id", "时长s", "方言汉字", "普通话", "IPA",
                    "字数", "音段改动", "调类改动", "调值改动", "备注", "已回退", "音频"])
        for r in rows:
            c = r["changed"]
            w.writerow([r["id"], r["duration"], r["text"], r["mandarin"], r["ipa"],
                        c["syllables"], c["seg"], c["cls"], c["tone"], c["note"],
                        "是" if r["reverted"] else "", r["wav"] or r["audio"]])

    sm = os.path.join(a.out, "summary.txt")
    with open(sm, "w", encoding="utf-8") as fh:
        fh.write("导出时间: %s\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        fh.write("修正条数: %d（其中已回退 %d，读失败 %d）\n"
                 % (len(rows), sum(1 for r in rows if r["reverted"]), bad))
        fh.write("\n相对模型原答案的改动量：\n")
        fh.write("  方言汉字整句改动: %d 条\n" % tot["dialect"])
        fh.write("  普通话整句改动  : %d 条\n" % tot["mandarin"])
        fh.write("  音段改动        : %d 处\n" % tot["seg"])
        fh.write("  调类改动        : %d 处\n" % tot["cls"])
        fh.write("  调值改动        : %d 处\n" % tot["tone"])
        fh.write("  备注新增/改动   : %d 处\n" % tot["note"])
        fh.write("\n缺 wav 的记录（音频被清理了，训练时不能用）: %d 条\n"
                 % sum(1 for r in rows if not r["wav"]))

    print(open(sm, encoding="utf-8").read())
    print("写入：")
    for p in (jl, cs, sm):
        print("  " + p)


if __name__ == "__main__":
    main()
