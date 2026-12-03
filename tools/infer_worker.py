# -*- coding: utf-8 -*-
"""推理子进程：把模型关在一个独立进程里跑，父进程（Web）永不碰 CUDA。

为什么需要它（2026-11-28 实测）：**Windows(WDDM) 上 PyTorch 释放显存后，
驱动不会把内存还给系统** —— `torch.cuda.empty_cache()` 之后 torch 自己报 0.00 GB，
但 `nvidia-smi` 仍然显示 ~3.4 GB 被这个进程占着，**只有进程退出才会真的降下来**。
所以"空闲释放显存"只能靠杀掉这个子进程来做。

协议（stdin/stdout 各一行 JSON，UTF-8）：
  启动 → 先输出 {"ready": true, "load_ms": 5000}
  请求 → {"op": "char"|"ipa", "wav": "D:/.../a.wav"}
  应答 → {"ok": true, "value": "...", "vram_gb": 3.87} 或 {"ok": false, "code": "...", "error": "..."}
  stdin 关闭 → 退出

注意：这个进程里所有库的 print/进度条都改道到 stderr，stdout 只留 JSON，
否则父进程会被 transformers 的日志撑爆。
"""
import json
import os
import sys

REAL_OUT = sys.stdout
sys.stdout = sys.stderr          # 库的输出全部进 stderr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def main():
    from wuhan_asr import _LocalEngine

    be = _LocalEngine()
    try:
        be._ensure()
    except Exception as e:
        REAL_OUT.write(json.dumps({"ready": False,
                                   "code": getattr(e, "code", "MODEL_LOAD_FAILED"),
                                   "error": getattr(e, "msg", str(e))}, ensure_ascii=False) + "\n")
        REAL_OUT.flush()
        return 1
    REAL_OUT.write(json.dumps({"ready": True, "load_ms": be.load_ms}, ensure_ascii=False) + "\n")
    REAL_OUT.flush()

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            REAL_OUT.write(json.dumps({"ok": False, "code": "BAD_REQUEST",
                                       "error": "不是合法 JSON"}, ensure_ascii=False) + "\n")
            REAL_OUT.flush()
            continue
        op = req.get("op") or "char"
        wav = req.get("wav") or ""
        try:
            if op == "ipa":
                val = be.ipa_syllables(wav)
            else:
                val = be.transcribe(wav)[0]
            resp = {"ok": True, "value": val}
        except Exception as e:
            resp = {"ok": False, "code": getattr(e, "code", "INFER_FAILED"),
                    "error": getattr(e, "msg", str(e))}
        resp["vram_gb"] = be.vram_gb()
        REAL_OUT.write(json.dumps(resp, ensure_ascii=False) + "\n")
        REAL_OUT.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
