# -*- coding: utf-8 -*-
"""
GIMEL Control: every GIMEL of the house, or of several houses, in one window.

A Playout is asked through its web panel (the same calls the browser makes); the rest of the programs,
through the link (gimel/remote.py). Each machine is asked once a second from a thread of its own: one that
does not answer does not hold up the others.
"""

import http.cookiejar
import json
import os
import threading
import time
import typing
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import config as config_module
from . import net
from .alerts import Alerts as Teller
from .config import Alerts
from .language import N_, tr
from .remote import PORTS

KINDS = (("playout", "GIMEL Playout"), ("nexus", "GIMEL Nexus"), ("cue_server", "GIMEL CUE Server"),
         ("link", "GIMEL Link"), ("monitor", "GIMEL Monitor"))


@dataclass
class Machine:
    name: str = N_("Machine")
    active: bool = True
    kind: str = "playout"
    address: str = ""                # host or host:port
    user: str = ""                   # a Playout with users
    key: str = ""
    warn: bool = True                # warn if it stops answering or broadcasting


@dataclass
class ControlConfig:
    machines: typing.List[Machine] = field(default_factory=list)
    alerts: Alerts = field(default_factory=Alerts)
    language: str = "es"


class Watched:
    """A machine, with the last thing it said."""

    def __init__(self, m: Machine, tell: Teller):
        self.m = m
        self.state = {}
        self.error = ""
        self.t_ok = 0.0
        self._tell = tell
        self._was_on = False
        self._conn = None
        self._answer = threading.Event()
        self._done = None
        self._opener = None
        self._lock = threading.Lock()
        self._end = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="control").start()

    def close(self) -> None:
        self._end.set()
        if self._conn is not None:
            self._conn.close()

    @property
    def alive(self) -> bool:
        return time.monotonic() - self.t_ok < 6.0 and bool(self.state)

    # ------------------------------------------------------------ Playout: over HTTP

    def url(self) -> str:
        host, port = net.split_address(self.m.address, PORTS["playout"])
        return "http://%s:%d" % (host, port)

    def _http(self, path: str, body=None, again: bool = True) -> dict:
        if self._opener is None:
            self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        req = urllib.request.Request(self.url() + path, None if body is None else json.dumps(body).encode("utf-8"),
                                     {"Content-Type": "application/json", "X-Gimel": "1"})
        try:
            with self._opener.open(req, timeout=5.0) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401 and again and path != "/api/login":
                self._http("/api/login", {"user": self.m.user, "key": self.m.key}, False)
                return self._http(path, body, False)
            text = e.read().decode("utf-8", "replace")[:200]
            if e.code == 401:
                raise OSError(tr("wrong password"))
            raise OSError(text or str(e))

    # ------------------------------------------------------------ the rest: over the link

    def _message(self, _, d: dict) -> None:
        if d.get("type") == "state":
            self.state, self.t_ok = d, time.monotonic()
            self.error = ""
        elif d.get("type") == "done":
            self._done = (bool(d.get("ok")), d.get("message", ""))
            self._answer.set()

    def _link(self):
        if self._conn is None or not self._conn.open:
            c = net.connect(self.m.address, PORTS.get(self.m.kind, 0), self.m.key, "control", "GIMEL Control")
            c.on_message = self._message
            c.start()
            self._conn = c
        return self._conn

    def _loop(self) -> None:
        while not self._end.is_set():
            try:
                if self.m.kind == "playout":
                    self.state = self._http("/api/state")
                    self.t_ok, self.error = time.monotonic(), ""
                else:
                    self._link().send({"type": "ask"})
            except Exception as e:
                self.error = str(getattr(e, "reason", "") or e)
            self._watch()
            self._end.wait(1.0 if not self.error else 4.0)

    def _watch(self) -> None:
        m = self.m
        if not m.warn:
            return
        if self.alive:
            self._tell.ok(m.name + "|gone")
            on = bool(self.state.get("on_air"))
            if on:
                self._was_on = True
                self._tell.ok(m.name + "|off")
            elif self._was_on and m.kind in ("playout", "nexus"):
                self._tell.problem(m.name + "|off", tr("%s is off air") % m.name, 20.0)
        elif self._was_on:
            self._tell.problem(m.name + "|gone", tr("%s does not answer") % m.name, 20.0)

    def do(self, action: str, **more) -> tuple:
        """An order: (ok, message). It waits for the answer."""
        try:
            if self.m.kind == "playout":
                r = self._http("/api/broadcast", {"action": action})
                return bool(r.get("ok")), r.get("message", "")
            with self._lock:
                self._answer.clear()
                self._link().send(dict(more, type="do", action=action))
                if not self._answer.wait(6.0):
                    return False, tr("%s does not answer") % self.m.name
                return self._done
        except Exception as e:
            return False, str(getattr(e, "reason", "") or e)


class Control:
    def __init__(self, data: str, cfg: ControlConfig = None):
        os.makedirs(data, exist_ok=True)
        self.path_cfg = os.path.join(data, "control.json")
        self.cfg = cfg or config_module.load_as(ControlConfig, self.path_cfg)
        self.tell = Teller(lambda: self.cfg.alerts, lambda: "GIMEL Control")
        self.machines = []
        self._apply()

    def _apply(self) -> None:
        keep = []
        for m in self.cfg.machines:
            if not (m.active and m.address.strip()):
                continue
            keep.append(next((w for w in self.machines if w.m == m and w not in keep), None) or Watched(m, self.tell))
        for w in self.machines:
            if w not in keep:
                w.close()
        self.machines = keep

    def save_config(self, cfg: ControlConfig) -> str:
        self.cfg = cfg
        config_module.save(cfg, self.path_cfg)
        self._apply()
        return ""

    def close(self) -> None:
        for w in self.machines:
            w.close()
