#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GIMEL Producer: recording your voice over a pre-recorded program.

    python producer.py                     # open the window
    python producer.py "program.gpa"       # with that program already open

It is a separate program: it does not broadcast, and can be used with GIMEL on air. The work is in gimel/program.py (the
.gpa files), gimel/studio.py (the audio) and gimel/ui/producer.py (the window).
"""

import argparse
import os
import socket
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PORT = 48953                # held while it is open: that is how the installer knows


def main() -> int:
    ap = argparse.ArgumentParser(description="GIMEL Producer: your voice over a pre-recorded program")
    ap.add_argument("program", nargs="?", default="", help="a .gpa or an audio file")
    ap.add_argument("--data", default="", help="data folder (GIMEL's own by default)")
    from gimel import legacy
    a = ap.parse_args(legacy.options(sys.argv[1:]))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PORT))
    except OSError:
        pass                                              # there is another one open: never mind, several can be opened
    from gimel.ui.producer import launch
    return launch(a.program, a.data)


if __name__ == "__main__":
    sys.exit(main())
