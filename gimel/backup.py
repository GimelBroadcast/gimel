# -*- coding: utf-8 -*-
"""
Redundancy: this machine as the MIRROR playout of another GIMEL.

The backup looks at the main one's web panel every two seconds. If it stops answering, or answers
but is not on air, for as long as configured, the backup goes on air itself (it takes over). When the
main one is back on air, the backup steps aside by itself (if so wanted).

While off air, the backup copies the main one's programming (slots, signals, blocks, events...) to be
ready with the same; what belongs to each machine (its card, its web panel, its Icecast servers and
this very backup configuration) is not copied. The music folders have to look the same from both
machines (a NAS, drives mapped with the same letter).

What it does not do: switching the output. Both playouts have to reach the transmitter through paths
that can be joined: an audio switcher with silence detection, or a fallback mount point in Icecast.
"""

import http.cookiejar
import json
import threading
import time
import urllib.error
import urllib.request

from . import config as config_module
from .language import N_, tr

OWN = ("output", "web", "icecast", "backup", "language", "auto_start", "network", "alerts", "programs", "guard")   # what is not copied


class Backup:
    def __init__(self, core):
        self.core = core
        self.alive = None                       # the main one answers (None: not asked yet)
        self.airs = False
        self.takeover = False                    # this backup is on air in its place
        self.detail = ""
        self._t_ok = time.monotonic()
        self._t_copy = float("-inf")            # the clock it is compared with starts at zero when the computer does
        self._opener = None
        self._url = ""
        self._exit_ = False
        self._worker = None

    def start_thread(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._loop, daemon=True, name="backup")
            self._worker.start()

    def close(self) -> None:
        self._exit_ = True

    def _loop(self) -> None:
        while not self._exit_:
            try:
                self.step()
            except Exception as e:
                self.detail = str(e)
            time.sleep(2.0)

    # ------------------------------------------------------------ http

    def _request(self, c, path: str, body=None):
        base = c.main_air.strip().rstrip("/")
        if "://" not in base:
            base = "http://" + base
        if self._opener is None or self._url != base:
            self._opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
            self._url = base
        data = None if body is None else json.dumps(body).encode("utf-8")
        pet = urllib.request.Request(base + path, data=data, headers={
            "Content-Type": "application/json", "X-Gimel": "1"})
        try:
            with self._opener.open(pet, timeout=3.0) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 401 and path != "/api/login" and c.key:
                self._request(c, "/api/login", {"key": c.key})
                with self._opener.open(pet, timeout=3.0) as r:
                    return json.loads(r.read().decode("utf-8"))
            raise

    # ------------------------------------------------------------ the step

    def step(self) -> None:
        n = self.core
        c = n.cfg.backup
        now = time.monotonic()
        if not c.active or not c.main_air.strip():
            self.alive = None
            self.takeover = False
            self._t_ok = now
            return
        try:
            e = self._request(c, "/api/state")
            self.alive, self.airs = True, bool(e.get("on_air"))
            self.detail = ""
        except Exception as ex:
            self.alive, self.airs = False, False
            self.detail = str(getattr(ex, "reason", "") or ex)[:200]
        i_air = n.playout.on_air
        if self.alive and self.airs:
            self._t_ok = now
            if self.takeover and c.give_back and i_air:
                n.stop()
                self.takeover = False
                n.broadcast_log.write(time.time(), "system", N_("The main playout is broadcasting again: "
                                                                "the backup steps aside"))
            elif not i_air:
                self.takeover = False
        elif not i_air and now - self._t_ok >= max(2.0, c.wait):
            good, message = n.start_up()
            if good:
                n.playout.unattended = True              # nobody is at this one: manual slots run by themselves
                self.takeover = True
                n.broadcast_log.write(time.time(), "system", N_("The main playout is not broadcasting: "
                                                                "the backup takes over"),
                                      remark=self.detail)
            else:
                self.detail = message
        if c.copy and self.alive and not n.playout.on_air and now - self._t_copy > 60.0:
            self._t_copy = now
            self._copy(c)

    def _copy(self, c) -> None:
        r = self._request(c, "/api/config")
        remote = r.get("config")
        if not isinstance(remote, dict):
            return
        local = config_module.to_dict(self.core.cfg)
        new = dict(remote)
        for k in OWN:
            new[k] = local[k]
        # a configuration from another version: whatever it does not know stays as it is here
        new = {k: new.get(k, local[k]) for k in local}
        if json.dumps(new, sort_keys=True) != json.dumps(local, sort_keys=True):
            self.core.save_config_dict(new)

    def state(self) -> dict:
        c = self.core.cfg.backup
        if not c.active:
            return {"active": False}
        if self.alive is None:
            text = tr("asking the main playout…")
        elif self.takeover:
            text = tr("TAKEN OVER: the main playout is not broadcasting and this backup is on air")
        elif self.alive and self.airs:
            text = tr("the main playout is on air; this backup is waiting")
        elif self.alive:
            text = tr("the main playout answers but is not broadcasting")
        else:
            text = tr("the main playout does not answer") + (" (%s)" % self.detail if self.detail else "")
        return {"active": True, "takeover": self.takeover, "alive": bool(self.alive), "airs": self.airs,
                "text": text}
