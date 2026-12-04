# -*- coding: utf-8 -*-
"""生成「调型核对页」：把音频实测的 F0 曲线和规范调值摆在一起，让人用眼睛听。

为什么需要这个：
  reports/tone_contour_decision.md 里量到「阴平最高且平 3/3、去声升 3/3」，
  但**我（助手）听不到音频**，没法判断测出来的曲线跟人耳听到的是不是一回事。
  这个页面就是把这个判断交给能听的人：每句给音频 + 波形级 F0 曲线 + 逐音节文字，
  听到的和看到的对不上，就说明测量还有问题。

用法：
  python tools/archive/make_tone_qa_page.py --per-speaker 2 --out reports/调型核对页.html
  python tools/archive/make_tone_qa_page.py --speakers G0579,G0580 --per-speaker 3

页面直接引用语料目录里的 wav（相对路径），用浏览器打开就能放音，不需要联网。
"""
import argparse
import collections
import html
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from f0_contour import (  # noqa: E402
    EXPECTED_SHAPE, SHAPES, contour_points, energy_series, f0_from_file, f0_series,
    read_wav, segment_energy, voiced_span,
)
from wuhan_g2p import han_to_ipa_detail  # noqa: E402

WAV_ROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
UTTRANS = os.path.join(ROOT, "UTTRANSINFO.txt")

CLS_COLOR = {
    "阴平": "#2563eb", "阳平": "#7c3aed", "上声": "#059669",
    "去声": "#dc2626", "轻声": "#6b7280", "合音": "#b45309",
}


def load_trans(path=UTTRANS):
    out = {}
    with open(path, encoding="utf-8-sig") as f:
        next(f, None)
        for line in f:
            p = line.rstrip("\r\n").split("\t")
            if len(p) >= 5:
                out[p[1]] = (p[2], p[4])
    return out


def measure(wav_path, text, ref):
    """返回 (rows, f0, e, segs, fs)：rows 里每个音节带 T20/50/80（半音 → 后面统一转 T）。"""
    detail = han_to_ipa_detail(text)
    x, fs = read_wav(wav_path)
    e, hop = energy_series(x, fs)
    f0, _backend = f0_from_file(wav_path, x, fs)
    segs = segment_energy(e, len(detail), hop, span=voiced_span(f0, e))
    db_med = float(np.median(e)) if e.size else -60.0
    rows = []
    for (a, b), d in zip(segs, detail):
        seg_e = e[a:b]
        pts = contour_points(f0, a, b)
        r = {
            "字": d["字"], "调类": d["调类"], "调值": d["调值"],
            "dur": round((b - a) * hop, 3),
            "rel_db": round(float(np.max(seg_e) - db_med) if seg_e.size else -99, 1),
            "a": a, "b": b, "st": None,
        }
        if pts is not None:
            r["st"] = [float(v) for v in 12.0 * np.log2(pts / ref)]
        rows.append(r)
    return rows, f0, e, segs, fs, hop


def finalize(rows, lo, hi, hop):
    """半音 → 0–5 的 T 值 + 调型判定。"""
    def toT(st):
        return 5.0 * float(np.clip((st - lo) / max(hi - lo, 1e-6), 0.0, 1.0))

    for r in rows:
        if r["st"] is None:
            r.update(T=None, shape="无浊音", delta=0.0)
            continue
        T = [toT(s) for s in r["st"]]
        r["T"] = T
        r["delta"] = round(T[2] - T[0], 2)
        d, dip = T[2] - T[0], T[1] - min(T[0], T[2])
        if r["rel_db"] < -9.0 and r["dur"] < 0.14:
            r["shape"] = "弱"
        elif dip < -0.9:
            r["shape"] = "降升"
        elif d >= 1.0:
            r["shape"] = "升"
        elif d <= -1.0:
            r["shape"] = "降"
        else:
            r["shape"] = "平"
    return rows


