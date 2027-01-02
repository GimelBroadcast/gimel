# -*- coding: utf-8 -*-
"""
Library: which files there are in each folder or playlist, and their analysis.

Nothing here blocks the caller. `list_files` and `track` answer at once with what
is known (or None if nothing is known yet) and leave the work requested: a thread
walks the folders and others do the analysis, with ffmpeg at low priority so as not
to disturb the broadcast. A folder on a slow NAS or a library of thousands of songs
to analyze stops nothing: they simply come into play as they are ready.
"""

import itertools
import os
import queue
import re
import threading
import time

from .analysis import AnalysisCache, Track, analyze
from .paths import is_audio, is_playlist


def _natural(path: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path)]


def read_playlist(path: str) -> list:
    """Entries of an .m3u/.m3u8/.pls playlist, in order."""
    base = os.path.dirname(os.path.abspath(path))
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    pls = path.lower().endswith(".pls")
    res = []
    for line in text.splitlines():
        l = line.strip()
        if not l or l.startswith("#"):
            continue
        if pls:
            if not (l.lower().startswith("file") and "=" in l):
                continue
            l = l.split("=", 1)[1].strip()
        if "://" in l[:12]:                               # internet stations: no
            continue
        if not os.path.isabs(l):
            l = os.path.join(base, l)
        l = os.path.normpath(l)
        if is_audio(l):
            res.append(l)
    return res


