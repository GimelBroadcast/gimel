# -*- coding: utf-8 -*-
"""
Passing programs (.gpa) from one computer to another.

One side shares a folder (the GIMEL Playout where they will be broadcast, or a GIMEL Producer); the other,
always a Producer, sees what is in it, brings a program over, records the voice tracks, and sends it back.

    {"type": "list"}                              -> {"type": "programs", "programs": [{name, size, t, ...}]}
    {"type": "get", "name"}                       -> {"type": "file", "name", "size"}, the bytes, {"type": "end", "sha"}
    {"type": "put", "name", "size"}, the bytes, {"type": "end", "sha"} -> {"type": "done", "ok", "message"}

A program that arrives replaces the one with its name only once it is complete and has been checked; the one
there was is kept next to it, as .previous.gpa.
"""

import hashlib
import os
import queue
import threading
import time
from dataclasses import dataclass

from . import net
from .language import tr
from .net import LinkError
from .paths import EXT_PROGRAM

PORT = 8969
CHUNK = 256 * 1024
PREVIOUS = ".previous" + EXT_PROGRAM


@dataclass
class Sharing:
    active: bool = False
    folder: str = ""
    key: str = ""


def _good_name(name: str) -> str:
    """Only a file name, and only a .gpa: whoever connects does not choose where it goes."""
    name = os.path.basename(str(name).replace("\\", "/")).strip()
    if not name.lower().endswith(EXT_PROGRAM) or name.startswith(".") or any(c in name for c in '<>:"|?*\0'):
        raise LinkError(tr("that is not the name of a program"))
    return name


def _send_file(conn, path: str, kind: str, progress=None, cancel=None) -> None:
    size, sha, done = os.path.getsize(path), hashlib.sha256(), 0
    conn.send({"type": kind, "name": os.path.basename(path), "size": size})
    with open(path, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            if cancel is not None and cancel():
                conn.close()
                raise LinkError(tr("Cancelled."))
            sha.update(b)
            while conn.open and conn._queue.qsize() > 16:       # as fast as the line takes it, and no faster
                time.sleep(0.01)
            if not conn.audio(b):
                raise LinkError(tr("the connection was lost"))
            done += len(b)
            if progress is not None:
                progress(done / max(1, size))
    conn.send({"type": "end", "sha": sha.hexdigest()})


class _Incoming:
    """A file that is arriving."""

    def __init__(self, folder: str, name: str, size: int):
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, _good_name(name))
        self.size, self.done = int(size), 0
        self._tmp = self.path + ".part"
        self._sha = hashlib.sha256()
        self._fh = open(self._tmp, "wb")

    def write(self, b: bytes) -> None:
        self.done += len(b)
        if self.done > self.size:
            self.drop()
            raise LinkError(tr("the file arrived damaged"))
        self._sha.update(b)
        self._fh.write(b)

    def finish(self, sha: str, keep: bool = True) -> str:
        self._fh.close()
        from .program import read_sheet
        try:
            if self.done != self.size or sha != self._sha.hexdigest():
                raise LinkError(tr("the file arrived damaged"))
            read_sheet(self._tmp)                         # and it has to be a program
            if os.path.exists(self.path) and keep:
                os.replace(self.path, self.path[:-len(EXT_PROGRAM)] + PREVIOUS)
            os.replace(self._tmp, self.path)
        except PermissionError:
            raise LinkError(tr("%s is in use: it may be on air. Try again later, or with another name.")
                            % os.path.basename(self.path))
        finally:
            self.drop()
        return self.path

    def drop(self) -> None:
        self._fh.close()
        try:
            os.remove(self._tmp)
        except OSError:
            pass


def programs_in(folder: str) -> list:
    from .program import read_sheet
    res = []
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return res
    for f in names:
        if not f.lower().endswith(EXT_PROGRAM) or f.endswith(PREVIOUS):
            continue
        p = os.path.join(folder, f)
        try:
            d = read_sheet(p)
            m = d.get("moments") or []
            res.append({"name": f, "title": d.get("name", ""), "station": d.get("station", ""), "dur": float(d.get("dur", 0)),
                        "size": os.path.getsize(p), "t": os.path.getmtime(p), "moments": len(m),
                        "recorded": sum(1 for x in m if x.get("voice"))})
        except Exception:
            continue
    return res


