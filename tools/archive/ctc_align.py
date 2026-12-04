# -*- coding: utf-8 -*-
"""强制对齐：用 Job A（CTC 声母/韵母器）给每个音节定时间边界。

为什么不能直接用 Viterbi 的 token 区间当代音节区间（2026-11-27 实测教训）：
  收敛的 CTC blank 先验极强，实测把 18 个 token 压进 228 帧里的 **18 帧**
  （每个 token 恰好 1 帧，占 20 ms）。拿这种区间去取 F0，一个音节里只有 0–9 个浊音帧，
  曲线全是噪声 —— 这才是「对齐后调型仍然判不准」的真因。
  加 blank 惩罚没用（blank 后验 ~0.9，减 3 也还是赢）。

所以改成三段式：
  1) CTC Viterbi 给出每个 **token 的锚点**（只信"在哪一帧"，不信"占多宽"）
  2) 音节中心 = 该音节首 token 与末 token 锚点的中点
  3) 相邻音节中心之间，取能量包络的**极小点**当边界（带朝中间偏置的代价，避免贴边）
  4) 句首/句尾用能量活跃段钳制，别把静音算进第一个音节

输出（data/align/<split>.jsonl，每行一句）：
  {"utt_id","speaker","n_syl","pco","syllables":[{"syl","ini","fin","t0","t1","conf","tone","tone_pred"}]}
  t0/t1 单位秒（10 ms 栅格）。

口径提醒：
  · PCO = 锚点区间内 argmax==token 的帧比例（受 1 帧区间影响，会偏低，看趋势不看绝对值）
  · 边界质量**不再**用「是否落在能量谷」自证（细化就是用能量谷做的，会循环论证）；
    真闸门是 reports/边界核对页.html 的人工判断。

用法：
  python tools/archive/ctc_align.py --ckpt output/ctc_a/best.pt --split test
  python tools/archive/ctc_align.py --ckpt output/ctc_a/best.pt --tone-ckpt output/ctc_b/best.pt --split dev
"""
import argparse
import json
import os
import sys

import numpy as np
import torch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from ctc_common import ctc_viterbi_align, unit_confidence  # noqa: E402
from ctc_model import infer_logp, load_ckpt, load_split, mel_of  # noqa: E402
from f0_contour import energy_series, f0_from_file, read_wav, voiced_span  # noqa: E402

HOP = 0.010          # 输入帧 10 ms
SUB = 2              # 模型时间降采样 → 输出帧 20 ms


def group_syllables(labels, units, ini_set):
    """单元 id 序列 → 音节分组：声母开新音节，韵母收尾，<unk> 单独成音节。"""
    groups, cur = [], []
    for u in labels:
        name = units[u]
        if name in ini_set:
            if cur:
                groups.append(cur)
            cur = [u]
        elif name == "<unk>":
            if cur:
                groups.append(cur)
            groups.append([u])
            cur = []
        else:
            cur.append(u)
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def pco_of(logp, spans, lab):
    hit = tot = 0
    for (a, b), u in zip(spans, lab):
        if b <= a:
            continue
        hit += int((logp[a:b].argmax(axis=-1) == u).sum())
        tot += b - a
    return hit / tot if tot else None


def active_span(e, drop_db=30.0, min_len=10):
    """能量活跃段（首/末帧），用来把首尾静音挡在音节外。"""
    thr = float(e.max()) - drop_db
    idx = np.where(e > thr)[0]
    if idx.size < min_len:
        return 0, len(e)
    return int(idx[0]), int(idx[-1]) + 1


