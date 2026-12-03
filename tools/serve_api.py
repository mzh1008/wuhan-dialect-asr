# -*- coding: utf-8 -*-
"""最小 HTTP 接口（stdlib，无第三方依赖），用于本地联调和演示。

  GET  /health               → {"ok": true, "exception_entries": N}
  POST /transcribe           → body: {"audio_path": "..."} 或 {"utt_id": "G0006_1_S0301.wav"}
  POST /transcribe_batch     → body: {"limit": 10}

注意：这是演示用的本地服务，没有鉴权、没有并发控制，不要直接对公网暴露。
ASR 后端默认 mock（返回语料参考文本）；有模型预测结果时用 --pred 指定 jsonl。
"""
import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import wuhan_asr as W  # noqa: E402

ROOT = W.ROOT
WAV_ROOT = os.path.join(ROOT, "Wuhan_Dialect_Scripted_Speech_Corpus", "WAV")
BACKEND = None


def resolve(audio_path=None, utt_id=None):
    if audio_path:
        p = os.path.abspath(audio_path)
        if not p.startswith(ROOT):
            raise ValueError("只允许访问项目目录内的文件")
        return p
    if utt_id:
        for spk in os.listdir(WAV_ROOT):
            p = os.path.join(WAV_ROOT, spk, utt_id)
            if os.path.exists(p):
                return p
    raise ValueError("需要 audio_path 或 utt_id")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if urlparse(self.path).path == "/health":
            self._send(200, {"ok": True, "exception_entries": len(W.EXC), "backend": BACKEND.name})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception as e:
            return self._send(400, {"error": f"bad json: {e}"})

        try:
            if path == "/transcribe":
                wav = resolve(body.get("audio_path"), body.get("utt_id"))
                return self._send(200, W.run_one(wav, BACKEND, norm_mode=body.get("norm_mode", "C")))
            if path == "/transcribe_batch":
                limit = int(body.get("limit", 10))
                files = []
                for spk in sorted(os.listdir(WAV_ROOT)):
                    d = os.path.join(WAV_ROOT, spk)
                    if os.path.isdir(d):
                        files += [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.endswith(".wav")][:1]
                return self._send(200, [W.run_one(p, BACKEND, norm_mode=body.get("norm_mode", "C")) for p in files[:limit]])
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(400, {"error": str(e)})

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))


def main():
    global BACKEND
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--pred", help="模型预测结果 jsonl")
    ap.add_argument("--no-exception", action="store_true")
    args = ap.parse_args()

    BACKEND = W.JsonlBackend(args.pred) if args.pred else W.MockBackend()
    if args.no_exception:
        W.EXC = {}
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"serving on http://127.0.0.1:{args.port}  backend={BACKEND.name}  exception={len(W.EXC)}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
