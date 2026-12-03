# -*- coding: utf-8 -*-
"""平台 Web 服务（stdlib，零第三方依赖）：访问口令 + 上传 + 三层解析。

为什么用 stdlib 而不是 FastAPI：本机隔离 venv 里没有 fastapi/uvicorn，
而这个服务要"随时能起来演示"；stdlib 足够（ThreadingHTTPServer + 手写 multipart）。

已实现（P0）：
  · 访问口令：`/api/login` 校验后发 HttpOnly cookie（会话存内存，默认 12 h）
  · 上传：multipart，wav/mp3/m4a/webm；有 ffmpeg 就统一转 16 kHz 单声道 wav
  · 限制：单条 ≤ `--max-seconds`（默认 10 s）、≤ `--max-mb`（默认 5 MB）
  · 落盘：`data/uploads/<YYYYMMDD>/<job_id>.<ext>` + `index.jsonl`，默认保留 7 天
  · 限流：转写 6 次/分钟/IP；口令连错 5 次锁 60 秒
  · 接口契约：`/api/transcribe` 返回 ①方言汉字 ②普通话 ③IPA(fixed-v1) + 逐字表

还没接的：真实推理后端（`--backend local` 会明确返回 501）。
现在用 `--backend replay` 返回样例，让前端先把界面跑通。

用法：
  python tools/serve_web.py --password 你的口令 --port 8000 --backend replay
  python tools/serve_web.py --no-auth --port 8000          # 仅本机调试
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import wave
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")
UPLOAD_ROOT = os.path.join(ROOT, "data", "uploads")
COOKIE = "wh_sess"
VERSION = "web-0.1"

CFG = {}                 # 运行期配置
SESS = {}                # token -> 过期时间戳
FAILS = defaultdict(list)   # ip -> [失败时间]
HITS = defaultdict(list)    # ip -> [转写时间]
LOCK = threading.Lock()     # 推理串行（单卡）
QUEUE = {"waiting": 0}


# ---------------------------------------------------------------- 工具
def now():
    return time.time()


class _Tee:
    """把日志同时写到控制台和文件（隧道调试时只能看文件）。"""

    def __init__(self, *targets):
        self.targets = targets

    def write(self, s):
        for t in self.targets:
            try:
                t.write(s)
                t.flush()
            except Exception:
                pass

    def flush(self):
        for t in self.targets:
            try:
                t.flush()
            except Exception:
                pass

    # 让被包装的模块以为这还是标准流（wuhan_asr 里会调 sys.stdout.reconfigure）
    def reconfigure(self, **kw):
        return None

    def isatty(self):
        return False

    @property
    def encoding(self):
        return "utf-8"

    def fileno(self):
        for t in self.targets:
            try:
                return t.fileno()
            except Exception:
                continue
        raise OSError("no fileno")


def log(msg):
    sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), msg))


def _rm(*paths):
    """尽力删除（清理失败绝不能把请求带崩：某些环境里删除会被拦截）。"""
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


_WARNED = set()


def warn_once(key, msg):
    """同一条警告只打一次，别把日志刷满。"""
    if key in _WARNED:
        return
    _WARNED.add(key)
    try:
        print("[warn] " + msg, file=sys.stderr, flush=True)
    except Exception:
        pass


def log_jsonl(rec):
    """写审计日志。**绝不因为写日志失败而让请求失败**：
    主文件写不进去（被占用 / 权限受限）时退到按天的副本，再不行就只打警告。
    """
    try:
        os.makedirs(UPLOAD_ROOT, exist_ok=True)
    except OSError:
        pass
    line = json.dumps(rec, ensure_ascii=False) + "\n"
    for name in ("index.jsonl", "index-%s.jsonl" % time.strftime("%Y%m%d")):
        try:
            with open(os.path.join(UPLOAD_ROOT, name), "a", encoding="utf-8") as f:
                f.write(line)
            return True
        except OSError:
            continue
    warn_once("LOG_FALLBACK", "审计日志写不进去（index.jsonl 被占用或无权限），本条只保留在运行日志里")
    return False


JOB_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


def job_files(job_id):
    """按 job_id 找这条音频的两个文件 → (原始文件, 16k wav)；没有的返回 None。"""
    if not JOB_RE.match(job_id or ""):
        return None, None
    d = os.path.join(UPLOAD_ROOT, job_id[:8])
    wav = os.path.join(d, job_id + ".16k.wav")
    if not os.path.isfile(wav):
        wav = None
    raw = None
    if os.path.isdir(d):
        for f in os.listdir(d):
            if f.startswith(job_id + ".") and not f.endswith(".16k.wav"):
                raw = os.path.join(d, f)
                break
    return raw, wav


def pinned_jobs():
    """被用户修正过的 job_id 集合 —— 这些音频永久保留，不参与过期清理。"""
    out = set()
    if not os.path.isdir(UPLOAD_ROOT):
        return out
    for day in os.listdir(UPLOAD_ROOT):
        d = os.path.join(UPLOAD_ROOT, day)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            if f.endswith(".fix.json"):
                out.add(f[:-len(".fix.json")])
    return out


def purge_old():
    """按 keep_days 清理过期上传；**被修正过的（有 .fix.json）永久保留**。"""
    days = CFG.get("keep_days", 7)
    if days is None or days <= 0:
        return 0
    cutoff = now() - days * 86400
    keep = pinned_jobs()
    n = 0
    for d in os.listdir(UPLOAD_ROOT) if os.path.isdir(UPLOAD_ROOT) else []:
        p = os.path.join(UPLOAD_ROOT, d)
        if not os.path.isdir(p) or not d.isdigit():
            continue
        for f in os.listdir(p):
            fp = os.path.join(p, f)
            jid = f.split(".", 1)[0]
            if jid in keep or f.endswith(".fix.json"):
                continue                      # 修正过的语料：永久保留
            try:
                if os.path.getmtime(fp) < cutoff:
                    _rm(fp)
                    n += 1
            except OSError:
                pass
        if not os.listdir(p):
            try:
                os.rmdir(p)
            except OSError:
                pass
    return n


def client_ip(h):
    xf = h.headers.get("X-Forwarded-For", "")
    if xf:
        return xf.split(",")[0].strip()
    return h.client_address[0]


def too_many(store, ip, window, limit):
    ts = [t for t in store[ip] if now() - t < window]
    store[ip] = ts
    return len(ts) >= limit


def authed(h):
    if CFG.get("no_auth"):
        return True
    raw = h.headers.get("Cookie", "") or ""
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE:
            exp = SESS.get(v)
            if exp and exp > now():
                return True
            SESS.pop(v, None)
    return False


def parse_multipart(body, boundary):
    """手写 multipart/form-data 解析（Python 3.13 已移除 cgi）。"""
    out = {}
    delim = b"--" + boundary
    for chunk in body.split(delim)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        head, _, data = chunk.partition(b"\r\n\r\n")
        if data.endswith(b"\r\n"):
            data = data[:-2]          # 只去一个 CRLF，别 rstrip（会吃掉音频尾字节）
        headers = {}
        for line in head.split(b"\r\n"):
            k, _, v = line.partition(b":")
            headers[k.strip().lower().decode("latin1")] = v.strip().decode("utf-8", "replace")
        disp = headers.get("content-disposition", "")
        name = re.search(r'name="([^"]*)"', disp)
        fn = re.search(r'filename="([^"]*)"', disp)
        out[name.group(1) if name else "_"] = {
            "filename": fn.group(1) if fn else None,
            "ctype": headers.get("content-type", ""),
            "data": data,
        }
    return out


def audio_info(path):
    """返回 (时长秒, 采样率, 声道)。wav 用 stdlib；其它格式靠 ffprobe。"""
    try:
        with wave.open(path, "rb") as w:
            return w.getnframes() / float(w.getframerate()), w.getframerate(), w.getnchannels()
    except wave.Error:
        pass
    if not shutil.which("ffprobe"):
        return None, None, None
    p = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json",
                        "-show_format", "-show_streams", path],
                       capture_output=True, text=True)
    if p.returncode != 0:
        return None, None, None
    j = json.loads(p.stdout or "{}")
    dur = float(j.get("format", {}).get("duration") or 0)
    st = (j.get("streams") or [{}])[0]
    return (dur or None), st.get("sample_rate"), st.get("channels")


def to_wav16k(src, dst):
    """统一成 16 kHz 单声道 wav。有 ffmpeg 用 ffmpeg，否则只接受 16k 单声道 wav。"""
    dur, sr, ch = audio_info(src)
    if shutil.which("ffmpeg"):
        p = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src,
                            "-ac", "1", "-ar", "16000", "-sample_fmt", "s16", dst],
                           capture_output=True, text=True)
        if p.returncode != 0:
            return False, f"ffmpeg 转换失败：{(p.stderr or '')[:200]}", dur
        d2, _, _ = audio_info(dst)
        return True, "", (d2 or dur)
    if sr == 16000 and ch == 1:
        shutil.copyfile(src, dst)
        return True, "", dur
    if sr is None:
        return False, ("无法识别这个音频（服务器未安装 ffmpeg；当前只支持 "
                       "16 kHz 单声道 wav）"), dur
    return False, ("服务器未安装 ffmpeg，只能接收 16 kHz 单声道 wav"
                   "（当前：%s Hz / %s 声道）" % (sr, ch)), dur


def demo_payload(job_id, elapsed_ms, tone_spec="fixed-v1"):
    """回放模式的结果：与音频内容无关，仅用于把界面跑通。"""
    syl = [("北", "pɤ", "阳平", "212", "入声表"), ("京", "tɕin", "阴平", "55", "普通话调类"),
           ("的", "ti", "轻声", "", "虚词表"), ("旧", "tɕiou", "去声", "35", "普通话调类"),
           ("书", "ɕy", "阴平", "55", "普通话调类"), ("市", "sɿ", "去声", "35", "普通话调类"),
           ("场", "tsʰaŋ", "上声", "42", "普通话调类"), ("在", "tsai", "去声", "35", "普通话调类"),
           ("哪儿", "laɚ", "上声", "42", "普通话调类")]
    sup = {"0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴", "5": "⁵"}
    ipa = " ".join(s[1] + "".join(sup.get(c, c) for c in s[3]) for s in syl)
    return {
        "job_id": job_id, "status": "done", "elapsed_ms": elapsed_ms,
        "demo": True,
        "text_dialect": "北京的旧书市场在哪儿",
        "text_mandarin": "北京的旧书市场在哪儿",
        "ipa": ipa, "tone_spec": tone_spec,
        "syllables": [{"字": a, "音段": b, "调类": c, "调值": d, "来源": e} for a, b, c, d, e in syl],
        "warnings": ["回放模式：结果与上传的音频无关，仅用于界面联调"],
    }


def local_payload(job_id, wav_path, t0):
    """真实推理一次 → 接口契约 payload（字段名固定，见手册 §6.2）。

    任何失败都转成带错误码的 HTTP 响应，绝不把 Python 栈丢给前端。

    两道闸门（tools/speech_guard.py）：
      · 进模型前：静音 / 纯噪声 / 蜂鸣 / 太短 → NO_SPEECH / TOO_SHORT（省一次 GPU 推理）
      · 出模型后：字数速率、单字复读、汉字数与 IPA 音节数对不上 → HALLUCINATION
    模型遇到没说话的音频**不会返回空**，而是背一段模板句，必须拦住。
    """
    from speech_guard import check_audio, check_pair
    from wuhan_asr import LocalError, LocalIPAPred, get_local_backend, run_one

    ok, code, msg, _feats = check_audio(wav_path)
    if not ok:
        raise LocalError(code, msg)

    be = get_local_backend()
    res = run_one(wav_path, be, ipa_pred=LocalIPAPred(be))

    ok, code, msg = check_pair(res.get("text_dialect", ""), res.get("ipa_detail"),
                               res.get("duration_sec") or 0)
    if not ok:
        raise LocalError(code, msg)

    syl = [{"字": d.get("字", ""), "音段": d.get("音段", ""),
            "调类": d.get("调类", ""), "调值": d.get("调值", ""),
            "来源": d.get("来源", "")} for d in res.get("ipa_detail") or []]
    return {
        "job_id": job_id,
        "status": "done",
        "elapsed_ms": int((now() - t0) * 1000),
        "demo": False,
        "text_dialect": res.get("text_dialect", ""),
        "text_mandarin": res.get("text_mandarin", ""),
        "mandarin_changes": res.get("mandarin_changes") or [],
        "ipa": res.get("ipa", ""),
        "tone_spec": res.get("tone_spec", "fixed-v1"),
        "syllables": syl,
        "warnings": res.get("warnings") or [],
    }


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    server_version = "WHWeb/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if CFG.get("verbose"):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    # ---- 基础响应
    def send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self._sent = True
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def err(self, code, ecode, msg, extra=None):
        body = {"status": "failed", "error": {"code": ecode, "message": msg}}
        if extra:
            body.update(extra)          # 例如 job_id：失败也允许回放/修正
        self.send(code, body)

    # ---- 兜底：任何未捕获异常都必须回一个 500，而不是让连接凭空断掉
    # （2026-11-28：经 Cloudflare 隧道时，线程抛异常 → 连接直接关闭 →
    #   cloudflared 报 "Unable to reach the origin service ... EOF"，日志里啥也没有）
    def _oops(self, where):
        import traceback
        tb = traceback.format_exc()
        log("ERROR %s: %s" % (where, tb))
        try:
            if not getattr(self, "_sent", False):
                self.err(500, "INTERNAL", "服务内部错误，请稍后重试（已记录日志）")
            else:
                self.close_connection = True       # 已经发过头，只能断开
        except Exception:
            self.close_connection = True

    def redirect(self, to, headers=None):
        h = {"Location": to}
        h.update(headers or {})
        self.send(302, b"", "text/plain; charset=utf-8", h)

    def page(self, name):
        p = os.path.join(WEB, name)
        if not os.path.exists(p):
            return self.send(500, "缺少页面 %s" % name, "text/plain; charset=utf-8")
        with open(p, "rb") as f:
            self.send(200, f.read(), "text/html; charset=utf-8")

    # ---- GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self._sent = False
        try:
            return self._get()
        except Exception:
            return self._oops("GET " + self.path)

    def _get(self):
        u = urlparse(self.path)
        p = u.path
        if p == "/api/health":
            body = {
                "ok": True, "version": VERSION, "auth": not CFG.get("no_auth"),
                "backend": CFG.get("backend"), "queue": QUEUE["waiting"],
                "tone_spec": "fixed-v1", "max_seconds": CFG["max_seconds"],
            }
            if CFG.get("backend") == "local":      # 运维看：模型在不在、占多少显存
                try:
                    from wuhan_asr import get_local_backend
                    be = get_local_backend()
                    body["model_loaded"] = be.loaded()
                    body["vram_gb"] = be.vram_gb()
                    body["idle_sec"] = round(be.idle_seconds(), 1)
                except Exception:
                    body["model_loaded"] = False
            return self.send(200, body)
        if p.startswith("/api/audio/"):
            if not authed(self):
                return self.err(401, "UNAUTHORIZED", "需要口令")
            return self.send_audio(p[len("/api/audio/"):])
        if p == "/favicon.ico":
            return self.send(204, b"", "image/x-icon")
        if p == "/":
            return self.redirect("/app" if authed(self) else "/login")
        if p == "/login":
            if authed(self):
                return self.redirect("/app")
            return self.page("login.html")
        if p in ("/app", "/index.html"):
            if not authed(self):
                return self.redirect("/login")
            return self.page("app.html" if os.path.exists(os.path.join(WEB, "app.html"))
                             else "mockup.html")
        return self.err(404, "NOT_FOUND", "没有这个地址")

    # ---- POST
    def do_POST(self):
        self._sent = False
        try:
            return self._post()
        except Exception:
            return self._oops("POST " + self.path)

    def _read_body(self):
        """按 Content-Length 或 chunked 读完整请求体（Cloudflare 有时会转成 chunked）。"""
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            chunks, total = [], 0
            while True:
                line = self.rfile.readline(65536).strip()
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if size == 0:
                    self.rfile.readline(65536)
                    break
                total += size
                if total > CFG["max_mb"] * 1024 * 1024 + 4096:
                    raise ValueError("chunked body too large")
                chunks.append(self.rfile.read(size))
                self.rfile.readline(65536)
            return b"".join(chunks)
        n = int(self.headers.get("Content-Length") or 0)
        if n > CFG["max_mb"] * 1024 * 1024 + 4096:
            return b"__TOO_LARGE__"
        return self.rfile.read(n) if n else b""

    def _post(self):
        u = urlparse(self.path)
        body = self._read_body()
        if body == b"__TOO_LARGE__":
            return self.err(413, "TOO_LARGE", "文件超过 %d MB" % CFG["max_mb"])

        if u.path == "/api/login":
            return self.login(body)
        if u.path == "/api/logout":
            raw = self.headers.get("Cookie", "") or ""
            for part in raw.split(";"):
                k, _, v = part.strip().partition("=")
                if k == COOKIE:
                    SESS.pop(v, None)
            return self.send(302, b"", "text/plain; charset=utf-8",
                             {"Set-Cookie": "%s=; Path=/; Max-Age=0" % COOKIE, "Location": "/login"})

        if u.path == "/api/transcribe":
            if not authed(self):
                return self.err(401, "UNAUTHORIZED", "需要口令")
            return self.transcribe(body)

        if u.path == "/api/correct":
            if not authed(self):
                return self.err(401, "UNAUTHORIZED", "需要口令")
            return self.correct(body)

        if u.path == "/api/delete_audio":
            if not authed(self):
                return self.err(401, "UNAUTHORIZED", "需要口令")
            return self.delete_audio(body)

        if u.path == "/api/admin/purge":
            if not authed(self):
                return self.err(401, "UNAUTHORIZED", "需要口令")
            return self.send(200, {"ok": True, "removed": purge_old()})

        return self.err(404, "NOT_FOUND", "没有这个接口")

    # ---- 口令
    def login(self, body):
        ip = client_ip(self)
        if too_many(FAILS, ip, 60, 5):
            return self.err(429, "LOCKED", "口令错误次数过多，请 60 秒后再试")
        ctype = self.headers.get("Content-Type", "")
        pw = ""
        if "application/json" in ctype:
            try:
                pw = (json.loads(body or b"{}") or {}).get("password", "")
            except Exception:
                pw = ""
        else:
            form = parse_qs(body.decode("utf-8", "replace"))
            pw = (form.get("password") or [""])[0]

        if CFG.get("no_auth"):
            pass
        elif not pw or not hmac.compare_digest(pw, CFG["password"]):
            FAILS[ip].append(now())
            if "application/json" in ctype:
                return self.err(401, "BAD_PASSWORD", "口令不对")
            return self.redirect("/login?e=1")

        token = secrets.token_urlsafe(24)
        SESS[token] = now() + CFG["session_hours"] * 3600
        FAILS.pop(ip, None)
        cookie = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (
            COOKIE, token, int(CFG["session_hours"] * 3600))
        if "application/json" in ctype:
            return self.send(200, {"ok": True}, headers={"Set-Cookie": cookie})
        return self.redirect("/app", {"Set-Cookie": cookie})

    # ---- 转写
    def transcribe(self, body):
        ip = client_ip(self)
        if too_many(HITS, ip, 60, CFG["rate_per_min"]):
            return self.err(429, "RATE_LIMIT", "请求太频繁，每分钟最多 %d 次" % CFG["rate_per_min"])
        HITS[ip].append(now())

        ctype = self.headers.get("Content-Type", "")
        m = re.search(r"boundary=([^;]+)", ctype)
        if "multipart/form-data" not in ctype or not m:
            return self.err(400, "BAD_REQUEST", "需要 multipart/form-data，字段名 audio")
        parts = parse_multipart(body, m.group(1).strip('"').encode())
        f = parts.get("audio")
        if not f or not f["data"]:
            return self.err(400, "NO_AUDIO", "没有收到 audio 字段")

        ext = os.path.splitext(f["filename"] or "")[1].lower()
        if ext not in (".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac"):
            return self.err(400, "BAD_FORMAT",
                            "只支持 wav / mp3 / m4a / webm / ogg / flac（收到 %s）" % (ext or "无扩展名"))

        job_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
        day = time.strftime("%Y%m%d")
        updir = os.path.join(UPLOAD_ROOT, day)
        os.makedirs(updir, exist_ok=True)
        raw = os.path.join(updir, job_id + ext)
        with open(raw, "wb") as fh:
            fh.write(f["data"])

        t0 = now()
        wav = os.path.join(updir, job_id + ".16k.wav")
        ok, why, dur = to_wav16k(raw, wav)
        if not ok:
            _rm(wav, raw)
            return self.err(400, "CONVERT_FAILED", why)
        if dur and dur > CFG["max_seconds"] + 0.05:
            _rm(wav, raw)
            return self.err(400, "TOO_LONG",
                            "音频 %.1f s，上限 %d s" % (dur, CFG["max_seconds"]))

        QUEUE["waiting"] += 1
        try:
            with LOCK:                      # 单卡串行：一次只跑一条
                if CFG["backend"] == "replay":
                    time.sleep(0.4)         # 模拟推理耗时，便于看前端三态
                    payload = demo_payload(job_id, int((now() - t0) * 1000))
                else:
                    try:
                        payload = local_payload(job_id, wav, t0)
                    except Exception as e:
                        code = getattr(e, "code", "INFER_FAILED")
                        msg = getattr(e, "msg", str(e))
                        status = {"MODEL_LOAD_FAILED": 503, "OOM": 503,
                                  "NO_SPEECH": 422, "TOO_SHORT": 422,
                                  "HALLUCINATION": 422}.get(code, 500)
                        sys.stderr.write("[local] %s %s: %s\n" % (job_id, code, msg))
                        log_jsonl({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "job_id": job_id,
                                   "ip": ip, "status": code,
                                   "file": os.path.relpath(raw, ROOT).replace("\\", "/"),
                                   "sec": round(dur or 0, 2), "bytes": len(f["data"])})
                        # 带上 job_id：即使没识别出来，也要能回放、能修正
                        return self.err(status, code, msg, {"job_id": job_id})
        finally:
            QUEUE["waiting"] = max(0, QUEUE["waiting"] - 1)

        payload.update({
            "audio_sec": round(dur or 0, 2),
            "audio_bytes": len(f["data"]),
            "ip": ip,
        })
        log_jsonl({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "job_id": job_id, "ip": ip,
                   "file": os.path.relpath(raw, ROOT).replace("\\", "/"),
                   "sec": round(dur or 0, 2), "bytes": len(f["data"]),
                   "elapsed_ms": payload["elapsed_ms"]})
        if not CFG.get("keep_days"):        # 永久保留时不动；否则每次请求顺手清一次
            pass
        else:
            purge_old()
        return self.send(200, payload)

    # ---- 回放：把这条音频吐回给浏览器（失败的结果也能回放）
    def send_audio(self, job_id):
        raw, wav = job_files(job_id)
        path = wav or raw
        if not path:
            return self.err(404, "NO_AUDIO", "找不到这条音频（可能已过期清理）")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            return self.err(500, "READ_FAILED", "读不到音频：%s" % e)
        ctype = "audio/wav" if path.endswith(".wav") else "application/octet-stream"
        self.send(200, data, ctype, {"Cache-Control": "private, max-age=3600"})

    # ---- 删除：用户主动删掉这一条音频（含 16k wav、修正文件）
    def delete_audio(self, body):
        try:
            d = json.loads(body.decode("utf-8") if isinstance(body, bytes) else body)
        except Exception:
            return self.err(400, "BAD_REQUEST", "需要 JSON 请求体")
        job_id = str(d.get("job_id") or "")
        if not JOB_RE.match(job_id):
            return self.err(400, "BAD_REQUEST", "job_id 不合法")
        day_dir = os.path.join(UPLOAD_ROOT, job_id[:8])
        if not os.path.isdir(day_dir):
            return self.err(404, "NO_AUDIO", "找不到这条音频（可能已过期清理）")

        gone, stuck = [], []
        for f in sorted(os.listdir(day_dir)):
            if not f.startswith(job_id + "."):
                continue
            path = os.path.join(day_dir, f)
            _rm(path)                      # 沙箱/回收站环境可能删不掉，下面再确认一次
            (stuck if os.path.exists(path) else gone).append(f)

        if not gone and not stuck:
            return self.err(404, "NO_AUDIO", "这条音频已经不存在了")

        log_jsonl({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "job_id": job_id,
                   "ip": client_ip(self), "deleted": True,
                   "files": gone, "stuck": stuck})
        if stuck:
            return self.send(500, {"ok": False, "deleted": gone, "stuck": stuck,
                                   "error": {"code": "DELETE_FAILED",
                                             "message": "部分文件删不掉（可能被占用）：%s" % ", ".join(stuck)}})
        return self.send(200, {"ok": True, "deleted": gone, "pinned": False})

    # ---- 纠错：用户修正三层结果 → 存成 .fix.json，并把这条音频永久保留
    def correct(self, body):
        try:
            d = json.loads(body.decode("utf-8") if isinstance(body, bytes) else body)
        except Exception:
            return self.err(400, "BAD_REQUEST", "需要 JSON 请求体")
        job_id = str(d.get("job_id") or "")
        raw, wav = job_files(job_id)
        if not raw and not wav:
            return self.err(404, "NO_AUDIO", "找不到这条音频（可能已过期清理）")

        day = job_id[:8]
        path = os.path.join(UPLOAD_ROOT, day, job_id + ".fix.json")

        # 回退：放弃这条修正 → 把 fix.json 改名成 .reverted.json（等于取消"永久保留"）
        # 为什么改名而不是删除：① 沙箱/回收站环境下删文件可能失败；② 留一份审计痕迹，
        # 以后还能分析"用户改了又撤回"的样本。
        if (d.get("action") or "") == "revert":
            if os.path.isfile(path):
                bak = path[:-len(".fix.json")] + ".fix.reverted.json"
                try:
                    os.replace(path, bak)
                except OSError:
                    try:
                        os.remove(path)
                    except OSError:
                        _rm(path)
            pinned = os.path.exists(path)
            log_jsonl({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "job_id": job_id,
                       "ip": client_ip(self), "reverted": True, "pinned": pinned})
            return self.send(200, {"ok": True, "pinned": pinned})

        syl = d.get("syllables")
        if not isinstance(syl, list):
            return self.err(400, "BAD_REQUEST", "syllables 必须是数组")
        clean = []
        for s in syl:
            if not isinstance(s, dict):
                continue
            clean.append({"字": str(s.get("字") or ""),
                          "音段": str(s.get("音段") or ""),
                          "调类": str(s.get("调类") or ""),
                          "调值": str(s.get("调值") or ""),
                          "备注": str(s.get("备注") or "")})

        rec = {
            "job_id": job_id,
            "audio": os.path.basename(raw) if raw else "",
            "wav16k": os.path.basename(wav) if wav else "",
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "ip": client_ip(self),
            "duration_sec": d.get("duration_sec"),
            "text_dialect": str(d.get("text_dialect") or ""),
            "text_mandarin": str(d.get("text_mandarin") or ""),
            "syllables": clean,
            "before": d.get("before") or {},     # 修正前的内容，便于以后统计/分析
            "pinned": True,                      # 永久保留标记（purge_old 认这个文件）
        }
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(rec, f, ensure_ascii=False, indent=1)
            os.replace(tmp, path)
        except OSError as e:
            return self.err(500, "WRITE_FAILED", "保存修正失败：%s" % e)

        log_jsonl({"t": rec["ts"], "job_id": job_id, "ip": rec["ip"], "corrected": True,
                   "file": os.path.relpath(raw or wav, ROOT).replace("\\", "/"),
                   "syllables": len(clean)})
        return self.send(200, {"ok": True, "pinned": True,
                               "file": os.path.relpath(path, ROOT).replace("\\", "/")})


def start_idle_watchdog(idle_sec):
    """后台线程：空闲太久就卸载模型，把显存还给系统。

    模型常驻是有意的（4.4 GB，换来每条 2–3 s 而不是 21 s），但笔记本 8 GB 的卡
    被别的东西（游戏/剪辑/其他推理）要用时，得能主动让出来。
    卸载后下一次请求会自动重新加载，代价 4–5 s。
    """

    def loop():
        while True:
            time.sleep(20)
            try:
                if QUEUE["waiting"] > 0:
                    continue
                from wuhan_asr import get_local_backend
                be = get_local_backend()
                idle = be.idle_seconds()
                if be.loaded() and idle > idle_sec:
                    if be.release():
                        sys.stderr.write("[idle] 空闲 %.0f s，已卸载模型并释放显存\n" % idle)
            except Exception as e:      # 看门狗绝不能把服务搞挂
                sys.stderr.write("[idle] watchdog: %s\n" % e)

    t = threading.Thread(target=loop, name="idle-unload", daemon=True)
    t.start()
    return t


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1", help="对外网开放用 0.0.0.0")
    ap.add_argument("--password", default=os.environ.get("ACCESS_PASSWORD", ""))
    ap.add_argument("--no-auth", action="store_true", help="关闭口令（仅本机调试）")
    ap.add_argument("--session-hours", type=float, default=12)
    ap.add_argument("--backend", default="replay", choices=["replay", "local"])
    ap.add_argument("--max-seconds", type=float, default=10)
    ap.add_argument("--max-mb", type=float, default=5)
    ap.add_argument("--rate-per-min", type=int, default=6)
    ap.add_argument("--keep-days", type=int, default=7, help="上传保留天数；0=永久（测试用）")
    ap.add_argument("--idle-unload", type=int, default=0,
                    help="空闲多少秒后卸载模型、把显存还给系统（0=常驻不卸，默认）；"
                         "卸载后下一次请求会重新加载，约 4–5 s")
    ap.add_argument("--preload", action="store_true",
                    help="启动就加载模型（隧道演示前建议加：否则第一条请求要等 20 s，"
                         "容易撞上 Cloudflare 超时）")
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    # 日志落盘：走隧道时只能靠文件排查（公网请求出错时控制台可能已经滚没了）
    logdir = os.path.join(ROOT, "logs")
    os.makedirs(logdir, exist_ok=True)
    _lf = open(os.path.join(logdir, "serve-%s.log" % time.strftime("%Y%m%d")),
               "a", encoding="utf-8", buffering=1)
    sys.stderr = _Tee(sys.stderr, _lf)
    sys.stdout = _Tee(sys.stdout, _lf)

    if not a.no_auth and not a.password:
        raise SystemExit("必须给 --password 或环境变量 ACCESS_PASSWORD（或用 --no-auth 仅本机调试）")
    if a.no_auth and a.host != "127.0.0.1":
        raise SystemExit("--no-auth 只能配 127.0.0.1，别把无口令的服务暴露出去")

    CFG.update({
        "password": a.password, "no_auth": a.no_auth, "backend": a.backend,
        "max_seconds": a.max_seconds, "max_mb": a.max_mb,
        "rate_per_min": a.rate_per_min, "session_hours": a.session_hours,
        "keep_days": a.keep_days, "verbose": a.verbose,
    })
    os.makedirs(UPLOAD_ROOT, exist_ok=True)
    removed = purge_old()
    print(f"[start] http://{a.host}:{a.port}")
    print(f"        口令={'关闭（no-auth）' if a.no_auth else '已启用'}"
          f"  后端={a.backend}  上限={a.max_seconds:.0f}s/{a.max_mb:.0f}MB"
          f"  保留={'永久' if a.keep_days == 0 else str(a.keep_days) + ' 天'}")
    if removed:
        print(f"        启动清理：删除 {removed} 个过期上传")
    if a.backend == "local" and a.preload:
        print("        预加载模型…（隧道演示前做这一步，别让第一条请求等 20 s）")
        try:
            from wuhan_asr import get_local_backend
            be = get_local_backend()
            be._ensure()
            print("        模型已就绪：load %s ms" % be.load_ms)
        except Exception as e:
            print("        预加载失败：%s（服务继续启动，请求时会重试）" % e)
    if a.backend == "local" and a.idle_unload > 0:
        start_idle_watchdog(a.idle_unload)
        print(f"        空闲卸载：{a.idle_unload}s 无请求就释放显存（下条请求会重新加载）")
    if a.host == "127.0.0.1":
        print("        提示：隧道请指向 http://127.0.0.1:%d（写成 localhost 可能走 IPv6 连不上）" % a.port)
    srv = ThreadingHTTPServer((a.host, a.port), H)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[stop]")
        srv.shutdown()


if __name__ == "__main__":
    main()
