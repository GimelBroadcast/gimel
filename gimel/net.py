# -*- coding: utf-8 -*-
"""
The network link the GIMEL programs use among themselves (CUE Server, Nexus, Link, Producer).

One TCP connection, with a shared password, that carries two things in order: messages (JSON) and
audio. The audio goes with the number of its frame, so a CUE can say "on frame N" and whoever gets
it cuts on that very sample, however long the network takes.

    handshake   client -> {"gimel": 1, "role", "name", "nonce"}      (one line of JSON each)
                server -> {"gimel": 1, "name", "nonce"}
                client -> {"proof": HMAC(key, "client" + both nonces)}
                server -> {"ok": true, "proof": HMAC(key, "server" + both nonces)}
    after that  type (1 byte), length (4), contents
                J  a message: 16 bytes of HMAC (session key, counter) + JSON
                S  an audio stream starts: JSON {"codec", "frame", "channels"}
                A  audio of that stream
                P / Q  ping and its answer: this is how the clocks are compared

The password never travels, and a message that was tampered with closes the connection. The audio is
not encrypted: over the internet, for something that must not be heard, use a VPN.
"""

import hashlib
import hmac
import json
import queue
import secrets
import socket
import struct
import subprocess
import threading
import time
from collections import deque

import numpy as np

from .language import tr
from .paths import WITHOUT_WINDOW

FS = 48000
MAX_FRAME = 8 << 20
IDLE = 12.0                 # s without hearing anything: the connection is dead
CODECS = ("opus", "pcm")


class LinkError(Exception):
    """Something to tell the user as it is."""


def split_address(address: str, port: int) -> tuple:
    """"host", "host:port", "[::1]:port" -> (host, port)."""
    a = address.strip().split("://")[-1].rstrip("/")
    if a.startswith("["):
        host, _, rest = a[1:].partition("]")
        return host, int(rest[1:]) if rest[1:].isdigit() else port
    host, sep, p = a.rpartition(":")
    if sep and p.isdigit() and ":" not in host:
        return host, int(p)
    return a, port


def _proof(key: str, who: str, a: str, b: str) -> str:
    return hmac.new(key.encode("utf-8"), ("%s|%s|%s" % (who, a, b)).encode("utf-8"), hashlib.sha256).hexdigest()


def _line(s: socket.socket) -> dict:
    """One line of the handshake, a byte at a time so as not to swallow what comes after."""
    b = bytearray()
    while not b.endswith(b"\n"):
        x = s.recv(1)
        if not x:
            raise LinkError(tr("the other end closed the connection"))
        b += x
        if len(b) > 4096:
            raise LinkError(tr("that is not a GIMEL program"))
    try:
        d = json.loads(b.decode("utf-8"))
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise LinkError(tr("that is not a GIMEL program"))
    return d


def _put_line(s: socket.socket, d: dict) -> None:
    s.sendall(json.dumps(d).encode("utf-8") + b"\n")


