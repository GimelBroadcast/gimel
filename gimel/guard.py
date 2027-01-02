# -*- coding: utf-8 -*-
"""
The guard: a tiny second process that opens GIMEL again if it dies or freezes.

GIMEL writes its heartbeat every two seconds: its process number, the time, and whether it is on air. When it
is closed properly it says so, and the guard leaves with it. If the process is gone without having said so, or
it has been stuck for a minute, the guard ends it, opens it again and, if it was on air, it goes back on air.

Three restarts in ten minutes are the limit: whatever keeps failing needs somebody to look at it.
"""

import json
import os
import subprocess
import sys
import threading
import time

from .paths import WITHOUT_WINDOW

BEAT, STUCK = 2.0, 60.0
FILE = "heartbeat.json"


def _path(data: str) -> str:
    return os.path.join(data, FILE)


def command(*args) -> list:
    """This same program, with other arguments."""
    if getattr(sys, "frozen", False):
        return [sys.executable] + list(args)
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return [sys.executable, os.path.join(root, "main.py")] + list(args)


class Heart:
    """GIMEL's side: it beats for as long as the playout thread moves."""

    def __init__(self, core):
        self.core = core
        self._end = threading.Event()
        self._guard = None
        if core.cfg.guard:
            self._write(False)
            try:
                self._guard = subprocess.Popen(command("--guard", "--data", core.data), stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                               creationflags=WITHOUT_WINDOW, close_fds=True,
                                               start_new_session=os.name != "nt")
            except OSError:
                pass
            threading.Thread(target=self._loop, daemon=True, name="heart").start()

    def _write(self, closed: bool) -> None:
        d = {"pid": os.getpid(), "t": time.time(), "on_air": self.core.playout.on_air, "closed": closed}
        try:
            with open(_path(self.core.data) + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(d, fh)
            os.replace(_path(self.core.data) + ".tmp", _path(self.core.data))
        except OSError:
            pass

    def _loop(self) -> None:
        last, moved = None, time.monotonic()
        while not self._end.wait(BEAT):
            turns = self.core.playout.turns
            if turns != last:
                last, moved = turns, time.monotonic()
            if time.monotonic() - moved < 20.0:             # the playout thread is alive
                self._write(False)

    def close(self) -> None:
        if self.core.cfg.guard or self._guard is not None:
            self._end.set()
            self._write(True)


def alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))        # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return code.value == 259
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    try:                                                  # a child nobody has collected yet is dead all the same
        with open("/proc/%d/stat" % int(pid)) as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def kill(pid: int) -> None:
    try:
        os.kill(int(pid), 9)
    except OSError:
        pass


def watch(data: str) -> int:
    """The guard's side: `GIMEL --guard`."""
    from . import updater
    restarts, missed = [], 0
    while True:
        time.sleep(BEAT)
        try:
            with open(_path(data), "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            missed += 1
            if missed > 30:
                return 0
            continue
        missed = 0
        if d.get("closed"):
            return 0
        pid = int(d.get("pid", 0))
        stuck = time.time() - float(d.get("t", 0)) > STUCK
        if alive(pid) and not stuck:
            continue
        if stuck and alive(pid):
            time.sleep(5.0)                               # the whole machine may have been asleep: give it a chance
            try:
                with open(_path(data), "r", encoding="utf-8") as fh:
                    if time.time() - float(json.load(fh).get("t", 0)) < STUCK:
                        continue
            except (OSError, ValueError):
                continue
            kill(pid)
            time.sleep(2.0)
        restarts = [t for t in restarts if time.monotonic() - t < 600.0] + [time.monotonic()]
        if len(restarts) > 3:
            return 1
        if d.get("on_air"):
            updater.mark_resume(data)
        subprocess.Popen(command("--data", data, "--restarted"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, start_new_session=os.name != "nt")
        return 0                                          # the one that opens brings its own guard
