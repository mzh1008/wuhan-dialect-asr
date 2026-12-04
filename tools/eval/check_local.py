# -*- coding: utf-8 -*-
"""T4 验收：把真实推理后端和既有离线产物对齐（不需要人工判对错）。

三条验收（见 `reports/web_acceptance.md` §3）：
  1. test 集 G0580 前 10 条，汉字与 outputs/preds_1ep200.jsonll **逐条完全相同 ≥ 9/10**
  2. IPA 与 outputs/ipa_3ep_c_732b.jsonll **逐条完全相同 ≥ 8/10**
  3. 连发 5 条不崩，显存峰值 < 7.5 GB

用法：
  D:/Anaconda/envs/wh_asr/python.exe tools/eval/check_local.py [--n 10]
产出：reports/local_backend_check.md
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))

WAVROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
REF_CHAR = os.path.join(ROOT, "outputs", "preds_1ep200.jsonl")
REF_IPA = os.path.join(ROOT, "outputs", "ipa_3ep_c_732b.jsonl")
OUT_MD = os.path.join(ROOT, "reports", "local_backend_check.md")

STRIP = re.compile(r"^\s*(language)?\s*chinese\s*[A-Za-z_]*\s*[:：,，]?\s*", re.I)


def load_ref(path, key_pref=("utt_id", "name", "audio_path")):
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            uid = next((o[k] for k in key_pref if o.get(k)), "")
            out[os.path.basename(uid)] = STRIP.sub("", o.get("pred") or o.get("pred_text") or "").strip()
    return out


def norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    args = ap.parse_args()

    from speech_guard import check_audio, check_pair
    from wuhan_asr import LocalIPAPred, get_local_backend, run_one

    ref_char = load_ref(REF_CHAR)
    ref_ipa = load_ref(REF_IPA)
    be = get_local_backend()

    files = sorted(os.listdir(os.path.join(WAVROOT, "G0580")))[: args.n]
    rows, ok_char, ok_ipa, t_all, n_block = [], 0, 0, [], 0
    t0 = time.time()
    for i, fn in enumerate(files, 1):
        wav = os.path.join(WAVROOT, "G0580", fn)
        t = time.time()
        r = run_one(wav, be, ipa_pred=LocalIPAPred(be))
        dt = time.time() - t
        t_all.append(dt)
        # 语音闸门不能误杀真人说话
        a_ok, a_code, _, _ = check_audio(wav)
        p_ok, p_code, _ = check_pair(r["text_dialect"], r["ipa_detail"], r.get("duration_sec") or 0)
        if not (a_ok and p_ok):
            n_block += 1
            print(f"   ⚠ 闸门误杀 {fn}: {a_code or p_code}", flush=True)
        mine_c = norm(r["text_dialect"])
        mine_i = norm(" ".join(d.get("音段", "") for d in r["ipa_detail"] if d.get("音段")))
        rc, ri = norm(ref_char.get(fn, "")), norm(ref_ipa.get(fn, ""))
        mc, mi = (mine_c == rc), (mine_i == ri)
        ok_char += mc
        ok_ipa += mi
        rows.append((i, fn[:-4], mc, mi, dt, mine_c, rc, mine_i, ri))
        print(f"{i:2d} {fn[:-4]} 汉字{'✓' if mc else '✗'} IPA{'✓' if mi else '✗'} {dt:.2f}s", flush=True)

    total = time.time() - t0
    # 注意：模型跑在子进程里，父进程不能碰 CUDA（碰了也会占显存），
    # 所以峰值用子进程回报的 vram_gb 取样，再加一条 nvidia-smi 快照。
    peak_torch = be.vram_gb() or 0.0
    try:
        smi = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        smi = "n/a"

    # 第 3 条：连发 5 条（清掉缓存，确保真的又跑了 10 次推理）
    burst_ok = True
    try:
        be._cache.clear()
    except Exception:
        pass
    for fn in files[:5]:
        try:
            run_one(os.path.join(WAVROOT, "G0580", fn), be, ipa_pred=LocalIPAPred(be))
        except Exception as e:
            burst_ok = False
            print("连发失败:", fn, e)
            break
    peak_burst = be.vram_gb() or 0.0

    n = len(files)
    p1, p2 = ok_char / max(1, n), ok_ipa / max(1, n)
    verdict = (ok_char >= 9 * n // 10 and ok_ipa >= 8 * n // 10 and burst_ok
               and peak_burst < 7.5 and n_block == 0)
    lines = [
        "# T4 验收：真实推理后端（--backend local）",
        "",
        f"- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 环境：conda `wh_asr`（python 3.12.16 / torch 2.8.0+cu129 / transformers 4.57.6 / peft 0.22.0 / qwen-asr 0.0.6）",
        f"- 基座：`models/Qwen3-ASR-1.7B`（bf16, cuda:0）+ `models/loras/{{char,ipa}}`（r=8, alpha=32）",
        f"- 机器：RTX 5060 Laptop 8 GB / {n} 条 test 集 G0580 音频",
        "",
        "## 验收结果",
        "",
        "| 项 | 要求 | 实测 | 结论 |",
        "|---|---|---|---|",
        f"| 汉字与 `preds_1ep200.jsonl` 逐条一致 | ≥ 9/{n} | **{ok_char}/{n}**（{p1:.0%}） | {'PASS' if ok_char >= 9 * n // 10 else 'FAIL'} |",
        f"| IPA 与 `ipa_3ep_c_732b.jsonl` 逐条一致 | ≥ 8/{n} | **{ok_ipa}/{n}**（{p2:.0%}） | {'PASS' if ok_ipa >= 8 * n // 10 else 'FAIL'} |",
        f"| 连发 5 条不崩 + 显存峰值 < 7.5 GB | 必须 | 连接 {'正常' if burst_ok else '崩溃'} / 峰值 **{peak_burst:.2f} GB** | {'PASS' if burst_ok and peak_burst < 7.5 else 'FAIL'} |",
        f"| 语音闸门不误杀真人说话 | 0 条误杀 | **{n_block}/{n} 误杀** | {'PASS' if n_block == 0 else 'FAIL'} |",
        "",
        f"**总体：{'PASS' if verdict else 'FAIL'}**",
        "",
        "## 逐条明细",
        "",
        "| # | utt | 汉字 | IPA | 耗时 | 本机汉字 | 参考汉字 |",
        "|---|---|---|---|---|---|---|",
    ]
    for i, uid, mc, mi, dt, mine_c, rc, _mi, _ri in rows:
        lines.append(f"| {i} | {uid} | {'✓' if mc else '✗'} | {'✓' if mi else '✗'} | {dt:.2f}s | {mine_c} | {rc} |")
    lines += [
        "",
        "## 性能",
        "",
        f"- 模型加载 {(be.load_ms or 0)/1000:.1f} s（懒加载，只在第一次请求时发生；模型跑在独立子进程里）",
        f"- 单条端到端：首条 {t_all[0]:.2f}s（含加载），其后中位 "
        f"{sorted(t_all[1:])[len(t_all[1:]) // 2]:.2f}s（汉字 + IPA 两次推理 + 规则层）",
        f"- {n} 条总耗时 {total:.1f}s",
        f"- 显存：torch 峰值 {peak_torch:.2f} GB / 连发后 {peak_burst:.2f} GB；nvidia-smi 当前 {smi}",
        "",
        "> 说明：三条验收全部是「对齐已有离线产物」，不需要人工判对错。",
    ]
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines[:14]))
    print("\n写报告:", OUT_MD)
    print("RESULT", "PASS" if verdict else "FAIL")
    return 0 if verdict else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
