# -*- coding: utf-8 -*-
"""
Break and rejoin CUEs, and the now-playing title.

A CUE is a notice to another system: "I am going to ads, for this long" and "I am
back". It is sent to as many servers as configured, each its own way:

    http      POST of the message to a URL (GET if the message is empty)
    tcp       the message, one line, to host:port
    udp       the message in a datagram to host:port
    file      the message written to a file
    dtmf      the digits of the message as tones within the audio itself

The playout schedules them a few seconds in advance with the exact clock time they
are due; a thread waits for that time and sends them. Each one goes in its own
thread: a dead server delays neither the others nor the broadcast.

Message variables: {event} {station} {block} {duration} {content} {silence} {time}
{date} {epoch}. `event` is break in the break CUE and endbreak in the rejoin one,
whatever the program language; `duration` is the time from one to the other;
`content`, how long the spots last.
"""

import heapq
import itertools
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime

import numpy as np

from .config import CUE_BREAK, CUE_ENDBREAK
from .language import tr

_RE_VAR = re.compile(r"\{(\w+)\}")
# the names the variables had up to 1.3: whoever typed their own messages keeps them working
_OLD_NAMES = {"evento": "event", "emisora": "station", "bloque": "block", "duracion": "duration",
              "contenido": "content", "silencio": "silence", "hora": "time", "fecha": "date",
              "texto": "text", "artista": "artist", "titulo": "title", "tipo": "kind"}
_ESCAPES = {"\\n": "\n", "\\r": "\r", "\\t": "\t"}


def number(x: float) -> str:
    """60 -> '60', 63.364 -> '63.364'."""
    s = "%.3f" % x
    return s.rstrip("0").rstrip(".") if "." in s else s


def variables(event: str, when: float, **more) -> dict:
    d = datetime.fromtimestamp(when)
    v = {"event": event, "time": d.strftime("%H:%M:%S.") + "%03d" % (d.microsecond // 1000),
         "date": d.strftime("%Y-%m-%d"), "epoch": "%.3f" % when}
    for k, x in more.items():
        v[k] = number(x) if isinstance(x, float) else str(x)
    return v


def compose(template: str, data: dict, url: bool = False) -> str:
    """Replace the known {variables}; everything else (the braces of a JSON) is left as it is."""
    def change(m):
        k = _OLD_NAMES.get(m.group(1), m.group(1))
        if k not in data:
            return m.group(0)
        return urllib.parse.quote(data[k], safe="") if url else data[k]
    text = _RE_VAR.sub(change, template)
    if not url:
        for a, b in _ESCAPES.items():
            text = text.replace(a, b)
    return text


def _host_port(target: str):
    host, _, port = target.strip().rpartition(":")
    return host.strip("[]") or "127.0.0.1", int(port)


def send(kind: str, target: str, text: str, data: dict) -> str:
    """Send one. Returns a summary of the result; raises if it fails."""
    if kind == "http":
        url = compose(target, data, url=True)
        if text.strip():
            json_ = text.lstrip()[:1] in "{["
            req = urllib.request.Request(
                url, data=text.encode("utf-8"), method="POST",
                headers={"Content-Type": "application/json" if json_ else "text/plain; charset=utf-8"})
        else:
            req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=3) as r:
            return "HTTP %d" % r.status
    if kind == "tcp":
        with socket.create_connection(_host_port(target), timeout=3) as s:
            s.sendall(text.encode("utf-8") + (b"" if text.endswith("\n") else b"\n"))
        return tr("sent")
    if kind == "udp":
        host, port = _host_port(target)
        familia = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(familia, socket.SOCK_DGRAM) as s:
            s.sendto(text.encode("utf-8"), (host, port))
        return tr("sent")
    if kind == "file":
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, target)
        return tr("written")
    raise ValueError(tr("unknown destination type: %s") % kind)


# ---------------------------------------------------------------- DTMF

_DTMF_ROWS = (697.0, 770.0, 852.0, 941.0)
_DTMF_COLS = (1209.0, 1336.0, 1477.0, 1633.0)
_DTMF_KEYS = "123A456B789C*0#D"