class Share:
    """A shared folder."""

    def __init__(self, name):
        self._name = name                  # function -> what this computer is called
        self._cfg = None
        self._srv = None
        self.error = ""
        self.on_program = None             # function(path, who): one has arrived

    def configure(self, cfg: Sharing) -> None:
        if cfg == self._cfg and self._srv is not None:
            return
        self.close()
        self._cfg = Sharing(**vars(cfg))
        if not (cfg.active and cfg.folder.strip()):
            self.error = ""
            return
        self._srv = net.Server(PORT, cfg.key, self._name(), self._connected)
        self._srv.start()
        self.error = self._srv.error

    def close(self) -> None:
        if self._srv is not None:
            self._srv.stop()
            self._srv = None

    def _connected(self, conn) -> None:
        if conn.peer.get("role") != "producer":
            conn.close()
            return
        folder, coming = self._cfg.folder, [None]

        def bad(text):
            conn.send({"type": "done", "ok": False, "message": str(text)})

        def message(c, d):
            kind = d.get("type")
            try:
                if kind == "list":
                    c.send({"type": "programs", "programs": programs_in(folder)})
                elif kind == "get":
                    path = os.path.join(folder, _good_name(d.get("name", "")))
                    if not os.path.isfile(path):
                        bad(tr("that program is no longer there"))
                        return

                    def go():
                        try:
                            _send_file(c, path, "file")
                        except (OSError, LinkError):
                            c.close()
                    threading.Thread(target=go, daemon=True, name="share").start()
                elif kind == "put":
                    if coming[0] is not None:
                        coming[0].drop()
                    coming[0] = _Incoming(folder, d.get("name", ""), d.get("size", 0))
                elif kind == "end" and coming[0] is not None:
                    x, coming[0] = coming[0], None
                    path = x.finish(str(d.get("sha", "")))
                    c.send({"type": "done", "ok": True, "message": os.path.basename(path)})
                    if self.on_program is not None:
                        self.on_program(path, c.peer.get("name") or c.address)
            except (OSError, LinkError, ValueError) as e:
                coming[0] = None
                bad(e)

        def data(_, b):
            if coming[0] is not None:
                try:
                    coming[0].write(b)
                except (OSError, LinkError) as e:
                    coming[0] = None
                    bad(e)
        conn.on_message, conn.on_audio = message, data
        conn.on_close = lambda c: coming[0] is not None and coming[0].drop()


class Remote:
    """The other side: a folder shared by another computer. Its methods wait; not for the window's thread."""

    def __init__(self, address: str, key: str, name: str):
        self._answers = queue.Queue()
        self._coming = None
        self._progress = None
        self.conn = net.connect(address, PORT, key, "producer", name)
        self.name = self.conn.peer.get("name", "")
        self.conn.on_message = lambda c, d: self._answers.put(d)
        self.conn.on_audio = self._data
        self.conn.on_close = lambda c: self._answers.put({"type": "closed"})
        self.conn.start()

    def close(self) -> None:
        self.conn.close()

    def _data(self, _, b: bytes) -> None:
        self._answers.put(b)

    def _wait(self, kinds: tuple, s: float = 30.0) -> dict:
        while True:
            try:
                d = self._answers.get(timeout=s)
            except queue.Empty:
                raise LinkError(tr("the other computer does not answer"))
            if isinstance(d, bytes):
                continue
            if d["type"] == "closed":
                raise LinkError(tr("the connection was lost"))
            if d["type"] == "done" and not d.get("ok"):
                raise LinkError(d.get("message") or "?")
            if d["type"] in kinds:
                return d

    def programs(self) -> list:
        self.conn.send({"type": "list"})
        return self._wait(("programs",), 60.0)["programs"]

    def get(self, name: str, folder: str, progress=None, cancel=None) -> str:
        """Bring a program to this computer. Returns where it was left."""
        self.conn.send({"type": "get", "name": name})
        d = self._wait(("file",))
        x = _Incoming(folder, d["name"], d["size"])
        while True:
            if cancel is not None and cancel():
                x.drop()
                self.close()
                raise LinkError(tr("Cancelled."))
            try:
                b = self._answers.get(timeout=20.0)
            except queue.Empty:
                b = {"type": "closed"}
            if isinstance(b, bytes):
                x.write(b)
                if progress is not None:
                    progress(x.done / max(1, x.size))
            elif b["type"] == "end":
                return x.finish(b.get("sha", ""))
            elif b["type"] == "closed":
                x.drop()
                raise LinkError(tr("the connection was lost"))

    def put(self, path: str, progress=None, cancel=None) -> str:
        """Send a program to the other computer. Returns the name it was left with."""
        _send_file(self.conn, path, "put", progress, cancel)
        return self._wait(("done",), 300.0)["message"]