class Connection:
    """
    One end of an open connection. What arrives is handed, from its own thread, to
    on_message(conn, dict), on_stream(conn, dict) and on_audio(conn, bytes).
    """

    QUEUE = 4000            # messages waiting to go out: beyond that, whoever is there does not read

    def __init__(self, s: socket.socket, session: bytes, side: str, peer: dict, address: str):
        self.peer = peer                    # what the other end said it was
        self.address = address
        self.offset = 0.0                   # clock of the other end minus ours (s)
        self.rtt = 0.0
        self.open = True
        self.since = time.time()
        self.sent = self.received = 0
        self.on_message = self.on_stream = self.on_audio = self.on_close = None
        self._s = s
        self._session = session
        self._side = side
        self._n_out = self._n_in = 0
        self._queue = queue.Queue(self.QUEUE)
        self._lock = threading.Lock()
        self._pings = deque(maxlen=16)
        s.settimeout(IDLE)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def start(self) -> None:
        for f in (self._write, self._read, self._ping):
            threading.Thread(target=f, daemon=True, name="link").start()

    # ------------------------------------------------ sending

    def _mac(self, side: str, n: int, body: bytes) -> bytes:
        return hmac.new(self._session, side.encode() + struct.pack(">Q", n) + body, hashlib.sha256).digest()[:16]

    def _frame(self, kind: bytes, body: bytes) -> bool:
        if not self.open:
            return False
        try:
            self._queue.put_nowait(kind + struct.pack(">I", len(body)) + body)
            return True
        except queue.Full:
            self.close()
            return False

    def send(self, message: dict) -> bool:
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        with self._lock:                                  # the counter has to follow the order of the queue
            mac = self._mac(self._side, self._n_out, body)
            self._n_out += 1
            return self._frame(b"J", mac + body)

    def stream(self, codec: str, frame: int, channels: int = 2) -> bool:
        return self._frame(b"S", json.dumps({"codec": codec, "frame": int(frame), "channels": channels}).encode())

    def audio(self, data: bytes) -> bool:
        return self._frame(b"A", data)

    def _write(self) -> None:
        try:
            while self.open:
                b = self._queue.get()
                if b is None:
                    break
                self._s.sendall(b)
                self.sent += len(b)
        except OSError:
            pass
        self.close()

    def _ping(self) -> None:
        n = 0
        while self.open:
            self._frame(b"P", struct.pack(">d", time.time()))
            n += 1
            time.sleep(0.3 if n < 8 else 3.0)

    # ------------------------------------------------ receiving

    def _exactly(self, n: int) -> bytes:
        b = bytearray()
        while len(b) < n:
            x = self._s.recv(min(n - len(b), 65536))
            if not x:
                raise OSError("closed")
            b += x
        return bytes(b)

    def _read(self) -> None:
        other = "client" if self._side == "server" else "server"
        try:
            while self.open:
                kind, n = struct.unpack(">cI", self._exactly(5))
                if n > MAX_FRAME:
                    break
                body = self._exactly(n)
                self.received += n + 5
                if kind == b"A":
                    if self.on_audio:
                        self.on_audio(self, body)
                elif kind == b"J":
                    if not hmac.compare_digest(body[:16], self._mac(other, self._n_in, body[16:])):
                        break
                    self._n_in += 1
                    if self.on_message:
                        self.on_message(self, json.loads(body[16:].decode("utf-8")))
                elif kind == b"S":
                    if self.on_stream:
                        self.on_stream(self, json.loads(body.decode("utf-8")))
                elif kind == b"P":
                    self._frame(b"Q", body + struct.pack(">d", time.time()))
                elif kind == b"Q":
                    t0, t1 = struct.unpack(">dd", body)
                    now = time.time()
                    # the quickest round trip is the one that says most about the other clock
                    self._pings.append((now - t0, t1 - (t0 + now) / 2.0))
                    self.rtt, self.offset = min(self._pings)
        except (OSError, ValueError, struct.error):
            pass
        self.close()

    def close(self) -> None:
        with self._lock:
            if not self.open:
                return
            self.open = False
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        try:
            self._s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._s.close()
        if self.on_close:
            self.on_close(self)


class Server:
    """Listens and, once the password is checked, hands each connection to on_connect(conn)."""

    def __init__(self, port: int, key: str, name: str, on_connect, host: str = "0.0.0.0"):
        self.port, self.key, self.name, self.host = int(port), key, name, host
        self.on_connect = on_connect
        self.error = ""
        self.last_error = ""        # why the last one that tried was turned away
        self._s = None
        self._bad = {}              # address -> (failures, until when it is not listened to)

    def start(self) -> bool:
        if not self.key:
            self.error = tr("Set a password first: without one, nobody can connect.")
            return False
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((self.host, self.port))
            s.listen(16)
        except OSError as e:
            self.error = tr("Port %d cannot be opened: %s") % (self.port, e)
            return False
        self._s = s
        self.error = ""
        threading.Thread(target=self._accept, args=(s,), daemon=True, name="link-server").start()
        return True

    def stop(self) -> None:
        s, self._s = self._s, None
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)              # on Linux, close() alone does not wake up accept()
            except OSError:
                pass
            s.close()

    def _accept(self, s) -> None:
        while self._s is s:
            try:
                c, address = s.accept()
            except OSError:
                return
            threading.Thread(target=self._shake, args=(c, address[0]), daemon=True, name="link-in").start()

    def _shake(self, c, address: str) -> None:
        n, until = self._bad.get(address, (0, 0.0))
        if time.monotonic() < until:
            c.close()
            return
        try:
            c.settimeout(8.0)
            hello = _line(c)
            if hello.get("gimel") != 1:
                raise LinkError(tr("that is not a GIMEL program"))
            mine, theirs = secrets.token_hex(16), str(hello.get("nonce", ""))
            _put_line(c, {"gimel": 1, "name": self.name, "nonce": mine})
            given = str(_line(c).get("proof", ""))
            if not hmac.compare_digest(given.encode(), _proof(self.key, "client", theirs, mine).encode()):
                self._bad[address] = (n + 1, time.monotonic() + (0.0 if n < 4 else min(300.0, 5.0 * 2 ** (n - 4))))
                _put_line(c, {"ok": False, "error": "key"})
                raise LinkError(tr("wrong password"))
            self._bad.pop(address, None)
            _put_line(c, {"ok": True, "proof": _proof(self.key, "server", theirs, mine)})
            session = _proof(self.key, "session", theirs, mine).encode()
            conn = Connection(c, session, "server", hello, address)
        except (LinkError, OSError) as e:
            self.last_error = "%s: %s" % (address, e)
            c.close()
            return
        self.on_connect(conn)
        conn.start()


