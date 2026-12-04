# -*- coding: utf-8 -*-
"""A5：音节级 IPA 评测（双轨）。

两条口径（见 `reports/定案_20261126_四项记音.md`）：
  · 折叠后音节准确率 —— 看「听得对不对」：两侧都折叠拼写变体再比
  · 严格一致率       —— 看「符号写得对不对」：原样字符串比较

外加一条「变体容忍」口径：同一字上语料里出现过的两种写法互算对
（`data/ipa_syl_variants.csv`，对应「21 条红字冻结成多合法变体、评测全收」）。

用法：
  python tools/eval/eval_ipa.py --pred outputs/ipa_v1_test.jsonll                 # 默认 test 集
  python tools/eval/eval_ipa.py --selftest                                       # 自检：pred=ref
  python tools/eval/eval_ipa.py --pred x.jsonl --split dev --out reports/archive/ipa_v1_result.md
"""
import argparse
import csv
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from build_fold_map import fold  # noqa: E402

SYLDIR = os.path.join(ROOT, "data", "swift_ipa_syl")
VARIANT_CSV = os.path.join(ROOT, "data", "ipa_syl_variants.csv")


def norm_prefix(text):
    """LoRA 有时会把 `language Chinese hubei` 当正文吐出来，先剥掉。"""
    t = (text or "").strip()
    if t.lower().startswith("language "):
        parts = t.split()
        # "language Chinese hubei ..." → 去掉前三个 token
        if len(parts) >= 3:
            t = " ".join(parts[3:])
    return t


def toks(text):
    return [s for s in norm_prefix(text).split() if s]


def load_ref(split):
    path = os.path.join(SYLDIR, f"{split}.jsonl")
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            out[o["utt_id"]] = toks(o["messages"][1]["content"])
    return out


def load_pred(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            uid = o.get("utt_id") or o.get("name") or o.get("id")
            txt = o.get("pred") or o.get("pred_text") or o.get("text") or ""
            if uid:
                out[uid] = toks(txt)
    return out


def load_variants():
    pairs = set()
    if not os.path.exists(VARIANT_CSV):
        return pairs
    with open(VARIANT_CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            a, b = r["音节A"], r["音节B"]
            pairs.add((a, b))
            pairs.add((b, a))
    return pairs


def align(ref, hyp):
    """把 hyp 对齐到 ref（Levenshtein），返回 [(ref项 or None, hyp项 or None)]。"""
    n, m = len(ref), len(hyp)
    # dp[i][j] = (cost, ops) —— 标准编辑距离，平局优先 匹配 > 替换 > 删除 > 插入
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    bt = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0] = i
        bt[i][0] = "del"
    for j in range(1, m + 1):
        dp[0][j] = j
        bt[0][j] = "ins"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            same = ref[i - 1] == hyp[j - 1]
            sub = dp[i - 1][j - 1] + (0 if same else 1)
            dele = dp[i - 1][j] + 1
            ins = dp[i][j - 1] + 1
            best = min(sub, dele, ins)
            dp[i][j] = best
            if same and sub == best:
                bt[i][j] = "eq"
            elif sub == best:
                bt[i][j] = "sub"
            elif dele == best:
                bt[i][j] = "del"
            else:
                bt[i][j] = "ins"
    out = []
    i, j = n, m
    while i > 0 or j > 0:
        op = bt[i][j]
        if op == "eq" or op == "sub":
            out.append((ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif op == "del":
            out.append((ref[i - 1], None))
            i -= 1
        else:
            out.append((None, hyp[j - 1]))
            j -= 1
    return list(reversed(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pred", help="含 utt_id/pred 的 jsonl")
    ap.add_argument("--split", default="test")
    ap.add_argument("--out", default="")
    ap.add_argument("--selftest", action="store_true", help="pred=ref，验证评测脚本本身")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    ref = load_ref(args.split)
    if args.selftest:
        pred = dict(ref)
        print("【自检模式】pred = ref，三条口径都应 100%")
    else:
        if not args.pred:
            ap.error("要么给 --pred，要么用 --selftest")
        pred = load_pred(args.pred)

    variants = load_variants()
    fcache = {}

    def f(s):
        if s not in fcache:
            fcache[s] = fold(s)[0]
        return fcache[s]

    stat = {k: 0 for k in ("n_ref", "strict", "folded", "variant", "sub", "ins", "del")}
    sent_strict = sent_folded = sent_variant = 0
    n_sent = 0
    missing = []
    cases = []

    for uid, ref_t in ref.items():
        hyp_t = pred.get(uid)
        if hyp_t is None:
            missing.append(uid)
            continue
        n_sent += 1
        stat["n_ref"] += len(ref_t)
        pairs = align(ref_t, hyp_t)
        s_strict = s_fold = s_var = True
        for r, h in pairs:
            if r is None:
                stat["ins"] += 1
                s_strict = s_fold = s_var = False
                continue
            if h is None:
                stat["del"] += 1
                s_strict = s_fold = s_var = False
                continue
            if r == h:
                stat["strict"] += 1
                stat["folded"] += 1
                stat["variant"] += 1
                continue
            s_strict = False
            stat["sub"] += 1
            if f(r) == f(h):
                stat["folded"] += 1
                stat["variant"] += 1
                s_fold = False
            elif (r, h) in variants:
                stat["variant"] += 1
                s_fold = s_var = False
            else:
                s_fold = s_var = False
        sent_strict += s_strict
        sent_folded += s_fold
        sent_variant += s_var
        if not s_var and len(cases) < 20:
            cases.append((uid, " ".join(ref_t), " ".join(hyp_t)))

    n = max(stat["n_ref"], 1)
    per = (stat["sub"] + stat["ins"] + stat["del"]) / n
    lines = []
    lines.append(f"# IPA 音节级评测（{args.split}）\n")
    lines.append(f"- 评测句数 **{n_sent}** / 参考句数 {len(ref)}"
                 + (f"，缺预测 {len(missing)} 句" if missing else ""))
    lines.append(f"- 参考音节数 **{stat['n_ref']}**")
    lines.append("")
    lines.append("| 口径 | 音节准确率 | 句级完全一致 |")
    lines.append("|---|---|---|")
    lines.append(f"| **折叠后**（听得对不对） | **{stat['folded']/n:.2%}** | {sent_folded/max(n_sent,1):.2%} |")
    lines.append(f"| 严格一致（符号写得对不对） | {stat['strict']/n:.2%} | {sent_strict/max(n_sent,1):.2%} |")
    lines.append(f"| 变体容忍（+ 多合法变体） | {stat['variant']/n:.2%} | {sent_variant/max(n_sent,1):.2%} |")
    lines.append("")
    lines.append(f"- 音节 PER（错/替/漏/多）= **{per:.2%}**"
                 f"（替换 {stat['sub']}、漏读 {stat['del']}、多读 {stat['ins']}）")
    lines.append("")
    if cases:
        lines.append("## 错误样例（前 10）")
        lines.append("")
        lines.append("| utt | 参考 | 预测 |")
        lines.append("|---|---|---|")
        for uid, r, h in cases[:10]:
            lines.append(f"| {uid} | `{r}` | `{h}` |")
        lines.append("")

    text = "\n".join(lines)
    print(text)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"→ 写入 {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
