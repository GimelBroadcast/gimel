# -*- coding: utf-8 -*-
"""
Receptor de CUE de muestra: escucha en los puertos que propone GIMEL (HTTP en
el 8951, TCP y UDP en el 8952) y escribe lo que llega, con su hora.

    python herramientas/servidor_cue.py
"""

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def decir(via: str, de: str, texto: str) -> None:
    t = time.time()
    print("%s.%03d  %-4s %-15s  %s" % (time.strftime("%H:%M:%S", time.localtime(t)), t % 1 * 1000, via, de, texto), flush=True)


class Http(BaseHTTPRequestHandler):
    def _atender(self) -> None:
        n = int(self.headers.get("Content-Length") or 0)
        decir("HTTP", self.client_address[0], self.rfile.read(n).decode("utf-8", "replace") or self.path)
        self.send_response(204)
        self.end_headers()

    do_POST = do_GET = _atender

    def log_message(self, *_):
        pass


def tcp() -> None:
    s = socket.create_server(("", 8952))
    while True:
        c, de = s.accept()
        with c:
            c.settimeout(5)
            try:
                decir("TCP", de[0], c.recv(65536).decode("utf-8", "replace").strip())
            except OSError:
                pass


def udp() -> None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", 8952))
    while True:
        d, de = s.recvfrom(65536)
        decir("UDP", de[0], d.decode("utf-8", "replace").strip())


if __name__ == "__main__":
    for f in (tcp, udp):
        threading.Thread(target=f, daemon=True).start()
    print("Esperando CUE: HTTP en el 8951, TCP y UDP en el 8952. Ctrl+C para salir.")
    try:
        ThreadingHTTPServer(("", 8951), Http).serve_forever()
    except KeyboardInterrupt:
        pass
