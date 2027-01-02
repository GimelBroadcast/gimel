# -*- coding: utf-8 -*-
"""
Sample CUE receiver: listens on the ports GIMEL suggests (HTTP on 8951, TCP and UDP on 8952) and writes what arrives,
with its time.

    python tools/cue_receiver.py
"""

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def say(via: str, de: str, text: str) -> None:
    t = time.time()
    print("%s.%03d  %-4s %-15s  %s" % (time.strftime("%H:%M:%S", time.localtime(t)), t % 1 * 1000, via, de, text), flush=True)


class Http(BaseHTTPRequestHandler):
    def _serve(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        say("HTTP", self.client_address[0], self.rfile.read(n).decode("utf-8", "replace") or self.path)
        self.send_response(204)
        self.end_headers()

    do_POST = do_GET = _serve

    def log_message(self, *_):
        pass


def tcp() -> None:
    s = socket.create_server(("", 8952))
    while True:
        c, de = s.accept()
        with c:
            c.settimeout(5)
            try:
                say("TCP", de[0], c.recv(65536).decode("utf-8", "replace").strip())
            except OSError:
                pass


def udp() -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", 8952))
    while True:
        d, de = s.recvfrom(65536)
        say("UDP", de[0], d.decode("utf-8", "replace").strip())


if __name__ == "__main__":
    for f in (tcp, udp):
        threading.Thread(target=f, daemon=True).start()
    print("Waiting for CUEs: HTTP on 8951, TCP and UDP on 8952. Ctrl+C to quit.")
    try:
        ThreadingHTTPServer(("", 8951), Http).serve_forever()
    except KeyboardInterrupt:
        pass
