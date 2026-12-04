# -*- coding: utf-8 -*-
"""零样本 baseline 推理：Qwen3-ASR-1.7B 直接转写，不训练。

用法（在 GPU 机器上）：
    /mnt/workspace/venv_asr/bin/python tools/run_baseline.py \
        --model /mnt/workspace/models/Qwen3-ASR-1.7B \
        --split test \
        --audio-root /mnt/workspace/wuhan/Wuhan_Dialect_Scripted_Speech_Corpus/WAV \
        --out outputs/zeroshot_test.jsonll

    # 再算分
    python tools/eval/eval_cer.py --pred outputs/zeroshot_test.jsonll

设计要点：
  · 音频路径按 speaker 重映射（jsonl 里存的是本地 Windows 绝对路径）
  · 批量 transcribe，单条失败不中断整个任务
  · 输出格式与 eval_cer.py 对齐：{"ref","pred","speaker"}，另附 language 便于观察模型判成了什么
"""
import argparse
import json
import os
import sys
import traceback

sys.stdout.reconfigure(encoding="utf-8")

REF_PREFIX = "language Chinese hubei"


def load_split(path, audio_root, limit=0):
    items = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            ref = r["messages"][1]["content"]
            if ref.startswith(REF_PREFIX):
                ref = ref[len(REF_PREFIX):]
            spk = r.get("speaker", "")
            name = os.path.basename(r["audios"][0].replace("\\", "/"))
            if audio_root:
                path_audio = os.path.join(audio_root, spk, name)
            else:
                path_audio = r["audios"][0]
            items.append({"ref": ref.strip(), "speaker": spk, "audio": path_audio, "name": name})
            if limit and len(items) >= limit:
                break
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="模型目录或 HF/魔搭 ID")
    ap.add_argument("--split", default="test", choices=["train", "dev", "test"])
    ap.add_argument("--data-dir", default="data/swift_text")
    ap.add_argument("--audio-root", default="", help="WAV 根目录（其下按说话人分文件夹）")
    ap.add_argument("--out", default="outputs/zeroshot_test.jsonll")
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条，0=全部")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--max-new-tokens", type=int, default=256)
    ap.add_argument("--language", default=None, help="强制语言，默认自动")
    ap.add_argument("--resume", action="store_true", help="跳过 out 里已有的条目")
    args = ap.parse_args()

    import torch
    from qwen_asr import Qwen3ASRModel

    src = os.path.join(args.data_dir, f"{args.split}.jsonl")
    items = load_split(src, args.audio_root, args.limit)
    print(f"载入 {len(items)} 条（{src}）", flush=True)

    done = {}
    if args.resume and os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    done[r["name"]] = r
                except Exception:
                    pass
        items = [x for x in items if x["name"] not in done]
        print(f"已完成 {len(done)} 条，待跑 {len(items)} 条", flush=True)

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)

    model = Qwen3ASRModel.from_pretrained(
        args.model,
        dtype=torch.bfloat16,
        device_map="cuda:0",
        max_inference_batch_size=args.batch_size,
        max_new_tokens=args.max_new_tokens,
    )
    print("模型已加载", flush=True)

    # 注意：resume 时 done 里的条目已经在文件里了，绝不能再写一遍（否则行数翻倍）
    mode = "a" if args.resume else "w"
    with open(args.out, mode, encoding="utf-8") as fout:
        if not args.resume:
            for r in done.values():
                fout.write(json.dumps(r, ensure_ascii=False) + "\n")

        n_ok = n_fail = 0
        for start in range(0, len(items), args.batch_size):
            batch = items[start:start + args.batch_size]
            try:
                results = model.transcribe(
                    audio=[b["audio"] for b in batch],
                    language=args.language,
                )
            except Exception:
                # 整批失败时逐条重试，定位坏文件
                results = []
                for b in batch:
                    try:
                        results.append(model.transcribe(audio=b["audio"], language=args.language)[0])
                    except Exception:
                        results.append(None)
                        print(f"[FAIL] {b['name']}\n{traceback.format_exc(limit=1)}", flush=True)

            for b, res in zip(batch, results):
                pred = (res.text if res is not None else "") or ""
                lang = getattr(res, "language", "") if res is not None else ""
                rec = {"ref": b["ref"], "pred": pred, "speaker": b["speaker"],
                       "name": b["name"], "language": lang}
                fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fout.flush()
                if res is None:
                    n_fail += 1
                else:
                    n_ok += 1

            print(f"进度 {min(start + args.batch_size, len(items))}/{len(items)}  ok={n_ok} fail={n_fail}", flush=True)

    print(f"\n完成：{args.out}  ok={n_ok} fail={n_fail}")
    print(f"下一步：python tools/eval/eval_cer.py --pred {args.out}")


if __name__ == "__main__":
    main()
