# -*- coding: utf-8 -*-
"""
How GIMEL Control sees and handles the programs that have no web panel (Nexus, CUE Server, Link, Monitor):
over the same link they use among themselves (gimel/net.py), with its password.

    {"type": "ask"}                      -> {"type": "state", ...}
    {"type": "do", "action": "...", ...} -> {"type": "done", "ok": bool, "message": str}
"""

from . import net

PORTS = {"nexus": 8964, "cue_server": 8960, "link": 8967, "monitor": 8966, "playout": 8950}


def serve(conn, state, act) -> None:
    """Attend to a connection from Control: state() -> dict, act(dict) -> (ok, message)."""
    def message(c, d):
        if d.get("type") == "ask":
            c.send(dict(state(), type="state"))
        elif d.get("type") == "do":
            try:
                ok, text = act(d)
            except Exception as e:
                ok, text = False, str(e)
            c.send({"type": "done", "ok": bool(ok), "message": str(text or "")})
    conn.on_message = message


class Door:
    """The port through which a program lets Control in. Without a password it does not open."""

    def __init__(self, kind: str, name, state, act):
        self._kind, self._name, self._state, self._act = kind, name, state, act
        self._srv = None
        self.error = ""

    def open(self, key: str) -> None:
        self.close()
        if not key:
            return
        self._srv = net.Server(PORTS[self._kind], key, self._name(), lambda c: serve(c, self._state, self._act))
        self._srv.start()
        self.error = self._srv.error

    def close(self) -> None:
        if self._srv is not None:
            self._srv.stop()
            self._srv = None