class Library:
    REFRESCO = 60.0               # how often a folder is looked at again

    def __init__(self, data_folder: str, ffmpeg: str, threads: int = 0):
        self.ffmpeg = ffmpeg
        self.cache = AnalysisCache(os.path.join(data_folder, "analysis.db"))
        self.changes = 0        # goes up when a source gains or loses files and when an analysis ends
        self._doubtful = set()  # sources that had audio and came out empty in the last pass
        self._lists = {}        # source key -> (time, [paths])
        self._stat = {}         # path -> (size, date)
        self._mem = {}          # path -> Track, already checked against the file
        self._bold = {}         # path -> (time, Track with error): files that are not there
        self._queue = queue.PriorityQueue()
        self._pend = {}               # path -> requested priority
        self._seq = itertools.count()
        self._lock = threading.Lock()
        self._scans = queue.Queue()
        self._scanning = set()
        self._exit_ = False
        self.done = 0               # analyses finished in this session
        n = threads or max(1, min(4, (os.cpu_count() or 2) // 2))
        self._threads = [threading.Thread(target=self._analyzer, daemon=True,
                                          name="analysis-%d" % i) for i in range(n)]
        self._threads.append(threading.Thread(target=self._scanner, daemon=True,
                                              name="scanner"))
        for h in self._threads:
            h.start()

    def close(self) -> None:
        self._exit_ = True
        self._scans.put(None)
        for _ in self._threads:
            self._queue.put((-1, next(self._seq), None))
        self.cache.close()

    # ------------------------------------------------------------ files

    @staticmethod
    def key(source: str) -> str:
        return os.path.normcase(os.path.abspath(source))

    def list_files(self, source: str, wait: float = 0.0):
        """
        Files of a folder (with subfolders), a playlist or a single file. None
        if it has not been looked at yet.
        """
        if not source:
            return []
        key = self.key(source)
        e = self._lists.get(key)
        if e is None or time.monotonic() - e[0] > self.REFRESCO:
            with self._lock:
                if key not in self._scanning:
                    self._scanning.add(key)
                    self._scans.put((key, source))
        if e is None and wait > 0:
            limit = time.monotonic() + wait
            while key not in self._lists and time.monotonic() < limit:
                time.sleep(0.02)
            e = self._lists.get(key)
        return e[1] if e else None

    def _scanner(self) -> None:
        while not self._exit_:
            job = self._scans.get()
            if job is None:
                return
            key, source = job
            old_one = self._lists.get(key)
            try:
                paths = self._walk(source)
            except Exception:
                paths = []
            if old_one is not None and old_one[1] and not paths and key not in self._doubtful:
                # it had audio and suddenly none: it may be a network drive that does not answer. It
                # is not taken as empty until it is so for two passes in a row
                self._doubtful.add(key)
                paths = old_one[1]
            else:
                self._doubtful.discard(key)
            self._lists[key] = (time.monotonic(), paths)
            with self._lock:
                self._scanning.discard(key)
                if old_one is not None and old_one[1] != paths:
                    self.changes += 1  # files were added or removed
            for r in paths:            # whatever is left to analyze, without hurry
                if r not in self._mem:
                    self.track(r)

    def _walk(self, source: str) -> list:
        paths = []
        if os.path.isdir(source):
            stack = [source]
            while stack:
                folder = stack.pop()
                try:
                    with os.scandir(folder) as it:
                        for inp in it:
                            if inp.is_dir():
                                stack.append(inp.path)
                            elif is_audio(inp.name):
                                try:
                                    st = inp.stat()
                                except OSError:
                                    continue
                                self._note(inp.path, st.st_size, st.st_mtime_ns)
                                paths.append(inp.path)
                except OSError:
                    continue
            paths.sort(key=_natural)
        elif is_playlist(source) and os.path.isfile(source):
            for r in read_playlist(source):
                try:
                    st = os.stat(r)
                except OSError:
                    continue
                self._note(r, st.st_size, st.st_mtime_ns)
                paths.append(r)
        elif is_audio(source) and os.path.isfile(source):
            st = os.stat(source)
            self._note(source, st.st_size, st.st_mtime_ns)
            paths.append(source)
        return paths

    def _note(self, path: str, size: int, date: int) -> None:
        old_one = self._stat.get(path)
        if old_one is not None and old_one != (size, date):
            self._mem.pop(path, None)                     # it was changed: analyze again
        self._stat[path] = (size, date)

    # ------------------------------------------------------------ analysis

    def track(self, path: str, urgent: bool = False):
        """The Track of a file, or None if it is still being analyzed."""
        p = self._mem.get(path)
        if p is not None:
            return p
        st = self._stat.get(path)
        if st is None:                                    # a single file nobody has listed
            bold = self._bold.get(path)
            if bold is not None and time.monotonic() - bold[0] < 5.0:
                return bold[1]
            try:
                s = os.stat(path)
            except OSError:
                p = Track(path=path, error="the file does not exist")
                self._bold[path] = (time.monotonic(), p)
                return p
            st = (s.st_size, s.st_mtime_ns)
            self._stat[path] = st
        p = self.cache.find(path, st[0], st[1])
        if p is not None:
            self._mem[path] = p
            return p
        self._enqueue(path, 0 if urgent else 5)
        return None

    def _enqueue(self, path: str, priority: int) -> None:
        with self._lock:
            ya = self._pend.get(path)
            if ya is not None and ya <= priority:
                return
            self._pend[path] = priority
        self._queue.put((priority, next(self._seq), path))

    def _analyzer(self) -> None:
        while not self._exit_:
            priority, _, path = self._queue.get()
            if path is None:
                return
            with self._lock:
                if self._pend.get(path) != priority:     # already done, or requested again with more urgency
                    continue
            try:
                p = analyze(self.ffmpeg, path)
            except Exception as e:
                p = Track(path=path, error=str(e)[:300])
            if self._exit_:
                return
            st = self._stat.get(path)
            if st is None:
                try:
                    s = os.stat(path)
                    st = (s.st_size, s.st_mtime_ns)
                except OSError:
                    st = (0, 0)
            try:
                self.cache.save(p, st[0], st[1])
            except Exception:
                pass
            self._mem[path] = p
            with self._lock:
                self._pend.pop(path, None)
                self.changes += 1                         # it can now be counted on
            self.done += 1

    def pending_count(self) -> int:
        return len(self._pend)

    def pending(self, source: str) -> bool:
        """It is not known yet what that source holds, or it is half analyzed."""
        if not source:
            return False
        paths = self.list_files(source)
        if paths is None:
            return True
        return any(r not in self._mem for r in paths[:60])

    def known(self, path: str):
        """The Track if it is already analyzed; requests nothing."""
        return self._mem.get(path)

    def summary(self, source: str) -> dict:
        """
        For the interface: how many files there are, how many are analyzed and how long they last.
        """
        paths = self.list_files(source)
        if paths is None:
            return {"reading": True, "files": 0, "analyzed": 0, "errors": 0, "seconds": 0.0}
        completed = errors = 0
        total = 0.0
        for r in paths:
            p = self._mem.get(r)
            if p is None:
                continue
            if p.error:
                errors += 1
            else:
                completed += 1
                total += p.length
        return {"reading": False, "files": len(paths), "analyzed": completed,
                "errors": errors, "seconds": total}
