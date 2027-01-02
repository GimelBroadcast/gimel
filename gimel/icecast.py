# -*- coding: utf-8 -*-
"""
Icecast output.

Each mount point is an ffmpeg process that receives through its standard input exactly
what goes out through the card (after the limiter), encodes it and sends it to the
server. There can be several at once (the same program in MP3 and AAC, or to two servers).

The audio thread waits for nobody: it leaves each block in a queue and goes on. If the
network stalls the queue fills up and the oldest is dropped (the listener notices a
jump), but the broadcast through the card does not even notice. If ffmpeg dies or the
server hangs up, it reconnects by itself every few seconds.

With MP3 or AAC the title of each song is also sent through the server's admin interface
(/admin/metadata).
"""

import base64
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import deque

from .language import tr
from .paths import WITHOUT_WINDOW

# format -> (ffmpeg codec, container, MIME type)
FORMATS = {
    "mp3": ("libmp3lame", "mp3", "audio/mpeg"),
    "aac": ("aac", "adts", "audio/aac"),
    "ogg": ("libvorbis", "ogg", "application/ogg"),
    "opus": ("libopus", "ogg", "application/ogg"),
}
WITH_TITLE = ("mp3", "aac")  # Ogg formats carry the title within the stream itself
RETRY = 5.0                  # seconds between connection attempts


class Stream:
    """A mount point."""

    QUEUE_MAX = 420                # blocks waiting, at most (~9 s)

    def __init__(self, ffmpeg: str, cfg, fs: int, station: str):
        self.ffmpeg = ffmpeg
        self.cfg = cfg
        self.fs = fs
        self.station = station
        self.state = "stopped"        # stopped | connecting | on_air | error
        self.detail = ""
        self.begin = 0.0  # when it connected (monotonic clock)
        self.lost = 0     # blocks dropped because of a stall
        self.last_title = ""
        self._queue = deque()
        self._end = False
        self._proc = None
        self._worker = None
        self._full_start = 0.0

    # ------------------------------------------------------------ audio thread

    def set(self, data: bytes) -> None:
        queue = self._queue
        queue.append(data)
        if len(queue) > self.QUEUE_MAX:
            try:
                queue.popleft()
            except IndexError:
                pass
            self.lost += 1
            now = time.monotonic()
            if not self._full_start:
                self._full_start = now
            elif now - self._full_start > 15.0:        # hopelessly stalled: reconnect
                self._full_start = 0.0
                self._kill()
        else:
            self._full_start = 0.0

    # ------------------------------------------------------------ control

    def start(self) -> None:
        if self._worker is not None:
            return
        self._end = False
        self._worker = threading.Thread(target=self._loop, daemon=True, name="icecast")
        self._worker.start()

    def stop(self) -> None:
        self._end = True
        self._kill()
        self.state = "stopped"
        self.detail = ""

    def _kill(self) -> None:
        p = self._proc
        if p is not None:
            try:
                if p.poll() is None:
                    p.kill()
            except Exception:
                pass

    def order(self) -> list:
        c = self.cfg
        codec, container, mime = FORMATS.get(c.format, FORMATS["mp3"])
        frequency = 48000 if c.format == "opus" else int(c.frequency)
        point = c.point if c.point.startswith("/") else "/" + c.point
        target = "icecast://%s:%s@%s:%d%s" % (
            urllib.parse.quote(c.user or "source", safe=""),
            urllib.parse.quote(c.key, safe=""), c.server.strip(), int(c.port),
            urllib.parse.quote(point))
        o = [self.ffmpeg, "-hide_banner", "-loglevel", "info", "-nostats",
             "-probesize", "32", "-analyzeduration", "0",
             "-f", "f32le", "-ar", str(self.fs), "-ac", "2", "-i", "pipe:0",
             "-vn", "-c:a", codec, "-b:a", "%dk" % int(c.bitrate),
             "-ar", str(frequency), "-ac", "2" if c.stereo else "1",
             "-content_type", mime,
             "-ice_name", c.title or self.station or "GIMEL",
             "-ice_public", "1" if c.public else "0"]
        if c.description:
            o += ["-ice_description", c.description]
        if c.genre:
            o += ["-ice_genre", c.genre]
        if c.web:
            o += ["-ice_url", c.web]
        if c.tls:
            o += ["-tls", "1"]
        o += ["-flush_packets", "1", "-f", container, target]
        return o

    def _loop(self) -> None:
        while not self._end:
            self.state = "connecting"
            self.detail = ""
            self._queue.clear()
            try:
                proc = subprocess.Popen(self.order(), stdin=subprocess.PIPE,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        creationflags=WITHOUT_WINDOW)
            except OSError as e:
                self.state, self.detail = "error", tr("could not start ffmpeg: %s") % e
                self._wait(RETRY)
                continue
            self._proc = proc
            reader = threading.Thread(target=self._read_notices, args=(proc,), daemon=True)
            reader.start()
            try:
                while not self._end and proc.poll() is None:
                    try:
                        data = self._queue.popleft()
                    except IndexError:
                        time.sleep(0.01)
                        continue
                    proc.stdin.write(data)
            except (OSError, ValueError):
                pass                                      # broken pipe: ffmpeg is dead
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
                self._kill()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    pass
                reader.join(timeout=2)
            if self._end:
                break
            self.state = "error"
            if not self.detail:
                self.detail = tr("the connection was lost")
            self._wait(RETRY)
        self.state = "stopped"
        self._worker = None

    def _wait(self, seconds: float) -> None:
        limit = time.monotonic() + seconds
        while not self._end and time.monotonic() < limit:
            time.sleep(0.1)

    def _read_notices(self, proc) -> None:
        """What ffmpeg says: it tells whether it has connected and, if not, why."""
        try:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                if line.startswith("Output #0"):
                    self.state = "on_air"             # header sent: the server has accepted
                    self.detail = ""
                    self.begin = time.monotonic()
                    if self.last_title:                # so that the listener does not have to wait for the next song
                        threading.Timer(2.5, self.title, args=(self.last_title,)).start()
                    continue
                low = line.lower()
                if any(x in low for x in ("error", "failed", "refused", "unauthorized", "forbidden",
                                          "timed out", "not found", "invalid")):
                    self.detail = translate(line)
        except Exception:
            pass

    # ------------------------------------------------------------ title

    def title(self, text: str) -> None:
        c = self.cfg
        self.last_title = text
        if not c.metadata or c.format not in WITH_TITLE or self.state != "on_air":
            return
        threading.Thread(target=self._send_title, args=(text,), daemon=True,
                         name="icecast-title").start()

    def _send_title(self, text: str) -> None:
        c = self.cfg
        point = c.point if c.point.startswith("/") else "/" + c.point
        url = "%s://%s:%d/admin/metadata?mount=%s&mode=updinfo&charset=UTF-8&song=%s" % (
            "https" if c.tls else "http", c.server.strip(), int(c.port),
            urllib.parse.quote(point, safe=""), urllib.parse.quote(text, safe=""))
        credential = base64.b64encode(("%s:%s" % (c.user or "source", c.key)).encode("utf-8"))
        req = urllib.request.Request(url, headers={"Authorization": "Basic " + credential.decode("ascii"),
                                                   "User-Agent": "GIMEL"})
        try:
            urllib.request.urlopen(req, timeout=5).close()
        except Exception:
            pass                                          # a lost title is not worth a notice