def dtmf_tones(text: str, fs: int = 48000, level: float = 0.25,
               tone: float = 0.08, pause: float = 0.06) -> np.ndarray:
    """The digits of `text` as DTMF tones (stereo). Anything that is not a key is ignored."""
    n_t, n_p = int(tone * fs), int(pause * fs)
    t = np.arange(n_t) / float(fs)
    border = np.minimum(1.0, np.minimum(np.arange(n_t), np.arange(n_t)[::-1]) / (0.004 * fs))
    chunks = []
    for ch in text.upper():
        i = _DTMF_KEYS.find(ch)
        if i < 0:
            continue
        s = (np.sin(2 * np.pi * _DTMF_ROWS[i // 4] * t)
             + np.sin(2 * np.pi * _DTMF_COLS[i % 4] * t)) * (level / 2.0) * border
        chunks.append(s)
        chunks.append(np.zeros(n_p))
    if not chunks:
        return np.zeros((0, 2), dtype=np.float32)
    mono = np.concatenate(chunks).astype(np.float32)
    return np.stack([mono, mono], axis=1)


# ---------------------------------------------------------------- sending

class Cues:
    def __init__(self, cfg_cue, simulated: bool = False):
        self.cfg = cfg_cue
        self.simulated = simulated
        self.scheduled = []            # simulation: (when, event, data)
        self.sent = deque(maxlen=100)  # for the interface
        self._heap = []
        self._seq = itertools.count()
        self._cond = threading.Condition()
        self._exit_ = False
        if not simulated:
            threading.Thread(target=self._loop, daemon=True, name="cues").start()

    def configure(self, cfg_cue) -> None:
        self.cfg = cfg_cue

    def close(self) -> None:
        with self._cond:
            self._exit_ = True
            self._cond.notify()

    def schedule_event(self, when: float, event: str, data: dict) -> None:
        """Fire the CUE `event` (begin | rejoin) at clock time `when`."""
        if self.simulated:
            self.scheduled.append((when, event, data))
            return
        with self._cond:
            heapq.heappush(self._heap, (when, next(self._seq), event, data))
            self._cond.notify()

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._heap and not self._exit_:
                    self._cond.wait()
                if self._exit_:
                    return
                when = self._heap[0][0]
                missing = when - time.time()
                if missing > 0.03:
                    self._cond.wait(min(missing - 0.03, 0.5))
                    continue
                _, _, event, data = heapq.heappop(self._heap)
            if missing > 0:
                time.sleep(missing)                         # the last milliseconds, fine-tuned
            self.go_live(event, data)

    def go_live(self, event: str, data: dict) -> None:
        for d in list(self.cfg.targets):
            if d.active and d.kind != "dtmf":
                threading.Thread(target=self._send, args=(d, event, data),
                                 daemon=True, name="cue").start()

    def _send(self, d, event: str, data: dict) -> None:
        text = compose(d.beginning if event == "beginning" else d.rejoin, data)
        result = ""
        attempts = 1 + (max(0, int(self.cfg.retries)) if d.kind in ("http", "tcp") else 0)
        for i in range(attempts):
            try:
                result = send(d.kind, d.target, text, data)
                break
            except Exception as e:
                result = "ERROR: %s" % e
                time.sleep(0.25)
        self.sent.append({"hour": time.time(), "event": event, "name": d.name,
                          "target": d.target, "kind": d.kind, "text": text,
                          "result": result})

    def test(self, d, event: str = "beginning") -> str:
        """Test send to one target, right now. Returns the result."""
        data = variables(CUE_BREAK if event == "beginning" else CUE_ENDBREAK, time.time(),
                         station="PRUEBA", block="Prueba", duration=60.0, content=60.0,
                         silence=5.0)
        if d.kind == "dtmf":
            return tr("DTMF tones are only sent while on air")
        try:
            text = compose(d.beginning if event == "beginning" else d.rejoin, data)
            return send(d.kind, d.target, text, data)
        except Exception as e:
            return "ERROR: %s" % e


class NowPlaying:
    """What is playing, to a text file or a URL (for RDS or streaming)."""

    def __init__(self, cfg_meta):
        self.cfg = cfg_meta
        self.latest = ""
        self.extra = None                 # function(text): Icecast wants it too
        # An aux list that announces its own items keeps the title while it plays: whatever the main
        # broadcast (still running underneath) announces meanwhile is kept for later.
        self.held = False
        self._pending = None

    def configure(self, cfg_meta) -> None:
        self.cfg = cfg_meta

    def release(self) -> bool:
        """
        The aux list lets go of the title: the last one of the main broadcast goes out. False if
        there was nothing kept.
        """
        self.held = False
        p, self._pending = self._pending, None
        if p is None:
            return False
        self.announce(*p)
        return True

    def announce(self, kind: str, title: str, artist: str, station: str, aux: bool = False) -> None:
        if self.held and not aux:
            self._pending = (kind, title, artist, station)
            return
        c = self.cfg
        data = {"title": title, "artist": artist, "station": station, "kind": kind}
        if kind == "song":
            text = compose(c.template or "{artist} - {title}", data).strip(" -")
        elif c.songs_only or not c.rest_text:
            return
        else:
            text = compose(c.rest_text, data)
        if text == self.latest:
            return
        self.latest = text
        if self.extra is not None:
            try:
                self.extra(text)
            except Exception:
                pass
        if c.active:
            threading.Thread(target=self._take_out, args=(text,), daemon=True, name="title").start()

    def _take_out(self, text: str) -> None:
        c = self.cfg
        try:
            if c.file:
                send("file", c.file, text, {})
        except Exception:
            pass
        try:
            if c.url:
                send("http", c.url, "", {"text": text})
        except Exception:
            pass
