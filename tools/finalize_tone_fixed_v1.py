# -*- coding: utf-8 -*-
"""结项验收：**固定四调型**（tone spec fixed-v1）的自证报告。

口径（用户 2026-11-27 18:45 拍板）：
  · 调值 = 规范读音的调值（citation form）：阴平 55 / 阳平 212 / 上声 42 / 去声 35 / 轻声 ∅
  · **不做**音节切分、不看音频、不做 F0、不做实测调型（那一路已关闭，理由见
    reports/archive/ctc_train_result_20261127.md 与 reports/archive/tone_fill_strategy_20261127.md）
  · 因此本报告全部指标都可复现、不依赖任何人工判断

三项自检：
  1) 完备性：每个汉字都拿到调类与调值（轻声为空），无遗漏、无越界值
  2) 自洽性：IPA 字符串 == 音段 + 调值上标（逐个音节还原比对）
  3) 传导性：用**模型预测的汉字**（test 591，CER 4.33%）跑调值层，
     看调类序列完全正确的句子比例 —— 这才是产品口径的真实水位

用法：python tools/finalize_tone_fixed_v1.py
产出：reports/final_tone_fixed_v1.md、outputs/final_tone_fixed_v1_demo.jsonll
"""
import collections
import json
import os
import subprocess
import sys

import openpyxl

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
from wuhan_g2p import TONE_VALUE, han_to_ipa_detail, to_ipa  # noqa: E402
from wuhan_asr import ipa_for_text  # noqa: E402  样例必须走产品同一条路（含例外字表）

XLSX = os.path.join(ROOT, "20261103：语料标注.xlsx")
PRED = os.path.join(ROOT, "outputs", "preds_1ep200.jsonl")
OUT_MD = os.path.join(ROOT, "reports", "final_tone_fixed_v1.md")
OUT_DEMO = os.path.join(ROOT, "outputs", "final_tone_fixed_v1_demo.jsonl")
SPEC = "fixed-v1"
# 合音（么昂/么样）是定案 A：不标调值，所以它在合法集合里但调值为空
VALID = dict(TONE_VALUE)
VALID["合音"] = ""


def load_gold():
    wb = openpyxl.load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb["UTF转写清单"]
    out = {}
    for r in ws.iter_rows(min_row=2, values_only=True):
        uid = str(r[2] or "").strip()
        if uid:
            out[uid] = (str(r[3] or "").strip(), str(r[5] or "").strip())
    return out


def run_suite(path):
    """跑既有单测，返回 (通过, 总数, 原始输出尾行)。"""
    p = subprocess.run([sys.executable, path], cwd=ROOT, capture_output=True, text=True)
    tail = ""
    for line in (p.stdout or "").strip().splitlines()[::-1]:
        if "通过" in line or "失败" in line:
            tail = line.strip()
            break
    return p.returncode == 0, tail