def translate(line: str) -> str:
    """The most common ffmpeg errors, in plain words."""
    low = line.lower()
    if "401" in low or "unauthorized" in low:
        return tr("the server rejects the user or the password")
    if "403" in low or "forbidden" in low:
        return tr("the server does not accept that mount point (is another source already on it?)")
    if "refused" in low:
        return tr("the server does not answer on that port (connection refused)")
    if "timed out" in low:
        return tr("the server does not respond (timed out)")
    if "failed to resolve" in low or "name or service not known" in low or "no such host" in low:
        return tr("server not found (unknown name)")
    if "unknown encoder" in low or "encoder not found" in low:
        return tr("this ffmpeg does not include the encoder for that format")
    return line[-160:]


class Broadcasts:
    """All the configured mount points."""

    def __init__(self, ffmpeg: str, engine):
        self.ffmpeg = ffmpeg
        self.engine = engine
        self.cfgs = []
        self.station = ""
        self.streams = []
        self.running = False
        self.last_title = ""

    def configure(self, cfgs: list, station: str) -> None:
        """Change the configuration; if on air, only what has changed reconnects."""
        self.cfgs = list(cfgs)
        self.station = station
        if self.running:
            self._synchronize()

    def any_active(self) -> bool:
        return any(c.active and c.server.strip() for c in self.cfgs)

    def start(self) -> None:
        self.running = True
        self._synchronize()

    def stop(self) -> None:
        self.running = False
        self.engine.tap = None
        for f in self.streams:
            f.stop()
        self.streams = []

    def _synchronize(self) -> None:
        want = [c for c in self.cfgs if c.active and c.server.strip()]
        continues, new = [], []
        for c in want:
            old_one = next((f for f in self.streams if f.cfg == c and f not in continues), None)
            if old_one is not None:
                continues.append(old_one)
                new.append(old_one)
            else:
                f = Stream(self.ffmpeg, c, self.engine.fs, self.station)
                f.last_title = self.last_title
                f.start()
                new.append(f)
        for f in self.streams:
            if f not in continues:
                f.stop()
        self.streams = new
        self.engine.tap = self._tap if new else None

    def _tap(self, block) -> None:
        """Called by the audio thread with each output block."""
        data = block.tobytes()
        for f in self.streams:
            f.set(data)

    def title(self, text: str) -> None:
        self.last_title = text
        for f in self.streams:
            f.title(text)

    def state(self) -> list:
        now = time.monotonic()
        res = []
        for f in self.streams:
            res.append({"name": f.cfg.name, "state": f.state, "detail": f.detail,
                        "seconds": now - f.begin if f.state == "on_air" else 0.0,
                        "lost": f.lost,
                        "target": "%s:%d%s" % (f.cfg.server, f.cfg.port, f.cfg.point)})
        return res
