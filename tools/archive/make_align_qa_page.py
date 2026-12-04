# -*- coding: utf-8 -*-
"""生成「边界核对页」：把 CTC 对齐算出的音节边界画在能量曲线上，让人用耳朵+眼睛判。

为什么必须有人看：G2 闸门要求「边界误差中位 <40 ms」，而这是**没有真值**的指标。
脚本能给的只有代理（边界是否落在能量谷），真值只能由人听出来。
所以这一页就是 G2 的执行工具：每句给音频 + 边界刻线 + 音节字符，边听边看。

用法：
  python tools/archive/make_align_qa_page.py --align data/align/test.jsonl --n 100
  python tools/archive/make_align_qa_page.py --align data/align/test.jsonl --speakers G0580 --n 20

产出 reports/边界核对页.html（引用语料目录的 wav，本地打开即可播放，不需联网）。
"""
import argparse
import html
import json
import os
import sys

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from f0_contour import energy_series, read_wav  # noqa: E402

AUDIO_ROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")


def energy_svg(rec, wav_path, w=880, h=110):
    """能量包络 + 音节边界刻线 + 音节文字。x 轴 = 时间。"""
    x, fs = read_wav(wav_path)
    e, hop = energy_series(x, fs)
    if e.size == 0:
        return "<p>无音频</p>", 0.0
    dur = len(x) / float(fs)
    pad_l, pad_r, pad_t, pad_b = 6, 6, 26, 14
    iw, ih = w - pad_l - pad_r, h - pad_t - pad_b
    e0, e1 = float(np.percentile(e, 2)), float(np.percentile(e, 99.5))
    span = max(e1 - e0, 1e-6)

    def tx(t):
        return pad_l + (t / max(dur, 0.01)) * iw

    def ty(v):
        return pad_t + (1.0 - min(max((v - e0) / span, 0.0), 1.0)) * ih

    step = max(1, len(e) // iw * 2)
    pts = " ".join(f"{tx(i * hop):.1f},{ty(e[i]):.1f}" for i in range(0, len(e), step))
    parts = [f'<svg viewBox="0 0 {w} {h}" class="wave">',
             f'<polyline points="{pts}" fill="none" stroke="#94a3b8" stroke-width="1"/>']

    syls = rec["syllables"]
    for k, s in enumerate(syls):
        x0 = tx(s["t0"])
        parts.append(f'<line x1="{x0:.1f}" y1="{pad_t - 4}" x2="{x0:.1f}" y2="{pad_t + ih}" '
                     f'stroke="#dc2626" stroke-width="1.2"/>')
        parts.append(f'<text x="{x0 + 2:.1f}" y="14" font-size="10" fill="#111827">'
                     f'{html.escape(s["syl"])}</text>')
        parts.append(f'<text x="{x0 + 2:.1f}" y="24" font-size="8" fill="#9ca3af">'
                     f'{s["t0"]:.2f}</text>')
    parts.append("</svg>")
    return "".join(parts), dur


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--align", default=os.path.join(ROOT, "data", "align", "test.jsonl"))
    ap.add_argument("--audio-root", default=AUDIO_ROOT)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--speakers", default="")
    ap.add_argument("--out", default=os.path.join(ROOT, "reports", "边界核对页.html"))
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    recs = [json.loads(l) for l in open(a.align, encoding="utf-8") if l.strip()]
    if a.speakers:
        keep = {s.strip() for s in a.speakers.split(",") if s.strip()}
        recs = [r for r in recs if r["speaker"] in keep]
    # 跨人均匀抽：按说话人分桶轮转取
    by = {}
    for r in recs:
        by.setdefault(r["speaker"], []).append(r)
    picked, i = [], 0
    spks = sorted(by)
    while len(picked) < min(a.n, len(recs)):
        for s in spks:
            if i < len(by[s]) and len(picked) < a.n:
                picked.append(by[s][i])
        i += 1
        if i > max(len(v) for v in by.values()):
            break

    body = []
    for k, r in enumerate(picked, 1):
        wav = os.path.join(a.audio_root, r["speaker"], r["utt_id"])
        if not os.path.exists(wav):
            continue
        rel = os.path.relpath(wav, os.path.dirname(a.out)).replace("\\", "/")
        svg, dur = energy_svg(r, wav)
        meta = (f'{r["utt_id"]} ｜ {r["speaker"]} ｜ {r["n_syl"]} 音节 ｜ {dur:.2f}s ｜ '
                f'PCO {r.get("pco")} ｜ 边界能量 {r.get("bnd_dev_ms")} ms')
        body.append(
            f'<div class="card"><div class="meta">{meta}</div>'
            f'<audio controls preload="none" src="{rel}"></audio>{svg}'
            f'<div class="ask">边界对不对：<label><input type="radio" name="q{k}">对</label>'
            f'<label><input type="radio" name="q{k}">有偏移</label>'
            f'<input class="note" placeholder="第几个音节偏了 / 偏得明显吗"></div></div>')

    doc = f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>边界核对页</title><style>
body{{font:13px/1.6 -apple-system,"Segoe UI",system-ui,sans-serif;margin:24px;color:#111827;background:#fff}}
h1{{font-size:18px;margin:0 0 4px}} .hint{{color:#6b7280;margin:0 0 18px}}
.card{{border:1px solid #e5e7eb;border-radius:8px;padding:10px 12px;margin:0 0 14px}}
.meta{{font-size:12px;color:#6b7280;margin-bottom:6px}}
audio{{width:100%;height:32px;margin-bottom:4px}}
.wave{{width:100%;height:110px;display:block}}
.ask{{font-size:12px;color:#374151;margin-top:4px;display:flex;gap:12px;align-items:center}}
.note{{flex:1;border:1px solid #e5e7eb;border-radius:4px;padding:3px 6px;font-size:12px}}
</style></head><body>
<h1>音节边界核对（{len(body)} 句）</h1>
<p class="hint">红线 = CTC 强制对齐算出的音节起点，红线上的字 = 该音节。听的时候注意：
字是不是在红线之后才起音、上一个字是不是在红线前就收尾。只需回答「对 / 有偏移（第几个）」。</p>
{''.join(body)}
</body></html>"""
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"写出 {a.out}（{len(body)} 句，{len(spks)} 人）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
