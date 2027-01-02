# -*- coding: utf-8 -*-
"""
GIMEL CUE Server: between the network's Playout and the local stations.

    GIMEL Playout --(audio and CUEs)--> CUE Server --(audio and CUEs)--> GIMEL Nexus, GIMEL Nexus...

The Playout publishes here its audio, numbered sample by sample, and its CUEs; each Nexus connects, says
which quality it wants, and gets both. The server also takes CUEs from other automation systems, in plain
text (TCP and UDP: "break 60", "endbreak") or over HTTP (POST /cue with that same text or with the JSON
GIMEL sends to its CUE targets), and the ones sent by hand from its window.

It keeps a record of each CUE and of when each station says it has executed it.
"""

import json
import os
import re
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config as config_module
from . import net, paths
from .language import tr
from .nexus import CUE_PORT
from .remote import serve

MAX_TEXT = 65536


@dataclass
class CueServerConfig:
    name: str = "GIMEL"
    port: int = CUE_PORT
    key: str = ""
    text: bool = False               # also listen for plain text CUEs, from other systems
    text_port: int = 8962            # TCP and UDP
    http_port: int = 8963
    text_allowed: str = ""           # addresses they are accepted from; empty = this machine only
    language: str = "es"


def parse_text(text: str) -> dict:
    """"break 60", "local 3600 MADRID", "endbreak", or GIMEL's JSON -> a CUE, or None."""
    text = text.strip()
    if text.startswith("{"):
        try:
            d = json.loads(text)
        except ValueError:
            return None
        event = str(d.get("event") or d.get("evento") or "")
        duration = d.get("duration", d.get("duracion", 0))
        kind, codes, block = d.get("kind"), d.get("codes"), d.get("block") or d.get("bloque")
    else:
        m = re.match(r"(?i)(break|local|endbreak|cue-out|cue-in)\b[\s:]*([\d.]+)?\s*(.*)$", text)
        if not m:
            return None
        event, duration = m.group(1).lower(), m.group(2) or 0
        kind = "local" if event == "local" else "ads"
        event = {"local": "break", "cue-out": "break", "cue-in": "endbreak"}.get(event, event)
        codes, block = m.group(3) if kind == "local" else "", ""
    if event not in ("break", "endbreak"):
        return None
    try:
        duration = float(duration or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return {"event": event, "kind": "local" if kind == "local" else "ads", "duration": duration,
            "codes": str(codes or ""), "block": str(block or "")}


class _Station:
    def __init__(self, conn, sender):
        self.conn = conn
        self.sender = sender
        self.did = None                # the last thing it said it did: {what, id, wall}


class CueServer:
    def __init__(self, data: str, cfg: CueServerConfig = None):
        self.data = data
        os.makedirs(data, exist_ok=True)
        self.path_cfg = os.path.join(data, "cue_server.json")
        self.cfg = cfg or config_module.load_as(CueServerConfig, self.path_cfg)
        self.ffmpeg = paths.find_ffmpeg()
        self.playout = None                 # the connection of the network's Playout
        self.stations = []
        self.log = deque(maxlen=300)        # {t, event, kind, codes, duration, block, from, to}
        self.active = None                  # the break under way, for whoever connects in the middle
        self.error = ""
        self.audio_at = 0.0                 # when audio last came in
        self._frame = None                  # the last frame that came in
        self._clock = None
        self._n = 0
        self._srv = None
        self._extra = []
        self._receiver = None
        self._lock = threading.RLock()
        self._end = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="cue-server").start()

    def start(self) -> bool:
        self.stop()
        c = self.cfg
        self._srv = net.Server(c.port, c.key, c.name, self._connected)
        ok = self._srv.start()
        self.error = self._srv.error
        if c.text:
            self._listen_text()
        return ok

    def stop(self) -> None:
        srv, self._srv = self._srv, None
        if srv is not None:
            srv.stop()
        for f in self._extra:
            try:
                f()
            except OSError:
                pass
        self._extra = []
        with self._lock:
            conns = [s.conn for s in self.stations] + ([self.playout] if self.playout else [])
        for c in conns:
            c.close()

    def close(self) -> None:
        self._end.set()
        self.stop()

    def save_config(self, cfg: CueServerConfig) -> str:
        self.cfg = cfg
        config_module.save(cfg, self.path_cfg)
        self.start()
        return self.error

    # ------------------------------------------------------------ connections

    def _connected(self, conn) -> None:
        role = conn.peer.get("role")
        if role == "playout":
            with self._lock:
                old, self.playout = self.playout, conn
                self._clock = None
            if old is not None:
                old.close()                               # there is one network: the last to arrive is the one that counts
            self._receiver = net.AudioReceiver(self.ffmpeg, conn, self._audio)
            conn.on_message = self._from_playout
            conn.on_close = self._playout_gone
        elif role == "nexus":
            codec = conn.peer.get("codec")
            bitrate = min(320, max(48, int(conn.peer.get("bitrate") or 192)))
            s = _Station(conn, net.AudioSender(self.ffmpeg, conn, codec, bitrate) if codec in net.CODECS else None)

            def message(_, d):
                if d.get("type") == "did":
                    s.did = {"what": d.get("what"), "id": d.get("id"), "wall": float(d.get("wall") or 0) - conn.offset}
            conn.on_message = message
            conn.on_close = lambda c: self._station_gone(s)
            with self._lock:
                self.stations.append(s)
                a = self.active
            threading.Timer(1.5, self._catch_up, args=(s, a)).start()
        elif role == "control":
            serve(conn, self.state, self.act)
        else:
            conn.close()

    def act(self, d: dict) -> tuple:
        """An order from GIMEL Control."""
        what = d.get("action")
        if what not in ("break", "endbreak"):
            return False, tr("unknown action")
        self.by_hand(what, "local" if d.get("kind") == "local" else "ads", float(d.get("seconds") or 0),
                     str(d.get("codes") or ""), who="GIMEL Control")
        return True, ""

    def _catch_up(self, s: _Station, a) -> None:
        """A station that connects halfway through its local programming joins what is left of it."""
        if a is not None and a is self.active and a["kind"] == "local":
            s.conn.send(dict(a, type="cue"))

    def _playout_gone(self, conn) -> None:
        with self._lock:
            if self.playout is conn:
                self.playout = None
                if self._receiver is not None:
                    self._receiver.close()

    def _station_gone(self, s: _Station) -> None:
        with self._lock:
            if s in self.stations:
                self.stations.remove(s)
        if s.sender is not None:
            s.sender.close()

    def _audio(self, frame: int, x) -> None:
        self._frame = frame + len(x)
        self.audio_at = time.monotonic()
        for s in list(self.stations):
            if s.sender is not None:
                s.sender.feed(frame, x)

    def _from_playout(self, conn, d: dict) -> None:
        if conn is not self.playout:
            return
        if d.get("type") == "clock":
            self._clock = float(d["wall"]) - conn.offset
            self._to_all({"type": "clock", "wall": self._clock})
        elif d.get("type") == "cue":
            d["wall"] = float(d.get("wall") or 0) - conn.offset     # on this machine's clock
            self.send(d, conn.peer.get("name") or "GIMEL Playout")

    def _to_all(self, d: dict) -> list:
        with self._lock:
            stations = list(self.stations)
        return [s for s in stations if s.conn.send(d)]

    # ------------------------------------------------------------ CUEs

    def send(self, d: dict, who: str) -> None:
        """Send a CUE to every station and put it on record."""
        keep = {k: d.get(k) for k in ("event", "id", "kind", "codes", "frame", "wall", "duration", "block")}
        got = self._to_all(dict(keep, type="cue"))
        with self._lock:
            if keep["event"] == "break":
                self.active = keep
            else:
                self.active = None
        self.log.appendleft(dict(keep, t=time.time(), who=who, n=len(got)))

    def by_hand(self, event: str, kind: str = "ads", duration: float = 0.0, codes: str = "", block: str = "",
                who: str = "") -> None:
        """A CUE that comes from a person or from another system: now."""
        with self._lock:
            self._n += 1
            fresh = time.monotonic() - self.audio_at < 2.0
            a = self.active
            if event == "endbreak":
                kind, codes = (a["kind"], a["codes"]) if a else (kind, codes)
            ident = "hand-%d-%d" % (int(time.time()), self._n) if event == "break" or a is None else a["id"]
            frame = self._frame if fresh else None
        self.send({"event": event, "id": ident, "kind": kind, "codes": codes, "duration": duration, "frame": frame,
                   "wall": time.time(), "block": block or tr("By hand")}, who or tr("By hand"))

    def _from_text(self, text: str, address: str) -> bool:
        allowed = config_module.codes(self.cfg.text_allowed) or {"127.0.0.1", "::1"}
        if address.upper() not in allowed:
            return False
        d = parse_text(text[:MAX_TEXT])
        if d is None:
            return False
        self.by_hand(d["event"], d["kind"], d["duration"], d["codes"], d["block"], address)
        return True

    def _listen_text(self) -> None:
        me, c = self, self.cfg
        host = "0.0.0.0" if c.text_allowed.strip() else "127.0.0.1"

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                n = min(MAX_TEXT, int(self.headers.get("Content-Length") or 0))
                ok = me._from_text(self.rfile.read(n).decode("utf-8", "replace"), self.client_address[0])
                self.send_response(204 if ok else 400)
                self.end_headers()

            def log_message(self, *_):
                pass

        try:
            h = ThreadingHTTPServer((host, c.http_port), Handler)
            threading.Thread(target=h.serve_forever, daemon=True, name="cue-http").start()
            self._extra.append(lambda: (h.shutdown(), h.server_close()))
            t = socket.create_server((host, c.text_port))
            u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            u.bind((host, c.text_port))
        except OSError as e:
            self.error = (self.error + "  " if self.error else "") + tr("Plain text CUEs: %s") % e
            return
        self._extra += [t.close, u.close]

        def one(s, a):
            with s:
                s.settimeout(30.0)
                try:
                    with s.makefile("r", encoding="utf-8", errors="replace") as fh:
                        for line in fh:
                            if line.strip():
                                me._from_text(line, a[0])
                except OSError:
                    pass

        def tcp():
            while True:
                try:
                    s, a = t.accept()
                except OSError:
                    return
                threading.Thread(target=one, args=(s, a), daemon=True).start()

        def udp():
            while True:
                try:
                    b, a = u.recvfrom(MAX_TEXT)
                except OSError:
                    return
                me._from_text(b.decode("utf-8", "replace"), a[0])
        for f in (tcp, udp):
            threading.Thread(target=f, daemon=True, name="cue-text").start()

    # ------------------------------------------------------------ state

    def _loop(self) -> None:
        while not self._end.wait(1.0):
            p = self.playout
            if p is not None:
                p.send({"type": "state", "stations": [s.conn.peer.get("name", "") for s in list(self.stations)]})
            a = self.active
            if a is not None and a["duration"] and time.time() > a["wall"] + a["duration"] + 5.0:
                self.active = None

    def state(self) -> dict:
        p = self.playout
        now = time.time()
        rows = []
        for s in list(self.stations):
            did = s.did
            rows.append({"name": s.conn.peer.get("name", ""), "address": s.conn.address, "since": s.conn.since,
                         "rtt": s.conn.rtt, "codec": s.sender.codec if s.sender else "",
                         "kbps": s.conn.sent * 8 / 1000.0 / max(1.0, now - s.conn.since),
                         "lost": s.sender.lost if s.sender else 0,
                         "away": bool(did and did["what"] == "away"), "did": did})
        return {"program": "cue_server", "station": self.cfg.name, "playout": p.peer.get("name", "") if p else "",
                "audio": time.monotonic() - self.audio_at < 2.0, "stations": rows, "active": self.active,
                "error": self.error, "rejected": self._srv.last_error if self._srv else "", "log": list(self.log)[:60],
                "clock": now}
