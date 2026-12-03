# -*- coding: utf-8 -*-
"""CTC 声学模型（Job A 对齐器 / Job B 本调器共用一套结构）。

结构（对应 reports/并行训练方案_20261127.md §3）：
  mel(1×80×T) → Conv2d(32) → Conv2d(32, 频率×2)   时间总降采样 2×（10ms→20ms）
              → Linear → 4 层 BiGRU(256) → Linear(单元数)
约 8 M 参数 / 显存 <1 GB（bs=16 时约 2 GB），两个 Job 可以同卡并行。

为什么用 BiGRU 而不是 Transformer：5 小时数据，8 M 参数的 GRU 更稳，
且 CTC + 双向 GRU 是语音识别对齐器的经典配置（音素识别器、Kaldi chain 前的对齐器都是这套）。
"""
import os

import numpy as np
import torch
import torch.nn as nn

import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ctc_common import BLANK, collapse_ids, ctc_viterbi_align, greedy_decode  # noqa: E402,F401
from ctc_data import edit_distance, labels_of, load_split, mel_of  # noqa: E402,F401


def out_len(T):
    """输入 T 帧 mel → 模型输出帧数（必须与 forward 的 stride 一致）。

    时间方向只降采样 2×（10 ms → 20 ms）。为什么不再降到 40 ms：
    G2 闸门要求音节边界误差中位 <40 ms，输出帧本身 40 ms 时分辨率就不够，
    边界永远卡在整帧上。20 ms 是精度与速度的折中。
    """
    return (T - 1) // 2 + 1


class CTCNet(nn.Module):
    def __init__(self, n_units, n_mels=80, hidden=256, layers=4, dropout=0.1):
        super().__init__()
        self.n_mels = n_mels
        self.conv = nn.Sequential(
            nn.Conv2d(1, 32, 3, padding=1, stride=(1, 2)),
            nn.BatchNorm2d(32), nn.ReLU(inplace=True),
            nn.Conv2d(32, 32, 3, padding=1, stride=(2, 1)),
            nn.BatchNorm2d(32), nn.ReLU(inplace=True),
        )
        feat = 32 * (n_mels // 2)      # 频率只降一次（conv2 的 stride=(2,1)：H 降、W 不动）
        self.proj = nn.Linear(feat, hidden)
        self.gru = nn.GRU(hidden, hidden, num_layers=layers, batch_first=True,
                          bidirectional=True,
                          dropout=dropout if layers > 1 else 0.0)
        self.out = nn.Linear(2 * hidden, n_units)
        self.drop = nn.Dropout(dropout)

    def forward(self, mel, lengths=None):
        """mel: (B, T, F) float32 → logits (B, T//2, U)。lengths: 输入帧数（用于 pad 掩码）。"""
        x = mel.transpose(1, 2).unsqueeze(1)          # (B,1,F,T)
        x = self.conv(x)
        x = x.permute(0, 3, 1, 2).flatten(2)          # (B,T',32*F')  注意是 permute 不是 transpose
        x = self.drop(torch.relu(self.proj(x)))
        if lengths is not None:
            from torch.nn.utils.rnn import pack_padded_sequence, pad_packed_sequence
            ol = torch.tensor([out_len(int(t)) for t in lengths], dtype=torch.long)
            packed = pack_padded_sequence(x, ol.clamp(min=1), batch_first=True,
                                          enforce_sorted=False)
            x, _ = self.gru(packed)
            x, _ = pad_packed_sequence(x, batch_first=True)
        else:
            x, _ = self.gru(x)
        return self.out(x)


def save_ckpt(path, model, vocab, meta, history=None, extra=None):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    torch.save({
        "model": model.state_dict(),
        "vocab": vocab,
        "meta": meta,
        "history": history or [],
        "extra": extra or {},
    }, path)


def load_ckpt(path, device="cpu"):
    ck = torch.load(path, map_location=device, weights_only=False)
    v = ck["vocab"]
    # 单元数只能从权重本身读：tone 权重也带着完整的 vocab.json（含 units 键），
    # 按 "units" in vocab 判断会把 7 类模型建成 83 类（踩过，out.weight 尺寸不匹配）。
    n_units = int(ck["model"]["out.weight"].shape[0])
    m = CTCNet(n_units, n_mels=v.get("mel", {}).get("n_mels", 80)).to(device)
    m.load_state_dict(ck["model"])
    m.eval()
    return m, ck


@torch.no_grad()
def infer_logp(model, mel, device="cpu", mel_dtype=torch.float32):
    """单条 mel (T,F) → log_probs (T//2, U) numpy。"""
    x = torch.from_numpy(np.asarray(mel, dtype=np.float32)).unsqueeze(0).to(device)
    if device != "cpu" and mel_dtype == torch.bfloat16:
        x = x.to(torch.bfloat16)
    logits = model(x)
    return torch.log_softmax(logits[0].float(), dim=-1).cpu().numpy()
