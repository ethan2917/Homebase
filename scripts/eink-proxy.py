#!/usr/bin/env python3
"""Serve Homebase's e-reader sleep screen on another port, for readers already set up for one.

The reader asks http://PI:8096/sleep.bmp; this passes the request to Homebase on 8095. If
Homebase doesn't answer, it returns an error, so the reader keeps the image it already has.

  python3 eink-proxy.py            # listens on 8096, asks http://localhost:8095
  PORT=8096 HOMEBASE=http://localhost:8095 python3 eink-proxy.py
"""
import os
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.getenv("PORT", "8096"))
HOMEBASE = os.getenv("HOMEBASE", "http://localhost:8095").rstrip("/")


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if not self.path.startswith("/sleep.bmp"):
            self.send_error(404)
            return
        try:
            with urllib.request.urlopen(HOMEBASE + self.path, timeout=8) as r:
                data = r.read()
        except Exception as e:  # noqa: BLE001
            self.send_error(502, f"Homebase didn't answer: {e}")
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/bmp")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