def connect(address: str, port: int, key: str, role: str, name: str, **more) -> Connection:
    """Open a connection to a Server. Raises LinkError with the reason if it is not possible."""
    host, port = split_address(address, port)
    if not host:
        raise LinkError(tr("the address is missing"))
    try:
        s = socket.create_connection((host, port), timeout=6.0)
    except OSError as e:
        raise LinkError(tr("%s does not answer: %s") % (address, e.strerror or e))
    try:
        mine = secrets.token_hex(16)
        _put_line(s, dict(more, gimel=1, role=role, name=name, nonce=mine))
        hello = _line(s)
        theirs = str(hello.get("nonce", ""))
        _put_line(s, {"proof": _proof(key, "client", mine, theirs)})
        r = _line(s)
        if not r.get("ok"):
            raise LinkError(tr("wrong password"))
        if not hmac.compare_digest(str(r.get("proof", "")).encode(), _proof(key, "server", mine, theirs).encode()):
            raise LinkError(tr("the other end does not know the password"))
        return Connection(s, _proof(key, "session", mine, theirs).encode(), "client", hello, "%s:%d" % (host, port))
    except (LinkError, OSError) as e:
        s.close()
        raise e if isinstance(e, LinkError) else LinkError(str(e))


class Client:
    """A connection that is always there: if it drops, it is opened again."""

    def __init__(self, address: str, port: int, key: str, role: str, name: str, on_connect, **more):
        self.args = (address, port, key, role, name)
        self.more = more
        self.on_connect = on_connect            # called with each new connection, before it starts
        self.conn = None
        self.error = ""
        self._exit_ = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="link-client").start()

    @property
    def connected(self) -> bool:
        return self.conn is not None and self.conn.open

    def send(self, message: dict) -> bool:
        c = self.conn
        return c is not None and c.send(message)

    def _loop(self) -> None:
        wait = 0.5
        while not self._exit_.is_set():
            try:
                c = connect(*self.args, **self.more)
            except LinkError as e:
                self.error = str(e)
                self._exit_.wait(wait)
                wait = min(10.0, wait * 1.6)
                continue
            self.error, wait = "", 0.5
            closed = threading.Event()
            self.on_connect(c)
            before = c.on_close
            c.on_close = lambda x: (closed.set(), before and before(x))
            self.conn = c
            c.start()
            while not closed.wait(0.5) and not self._exit_.is_set():
                pass
            c.close()
            self.error = tr("the connection was lost")
        self.conn = None

    def close(self) -> None:
        self._exit_.set()
        if self.conn is not None:
            self.conn.close()


# ---------------------------------------------------------------- audio over the link

