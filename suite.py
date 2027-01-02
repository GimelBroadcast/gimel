#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
The other programs of GIMEL, each with its window. On Windows each one has its own .exe; here:

    python suite.py nexus          the local station of a network
    python suite.py cue-server     between the network's Playout and the local stations
    python suite.py traffic        advertisers and campaigns
    python suite.py link           live audio from one place to another
    python suite.py control        every GIMEL in one window
    python suite.py monitor        listens from outside, and warns

With --headless they work without a window, on a machine without a screen (all but traffic and control).
"""

import argparse
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# a port that is held while the program is open: it is how the second copy, and the installer, know
PROGRAMS = {"nexus": 48954, "cue-server": 48955, "traffic": 48956, "link": 48957, "control": 48958, "monitor": 48959}


def _which(argv: list) -> str:
    """The program: the first argument or, in an .exe, its own name ("GIMEL CUE Server.exe")."""
    if len(argv) > 1 and argv[1] in PROGRAMS:
        return argv.pop(1)
    me = sys.executable if getattr(sys, "frozen", False) else argv[0]
    name = os.path.splitext(os.path.basename(me))[0].lower().replace("gimel", "").strip(" -_").replace(" ", "-")
    return name if name in PROGRAMS else ""


def _headless(which: str, data: str) -> int:
    if which == "nexus":
        from gimel.nexus import Nexus as Program
    elif which == "cue-server":
        from gimel.cue_server import CueServer as Program
    elif which == "link":
        from gimel.link import Link as Program
    elif which == "monitor":
        from gimel.monitor import Monitor as Program
    else:
        print("This program needs its window.")
        return 2
    from gimel import language
    p = Program(data)
    language.set(p.cfg.language)
    if hasattr(p, "start"):
        r = p.start()
        ok, text = r if isinstance(r, tuple) else (r, p.error)
        if text:
            print(text)
        if not ok:
            p.close()
            return 1
    print("GIMEL %s is running. Ctrl+C to quit." % which)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        return 0
    finally:
        p.close()


def main() -> int:
    argv = list(sys.argv)
    which = _which(argv)
    ap = argparse.ArgumentParser(description="The other programs of GIMEL")
    if not which:
        ap.add_argument("program", choices=sorted(PROGRAMS))
    ap.add_argument("--data", default="", help="data folder (GIMEL's own by default)")
    ap.add_argument("--headless", action="store_true", help="without a window")
    a = ap.parse_args(argv[1:])
    which = which or a.program
    from gimel import paths
    data = a.data or paths.data_folder()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PROGRAMS[which]))
        s.listen(1)
    except OSError:
        print("It is already open on this machine.")
        if which not in ("traffic", "control") and not a.headless:
            from main import warn
            warn("It is already open on this machine.")
        return 1
    if a.headless:
        return _headless(which, data)
    if which in ("nexus", "link"):
        paths.raise_priority()
    if which == "nexus":
        from gimel.ui.suite_nexus import launch_nexus as launch
    elif which == "cue-server":
        from gimel.ui.suite_nexus import launch_cue_server as launch
    elif which == "link":
        from gimel.ui.suite_more import launch_link as launch
    elif which == "monitor":
        from gimel.ui.suite_more import launch_monitor as launch
    elif which == "control":
        from gimel.ui.suite_more import launch_control as launch
    else:
        from gimel.ui.suite_traffic import launch
    return launch(data)


if __name__ == "__main__":
    sys.exit(main())
