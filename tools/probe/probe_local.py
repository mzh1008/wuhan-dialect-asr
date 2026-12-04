# -*- coding: utf-8 -*-
"""探针：加载基座 + 注入 LoRA，确认结构和显存（T4 第一步）。

只做三件事，不跑推理：
  1. 加载 models/Qwen3-ASR-1.7B（bf16, cuda:0）
  2. 用 peft 把 target_modules 正则套上去，打印被替换的模块数与命名
  3. 把 safetensors 权重按名字映射进 adapter，报 missing / unexpected
用法：
  D:/Anaconda/envs/wh_asr/python.exe tools/probe/probe_local.py
"""
import os
import re
import sys

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下
BASE = os.path.join(ROOT, "models", "Qwen3-ASR-1.7B")
LORA = {"char": os.path.join(ROOT, "models", "loras", "char"),
        "ipa": os.path.join(ROOT, "models", "loras", "ipa")}
TARGET = r"^(thinker\.model(?=\.).*\.(gate_proj|q_proj|down_proj|up_proj|v_proj|o_proj|k_proj))$"


def gpu(tag):
    import torch
    if torch.cuda.is_available():
        used = torch.cuda.memory_allocated() / 2**30
        reserved = torch.cuda.memory_reserved() / 2**30
        print(f"[显存] {tag}: allocated {used:.2f} GB / reserved {reserved:.2f} GB", flush=True)


def main():
    import torch
    from qwen_asr import Qwen3ASRModel
    from safetensors.torch import load_file
    from peft import LoraConfig, inject_adapter_in_model

    print("=== 1. 加载基座 ===", flush=True)
    m = Qwen3ASRModel.from_pretrained(BASE, dtype=torch.bfloat16, device_map="cuda:0",
                                      max_inference_batch_size=1, max_new_tokens=256)
    model = m.model
    print("wrapper:", type(m).__name__, "| inner model:", type(model).__name__)
    print("inner dtype:", model.dtype, "| device:", m.device)
    n = sum(p.numel() for p in model.parameters())
    print(f"参数 {n/1e9:.3f} B", flush=True)
    gpu("加载后")

    print("\n=== 2. 父模块名 ===", flush=True)
    names = [k for k in model.state_dict().keys()]
    hit = [k for k in names if re.search(TARGET, k.rsplit(".", 1)[0])]
    print("命中 target 正则的权重数:", len(hit))
    for k in hit[:3]:
        print("  ", k, tuple(model.state_dict()[k].shape))
    # 打印 thinker 层级
    for attr in ["thinker", "language_model", "model"]:
        sub = getattr(model, attr, None)
        if sub is not None:
            print(f"model.{attr} -> {type(sub).__name__}")

    print("\n=== 3. 注入 LoRA（char） ===", flush=True)
    cfg = LoraConfig(r=8, lora_alpha=32, lora_dropout=0.05,
                     target_modules=TARGET, task_type="CAUSAL_LM")
    model = inject_adapter_in_model(cfg, model, adapter_name="char")
    print("注入完成；当前显存：", flush=True)
    gpu("注入后")

    # 看一个被替换模块的键名格式
    sample = None
    for name, mod in model.named_modules():
        if re.search(TARGET, name) and hasattr(mod, "lora_A"):
            sample = (name, mod)
            break
    if sample:
        nm, mod = sample
        print("样例模块:", nm, "->", type(mod).__name__)
        for k in list(mod.state_dict().keys())[:4]:
            print("   ", k, tuple(mod.state_dict()[k].shape))

    print("\n=== 4. 灌权重 ===", flush=True)
    sd = load_file(os.path.join(LORA["char"], "adapter_model.safetensors"))
    mapped = {}
    for k, v in sd.items():
        k2 = k[len("base_model.model."):] if k.startswith("base_model.model.") else k
        # ...layers.0.mlp.down_proj.lora_A.weight -> ...lora_A.char.weight
        k2 = re.sub(r"(\.lora_[AB])\.weight$", r"\1.char.weight", k2)
        mapped[k2] = v
    missing, unexpected = model.load_state_dict(mapped, strict=False)
    lora_missing = [k for k in missing if "lora_" in k]
    print(f"load_state_dict: missing {len(missing)}（其中 lora 相关 {len(lora_missing)}）, unexpected {len(unexpected)}")
    for k in lora_missing[:3]:
        print("  missing:", k)
    for k in unexpected[:3]:
        print("  unexpected:", k)
    gpu("灌权重后")
    print("\nOK")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
