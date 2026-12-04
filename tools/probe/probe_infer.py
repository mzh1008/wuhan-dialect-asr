# -*- coding: utf-8 -*-
"""探针 2：用 PeftModel 挂两个 adapter，跑 3 条 test 音频，和既有预测比对。

用法：
  D:/Anaconda/envs/wh_asr/python.exe tools/probe/probe_infer.py [--n 3]
"""
import argparse
import json
import os
import sys
import time

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
BASE = os.path.join(ROOT, "models", "Qwen3-ASR-1.7B")
CHAR = os.path.join(ROOT, "models", "loras", "char")
IPA = os.path.join(ROOT, "models", "loras", "ipa")
WAVROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
CHARS = "〇一二三四五六七八九"


def load_ref(path):
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            o = json.loads(line)
            uid = o.get("utt_id") or o.get("name") or ""
            out[os.path.basename(uid)] = (o.get("pred") or o.get("pred_text") or "")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    args = ap.parse_args()

    import torch
    from qwen_asr import Qwen3ASRModel
    from peft import PeftModel

    t0 = time.time()
    m = Qwen3ASRModel.from_pretrained(BASE, dtype=torch.bfloat16, device_map="cuda:0",
                                      max_inference_batch_size=1, max_new_tokens=256)
    print(f"基座加载 {time.time()-t0:.1f}s", flush=True)
    t0 = time.time()
    pm = PeftModel.from_pretrained(m.model, CHAR, adapter_name="char")
    pm.load_adapter(IPA, adapter_name="ipa")
    m.model = pm
    print(f"两个 adapter 挂载 {time.time()-t0:.1f}s；adapters={list(pm.peft_config)}", flush=True)
    print("显存 allocated %.2f GB / reserved %.2f GB" % (
        torch.cuda.memory_allocated() / 2**30, torch.cuda.memory_reserved() / 2**30), flush=True)

    files = sorted(os.listdir(os.path.join(WAVROOT, "G0580")))[: args.n]
    ref_char = load_ref(os.path.join(ROOT, "outputs", "preds_1ep200.jsonl"))
    ref_ipa = load_ref(os.path.join(ROOT, "outputs", "ipa_3ep_c_732b.jsonl"))

    for fn in files:
        wav = os.path.join(WAVROOT, "G0580", fn)
        uid = fn[:-4]
        t0 = time.time()
        pm.set_adapter("char")
        r1 = m.transcribe(audio=wav)
        dt1 = time.time() - t0
        t0 = time.time()
        pm.set_adapter("ipa")
        r2 = m.transcribe(audio=wav)
        dt2 = time.time() - t0
        print("\n---", uid, f"char {dt1:.2f}s / ipa {dt2:.2f}s")
        print("  char 本机:", r1[0].text)
        print("  char 参考:", ref_char.get(uid, "(无)"))
        print("  ipa  本机:", r2[0].text)
        print("  ipa  参考:", ref_ipa.get(uid, "(无)"))
        print("  显存 peak %.2f GB" % (torch.cuda.max_memory_allocated() / 2**30))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
