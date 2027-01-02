#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GIMEL: radio playout by exact hourly rotations.

    python main.py                 # desktop window (and web panel, if enabled)
    python main.py --web           # just the web panel, no window
    python main.py --on-air        # go on air as soon as it opens
    python main.py --prerecord program.mp3 --from-hour 20 --hours 2
    python main.py --update        # say whether a new version is published, and exit

Each hour is planned in one piece: the time signal on the hour, the ad or break blocks at their minute and with their exact
length, and in between the music of whichever slot applies, with the songs chosen and crossed so that the segment lasts
exactly what it has to.

There are two interfaces on the same core: a desktop one (PyQt6) and a web panel (Flask). Without PyQt6 only the web panel
starts.
"""

import argparse
import os
import socket
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


PORT = 48951


def single_instance():
    """Two GIMELs at once would step on the same rotation and the same card."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", PORT))
        s.listen(1)
        return s
    except OSError:
        return None


def hand_over(path: str) -> bool:
    """Ask the GIMEL that is open to add a program. False if there is none."""
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=3.0) as s:
            s.sendall(("GIMEL-ADD " + os.path.abspath(path) + "\n").encode("utf-8"))
            return s.recv(16).startswith(b"OK")
    except OSError:
        return False


def attend(latch, core) -> None:
    """
    The other side: whoever is holding the port gets the programs. Only a .gpa that exists, and only with our own
    greeting first: a web page of this machine's browser cannot pass for it.
    """
    import threading

    def loop():
        while True:
            try:
                s, _ = latch.accept()
            except OSError:
                return
            try:
                with s:
                    s.settimeout(3.0)
                    line = s.makefile("rb").readline(4096).decode("utf-8", "replace").rstrip("\r\n")
                    path = line[10:] if line.startswith("GIMEL-ADD ") else ""
                    if path.lower().endswith(".gpa") and os.path.isfile(path):
                        add_program(core, path)
                        s.sendall(b"OK\n")
            except OSError:
                pass
    threading.Thread(target=loop, daemon=True, name="latch").start()


def add_program(core, path: str) -> None:
    good, message = core.aux.action({"action": "add", "entries": 0, "paths": [path]})
    from gimel.language import tr
    core.playout._notice(message if not good else tr("%s is in aux list 1, ready to play") % os.path.basename(path))


def warn(text: str) -> None:
    """
    On the console; and if there is none (the .exe has none), in a window, or nobody would know.
    """
    print(text)
    if sys.stdout is None and os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "GIMEL", 0x40)


def query_version() -> int:
    """
    --update: this version and the last published one. Exits with 0 if it is the last, 10 if there
    is another and 1 if unknown.
    """
    from gimel import __version__, updater
    try:
        v = updater.last()
    except updater.Error as e:
        print("GIMEL %s. %s" % (__version__, e))
        return 1
    if v is None:
        print("GIMEL %s. No version has been published yet." % __version__)
    elif updater.is_newer(v):
        print("GIMEL %s. There is a new version: %s (%s)" % (__version__, v.version, v.page))
        return 10
    else:
        print("GIMEL %s. This is the latest version." % __version__)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="GIMEL: radio playout by exact hourly rotations")
    ap.add_argument("--web", action="store_true",
                    help="just the web panel, no desktop window")
    ap.add_argument("--no-web", action="store_true", help="do not open the web panel")
    ap.add_argument("--on-air", action="store_true", help="go on air when it opens")
    ap.add_argument("--host", default="", help="address the web panel listens on")
    ap.add_argument("--port", type=int, default=0, help="web panel port")
    ap.add_argument("--data", default="",
                    help="folder for configuration, analysis and log (./datos by default)")
    ap.add_argument("--update", action="store_true",
                    help="say whether a new version is published on GitHub, and exit")
    g = ap.add_argument_group("pre-record hours to a file (without opening the window or going on air)")
    g.add_argument("--prerecord", metavar="FILE", default="",
                   help="render to this .mp3, .wav, .flac or .gpa file (or folder, with --per-hour)")
    g.add_argument("--date", default="", help="day, YYYY-MM-DD (today by default)")
    g.add_argument("--from-hour", type=int, default=0, metavar="H", help="starting hour, 0 to 23")
    g.add_argument("--hours", type=int, default=1, metavar="N", help="how many hours")
    g.add_argument("--per-hour", action="store_true", help="one file per hour")
    g.add_argument("--with-signals", action="store_true", help="with the time signals")
    g.add_argument("--with-ads", action="store_true", help="with the ad blocks")
    g.add_argument("--no-events", action="store_true", help="without the events")
    ap.add_argument("--guard", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--restarted", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--add-program", metavar="FILE", default="",
                    help="add a .gpa to the first aux list of the GIMEL that is open")
    ap.add_argument("--job", default="", help=argparse.SUPPRESS)
    from gimel import legacy
    a = ap.parse_args(legacy.options(sys.argv[1:]))

    if a.job or a.prerecord:
        from gimel import render
        return render.from_command_line(a)

    if a.update:
        return query_version()

    if a.guard:
        from gimel import guard
        return guard.watch(a.data)

    if a.add_program and hand_over(a.add_program):
        return 0
    latch = single_instance()
    if latch is None:
        warn("GIMEL is already open on this machine.")
        return 1

    from gimel import updater, paths
    from gimel.core import Core

    paths.raise_priority()
    core = Core(a.data)
    if a.host:
        core.cfg.web.host = a.host
    if a.port:
        core.cfg.web.port = a.port

    attend(latch, core)
    if a.add_program:
        add_program(core, os.path.abspath(a.add_program))

    web = None
    if (core.cfg.web.active or a.web) and not a.no_web:
        try:
            from gimel.web.server import WebServer
            web = WebServer(core)
            if web.start():
                print("Web panel: %s" % web.url)
            else:
                print(web.error)
                web = None if not a.web else web
        except ImportError:
            print("Flask is missing (pip install flask): no web panel.")
            web = None

    launch = None
    if not a.web:
        try:
            from gimel.ui.main_window import launch
        except ImportError as e:
            print("PyQt6 is missing (%s): starting with just the web panel." % e)

    if launch is None and (web is None or not web.url):
        warn("No interface available: install PyQt6 or Flask (pip install -r requirements.txt).")
        core.close()
        return 1

    if core.error:
        print(core.error)
    # if it was closed on air in order to update, it goes back on air when it returns
    go_live = updater.resume(core.data) or a.on_air or core.cfg.auto_start

    try:
        if launch is not None:
            return launch(core, web, go_live)            # the window starts the broadcast, once built
        if go_live:
            good, message = core.start_up()
            if message:
                print(message)
        print("GIMEL is running. Ctrl+C to quit.")
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        return 0
    finally:
        if web is not None:
            web.stop()
        core.close()
        latch.close()


if __name__ == "__main__":
    sys.exit(main())