def svg_for(rows, f0, fs, hop, dur, ref, lo, hi, w=900, h=120):
    """一条 F0 曲线 + 音节分界 + 调型底色。x=时间，y=T 值（0–5）。"""
    def toT(st):
        return 5.0 * float(np.clip((st - lo) / max(hi - lo, 1e-6), 0.0, 1.0))

    pad_l, pad_r, pad_t, pad_b = 34, 8, 8, 18
    iw, ih = w - pad_l - pad_r, h - pad_t - pad_b
    tx = lambda t: pad_l + (t / max(dur, 0.01)) * iw          # noqa: E731
    ty = lambda T: pad_t + (1 - T / 5.0) * ih                 # noqa: E731

    parts = [f'<svg viewBox="0 0 {w} {h}" class="curve" preserveAspectRatio="none">']
    # 横向网格（T=1..4）
    for k in range(1, 5):
        y = ty(k)
        parts.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{w-pad_r}" y2="{y:.1f}" '
                     f'stroke="#e5e7eb" stroke-width="1"/>')
        parts.append(f'<text x="{pad_l-6}" y="{y+3.5:.1f}" text-anchor="end" '
                     f'font-size="9" fill="#9ca3af">{k}</text>')

    # 每个音节的底色块
    for r in rows:
        x0, x1 = tx(r["a"] * hop), tx(r["b"] * hop)
        c = CLS_COLOR.get(r["调类"], "#94a3b8")
        parts.append(f'<rect x="{x0:.1f}" y="{pad_t}" width="{max(x1-x0-1,1):.1f}" '
                     f'height="{ih}" fill="{c}" opacity="0.07"/>')
        parts.append(f'<line x1="{x1:.1f}" y1="{pad_t}" x2="{x1:.1f}" y2="{pad_t+ih}" '
                     f'stroke="#e5e7eb" stroke-width="1" stroke-dasharray="2 2"/>')

    # F0 折线（按音节分段，避免跨音节连线）
    for r in rows:
        pts = []
        for i in range(r["a"], min(r["b"], len(f0))):
            v = f0[i]
            if np.isfinite(v) and v > 0:
                pts.append(f'{tx(i*hop):.1f},{ty(toT(12*np.log2(v/ref))):.1f}')
        if len(pts) >= 2:
            c = CLS_COLOR.get(r["调类"], "#94a3b8")
            parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{c}" '
                         f'stroke-width="2" stroke-linejoin="round"/>')
        # 三个采样点
        if r.get("T"):
            for frac, T in zip((0.2, 0.5, 0.8), r["T"]):
                t = (r["a"] + frac * (r["b"] - r["a"])) * hop
                parts.append(f'<circle cx="{tx(t):.1f}" cy="{ty(T):.1f}" r="2.2" '
                             f'fill="#fff" stroke="{CLS_COLOR.get(r["调类"], "#94a3b8")}" stroke-width="1.5"/>')
    parts.append("</svg>")
    return "".join(parts)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--speakers", default="", help="逗号分隔；默认全部 10 人")
    ap.add_argument("--per-speaker", type=int, default=2)
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "调型核对页.html"))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    trans = load_trans()
    spks = [s.strip() for s in a.speakers.split(",") if s.strip()] or \
           sorted(d for d in os.listdir(WAV_ROOT) if os.path.isdir(os.path.join(WAV_ROOT, d)))

    cards, stat_sum, stat_n = [], 0, 0
    per_spk = []
    for spk in spks:
        d = os.path.join(WAV_ROOT, spk)
        files = [f for f in sorted(os.listdir(d)) if f.endswith(".wav") and f in trans][: a.per_speaker]
        if not files:
            continue
        # 说话人参照：本批文件的 F0 中位
        meds = []
        for f in files:
            x, fs = read_wav(os.path.join(d, f))
            v, _ = f0_from_file(os.path.join(d, f), x, fs)
            v = v[np.isfinite(v)]
            if v.size >= 20:
                meds.append(float(np.median(v)))
        ref = float(np.median(meds)) if meds else 200.0

        allrows = []
        payload = []
        for f in files:
            _, text = trans[f]
            rows, f0, e, segs, fs, hop = measure(os.path.join(d, f), text, ref)
            y, _ = read_wav(os.path.join(d, f))
            dur = len(y) / fs
            payload.append((f, text, rows, f0, fs, hop, dur))
            allrows += [r for r in rows if r["st"]]

        # 该说话人的半音刻度（p5–p95）
        v = [r["st"][0] for r in allrows if r["st"]]
        lo, hi = (float(np.percentile(v, 5)), float(np.percentile(v, 95))) if v else (-3.0, 3.0)
        if hi <= lo:
            hi = lo + 1.0

        hit = tot = 0
        for f, text, rows, f0, fs, hop, dur in payload:
            rows = finalize(rows, lo, hi, hop)
            for r in rows:
                if r["调类"] in EXPECTED_SHAPE and r["shape"] != "无浊音":
                    tot += 1
                    hit += (r["shape"] == EXPECTED_SHAPE[r["调类"]])
            stat_sum += hit if False else 0
            cards.append((spk, f, text, rows, f0, fs, hop, dur, ref, lo, hi))
        per_spk.append((spk, hit, tot, ref))
        stat_sum += hit
        stat_n += tot
        print(f"{spk}  F0 中位 {ref:.0f} Hz  一致 {hit}/{tot} = {hit/max(tot,1):.1%}")

    # ---------------- HTML ----------------
    rows_html = []
    for spk, f, text, rows, f0, fs, hop, dur, ref, lo, hi in cards:
        svg = svg_for(rows, f0, fs, hop, dur, ref, lo, hi)
        chips = "".join(
            f'<span class="chip" style="--c:{CLS_COLOR.get(r["调类"], "#94a3b8")}">'
            f'<b>{html.escape(r["字"])}</b>'
            f'<i>{html.escape(r["调类"])}{("/" + r["调值"]) if r["调值"] else ""}</i>'
            f'<u>{r["shape"]}</u>'
            f'<s>{("%+.1f" % r["delta"]) if r.get("delta") is not None and r["shape"] != "无浊音" else "—"}</s>'
            f'</span>' for r in rows)
        rel = os.path.relpath(os.path.join(WAV_ROOT, spk, f), os.path.dirname(a.out)).replace("\\", "/")
        rows_html.append(f"""
    <section class="card">
      <header><b>{spk}</b> · {f} · {dur:.2f}s · F0 中位 {ref:.0f} Hz
        <span class="hint">规范调值（小字）vs 实测调型（大字）</span></header>
      <audio controls preload="none" src="{html.escape(rel)}"></audio>
      {svg}
      <div class="chips">{chips}</div>
    </section>""")

    sum_rows = "".join(
        f"<tr><td>{s}</td><td>{r:.0f} Hz</td><td>{h}/{t}</td><td>{h/max(t,1):.1%}</td></tr>"
        for s, h, t, r in per_spk)

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>调型核对页 · 武汉方言</title>
<style>
  :root {{ --fg:#111827; --muted:#6b7280; --line:#e5e7eb; --bg:#ffffff; --soft:#f9fafb; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:28px 32px 60px; background:var(--bg); color:var(--fg);
         font:14px/1.6 "Microsoft YaHei","PingFang SC",system-ui,sans-serif; }}
  h1 {{ font-size:20px; margin:0 0 6px; }}
  .lead {{ color:var(--muted); margin:0 0 18px; max-width:900px; }}
  table {{ border-collapse:collapse; margin:0 0 24px; font-size:13px; }}
  th,td {{ border:1px solid var(--line); padding:5px 12px; text-align:right; }}
  th {{ background:var(--soft); font-weight:600; }}
  td:first-child, th:first-child {{ text-align:left; }}
  .card {{ border:1px solid var(--line); border-radius:10px; padding:12px 14px; margin:0 0 14px;
           background:var(--bg); }}
  .card header {{ font-size:13px; color:var(--muted); margin-bottom:8px; }}
  .card header b {{ color:var(--fg); }}
  .hint {{ float:right; }}
  audio {{ width:100%; height:32px; margin-bottom:6px; }}
  svg.curve {{ width:100%; height:120px; display:block; }}
  .chips {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }}
  .chip {{ border:1px solid var(--line); border-left:3px solid var(--c); border-radius:6px;
           padding:3px 8px; display:inline-flex; gap:6px; align-items:baseline; background:var(--soft); }}
  .chip b {{ font-size:15px; }}
  .chip i {{ font-style:normal; font-size:11px; color:var(--muted); }}
  .chip u {{ text-decoration:none; font-weight:600; color:var(--c); }}
  .chip s {{ text-decoration:none; font-size:11px; color:var(--muted); }}
  .note {{ border-left:3px solid #f59e0b; background:#fffbeb; padding:10px 14px; border-radius:6px;
           max-width:900px; font-size:13px; }}