class AudioSender:
    """
    The audio of an engine (or a card), to one connection. feed() is called with each block by the
    audio thread and never waits: the work is done in another one.

    Opus goes through an ffmpeg of its own, from its first page: that is why whoever connects later
    gets a new stream (a new AudioSender) and never picks up one halfway, and why frame numbers
    still add up after decoding.
    """

    def __init__(self, ffmpeg: str, conn: Connection, codec: str = "opus", bitrate: int = 192):
        self.conn = conn
        self.codec = codec if codec in CODECS else "opus"
        self.lost = 0
        self._ffmpeg = ffmpeg
        self._bitrate = int(bitrate)
        self._queue = deque()
        self._ready = threading.Event()
        self._next = None                  # frame that should come now
        self._proc = None
        self._end = False
        threading.Thread(target=self._loop, daemon=True, name="link-audio").start()

    def feed(self, frame: int, block: np.ndarray) -> None:
        if len(self._queue) > 400:                        # ~8 s: whoever is there cannot keep up
            self.lost += 1
            return
        self._queue.append((int(frame), np.array(block, dtype=np.float32)))
        self._ready.set()

    def close(self) -> None:
        self._end = True
        self._ready.set()

    def _restart(self, frame: int) -> None:
        self._stop_encoder()
        self.conn.stream(self.codec, frame)
        if self.codec == "opus":
            p = self._proc = subprocess.Popen(
                [self._ffmpeg, "-v", "error", "-probesize", "32", "-analyzeduration", "0", "-f", "f32le",
                 "-ar", str(FS), "-ac", "2", "-i", "pipe:0", "-c:a", "libopus", "-b:a", "%dk" % self._bitrate,
                 "-application", "audio", "-frame_duration", "20", "-page_duration", "20000", "-flush_packets", "1",
                 "-f", "ogg", "pipe:1"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                creationflags=WITHOUT_WINDOW)
            threading.Thread(target=self._pages, args=(p,), daemon=True, name="link-opus").start()

    def _pages(self, p) -> None:
        while True:
            b = p.stdout.read(4096)
            if not b:
                break
            if p is self._proc:
                self.conn.audio(b)
        p.stdout.close()
        p.wait()

    def _stop_encoder(self) -> None:
        p, self._proc = self._proc, None
        if p is not None:
            try:
                p.stdin.close()
            except OSError:
                pass
            p.kill()

    def _loop(self) -> None:
        while not self._end and self.conn.open:
            self._ready.wait(1.0)
            self._ready.clear()
            while self._queue and not self._end:
                frame, x = self._queue.popleft()
                if self._next is None or frame != self._next:
                    self._restart(frame)                 # a jump: the stream starts over at that frame
                self._next = frame + len(x)
                try:
                    if self.codec == "pcm":
                        self.conn.audio((np.clip(x, -1.0, 1.0) * 32767.0).round().astype("<i2").tobytes())
                    else:
                        self._proc.stdin.write(x.astype("<f4").tobytes())
                except OSError:
                    self._next = None
        self._stop_encoder()


class AudioReceiver:
    """What comes through a connection, decoded: on_audio(frame, block n x 2) from its own thread."""

    def __init__(self, ffmpeg: str, conn: Connection, on_audio):
        self._ffmpeg = ffmpeg
        self._on_audio = on_audio
        self._codec = ""
        self._frame = 0
        self._proc = None
        conn.on_stream = self._stream
        conn.on_audio = self._data

    def _stream(self, _, d: dict) -> None:
        self.close()
        self._codec, self._frame = str(d.get("codec")), int(d.get("frame", 0))
        if self._codec == "opus":
            p = self._proc = subprocess.Popen(
                [self._ffmpeg, "-v", "error", "-flags", "low_delay", "-probesize", "4096",
                 "-analyzeduration", "0", "-f", "ogg", "-i", "pipe:0", "-ac", "2", "-ar", str(FS), "-f", "f32le",
                 "-flush_packets", "1", "pipe:1"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0,
                creationflags=WITHOUT_WINDOW)
            threading.Thread(target=self._decoded, args=(p, self._frame), daemon=True, name="link-decoder").start()

    def _data(self, _, b: bytes) -> None:
        if self._codec == "pcm":
            x = np.frombuffer(b, dtype="<i2").reshape(-1, 2).astype(np.float32) / 32767.0
            self._on_audio(self._frame, x)
            self._frame += len(x)
        elif self._proc is not None:
            try:
                self._proc.stdin.write(b)
            except OSError:
                pass

    def _decoded(self, p, frame: int) -> None:
        rest = b""
        while True:
            b = p.stdout.read(8192)
            if not b:
                break
            b = rest + b
            n = len(b) // 8
            rest = b[n * 8:]
            if n and p is self._proc:
                self._on_audio(frame, np.frombuffer(b, dtype="<f4", count=n * 2).reshape(-1, 2).copy())
                frame += n
        p.stdout.close()
        p.wait()

    def close(self) -> None:
        p, self._proc = self._proc, None
        if p is not None:
            try:
                p.stdin.close()
            except OSError:
                pass
            p.kill()