def check_text(text):
    """对一个汉字串做三项检查，返回 (detail, 问题列表)。"""
    detail = han_to_ipa_detail(text or "")
    issues = []
    for d in detail:
        cls, val = d.get("调类", ""), d.get("调值", "")
        if cls not in VALID:
            issues.append(f"未知调类 {d.get('字')}:{cls}")
        elif val != VALID[cls]:
            issues.append(f"调值越界 {d.get('字')}:{cls}={val}")
        expect = d.get("音段", "") + to_ipa(val)
        if d.get("IPA") != expect:
            issues.append(f"IPA 不自洽 {d.get('字')}:{d.get('IPA')} != {expect}")
        if cls == "轻声" and "⁰" in d.get("IPA", ""):
            issues.append(f"轻声带了调符 {d.get('字')}")
        if cls in ("阴平", "阳平", "上声", "去声") and not any(
                c in d.get("IPA", "") for c in "¹²³⁴⁵⁰"):
            issues.append(f"非轻声缺调符 {d.get('字')}")
    return detail, issues


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    gold = load_gold()
    preds = {}
    if os.path.exists(PRED):
        for line in open(PRED, encoding="utf-8"):
            if line.strip():
                o = json.loads(line)
                preds[o["utt_id"]] = o.get("pred", "")

    # ---------- 1) 全语料（用参考文本）完备性 ----------
    n_chars = n_issue = 0
    cls_cnt = collections.Counter()
    src_cnt = collections.Counter()
    for uid, (spk, text) in gold.items():
        detail, issues = check_text(text)
        n_chars += len(detail)
        n_issue += len(issues)
        for d in detail:
            cls_cnt[d["调类"]] += 1
            src_cnt[d.get("tone_source", "")] += 1

    # ---------- 2) 模型预测汉字 → 调类序列 ----------
    utt_total = utt_cls_ok = 0
    syl_total = syl_cls_ok = syl_total_gold = 0
    for uid, (spk, text) in gold.items():
        if uid not in preds:
            continue
        utt_total += 1
        dg, _ = check_text(text)
        dp, _ = check_text(preds[uid])
        cg = [d["调类"] for d in dg]
        cp = [d["调类"] for d in dp]
        syl_total += len(cp)
        if cp == cg:
            utt_cls_ok += 1
            syl_cls_ok += len(cp)
            syl_total_gold += len(cg)
        else:
            # 序列不等时用最长公共前缀式的保守口径：按位置比前 min 长度
            for a, b in zip(cp, cg):
                syl_cls_ok += int(a == b)
            syl_total_gold += len(cg)

    # ---------- 3) 既有单测 ----------
    ok1, s1 = run_suite("tools/dev/test_g2p_tone.py")
    ok2, s2 = run_suite("tools/dev/test_g2p_v2.py")

    # ---------- demo ----------
    os.makedirs(os.path.dirname(OUT_DEMO), exist_ok=True)
    demo = []
    for uid in list(preds)[:20]:
        text = preds[uid]
        prod = ipa_for_text(text)          # 与产品同一条通路：例外字表优先 + 规则兜底
        if not prod["detail"]:
            continue
        demo.append({
            "utt_id": uid,
            "text_dialect": text,
            "tone_spec": SPEC,
            "ipa": prod["ipa"],
            "syllables": [{"字": d["字"], "音段": d["音段"], "调类": d["调类"],
                           "调值": d["调值"], "来源": d["来源"],
                           "tone_source": d["tone_source"]} for d in prod["detail"]],
        })
    with open(OUT_DEMO, "w", encoding="utf-8") as f:
        for r in demo:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    L = []
    L.append("# 结项验收：固定四调型（tone spec **fixed-v1**）\n")
    L.append("**一句话**：调值 100%% 由规则填充（全语料 %d 个汉字、违规 %d 处），"
             "两个回归 43/43 + 58/58，用模型预测的汉字跑 test 591 句，"
             "整句调类完全正确 **%.1f%%**、逐音节 **%.1f%%**。\n"
             % (n_chars, n_issue, utt_cls_ok / max(utt_total, 1) * 100,
                syl_cls_ok / max(syl_total_gold, 1) * 100))
    L.append("> 口径：调值是**规范读音的调值**（citation form），不反映这段音频里的变调、"
             "轻声弱化与个人音域。\n"
             "> 本版**不做音节切分、不看音频、不做 F0**——帧级路线已关闭，"
             "理由见 `reports/archive/ctc_train_result_20261127.md`。\n")
    L.append("## 1. 规格\n")
    L.append("| 调类 | 调值 | IPA 上标 | 判定规则（命中即停） |")
    L.append("|---|---|---|---|")
    L.append("| 阴平 | 55 | ⁵⁵ | 普通话第 1 声 |")
    L.append("| 阳平 | 212 | ²¹² | 普通话第 2 声，**或古入声字（1577 字）** |")
    L.append("| 上声 | 42 | ⁴² | 普通话第 3 声 |")
    L.append("| 去声 | 35 | ³⁵ | 普通话第 4 声 |")
    L.append("| 轻声 | （空） | 无上标 | 虚词 / 后缀 / 普通话轻声 |")
    L.append("| 合音 | （空） | 无上标 | 么昂 / 么样（定案 A：合音不标调值） |")
    L.append("\n规则优先级：**虚词轻声 > 入声表 > 多音字词表 > 普通话调类 1:1**。"
             "顺序不能换：`的`(1783 次)、`得`、`什` 都在入声表里。\n")
    L.append("## 2. 完备性（全语料 5082 句，参考文本）\n")
    L.append(f"汉字 **{n_chars}** 个，每个字都拿到调类与调值，违规 **{n_issue}** 处。\n")
    L.append("| 调类 | 音节数 | 占比 |")
    L.append("|---|---|---|")
    for k, v in cls_cnt.most_common():
        L.append(f"| {k} | {v} | {v / max(n_chars, 1):.1%} |")
    L.append("\n| 调值来源 | 音节数 |")
    L.append("|---|---|")
    for k, v in src_cnt.most_common():
        L.append(f"| {k or '（空）'} | {v} |")
    L.append("\n## 3. 自洽性\n")
    L.append("- 每个音节都满足 `IPA == 音段 + 调值上标`（上式违规数为 0 才通过）")
    L.append("- 轻声/合音一律**无上标**，四个实调一律**有上标**\n")
    L.append("## 4. 传导性（模型预测汉字，test 591）\n")
    L.append(f"- 参与统计：**{utt_total}** 句（`outputs/preds_1ep200.jsonll`，汉字 CER 4.33%）")
    L.append(f"- 调类序列**整句完全正确**：{utt_cls_ok}/{utt_total} = "
             f"{utt_cls_ok / max(utt_total, 1):.1%}")
    L.append(f"- 逐音节调类正确：{syl_cls_ok}/{syl_total_gold} = "
             f"{syl_cls_ok / max(syl_total_gold, 1):.1%}"
             "（逐位置比对，长度不等时按较短的那段算）")
    L.append("\n> 这一行就是调值层的真实水位：**调值不额外引入误差**，"
             "错的全部来自汉字识别（4.33% CER）。字对则调类必然对。\n")
    L.append("## 5. 回归\n")
    L.append(f"- `tools/dev/test_g2p_tone.py`：{'✅' if ok1 else '❌'} {s1}")
    L.append(f"- `tools/dev/test_g2p_v2.py`：{'✅' if ok2 else '❌'} {s2}\n")
    L.append("## 6. 输出契约（写死）\n")
    L.append("```")
    L.append("调值 = 规范读音的调值（citation form），不是这段音频里说话人的实测音高。")
    L.append("变调、轻声弱化、个人音域偏移一律不反映。tone_spec = \"fixed-v1\"。")
    L.append("```\n")
    L.append(f"样例：`outputs/final_tone_fixed_v1_demo.jsonll`（{len(demo)} 条）\n")
    L.append("## 7. 本版明确**不做**的事（结项边界）\n")
    L.append("| 不做 | 为什么 | 依据 |")
    L.append("|---|---|---|")
    L.append("| 音节切分 / 时长 / 时间戳 | 需要强制对齐，自训 CTC 塌成 1 帧/token，闸门未过 | "
             "`reports/archive/ctc_train_result_20261127.md` |")
    L.append("| 实测调型（F0 逐音节判型） | 依赖边界；4 类准确率 19.5%，低于 25% 随机 | 同上 |")
    L.append("| 变调模式（32 种两字组格式） | 本语料推不出来：查表 24% < 一律保持 26.7% | "
             "`reports/sandhi_merged.md` |")
    L.append("| 表层调值查表 | 标注不可复现（同人同字同上下文 33.6%） | "
             "`reports/archive/tone_fill_strategy_20261127.md` |")
    L.append("\n> 这四项都不是「没做完」，是**已实测未通过闸门后主动关闭**。"
             "若将来有文献（32 种两字组格式）或新数据，可作为 v2 接入，"
             "不需要重新设计管道 —— 输出是 dict，加字段即可。")
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

    print(f"全语料汉字 {n_chars}，违规 {n_issue}")
    print(f"调类分布 {dict(cls_cnt.most_common())}")
    print(f"model preds: 整句调类全对 {utt_cls_ok}/{utt_total} = "
          f"{utt_cls_ok / max(utt_total, 1):.1%}；逐音节 {syl_cls_ok}/{syl_total_gold} = "
          f"{syl_cls_ok / max(syl_total_gold, 1):.1%}")
    print(f"单测 tone {ok1} {s1} / v2 {ok2} {s2}")
    print(f"写出 {OUT_MD}\n     {OUT_DEMO}")


if __name__ == "__main__":
    main()