</style></head><body>
<h1>调型核对页</h1>
<p class="lead">每句：音频 + 纵轴 0–5 的实测 T 值曲线（说话人内归一化）+ 逐音节「字 / 规范调类+调值 / 实测调型 / Δ(T80−T20)」。
颜色 = 规范调类；曲线上的白点是 20/50/80% 三个采样点。<b>听到的和曲线不一致的地方，就是要修的地方。</b></p>

<div class="note"><b>怎么判：</b>阴平应<b>高而平</b>、去声应<b>上升</b>、上声应<b>下降</b>、阳平是<b>低降升</b>（最不确定，212 目前基本没测出来）。
如果某一格听起来明明是升的，曲线却是降的，多半是音节边界切错了（能量 DP 切的，没有强制对齐），不是 F0 算错。</div>

<table>
<tr><th>说话人</th><th>F0 中位</th><th>一致音节</th><th>一致率</th></tr>
{sum_rows}
<tr><th>合计</th><th>—</th><th>{stat_sum}/{stat_n}</th><th>{stat_sum/max(stat_n,1):.1%}</th></tr>
</table>
{''.join(rows_html)}
</body></html>"""

    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"\n合计一致 {stat_sum}/{stat_n} = {stat_sum/max(stat_n,1):.1%}")
    print("written", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