def refine_syllable_spans(e, groups, spans, span_active=None, sub=SUB):
    """token 锚点 → 音节区间（10 ms 帧）。边界落在能量谷且被中心位置约束。

    span_active：语音活跃段 (a0, a1)。**必须用浊音跨度，不能用能量阈值** ——
    手机录音底噪高，能量法会把整段静音算成"有声音"，于是首音节吞掉 0.3 s 静音，
    后面每个音节整体后移，F0 全串味（2026-11-27 实测：阴平测成 122 Hz 的低音）。
    """
    T = len(e)
    centers, gi = [], 0
    for g in groups:
        s0 = spans[gi][0] * sub
        s1 = max(spans[gi + len(g) - 1][1] * sub, s0 + 1)
        centers.append((s0 + s1) // 2)
        gi += len(g)

    a0, a1 = span_active if span_active else active_span(e)
    bounds = [max(0, min(centers[0] - 3, a0))]
    for k in range(len(centers) - 1):
        lo, hi = centers[k] + 1, centers[k + 1]
        if hi <= lo:
            bounds.append(min(max(lo, hi), T - 1))
            continue
        seg = e[lo:hi]
        # 代价 = 能量（越低越好）+ 偏离区间中线（贴边太近要罚）
        w = np.abs(np.linspace(-1.0, 1.0, len(seg)))
        cost = seg / 10.0 + 1.2 * w
        bounds.append(lo + int(np.argmin(cost)))
    bounds.append(min(T, max(centers[-1] + 3, a1)))

    # 单调 + 最小宽度
    for k in range(1, len(bounds)):
        if bounds[k] < bounds[k - 1] + 2:
            bounds[k] = bounds[k - 1] + 2
    bounds[-1] = min(bounds[-1], T)
    out = []
    for k in range(len(centers)):
        a, b = bounds[k], bounds[k + 1]
        if b <= a:
            b = min(T, a + 2)
        out.append((a, b))
    return out


def tone_in_span(tlogp, a, b):
    """Job B 后验在 [a,b)（20 ms 帧）内平均 → (调类 id 1..6, 置信)。"""
    if b <= a:
        return None, 0.0
    p = np.exp(tlogp[a:b])
    mm = p.mean(axis=0)
    return int(mm[1:].argmax()) + 1, float(mm[1:].max() / max(mm[1:].sum(), 1e-9))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", required=True)
    ap.add_argument("--data", default=os.path.join(ROOT, "data", "ctc"))
    ap.add_argument("--split", default="test")
    ap.add_argument("--out", default=None)
    ap.add_argument("--tone-ckpt", default=None)
    ap.add_argument("--audio-root",
                    default=os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV"))
    ap.add_argument("--report", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--blank-penalty", type=float, default=0.0,
                    help="对齐时给 blank 减多少（实测收敛 CTC 减 3 也不改变塌缩，留作调试）")
    ap.add_argument("--min-dur", type=int, default=1, help="token 最小驻留帧数（锚点用，1 即可）")
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    out = a.out or os.path.join(ROOT, "data", "align", f"{a.split}.jsonl")
    report = a.report or os.path.join(ROOT, "reports", f"ctc_align_{a.split}.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)

    model, ck = load_ckpt(a.ckpt, a.device)
    vocab = ck["vocab"]
    units, ini_set = vocab["units"], set(vocab.get("initials", []))

    tone_model, tone_names = None, None
    if a.tone_ckpt:
        tone_model, tck = load_ckpt(a.tone_ckpt, a.device)
        tone_names = tck["vocab"]["tones"]

    sp = load_split(os.path.join(a.data, f"{a.split}.npz"), key="a")
    n = len(sp["flen"])
    idxs = [i for i in range(n) if int(sp["off"][i + 1]) > int(sp["off"][i])]
    if a.limit:
        idxs = idxs[: a.limit]
    print(f"{a.split}: {len(idxs)}/{n} 句  device={a.device}")

    recs, pcos, confs, durs = [], [], [], []
    tone_ok = tone_tot = 0
    tone_conf = []
    n_fail = n_bad = 0

    for cnt, i in enumerate(idxs):
        mel = mel_of(sp, i)
        logp = infer_logp(model, mel, a.device)
        lab = [int(x) for x in sp["lab_a"][int(sp["off_a"][i]):int(sp["off_a"][i + 1])]]
        meta0 = sp["recs"][i] if sp["recs"] else {}
        wav0 = os.path.join(a.audio_root, meta0.get("speaker", ""), meta0.get("utt_id", ""))
        if not os.path.exists(wav0):
            n_fail += 1
            continue
        x0, fs0 = read_wav(wav0)
        e0, hop0 = energy_series(x0, fs0)
        f0_0, _b0 = f0_from_file(wav0, x0, fs0)
        # 先掐掉首尾静音再对齐：模型会在起始静音里塞 token，导致整句边界整体后移
        v0, v1 = voiced_span(f0_0, e0)
        k0, k1 = max(0, v0 // SUB), min(logp.shape[0], max(v0 // SUB + 2, v1 // SUB))
        spans = ctc_viterbi_align(logp[k0:k1], lab, blank_penalty=a.blank_penalty,
                                 min_dur=a.min_dur)
        if spans is None:
            n_fail += 1
            continue
        spans = [(s + k0, e + k0) for s, e in spans]
        p = pco_of(logp, spans, lab)
        cf = unit_confidence(logp, spans, lab)
        pcos.append(p)
        confs.extend(cf)

        groups = group_syllables(lab, units, ini_set)
        meta = sp["recs"][i] if sp["recs"] else {}
        if meta and len(groups) != meta["n_syl"]:
            n_bad += 1

        e, hop, f0 = e0, hop0, f0_0
        syl_spans = refine_syllable_spans(e, groups, spans, span_active=voiced_span(f0, e))

        tlogp = infer_logp(tone_model, mel, a.device) if tone_model is not None else None
        tlab = [int(v) for v in sp["lab_b"][int(sp["off_b"][i]):int(sp["off_b"][i + 1])]]
        use_tone = tlogp is not None and len(tlab) == len(groups)

        syls, gi = [], 0
        for k, g in enumerate(groups):
            s0, s1 = spans[gi][0], spans[gi + len(g) - 1][1]
            conf = float(np.mean(cf[gi:gi + len(g)]))
            gi += len(g)
            a10, b10 = syl_spans[k]
            dur = (b10 - a10) * hop
            durs.append(dur)
            d = {
                "syl": "".join(units[u] for u in g),
                "ini": units[g[0]] if (len(g) > 1 or units[g[0]] in ini_set) else "",
                "fin": units[g[-1]],
                "t0": round(a10 * hop, 3),
                "t1": round(b10 * hop, 3),
                "dur": round(dur, 3),
                "conf": round(conf, 3),
            }
            if use_tone:
                # 池化必须用**细化后的整音节区间**，不能用 1 帧锚点：
                # 1 帧上的后验等于单帧噪声，实测把本调准确率压到 26.8%
                a2 = min(a10 // SUB, tlogp.shape[0] - 2)
                b2 = min(max(a10 // SUB + 1, b10 // SUB), tlogp.shape[0])
                pred, pc = tone_in_span(tlogp, a2, b2)
                d["tone"] = tone_names[tlab[k]]
                d["tone_pred"] = tone_names[pred] if pred else ""
                d["tone_conf"] = round(pc, 3)
                tone_tot += 1
                tone_ok += int(d["tone_pred"] == d["tone"])
                tone_conf.append(pc)
            syls.append(d)

        recs.append({"utt_id": meta.get("utt_id", ""), "speaker": meta.get("speaker", ""),
                     "n_syl": len(syls), "pco": round(p, 3) if p is not None else None,
                     "syllables": syls})
        if cnt % 100 == 0:
            print(f"  {cnt}/{len(idxs)}…", flush=True)

    with open(out, "w", encoding="utf-8") as f:
        for r in recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def med(xs):
        return float(np.median(xs)) if len(xs) else None

    pco, conf, dmed = med(pcos), med(confs), med(durs)
    n_syl = sum(r["n_syl"] for r in recs)
    ok_dur = (float(np.mean([(0.08 <= d <= 0.60) for d in durs])) if durs else None)
    tone_acc = (tone_ok / tone_tot) if tone_tot else None

    print("\n=== 对齐结果 ===")
    print(f"  句 {len(recs)}（失败 {n_fail}）音节 {n_syl}；分组数异常 {n_bad} 句")
    print(f"  PCO {pco:.3f}（1 帧锚点口径，天然偏低）  token 置信中位 {conf:.3f}" if pco else "")
    print(f"  音节时长中位 {dmed * 1000:.0f} ms；落在 80–600 ms 的比例 {ok_dur:.1%}" if dmed else "")
    if tone_acc is not None:
        print(f"  本调音节级准确率 {tone_acc:.1%}（{tone_ok}/{tone_tot}）")

    L = ["# 强制对齐结果（ctc_align.py 自动生成）\n",
         f"- 权重：`{a.ckpt}`" + (f" + `{a.tone_ckpt}`" if a.tone_ckpt else ""),
         f"- 数据：`{a.split}` → {len(recs)} 句 / {n_syl} 音节（失败 {n_fail}，分组数异常 {n_bad} 句）",
         "- 边界做法：CTC 锚点 → 音节中心 → 相邻中心之间取能量谷（不是直接拿 token 区间）\n",
         "## 指标\n",
         "| 指标 | 值 | 口径 |", "|---|---|---|",
         f"| PCO | {pco:.3f} | 锚点区间内 argmax==token 的帧比例（锚点仅 1 帧，天然偏低，看趋势） |" if pco else "| PCO | — | |",
         f"| token 置信（中位） | {conf:.3f} | token 区间平均后验 |" if conf else "",
         f"| 音节时长（中位） | {dmed * 1000:.0f} ms | 能量谷细化后的音节宽度 |" if dmed else "",
         f"| 时长 80–600 ms | {ok_dur:.1%} | 越界说明边界被静音/邻字带偏 |" if ok_dur is not None else "",
         f"| 本调音节级准确率 | {tone_acc:.1%} | B 后验在 token 区间平均后 argmax；闸门 ≥65% |" if tone_acc is not None else "",
         "\n> ⚠️ 边界质量的真闸门是人工核对页（`reports/边界核对页.html`），"
         "不是自动指标 —— 细化本身就用能量谷，自证会循环论证。\n",
         "## 抽样\n",
         "| utt | 音节 | 首音节 | 边界(s) |", "|---|---|---|---|"]
    for r in recs[:20]:
        b = " / ".join(f"{s['t1']:.2f}" for s in r["syllables"][:-1][:6])
        L.append(f"| {r['utt_id']} | {r['n_syl']} | `{r['syllables'][0]['syl']}` | {b} |")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
    print(f"\n写出 {out}\n报告 {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
