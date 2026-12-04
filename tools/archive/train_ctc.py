# -*- coding: utf-8 -*-
"""CTC 训练器：--task align（声母/韵母，给强制对齐用）或 --task tone（6 调类）。

两个 Job 结构相同、只是词表和标签不同，共用这一个脚本（两份 .sh 只是薄封装）。
并行方式：两个进程各自 nohup，各自 <1.5 GB 显存，A10 24G 完全够。

用法（远端）：
  bash tools/archive/train_ctc_align.sh
  bash tools/archive/train_ctc_tone.sh
  PY=/mnt/workspace/venv_lf/bin/python bash tools/archive/train_ctc_align.sh --max-steps 20   # dry-run

本机（无 torch）跑不了；脚本本身只依赖 numpy + torch。
"""
import argparse
import json
import math
import os
import sys
import time

import numpy as np
import torch
import torch.nn as nn

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # 同目录的兄弟模块
sys.path.insert(0, os.path.join(ROOT, "tools"))   # 运行时模块仍在 tools/ 根下

from ctc_common import BLANK  # noqa: E402
from ctc_model import (  # noqa: E402
    CTCNet, edit_distance, labels_of, load_split, mel_of, out_len, save_ckpt,
)


def make_batches(n, flen, lens, bs, shuffle, seed=0):
    """长度分桶的批：把相近长度的句子放一起，减少 padding 浪费。

    先按长度排序，再在 bs*10 的窗口内打乱 —— 既省显存又不至于每轮顺序完全一样。
    """
    order = list(range(n))
    rng = np.random.RandomState(seed)
    if shuffle:
        # 窗口内打乱
        win = bs * 10
        chunks = [order[i:i + win] for i in range(0, n, win)]
        out = []
        for ch in chunks:
            ch = sorted(ch, key=lambda i: flen[i])
            jitter = [(flen[i] + rng.randint(0, 8), i) for i in ch]
            jitter.sort()
            out.extend([i for _, i in jitter])
        order = out
    else:
        order = sorted(order, key=lambda i: flen[i])
    return [order[i:i + bs] for i in range(0, len(order), bs)]


def collate(split, idxs):
    mels = [mel_of(split, i).astype(np.float32) for i in idxs]
    labs = [labels_of(split, i) for i in idxs]
    flen = [m.shape[0] for m in mels]
    T = max(flen)
    F = mels[0].shape[1]
    x = np.zeros((len(mels), T, F), dtype=np.float32)
    for k, m in enumerate(mels):
        x[k, :m.shape[0]] = m
    return torch.from_numpy(x), torch.tensor(flen), labs


@torch.no_grad()
def evaluate(model, split, idxs, bs, device, amp=True):
    model.eval()
    loss_fn = nn.CTCLoss(blank=BLANK, zero_infinity=True)
    tot_loss, n_tok, n_err, n_exact, n_pos_ok, n_pos_tot = 0.0, 0, 0, 0, 0, 0
    for b in make_batches(len(idxs), split["flen"][idxs], None, bs, shuffle=False):
        sel = [idxs[i] for i in b]
        x, flen, labs = collate(split, sel)
        x = x.to(device)
        with torch.autocast("cuda", dtype=torch.bfloat16, enabled=(amp and device != "cpu")):
            logits = model(x, flen)
        logp = torch.log_softmax(logits.float(), dim=-1)
        ol = torch.tensor([min(logp.shape[1], out_len(int(t))) for t in flen],
                          dtype=torch.long)
        tgt = torch.tensor([t for lab in labs for t in lab], dtype=torch.long)
        tl = torch.tensor([len(lab) for lab in labs], dtype=torch.long)
        if len(tgt) == 0:
            continue
        loss = loss_fn(logp.transpose(0, 1), tgt, ol, tl)
        tot_loss += float(loss) * len(labs)
        np_logp = logp.cpu().numpy()
        for k, lab in enumerate(labs):
            T = int(ol[k])
            pred = _greedy(np_logp[k, :T])
            n_err += edit_distance(pred, lab)
            n_tok += len(lab)
            n_exact += int(pred == lab)
            if len(pred) == len(lab):
                n_pos_ok += sum(int(a == b) for a, b in zip(pred, lab))
                n_pos_tot += len(lab)
    model.train()
    n_utt = max(len(idxs), 1)
    return {
        "loss": tot_loss / n_utt,
        "uer": n_err / max(n_tok, 1),
        "seq_acc": n_exact / n_utt,
        "pos_acc": (n_pos_ok / n_pos_tot) if n_pos_tot else None,
        "pos_cov": n_pos_tot / max(n_tok, 1),
    }


