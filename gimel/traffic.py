# -*- coding: utf-8 -*-
"""
GIMEL Traffic: advertisers and campaigns, shared out among the ad blocks.

The blocks are those of GIMEL Playout (its "Ads / break" page) whose spot order is "GIMEL Traffic". A
campaign says which spots, between which dates, which days and hours, and how many times a day. With that, a
list per break is written in the `traffic` folder of the data folder, with the same format as imported logs
(gimel/logs.py), and the Playout plays it.

How they are shared out: each campaign has its plays spread evenly over its hours; in a break there is
never the same advertiser twice, nor two of the same sector (two banks, two car dealers), and no break goes
over its length. What does not fit is not hidden: it is listed, with the reason.

The report compares what was due with what the broadcast log says went on air.
"""

import os
import threading
import time
import typing
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import config as config_module
from . import logs
from .config import _every_day
from .language import N_, tr
from .paths import is_audio, is_playlist

ORDER = "traffic"
AHEAD = 7                        # days that are kept ready


@dataclass
class Campaign:
    name: str = N_("Campaign")
    active: bool = True
    advertiser: str = ""
    sector: str = ""                 # two of the same sector do not go in the same break
    source: str = ""                 # a spot, or a folder or playlist with several: they take turns
    first: str = ""                  # dates, YYYY-MM-DD; empty = no limit
    last: str = ""
    days: typing.List[bool] = field(default_factory=_every_day)
    begin: int = 0
    until: int = 24
    plays: int = 4                   # per day
    position: str = "any"            # any | first | last, within the break
    priority: int = 2                # 1 low | 2 normal | 3 high: who stays out if there is no room

    def on(self, d: date) -> bool:
        s = d.isoformat()
        return self.active and bool(self.source) and self.days[d.weekday()] and \
            (self.first.strip() or "0") <= s <= (self.last.strip() or "9999")


@dataclass
class TrafficConfig:
    campaigns: typing.List[Campaign] = field(default_factory=list)
    language: str = "es"


class Break:
    def __init__(self, t: float, hour: int, minute: int, length: float, name: str):
        self.t, self.hour, self.minute, self.length, self.name = t, hour, minute, length, name
        self.items = []                     # [(campaign, path, seconds)]

    @property
    def used(self) -> float:
        return sum(x[2] for x in self.items)


def breaks_of(cfg, d: date) -> list:
    """The breaks of a day that Traffic has to fill, from the Playout's configuration."""
    res = []
    for h in range(24):
        t0 = datetime(d.year, d.month, d.day, h)
        if not cfg.slot_at(t0).ads:
            continue
        for b in cfg.ads:
            if b.order == ORDER and b.content == "spots" and b.covers(d.weekday(), h):
                res.append(Break(t0.timestamp() + b.offset(), h, b.minute, b.duration, b.name))
    return sorted(res, key=lambda b: b.t)


def share_out(campaigns: list, breaks: list, spots, d: date) -> list:
    """
    Fill the breaks. spots(source) -> [(path, seconds)]. Returns what was left out: [(campaign, how many,
    why)].
    """
    out = []
    todo = [c for c in campaigns if c.on(d)]

    def mine(c):
        return [b for b in breaks if (c.begin <= b.hour < c.until if c.until > c.begin
                                      else b.hour >= c.begin or b.hour < c.until)]
    # those with more priority first and, among them, those with less to choose from
    for c in sorted(todo, key=lambda c: (-c.priority, len(mine(c)) / max(1.0, c.plays), c.name)):
        files = [x for x in spots(c.source) if x[1] > 0]
        where = mine(c)
        if not files:
            out.append((c, c.plays, tr("its spots cannot be found")))
            continue
        if not where:
            out.append((c, c.plays, tr("there are no breaks at its hours")))
            continue
        turn = zlib.crc32(c.name.encode("utf-8")) + d.toordinal() * c.plays       # they take turns from day to day too
        missing, why = 0, ""
        for k in range(c.plays):
            path, seconds = files[(turn + k) % len(files)]
            ideal = (k + 0.5) * len(where) / c.plays - 0.5
            good = []
            for i, b in enumerate(where):
                if any(x[0] is c or c.advertiser.strip() and x[0].advertiser.strip().lower() == c.advertiser.strip().lower()
                       for x in b.items):
                    why = why or tr("it would be twice in the same break")
                elif c.sector.strip() and any(x[0].sector.strip().lower() == c.sector.strip().lower() for x in b.items):
                    why = tr("it would be next to a competitor")
                elif b.used + seconds > b.length + 0.05:
                    why = tr("there is no room in the breaks")
                elif c.position != "any" and any(x[0].position == c.position for x in b.items):
                    why = tr("the first or last place is taken")
                else:
                    good.append((abs(i - ideal), b.used / b.length, i, b))
            if not good:
                missing += 1
                continue
            min(good, key=lambda x: x[:3])[3].items.append((c, path, seconds))
        if missing:
            out.append((c, missing, why))
    order = {"first": 0, "any": 1, "last": 2}
    for b in breaks:
        # within the break, not always in the same place
        b.items.sort(key=lambda x: (order.get(x[0].position, 1), zlib.crc32(("%s%d" % (x[0].name, int(b.t))).encode())))
    return out


