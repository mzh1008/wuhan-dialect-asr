# -*- coding: utf-8 -*-
"""武汉方言 AI 转写平台 · 端到端管道（整合层）

一条音频 → 三样输出：
  ① 武汉方言汉字     （ASR 模型，后端可插拔）
  ② 普通话对照文本   （方言对照层，规则，见 dialect_norm.py）
  ③ IPA             （音段：例外字表优先 + 规则兜底；声调：字→调类→固定调值）

设计要点：
  · ASR 后端可插拔。模型没训好时用 mock / jsonl 也能把整条管道跑通、做演示。
  · IPA 的声调不从音频学：调类由"字"推（普通话调类 + 古入声归阳平），
    调值固定 55/212/42/35（tone_spec=fixed-v1，见 reports/final_tone_fixed_v1.md）。
    不做音节切分/实测调型——帧级路线已关闭。
  · 每个字段都带 provenance（来源），便于排查。

用法：
  python tools/wuhan_asr.py --audio WAV/G0006/G0006_1_S0301.wav
  python tools/wuhan_asr.py --demo 12                 # 批量抽 12 条出报告
  python tools/wuhan_asr.py --audio x.wav --pred p.jsonl   # 用模型预测结果
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import subprocess
import threading
import time
import wave

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)

from dialect_norm import normalize as norm_mandarin          # noqa: E402
from ipa_norm import SUP                                      # noqa: E402
from wuhan_g2p import han_to_ipa_detail, to_ipa                # noqa: E402

HANZI = re.compile(r"[\u4e00-\u9fff]")

# 已知合音：这两个汉字在语料中常被记为「一个」音节（152/274 行）。
# 目前按字拆分输出，并给出提示；等《标注规范 v2》定了合音调值后再合并。
LIAISON = {"么昂": "maŋ"}


# ------------------------------------------------------------------ 资源
def load_exceptions(path=None):
    """读入例外字表（字 → 音段），来自 reports/char_exception.csv。

    两层修正，缺一不可：
      1. 过一遍 v2 折叠 —— 表是从标注统计的**旧写法**（人 ʐən / 水 ʂuei），
         不折叠会把 A1 之前的符号吐回来（实测踩过：人 → ʐən）。
      2. 用 `data/char_ruling.csv` 的 40 条人工裁定覆盖 —— 那张表里的"众数读音"
         有 71% 已被裁定推翻（有 io→iou、人 ʐən→lən、何 xɤ→xo），
         不覆盖等于把废弃的多数票又请回生成通路。
    """
    path = path or os.path.join(ROOT, "reports", "char_exception.csv")
    out = {}
    if os.path.exists(path):
        from build_fold_map import fold

        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if r.get("建议入例外表") == "是" and r.get("众数读音"):
                    out[r["字"]] = fold(r["众数读音"])[0]

    ruling = os.path.join(ROOT, "data", "char_ruling.csv")
    if os.path.exists(ruling):
        with open(ruling, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                ch = (r.get("字") or "").strip()
                val = (r.get("采纳") or "").strip()
                if len(ch) == 1 and val:
                    out[ch] = val          # 人工裁定优先

    # 「了」同字两读：裁定取 liau（动词/了解），但助词「了」标注多写 la。
    # 逐字套用会让「他来了」变成 lai liau。宁可交给规则层（pypinyin 能分辨），
    # 从例外表里摘掉。A3 建数据集时也是同样处理（RULING_SKIP）。
    out.pop("了", None)
    return out


EXC = load_exceptions()


# ------------------------------------------------------------------ IPA 层
def _levenshtein_pairs(a, b):
    """把序列 b 对齐到 a，返回**下标对** [(i 或 -1, j 或 -1)]。

    返回下标而不是元素值，因为两侧都可能有重复项（比如连续两个 "ti"），
    用值回查会串位。
    """
    n, m = len(a), len(b)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    bt = [[None] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        dp[i][0], bt[i][0] = i, "del"
    for j in range(1, m + 1):
        dp[0][j], bt[0][j] = j, "ins"
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            same = a[i - 1] == b[j - 1]
            sub = dp[i - 1][j - 1] + (0 if same else 1)
            dele = dp[i - 1][j] + 1
            ins = dp[i][j - 1] + 1
            best = min(sub, dele, ins)
            dp[i][j] = best
            bt[i][j] = "eq" if (same and sub == best) else ("sub" if sub == best else ("del" if dele == best else "ins"))
    out, i, j = [], n, m
    while i > 0 or j > 0:
        op = bt[i][j]
        if op in ("eq", "sub"):
            out.append((i - 1, j - 1))
            i, j = i - 1, j - 1
        elif op == "del":
            out.append((i - 1, -1))
            i -= 1
        else:
            out.append((-1, j - 1))
            j -= 1
    return list(reversed(out))


def _edit_distance(a, b):
    n, m = len(a), len(b)
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (0 if a[i - 1] == b[j - 1] else 1))
        prev = cur
    return prev[m]


def _rule_variants(text):
    """给出规则侧的两种音节序列：合并版（么昂→1 个 / 花儿→xuaɚ）与拆开版。

    为什么两种都要：标注里这两个词本身就时合时分（么昂 274 行里只有 157 行合音），
    模型学出来也会时合时分。只提供一种，另一种就会被误报成「漏读/多读」。
    儿化同理：标注有人写 xua ɚ（两音节），有人写 xua˞（一音节）。
    """
    fused = han_to_ipa_detail(text) if text else []
    plain = []
    for d in fused:
        if d.get("合音"):
            # 拆回逐字（用 _apply_overrides 重新取每字的规则读音）
            for ch in d["字"]:
                sub = han_to_ipa_detail(ch)
                if sub:
                    plain.append(sub[0])
        elif d.get("儿化"):
            # 拆成「母音节 + 儿 ɯ」：母音节去掉韵尾 ɚ
            prev = dict(d)
            seg = prev["音段"]
            prev["音段"] = seg[:-1] if seg.endswith("ɚ") else seg
            prev["字"] = prev["字"][:-1]
            prev.pop("儿化", None)
            prev["IPA"] = prev["音段"] + to_ipa(prev["调值"])
            plain.append(prev)
            er = han_to_ipa_detail("儿")
            if er:
                plain.append(er[0])
        else:
            plain.append(d)
    return fused, plain


def ipa_from_model(text, syllables):
    """主通路：**音段来自音频模型**，声调由规则从汉字补。

    text       : ①方言汉字（同一条音频的 ASR 结果）
    syllables  : 模型吐出的音节序列（无声调），如 ["pɤ","tɕin","ti",...]

    设计约束（HANDOFF §0.5.5）：
      · 音段一律用模型的，规则/字表**不覆盖**（字表只在完全没有模型时才兜底）
      · 声调是「字的属性」，按字对齐后补上去；模型多读/漏读的音节不补调
      · 合音词有「合/分」两种合法读法，两种规则序列都试，取编辑距离小的那个
    """
    fused, plain = _rule_variants(text)
    cands = [fused] + ([plain] if len(plain) != len(fused) else [])
    rules = min(cands, key=lambda seq: _edit_distance([r["音段"] for r in seq], syllables))
    segs = [r["音段"] for r in rules]
    pairs = _levenshtein_pairs(segs, syllables)

    detail, n_tone = [], 0
    for i, j in pairs:
        if j < 0:
            r = rules[i]
            # 模型漏读：只在 detail 里留痕，不输出音节
            detail.append({"字": r["字"], "音段": "", "调类": r["调类"], "调值": r["调值"],
                           "IPA": "", "来源": "模型漏读", "tone_source": ""})
            continue
        if i < 0:
            # 模型多读：没有对应的字，因此无从取调
            detail.append({"字": "", "音段": syllables[j], "调类": "", "调值": "",
                           "IPA": syllables[j], "来源": "模型（无对应字）", "tone_source": ""})
            continue
        r = rules[i]
        n_tone += 1
        item = {
            "字": r["字"], "音段": syllables[j], "调类": r["调类"], "调值": r["调值"],
            "IPA": syllables[j] + to_ipa(r["调值"]),
            "来源": "模型音段+规则调值", "tone_source": r["tone_source"],
        }
        if r.get("合音"):
            item["合音"] = True       # 溯源标记要一路带下去，否则「合音词按字拆分」会误报
        detail.append(item)

    warn = []
    extra = [d for d in detail if d["来源"] == "模型（无对应字）"]
    lost = [d for d in detail if d["来源"] == "模型漏读"]
    if extra:
        warn.append(f"模型多读 {len(extra)} 个音节（无对应汉字，未标调）：{' '.join(d['音段'] for d in extra[:5])}")
    if lost:
        warn.append(f"模型漏读 {len(lost)} 个音节：{''.join(d['字'] for d in lost[:8])}")
    split_liaison = [k for k in LIAISON if k in text and not any(
        d.get("合音") and d["字"] == k for d in detail)]
    if split_liaison:
        warn.append(f"合音词按字拆分：{'、'.join(split_liaison)}（标注里多记为单音节；"
                    f"本次模型与规则都按音节读，未合音）")
    return {
        "ipa": " ".join(d["IPA"] for d in detail if d["IPA"]),
        "detail": detail,
        "warnings": warn,
        "source": "model",
        "tone_covered": n_tone,
    }


def ipa_for_text(text, use_exception=True):
    """兜底通路：汉字 → IPA（规则 + 例外字表）。

    ⚠️ 这条路**不看音频**。只在没有模型音段时才走，
    输出里会带 warning 标明「IPA 为规则生成」。
    """
    detail = []
    for d in han_to_ipa_detail(text):
        ch, seg, cls, val = d["字"], d["音段"], d["调类"], d["调值"]
        src = "规则"
        if use_exception and ch in EXC:
            seg = EXC[ch]
            src = "例外表"
        syl = seg + to_ipa(val)
        detail.append(
            {"字": ch, "音段": seg, "调类": cls, "调值": val, "IPA": syl,
             "来源": src, "tone_source": d["tone_source"]}
        )
    warn = []
    for k, v in LIAISON.items():
        if k in text:
            warn.append(f"合音：{k} → [{v}]（规则层已合音，见 ipa_detail 中「合音」条目）")
    return {"ipa": " ".join(d["IPA"] for d in detail), "detail": detail, "warnings": warn}


# ------------------------------------------------------------------ ASR 后端
class MockBackend:
    """演示用：直接返回原始语料的参考文本（不等于模型能力，仅用于打通管道）。"""

    name = "mock"

    def __init__(self, corpus=None):
        corpus = corpus or os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus")
        self.ref = {}
        with open(os.path.join(corpus, "UTTRANSINFO.txt"), encoding="utf-8") as f:
            for r in csv.DictReader(f, delimiter="\t"):
                self.ref[r["UTTRANS_ID"]] = r["TRANSCRIPTION"]

    def transcribe(self, wav_path):
        uid = os.path.basename(wav_path)
        return self.ref.get(uid, ""), {"backend": "mock", "note": "参考文本，不是模型输出"}


class JsonlBackend:
    """用外部推理脚本产出的预测结果（每行 {utt_id, pred}）。"""

    name = "jsonl"

    def __init__(self, path):
        self.pred = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                uid = o.get("utt_id") or o.get("audio_path") or ""
                self.pred[os.path.basename(uid)] = o.get("pred_text", o.get("pred", ""))

    def transcribe(self, wav_path):
        return self.pred.get(os.path.basename(wav_path), ""), {"backend": "jsonl"}


class IPAPred:
    """模型吐出的音节序列（每行 {utt_id|name, pred}），无声调。

    与 JsonlBackend 分开：一条音频要两个模型结果（汉字 + IPA），
    分别由两个后端提供，互不依赖。
    """

    def __init__(self, path):
        self.pred = {}
        self.path = path
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                o = json.loads(line)
                uid = o.get("utt_id") or o.get("name") or o.get("audio_path") or ""
                txt = o.get("pred") or o.get("pred_text") or ""
                txt = re.sub(r"^\s*(language)?\s*chinese\s*[A-Za-z_]*\s*[:：,，]?\s*", "", txt, flags=re.I)
                self.pred[os.path.basename(uid)] = [s for s in txt.split() if s]

    def get(self, wav_path):
        return self.pred.get(os.path.basename(wav_path))


# ------------------------------------------------------------------ 管道
def duration_of(path):
    try:
        with wave.open(path, "rb") as w:
            return round(w.getnframes() / w.getframerate(), 2)
    except Exception:
        return None


def measure_tone(wav_path, text):
    """③b：从**音频实测**每音节调型（确定性，不训模型）。

    与 ③ 的关系：③ 的调值是「这个字该怎么念」（规范，从字推），
    这里是「这段音频实际怎么念」。两者并列输出，谁也不覆盖谁。

    依赖 numpy + tools/f0_contour.py；缺依赖时返回 error，不影响主输出。
    """
    try:
        import numpy as np
        import f0_contour as fc
    except Exception as e:  # 缺 numpy / 模块时的降级
        return {"error": f"F0 模块不可用（{e}）；请用带 numpy 的 python 运行", "syllables": []}

    detail = han_to_ipa_detail(text)
    if not detail:
        return {"error": "没有可用汉字", "syllables": []}

    try:
        x, fs = fc.read_wav(wav_path)
        f0 = fc.f0_series(x, fs)
        v = f0[np.isfinite(f0)]
        ref = float(np.median(v)) if v.size >= 20 else 200.0
        rows = fc.measure_file(wav_path, text, detail, ref)
        fc.finalize(rows, -3.0, 3.0)      # 单文件：本句 ±3 半音当刻度（句内可比，跨句不可比）
    except Exception as e:
        return {"error": f"测量失败：{e}", "syllables": []}

    out = []
    for r in rows:
        out.append({
            "字": r["字"], "调类": r["调类"], "调值": r["调值"],
            "实测调型": r.get("shape"),
            "T": [r.get("T20"), r.get("T50"), r.get("T80")],
            "时长": r["dur"], "相对音量": r["rel_db"],
        })
    return {
        "f0_median_hz": round(ref, 1),
        "scale": "本句 F0 中位 ±3 半音 → T 0–5（句内可比）",
        "syllables": out,
        "note": "实测调型反映表层实现（含变调/轻声弱化），与 ③ 的规范调值不是同一口径；"
                "音节边界目前由能量 DP 估计，未做强制对齐，边界可能偏 1–2 个音节。",
    }


def run_one(wav_path, backend, use_exception=True, norm_mode="C", ipa_pred=None,
            tone_measured=False):
    text, meta = backend.transcribe(wav_path)
    text = (text or "").strip()
    if text.startswith("language Chinese"):
        # ⚠️ 这里只能用 [A-Za-z]：Python 的 \w 含汉字，模型输出
        # "language Chinese hubei北京的旧书市场" 时 \w* 会把 "hubei北京…" 全吃掉 → 文本变空。
        text = re.sub(r"^language Chinese\s*[A-Za-z_]*\s*", "", text).strip()

    mand = norm_mandarin(text, mode=norm_mode) if text else {"普通话": "", "改动": [], "有信息损失的改动数": 0}

    # ③ IPA：优先用音频模型的音段（+ 规则补调值）；没有模型结果才退回纯规则
    syls = ipa_pred.get(wav_path) if ipa_pred else None
    if syls:
        ipa = ipa_from_model(text, syls)
    else:
        ipa = ipa_for_text(text, use_exception) if text else {"ipa": "", "detail": []}
        ipa["source"] = "rule"
        ipa.setdefault("warnings", []).append("IPA 由规则生成（无音频模型结果，音段不看音频）")

    warn = list(ipa.get("warnings", []))
    if not text:
        warn.append("ASR 未返回文本")
    if HANZI.search(text) is None and text:
        warn.append("返回文本不含汉字")

    res = {
        "audio": os.path.basename(wav_path),
        "speaker": os.path.basename(os.path.dirname(wav_path)),
        "duration_sec": duration_of(wav_path),
        "text_dialect": text,
        "text_mandarin": mand["普通话"],
        "mandarin_changes": mand["改动"],
        "mandarin_mode": norm_mode,
        "content_drift": mand.get("内容漂移", 0),
        "ipa": ipa["ipa"],
        "ipa_detail": ipa["detail"],
        "ipa_source": ipa.get("source", ""),
        "tone_covered": ipa.get("tone_covered"),
        # 声调口径（2026-11-27 定稿）：固定四调型，规范调值，不看音频
        "tone_spec": "fixed-v1",
        "tone_values": {"阴平": "55", "阳平": "212", "上声": "42", "去声": "35",
                        "轻声": "", "合音": ""},
        "warnings": warn,
        "asr_meta": meta,
    }
    if tone_measured:
        # ⚠️ 已停用（2026-11-27）：帧级路线需要强制对齐，实测未过闸门，
        # 且没有再投入人力验收的前提。保留代码只为研究复现，产品不得启用。
        res["tone_measured"] = measure_tone(wav_path, text)
        warn.append("tone_measured 已停用（fixed-v1 口径不输出实测调型）："
                    "需要音节强制对齐，闸门未通过，见 reports/ctc_train_result_20261127.md")
    return res


# ------------------------------------------------------------ 真实推理后端
class LocalError(RuntimeError):
    """带错误码的推理异常；Web 层据此返回 503 / 500 / 504，不把栈丢给用户。

    错误码与《平台_待办与接手》§5.4 对应：
      MODEL_LOAD_FAILED（503）/ OOM（503）/ INFER_FAILED（500）/ TIMEOUT（504）
    """

    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
        self.msg = msg


class LocalIPAPred:
    """把 LocalBackend 的 IPA 结果包装成 IPAPred 的 `.get(path)` 接口。

    run_one 只认 `ipa_pred.get(wav_path) -> list[str]`，这样 JSONL 后端和
    真模型后端可以共用同一条管道，不必改 run_one。
    """

    def __init__(self, backend):
        self.backend = backend

    def get(self, wav_path):
        return self.backend.ipa_syllables(wav_path)


class _LocalEngine:
    """**在子进程里**真跑模型的引擎（由 `tools/infer_worker.py` 使用）。

    设计（《平台_待办与接手》§5.1）：
      · **懒加载**：第一次真要推理时才占显存
      · **单例**：一个子进程只留一份基座（bf16 约 4.4 GB），两个 adapter 各 ~33 MB
      · **串行**：8 GB 卡不能并发，transcribe / ipa 共用同一把锁
      · **失败不抛栈**：统一抛 LocalError(code, msg)

    实测（2026-11-28，RTX 5060 Laptop 8 GB）：加载 4.0 s、两 adapter 挂载 0.6 s、
    4.6 s 音频 char ~1-3 s / ipa ~1-2 s，显存峰值 4.38 GB。
    """

    name = "local"

    def __init__(self, base=None, char=None, ipa=None, max_new_tokens=256, lock=None):
        self.base = base or os.path.join(ROOT, "models", "Qwen3-ASR-1.7B")
        self.char = char or os.path.join(ROOT, "models", "loras", "char")
        self.ipa = ipa or os.path.join(ROOT, "models", "loras", "ipa")
        self.max_new_tokens = max_new_tokens
        self._lock = lock or threading.Lock()
        self._m = None          # Qwen3ASRModel（qwen_asr 的包装器）
        self._pm = None         # PeftModel（挂两个 adapter）
        self._cache = {}
        self.load_ms = None
        self.last_used = 0.0    # 上次推理完成的时间戳；空闲卸载用

    # ---- 加载
    def loaded(self):
        return self._pm is not None

    def release(self):
        """卸载模型、把显存还给系统（下次请求会自动重新加载，约 4–5 s）。

        为什么需要：PyTorch 的缓存分配器释放后不会主动还给驱动，
        一个常驻进程会一直占着 ~4.4 GB。要真降下来必须
        ①丢掉引用 ②gc ③torch.cuda.empty_cache() 三步都做。
        """
        with self._lock:
            if self._pm is None:
                return False
            self._m = None
            self._pm = None
            self._cache.clear()
            try:
                import gc
                gc.collect()
                import torch
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
            except Exception:
                pass
            self.load_ms = None
            return True

    def idle_seconds(self):
        return (time.time() - self.last_used) if self.last_used else 0.0

    def _ensure(self):
        if self._pm is not None:
            return
        with self._lock:
            if self._pm is not None:
                return
            try:
                import torch                                    # noqa: F401
                from qwen_asr import Qwen3ASRModel
                from peft import PeftModel
            except Exception as e:                              # 依赖没装齐
                raise LocalError("MODEL_LOAD_FAILED",
                                 "推理解析环境不完整（%s: %s）；请用 conda 环境 wh_asr 的解释器"
                                 % (type(e).__name__, e))
            t0 = time.time()
            try:
                m = Qwen3ASRModel.from_pretrained(
                    self.base, dtype=torch.bfloat16, device_map="cuda:0",
                    max_inference_batch_size=1, max_new_tokens=self.max_new_tokens)
                pm = PeftModel.from_pretrained(m.model, self.char, adapter_name="char")
                pm.load_adapter(self.ipa, adapter_name="ipa")
                m.model = pm                    # 换掉内层，包装器的 device/dtype 不受影响
            except Exception as e:
                raise LocalError("MODEL_LOAD_FAILED",
                                 "加载模型失败：%s: %s" % (type(e).__name__, e))
            self._m, self._pm = m, pm
            self.load_ms = int((time.time() - t0) * 1000)

    def vram_gb(self):
        """当前显存占用（GB），给 /api/health 和运维看。"""
        try:
            import torch
            if torch.cuda.is_available():
                return round(torch.cuda.memory_allocated() / 2**30, 2)
        except Exception:
            pass
        return None

    # ---- 单条推理（内部）
    def _infer(self, wav_path, adapter):
        key = (os.path.abspath(wav_path), adapter)
        if key in self._cache:
            return self._cache[key]
        self._ensure()
        with self._lock:
            try:
                self._pm.set_adapter(adapter)
                out = self._m.transcribe(audio=wav_path)
            except Exception as e:
                cname = type(e).__name__
                if "OutOfMemory" in cname:
                    try:
                        import torch
                        torch.cuda.empty_cache()
                    except Exception:
                        pass
                    raise LocalError("OOM", "显存不足，请缩短音频（上限 10 秒）")
                raise LocalError("INFER_FAILED", "%s: %s" % (cname, e))
        text = (out[0].text or "").strip() if out else ""
        self._cache[key] = text
        self.last_used = time.time()
        if len(self._cache) > 64:
            self._cache.clear()
        return text

    # ---- 后端接口（run_one 调用）
    def transcribe(self, wav_path):
        """① 方言汉字。返回 (text, meta)，与 JsonlBackend / MockBackend 一致。"""
        t0 = time.time()
        text = self._infer(wav_path, "char")
        return text, {"backend": "local", "adapter": "char",
                      "elapsed_ms": int((time.time() - t0) * 1000),
                      "base": os.path.basename(self.base),
                      "load_ms": self.load_ms}

    def ipa_syllables(self, wav_path):
        """③ IPA 音段序列（无声调），交给 run_one 补固定调值。"""
        txt = self._infer(wav_path, "ipa")
        if not txt:
            return None
        txt = re.sub(r"^\s*(language)?\s*chinese\s*[A-Za-z_]*\s*[:：,，]?\s*", "", txt, flags=re.I)
        return [s for s in txt.split() if s]


class LocalBackend:
    """Web 进程用的推理后端：把模型关在一个**独立子进程**里跑。

    为什么不在本进程里加载（2026-11-28 实测结论，重要）：
    **Windows(WDDM) 下 PyTorch 释放显存后驱动不会归还** —— `torch.cuda.empty_cache()`
    之后 torch 自己报 0.00 GB，但 `nvidia-smi` 仍显示 ~3.4 GB 被该进程占着，
    **只有进程退出才真降下来**（实测：停服务 6043 MiB → 1347 MiB）。
    所以"空闲时把显存让出来"只能靠杀掉子进程，见 `release()`。

    对外接口与 JsonlBackend / MockBackend 一致：
      · `transcribe(wav) -> (text, meta)`
      · `ipa_syllables(wav) -> list[str] | None`
      · `loaded()` / `release()` / `idle_seconds()` / `vram_gb()`
    失败统一抛 LocalError(code, msg)，由 Web 层转 503/500。
    """

    name = "local"

    def __init__(self, python=None, worker=None, lock=None):
        self.python = python or sys.executable
        self.worker = worker or os.path.join(HERE, "infer_worker.py")
        self._lock = lock or threading.Lock()
        self._p = None
        self._cache = {}
        self.load_ms = None
        self.last_used = 0.0
        self._vram = None

    # ---- 子进程生命周期
    def loaded(self):
        return self._p is not None and self._p.poll() is None

    def _ensure(self):
        if self.loaded():
            return
        with self._lock:
            if self.loaded():
                return
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
            try:
                p = subprocess.Popen(
                    [self.python, self.worker], cwd=ROOT, env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
            except Exception as e:
                raise LocalError("MODEL_LOAD_FAILED", "起推理子进程失败：%s: %s" % (type(e).__name__, e))
            line = p.stdout.readline()
            try:
                hello = json.loads(line) if line else {}
            except Exception:
                hello = {}
            if not hello.get("ready"):
                try:
                    p.kill()
                except Exception:
                    pass
                raise LocalError(hello.get("code") or "MODEL_LOAD_FAILED",
                                 hello.get("error") or "推理子进程启动失败（无输出）")
            self._p = p
            self.load_ms = hello.get("load_ms")

    def release(self):
        """杀掉子进程 → 显存真的还给系统；下次请求会自动重新拉起（约 4–5 s）。"""
        with self._lock:
            if self._p is None:
                return False
            try:
                self._p.kill()
                self._p.wait(timeout=10)
            except Exception:
                pass
            self._p = None
            self._cache.clear()
            self._vram = None
            self.load_ms = None
            return True

    def idle_seconds(self):
        return (time.time() - self.last_used) if self.last_used else 0.0

    def vram_gb(self):
        return self._vram

    # ---- 单条推理
    def _call(self, op, wav_path):
        key = (os.path.abspath(wav_path), op)
        if key in self._cache:
            return self._cache[key]
        self._ensure()
        err = None
        resp = None
        with self._lock:
            p = self._p
            if p is None:
                err = LocalError("MODEL_LOAD_FAILED", "推理子进程不在")
            else:
                try:
                    p.stdin.write(json.dumps({"op": op, "wav": os.path.abspath(wav_path)},
                                             ensure_ascii=False) + "\n")
                    p.stdin.flush()
                    line = p.stdout.readline()
                    if not line:
                        err = LocalError("INFER_FAILED", "推理子进程意外退出")
                    else:
                        resp = json.loads(line)
                        if not resp.get("ok"):
                            err = LocalError(resp.get("code") or "INFER_FAILED",
                                             resp.get("error") or "推理失败")
                        else:
                            self._vram = resp.get("vram_gb")
                except Exception as e:
                    err = LocalError("INFER_FAILED", "与推理子进程通信失败：%s: %s"
                                     % (type(e).__name__, e))
        if err is not None:
            self.release()          # 出问题就重启子进程，别带着坏状态继续
            raise err
        val = resp.get("value")
        self._cache[key] = val
        self.last_used = time.time()
        if len(self._cache) > 64:
            self._cache.clear()
        return val

    def transcribe(self, wav_path):
        t0 = time.time()
        text = self._call("char", wav_path) or ""
        return text, {"backend": "local", "adapter": "char", "mode": "subprocess",
                      "elapsed_ms": int((time.time() - t0) * 1000), "load_ms": self.load_ms}

    def ipa_syllables(self, wav_path):
        return self._call("ipa", wav_path) or None


_LOCAL = None
_LOCAL_LOCK = threading.Lock()

def get_local_backend(**kw):
    """进程级单例：整个服务只跑一个推理子进程。"""
    global _LOCAL
    if _LOCAL is None:
        with _LOCAL_LOCK:
            if _LOCAL is None:
                _LOCAL = LocalBackend(**kw)
    return _LOCAL


DEMO_IDS = [
    "G0006_1_S0301", "G0006_1_S0302", "G0007_1_S0032", "G0007_1_S0050",
    "G0011_1_S0026", "G0575_1_S0100", "G0576_1_S0200", "G0578_1_S0300",
    "G0579_1_S0400", "G0580_1_S0500", "G0010_1_S0185", "G0009_1_S0100",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--audio")
    ap.add_argument("--pred", help="汉字模型预测结果 jsonl；不给则用 mock 后端")
    ap.add_argument("--ipa-pred", help="IPA 模型预测结果 jsonl（音节序列，无声调）；给了就走「音段来自模型」主通路")
    ap.add_argument("--demo", type=int, help="批量演示 N 条")
    ap.add_argument("--no-exception", action="store_true", help="兜底通路上不用例外字表")
    ap.add_argument("--norm-mode", default="C", choices=["A", "C"], help="普通话归一化模式")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--tone-measured", action="store_true",
                    help="[已停用 2026-11-27] 实测每音节调型：需要强制对齐，闸门未通过；"
                         "现行口径是固定四调型 fixed-v1（--help 见 reports/final_tone_fixed_v1.md）")
    args = ap.parse_args()

    backend = JsonlBackend(args.pred) if args.pred else MockBackend()
    ipa_pred = IPAPred(args.ipa_pred) if args.ipa_pred else None
    use_exc = not args.no_exception

    if args.audio:
        res = run_one(args.audio, backend, use_exc, args.norm_mode, ipa_pred,
                      tone_measured=args.tone_measured)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    # 批量演示：从语料里挑真实存在的文件
    wav_root = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
    cands = []
    for spk in sorted(os.listdir(wav_root)):
        d = os.path.join(wav_root, spk)
        if not os.path.isdir(d):
            continue
        files = sorted(f for f in os.listdir(d) if f.endswith(".wav"))
        if files:
            cands.append(os.path.join(d, files[min(2, len(files) - 1)]))
    n = min(args.demo or 10, len(cands))
    results = [run_one(p, backend, use_exc, args.norm_mode, ipa_pred,
                       tone_measured=args.tone_measured) for p in cands[:n]]

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return

    for r in results:
        print("=" * 70)
        print(f"{r['audio']}  ({r['speaker']}, {r['duration_sec']}s)  [后端 {r['asr_meta']['backend']}]")
        print(f"  ① 方言汉字 : {r['text_dialect']}")
        print(f"  ② 普通话   : {r['text_mandarin']}")
        if r["mandarin_changes"]:
            print("     改动     : " + "，".join(f"{c['原']}→{c['新']}({c['规则']})" for c in r["mandarin_changes"]))
        print(f"  ③ IPA      : {r['ipa']}   [{r['ipa_source']}]")
        miss = [d["字"] for d in r["ipa_detail"] if not d["音段"]]
        if miss:
            print(f"     ⚠ 无音段: {''.join(miss)}")
        tm = r.get("tone_measured")
        if tm and tm.get("syllables"):
            print(f"  ③b 实测调型: F0 中位 {tm['f0_median_hz']:.0f} Hz（本句刻度）")
            line = " ".join(
                f"{(d['字'] or '?')}[{d['实测调型']}]" for d in tm["syllables"])
            print(f"      {line}")
        elif tm and tm.get("error"):
            print(f"  ③b 实测调型: 不可用（{tm['error']}）")
        for w in r["warnings"]:
            print(f"     ! {w}")
    print("=" * 70)
    print(f"共 {len(results)} 条。后端 mock 返回的是语料参考文本，用于验证管道，非模型能力。")


if __name__ == "__main__":
    main()