def _greedy(row):
    best = row.argmax(axis=-1)
    out, prev = [], -1
    for b in best:
        b = int(b)
        if b != prev and b != BLANK:
            out.append(b)
        prev = b
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", choices=["align", "tone"], required=True)
    ap.add_argument("--data", default=os.path.join(ROOT, "data", "ctc"))
    ap.add_argument("--out", default=None)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--bs", type=int, default=16)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--hidden", type=int, default=256)
    ap.add_argument("--layers", type=int, default=4)
    ap.add_argument("--dropout", type=float, default=0.1)
    ap.add_argument("--max-steps", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="只用前 N 条（dry-run 用）")
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--no-amp", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--patience", type=int, default=8)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    torch.manual_seed(a.seed)
    np.random.seed(a.seed)
    out = a.out or os.path.join(ROOT, "output", f"ctc_{'a' if a.task == 'align' else 'b'}")
    os.makedirs(out, exist_ok=True)

    key = "a" if a.task == "align" else "b"
    vocab = json.load(open(os.path.join(a.data, "vocab.json"), encoding="utf-8"))
    n_units = len(vocab["units"] if key == "a" else vocab["tones"])

    tr = load_split(os.path.join(a.data, "train.npz"), key=key)
    dv = load_split(os.path.join(a.data, "dev.npz"), key=key)
    if tr["mel"] is None:
        raise SystemExit("[FAIL] npz 里没有 mel：先用 tools/archive/build_ctc_data.py（不带 --no-mel）")

    def usable(split, limit=0):
        idx = [i for i in range(len(split["flen"])) if int(split["off"][i + 1]) > int(split["off"][i])]
        if split["b_ok"] is not None:
            idx = [i for i in idx if bool(split["b_ok"][i])]
        if limit:
            idx = idx[:limit]
        return idx

    tr_idx = usable(tr, a.limit)
    dv_idx = usable(dv, a.limit)
    print(f"task={a.task}  单元 {n_units}  train {len(tr_idx)}  dev {len(dv_idx)}  device={a.device}")
    print(f"输出 {out}")

    model = CTCNet(n_units, n_mels=80, hidden=a.hidden, layers=a.layers,
                   dropout=a.dropout).to(a.device)
    n_par = sum(p.numel() for p in model.parameters()) / 1e6
    print(f"参数 {n_par:.2f} M")

    opt = torch.optim.AdamW(model.parameters(), lr=a.lr, weight_decay=1e-4)
    steps_per_epoch = math.ceil(len(tr_idx) / a.bs)
    total = a.max_steps or steps_per_epoch * a.epochs
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=a.lr, total_steps=max(total, 1),
                                               pct_start=0.15)
    loss_fn = nn.CTCLoss(blank=BLANK, zero_infinity=True)

    hist, best, bad_epochs, gstep = [], 1e9, 0, 0
    t0 = time.time()
    for ep in range(1, a.epochs + 1):
        model.train()
        run, nb = 0.0, 0
        batches = make_batches(len(tr_idx), tr["flen"][tr_idx], None, a.bs, True, seed=a.seed + ep)
        for b in batches:
            sel = [tr_idx[i] for i in b]
            x, flen, labs = collate(tr, sel)
            x = x.to(a.device)
            with torch.autocast("cuda", dtype=torch.bfloat16,
                                enabled=(not a.no_amp and a.device != "cpu")):
                logits = model(x, flen)
            logp = torch.log_softmax(logits.float(), dim=-1)
            ol = torch.tensor([min(logp.shape[1], out_len(int(t))) for t in flen],
                              dtype=torch.long)
            tgt = torch.tensor([t for lab in labs for t in lab], dtype=torch.long)
            tl = torch.tensor([len(lab) for lab in labs], dtype=torch.long)
            if len(tgt) == 0:
                continue
            loss = loss_fn(logp.transpose(0, 1), tgt, ol, tl)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
            opt.step()
            if gstep < total - 1:
                sched.step()
            gstep += 1
            run += float(loss)
            nb += 1
            if gstep % 20 == 0:
                print(f"  ep{ep} step{gstep}/{total} loss {run / max(nb, 1):.3f} "
                      f"({time.time() - t0:.0f}s)", flush=True)
            if a.max_steps and gstep >= a.max_steps:
                break

        ev = evaluate(model, dv, dv_idx, a.bs, a.device, amp=not a.no_amp)
        rec = {"epoch": ep, "step": gstep, "train_loss": run / max(nb, 1), **ev}
        hist.append(rec)
        print(f"[ep{ep}] train {rec['train_loss']:.3f} | dev loss {ev['loss']:.3f} "
              f"UER {ev['uer']:.4f} seq {ev['seq_acc']:.3f} "
              f"pos {('%.3f' % ev['pos_acc']) if ev['pos_acc'] is not None else '—'} "
              f"| {time.time() - t0:.0f}s", flush=True)
        save_ckpt(os.path.join(out, "last.pt"), model, vocab,
                  {"task": a.task, "units": n_units, "args": vars(a)}, hist)
        if ev["loss"] < best:
            best, bad_epochs = ev["loss"], 0
            save_ckpt(os.path.join(out, "best.pt"), model, vocab,
                      {"task": a.task, "units": n_units, "args": vars(a)}, hist,
                      extra={"best_epoch": ep, "best_dev": ev})
        else:
            bad_epochs += 1
        json.dump(hist, open(os.path.join(out, "history.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=1)
        if a.max_steps and gstep >= a.max_steps:
            print("[stop] 达到 max-steps")
            break
        if bad_epochs >= a.patience:
            print(f"[stop] dev loss 连续 {a.patience} 轮不降")
            break

    print(f"[DONE] {time.time() - t0:.0f}s  best dev loss {best:.4f}")
    print(f"  权重 {os.path.join(out, 'best.pt')}")


if __name__ == "__main__":
    sys.exit(main())