class Traffic:
    def __init__(self, data: str, library=None):
        self.data = data
        self.folder = os.path.join(data, "traffic")
        self.path_cfg = os.path.join(data, "traffic.json")
        self.library = library
        self.cfg = config_module.load_as(TrafficConfig, self.path_cfg)
        self._lock = threading.Lock()
        self._stamp = None

    def save_config(self, cfg: TrafficConfig) -> str:
        self.cfg = cfg
        config_module.save(cfg, self.path_cfg)
        return ""

    def playout_config(self):
        return config_module.load(os.path.join(self.data, "config.json"))

    def spots(self, source: str, wait_s: float = 20.0) -> list:
        """[(path, seconds)] of a campaign. It waits for them to be analyzed."""
        if not source:
            return []
        lib = self.library
        if is_audio(source) and not is_playlist(source):
            paths = [source] if os.path.isfile(source) else []
        else:
            paths = lib.list_files(source, wait=wait_s) or []
        res, limit = [], time.monotonic() + wait_s
        for p in paths:
            t = lib.track(p, urgent=True)
            while t is None and time.monotonic() < limit:
                time.sleep(0.05)
                t = lib.track(p, urgent=True)
            if t is not None and not t.error:
                res.append((p, t.length))
        return res

    def plan(self, d: date, cfg=None) -> tuple:
        """(breaks, what was left out) of a day, without writing anything."""
        breaks = breaks_of(cfg or self.playout_config(), d)
        memory = {}

        def spots(source):
            if source not in memory:
                memory[source] = self.spots(source)
            return memory[source]
        return breaks, share_out(self.cfg.campaigns, breaks, spots, d)

    def write(self, days: int = AHEAD, cfg=None, start: date = None) -> list:
        """
        The lists of the next few days. Today's breaks that have already gone by are left as they were.
        Returns what was left out: [(day, campaign, how many, why)].
        """
        with self._lock:
            os.makedirs(self.folder, exist_ok=True)
            cfg = cfg or self.playout_config()
            first = start or date.today()
            res, now = [], time.time()
            for k in range(days):
                d = first + timedelta(days=k)
                breaks, out = self.plan(d, cfg)
                res += [(d, c, n, why) for c, n, why in out]
                names = set()
                for b in breaks:
                    name = logs.break_file_name(d, b.hour, b.minute)
                    names.add(name)
                    if b.t < now + 120.0:
                        continue
                    path = os.path.join(self.folder, name)
                    with open(path + ".tmp", "w", encoding="utf-8") as fh:
                        fh.write("#EXTM3U\n# GIMEL Traffic\n")
                        for c, p, s in b.items:
                            fh.write("#EXTINF:%d,%s\n%s\n" % (round(s), (c.advertiser or c.name).replace("\n", " "), p))
                    os.replace(path + ".tmp", path)
                for f in os.listdir(self.folder):         # breaks that no longer exist
                    if f.startswith(d.isoformat()) and f.endswith(".m3u8") and f not in names:
                        os.remove(os.path.join(self.folder, f))
            old = (date.today() - timedelta(days=60)).isoformat()
            for f in os.listdir(self.folder):
                if f.endswith(".m3u8") and f[:10] < old:
                    os.remove(os.path.join(self.folder, f))
            return res

    def refresh(self, cfg) -> bool:
        """
        Called by the Playout every minute: the lists are redone each day, and when the campaigns or the
        blocks change. Returns whether they were.
        """
        if not any(b.order == ORDER for b in cfg.ads):
            return False
        try:
            t = os.path.getmtime(self.path_cfg)
        except OSError:
            return False
        stamp = (t, date.today(), repr(cfg.ads), repr([(s.ads, s.begin, s.until, s.days, s.active) for s in cfg.slots]))
        if stamp == self._stamp:
            return False
        self.cfg = config_module.load_as(TrafficConfig, self.path_cfg)
        self.write(cfg=cfg)
        self._stamp = stamp
        return True

    def report(self, broadcast_log, begin: date, until: date) -> list:
        """
        [{"campaign", "advertiser", "due", "aired", "cut", "seconds"}] between two dates. Due: what the lists
        of each day said, as they were written.
        """
        from .certificate import rows
        by_path, res = {}, {}
        for c in self.cfg.campaigns:
            r = res[id(c)] = {"campaign": c.name, "advertiser": c.advertiser, "due": 0, "aired": 0, "cut": 0, "seconds": 0.0}
            for p, _ in self.spots(c.source, 5.0):
                by_path.setdefault(os.path.normcase(os.path.abspath(p)), r)
        d = begin
        while d <= until:
            try:
                files = [f for f in os.listdir(self.folder) if f.startswith(d.isoformat()) and f.endswith(".m3u8")]
            except OSError:
                files = []
            for f in files:
                with open(os.path.join(self.folder, f), encoding="utf-8") as fh:
                    for line in fh:
                        if line.strip() and not line.startswith("#"):
                            r = by_path.get(os.path.normcase(os.path.abspath(line.strip())))
                            if r is not None:
                                r["due"] += 1
            d += timedelta(days=1)
        for f in rows(broadcast_log, begin, until):
            r = by_path.get(os.path.normcase(os.path.abspath(f.get("file") or ".")))
            if r is not None:
                r["cut" if f["state"] else "aired"] += 1
                try:
                    r["seconds"] += float(f.get("seconds") or 0)
                except ValueError:
                    pass
        return list(res.values())
