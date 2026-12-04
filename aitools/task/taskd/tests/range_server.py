#!/usr/bin/env python3
"""验收用的 1GiB Range 服务器：内容确定、限速、支持断点续传。

    python3 range_server.py --size 1GiB --rate 24 --port 0

启动后打印：
    PORT=<port>
    SHA256=<整份内容的 sha256>
"""
from __future__ import annotations

import argparse
import hashlib
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ARGS = None
PATTERN = b""
PSIZE = 0
TOTAL = 0
SHA = ""


def build(size: int, seed: str) -> None:
    global PATTERN, PSIZE, TOTAL, SHA
    PSIZE = 1 << 20
    PATTERN = hashlib.shake_256(f"taskd-accept-{seed}".encode()).digest(PSIZE)
    TOTAL = size
    h = hashlib.sha256()
    sent = 0
    while sent < TOTAL:
        take = min(PSIZE, TOTAL - sent)
        h.update(PATTERN[:take])
        sent += take
    SHA = h.hexdigest()


def parse_size(text: str) -> int:
    t = text.strip().upper().replace(" ", "")
    if t.endswith("IB"):
        t = t[:-2]
    elif t.endswith("B"):
        t = t[:-1]
    units = {"K": 1 << 10, "M": 1 << 20, "G": 1 << 30, "T": 1 << 40}
    if t and t[-1] in units:
        return int(float(t[:-1]) * units[t[-1]])
    return int(t)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _range(self):
        h = self.headers.get("Range") or ""
        if not h.startswith("bytes="):
            return None, None
        spec = h[6:].split(",")[0].strip()
        start_s, _, end_s = spec.partition("-")
        try:
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else TOTAL - 1
        except ValueError:
            return None, None
        start = max(0, start)
        end = min(TOTAL - 1, end)
        if start > end:
            return -1, -1
        return start, end

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(TOTAL))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()

    def do_GET(self):
        if self.path not in ("/blob", "/"):
            self.send_error(404)
            return
        start, end = self._range()
        if start == -1:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{TOTAL}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if start is None:
            start, end = 0, TOTAL - 1
            self.send_response(200)
        else:
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{TOTAL}")
        length = end - start + 1
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        rate = ARGS.rate * 1024 * 1024 if ARGS.rate else 0
        chunk = 256 * 1024
        pos = start
        t0 = time.time()
        sent = 0
        try:
            while pos <= end:
                off = pos % PSIZE
                take = min(chunk, end - pos + 1, PSIZE - off)
                self.wfile.write(PATTERN[off:off + take])
                self.wfile.flush()
                pos += take
                sent += take
                if rate:
                    target = sent / rate
                    drift = target - (time.time() - t0)
                    if drift > 0:
                        time.sleep(min(drift, 1.0))
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *a):
        pass


def main() -> int:
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", default="1GiB")
    ap.add_argument("--rate", type=float, default=24.0, help="MiB/s，0 表示不限速")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--seed", default="v1")
    ARGS = ap.parse_args()
    build(parse_size(ARGS.size), ARGS.seed)
    srv = ThreadingHTTPServer(("127.0.0.1", ARGS.port), Handler)
    print(f"PORT={srv.server_address[1]}", flush=True)
    print(f"SIZE={TOTAL}", flush=True)
    print(f"SHA256={SHA}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
