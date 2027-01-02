# -*- coding: utf-8 -*-
"""
Core: brings together library, rotation, engine, playout and CUEs, and is the only thing
the interfaces see. The desktop one and the web panel call the same methods, so they do
exactly the same.
"""

import math
import os
import re
import string
import threading
import time
import unicodedata
from datetime import datetime

from . import NAME, __version__
from . import config as config_module
from . import language, legacy
from . import engine as engine_module
from . import paths
from . import certificate, logs
from . import render as render_module
from .alerts import Watch
from .aux_lists import Aux
from .exchange import Share
from .guard import Heart
from .music import Music, key as music_key
from .network import NetworkOut
from .library import Library
from .recordings import Recordings
from .marks import Marks
from .backup import Backup
from .cue import Cues, NowPlaying
from .playout import Playout
from .traffic import Traffic
from .icecast import Broadcasts
from .language import N_, tr
from .broadcast_log import BroadcastLog
from .rotation import Rotation


def plain(text: str) -> str:
    """In lower case and without accents, to search."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


class Core:
    def __init__(self, data: str = ""):
        self.data = data or paths.data_folder()
        os.makedirs(self.data, exist_ok=True)            # with --data it may be a folder that does not exist yet
        legacy.upgrade(self.data)                         # the files of 1.3, if this is the first time
        self.path_cfg = os.path.join(self.data, "config.json")
        self.cfg = config_module.load(self.path_cfg)
        self.cfg.language = language.set(self.cfg.language)
        self.ffmpeg = paths.find_ffmpeg()
        soxr = paths.ffmpeg_has_soxr(self.ffmpeg) if self.ffmpeg else False
        self.bib = Library(self.data, self.ffmpeg)
        self.rotation = Rotation(os.path.join(self.data, "rotation.json"))
        self.engine = engine_module.Engine(48000)
        self.broadcast_log = BroadcastLog(os.path.join(self.data, "registro"))
        self.cues = Cues(self.cfg.cue)
        self.title = NowPlaying(self.cfg.metadata)
        self.broadcasts = Broadcasts(self.ffmpeg, self.engine)
        self.broadcasts.configure(self.cfg.icecast, self.cfg.station)
        self.title.extra = self.broadcasts.title
        self.playout = Playout(self.cfg, self.bib, self.rotation, self.engine, self.ffmpeg, soxr,
                               self.broadcast_log, self.cues, self.title)
        self.playout.reopen = self._reopen
        self.music = Music(os.path.join(self.data, "music.json"))
        self.playout.music = self.music
        self.traffic = Traffic(self.data, self.bib)
        self.playout.traffic_folder = self.traffic.folder
        self.network = NetworkOut(self.ffmpeg, self.engine)
        self.network.airing = lambda: self.playout.on_air
        self.network.configure(self.cfg.network, self.cfg.station)
        self.playout.network = self.network
        self.share = Share(lambda: self.cfg.station)
        self.share.on_program = lambda path, who: self.playout._notice(
            tr("%s has sent the program %s") % (who, os.path.basename(path)))
        self.share.configure(self.cfg.programs)
        self.stopped_by_hand = True                       # until it goes on air
        # aux lists, cart wall and preview: live operation, with its own file
        self.aux = Aux(self.data, self.engine, self.bib, self.ffmpeg, soxr,
                       cfg=lambda: self.cfg, broadcast_log=self.broadcast_log, title=self.title,
                       playout=self.playout)
        self.marks = Marks(os.path.join(self.data, "marks.json"))
        self.aux.marks = self.marks
        self.recordings = Recordings(self.ffmpeg, self.engine, lambda: self.cfg, self.aux, self.broadcast_log)
        self.backup = Backup(self)
        self.render = None                # the pre-recording in progress, or the last one
        self._lock = threading.RLock()
        self._vu = [0.0, 0.0, 1.0]
        self._t_vu = time.monotonic()
        self.output_notice = ""
        self._apply_output()
        self._warm()
        self.playout.start_thread()
        self.aux.start_thread()
        if self.ffmpeg:
            self.recordings.start_thread()
        self.backup.start_thread()
        self.watch = Watch(self)
        self.heart = Heart(self)
        self._closing = threading.Event()
        threading.Thread(target=self._errands, daemon=True, name="errands").start()

    @property
    def error(self) -> str:
        """What prevents going on air, if anything."""
        return "" if self.ffmpeg else tr(
            "ffmpeg not found. Install it (winget install Gyan.FFmpeg) or put ffmpeg.exe in the "
            "program folder.")

    def close(self) -> None:
        self.stopped_by_hand = True
        self._closing.set()
        self.watch.close()
        self.heart.close()
        self.backup.close()
        self.cancel_prerecord()
        self.playout.stop()
        time.sleep(0.8)                                   # the fade, and time to put on record what was cut
        self.playout.stop_thread()
        self.aux.close()
        self.recordings.close()
        self.broadcasts.stop()
        self.network.close()
        self.share.close()
        self.engine.close()
        self.cues.close()
        self.music.save()
        self.rotation.save()
        self.broadcast_log.flush()
        self.bib.close()

    def _errands(self) -> None:
        """What is done now and then, and may take a while."""
        while not self._closing.wait(3.0 if self.traffic._stamp is None else 60.0):
            try:
                if self.traffic.refresh(self.cfg):
                    self.playout.replan()
                elif self.traffic._stamp is None:
                    self._closing.wait(30.0)
                self.music.save()
            except Exception:
                self._closing.wait(60.0)

    # ------------------------------------------------------------ broadcast

    def start_up(self):
        """Open the output and go on air. Returns (ok, message)."""
        with self._lock:
            if self.error:
                return False, self.error
            if self.playout.on_air:
                return True, ""
            s = self.cfg.output
            if s.api == engine_module.WITHOUT_CARD and not self.broadcasts.any_active() and \
                    not (self.cfg.network.active or self.cfg.network.direct):
                return False, tr("Nowhere to broadcast: the output is “No sound card” and there is "
                                 "no active Icecast server.")
            try:
                self.output_notice = self.engine.open(s.api, s.device, s.latency_ms / 1000.0)
            except Exception as e:
                return False, tr("Cannot open the audio output: %s") % e
            self.broadcasts.start()
            self.playout.start_up()
            self.stopped_by_hand = False
            return True, self.output_notice

    def stop(self) -> None:
        self.stopped_by_hand = True
        with self._lock:
            self.playout.stop()
        threading.Timer(0.9, self._close_output).start()  # after the outgoing fade

    def _close_output(self) -> None:
        with self._lock:
            if not self.playout.on_air:
                self.broadcasts.stop()
                self.engine.close()

    def skip(self) -> None:
        self.playout.skip()

    # ------------------------------------------------------------ the rundown, edited by hand

    def search(self, text: str, most: int = 60) -> list:
        """Songs of the station with all those words in their title, artist or file name."""
        words = plain(text).split()
        res, seen = [], set()
        plays = self.rotation.e.get("#plays", {})
        for slot in [self.cfg.general] + self.cfg.slots:
            if not slot.songs or slot.order in ("rundown", "program"):
                continue
            for path in self.bib.list_files(slot.songs) or []:
                if path in seen or not paths.is_audio(path):
                    continue
                seen.add(path)
                p = self.bib.known(path)
                if p is not None and p.error:
                    continue
                title = (p.title if p is not None else "") or os.path.splitext(os.path.basename(path))[0]
                artist = p.artist if p is not None else ""
                line = plain(title + " " + artist + " " + os.path.basename(path))
                if all(x in line for x in words):
                    last = plays.get(music_key(path))
                    res.append({"path": path, "title": title, "artist": artist, "dur": p.length if p is not None else 0.0,
                                "category": self.music.category(path), "last": last[0] if last else 0.0})
        res.sort(key=lambda x: (plain(x["artist"]), plain(x["title"])))
        return res[:most]

    def request(self, path: str, where: str = "next", before: str = ""):
        """Put an audio in the rundown, from the library or from anywhere. Returns (ok, message)."""
        if not paths.is_audio(path) or not os.path.isfile(path):
            return False, tr("That is not an audio file: %s") % os.path.basename(path)
        self.playout.request(path, where if where in ("next", "queue", "before") else "next", before)
        return True, ""

    def hold(self) -> None:
        self.playout.hold()

    def replan(self) -> None:
        self.playout.replan()

    def _reopen(self) -> None:
        """The card has stopped asking for audio (unplugged, driver down): again."""
        s = self.cfg.output
        self.engine.close()
        engine_module.devices(refresh=True)
        self.output_notice = self.engine.open(s.api, s.device, s.latency_ms / 1000.0)

    def _apply_output(self) -> None:
        s = self.cfg.output
        self.engine.volume = 10.0 ** (s.volume_db / 20.0)
        self.engine.limiter = bool(s.limiter)
        self.engine.delay = s.delay_ms / 1000.0

    def _warm(self) -> None:
        """Request the walk and the analysis of everything the configuration names."""
        for o in config_module.sources(self.cfg):
            if os.path.isfile(o) and paths.is_audio(o):
                self.bib.track(o, urgent=True)
            else:
                self.bib.list_files(o)

    # ------------------------------------------------------------ state

    def state(self) -> dict:
        """The playout snapshot plus what the core adds: level meter, output, version."""
        snapshot = dict(self.playout.snapshot())
        with self._lock:
            now = time.monotonic()
            l, r, red = self.engine.levels()
            drops = math.exp(-(now - self._t_vu) / 0.35)
            self._t_vu = now
            self._vu[0] = max(l, self._vu[0] * drops)
            self._vu[1] = max(r, self._vu[1] * drops)
            self._vu[2] = min(red, 1.0 - (1.0 - self._vu[2]) * drops)
            snapshot["vu"] = [self._vu[0], self._vu[1]]
            snapshot["limiting"] = self._vu[2] < 0.97
        snapshot["clock"] = time.time()
        snapshot["tz"] = time.localtime().tm_gmtoff          # so that the web panel shows the time here
        snapshot["station"] = self.cfg.station
        snapshot["language"] = language.current()
        snapshot["name"] = NAME
        snapshot["version"] = __version__
        snapshot["output"] = list(self.engine.device) if self.engine.is_open() else \
            [self.cfg.output.api, self.cfg.output.device or N_("Default")]
        snapshot["output_notice"] = self.output_notice
        snapshot["icecast"] = self.broadcasts.state()
        snapshot["error"] = self.error
        snapshot["aux"] = self.aux.summary()
        snapshot["main_level"] = self.engine.main_air
        a = snapshot.get("current")
        if a:
            a = snapshot["current"] = dict(a)
            a["intro"] = self.marks.intro(a.get("path", ""))
        sig = next((f for f in snapshot.get("rundown") or [] if f["state"] in ("plan", "prep", "prog")
                    and f["kind"] not in ("silence", "cue", "jingle")), None)
        snapshot["next_item"] = sig
        snapshot["backup"] = self.backup.state()
        snapshot["network"] = self.network.state()
        snapshot["alerts"] = self.watch.alerts.active()
        g = self.recordings.state()
        snapshot["recording"] = [x["name"] for x in g["in_progress"]] + ([N_("Air logger")] if g["logger"] else [])
        return snapshot

    # ------------------------------------------------------------ intro, logs, certificate

    def mark_intro(self, path: str = "", seconds=None):
        """
        Without a path: the intro of what is on air, here and now (it is pressed just
        as the vocals come in). Returns (ok, message).
        """
        if not path:
            a = self.playout.current
            if a is None or a.state != "air" or a.kind != "song":
                return False, tr("No song is playing right now.")
            path = a.track.path
            seconds = max(0.0, self.engine.now() - a.t_start)
        try:
            seconds = float(seconds)
        except (TypeError, ValueError):
            return False, tr("unreadable command")
        self.marks.set_intro(path, seconds)
        self.aux.version += 1
        if seconds <= 0.05:
            return True, tr("Intro removed.")
        return True, tr("Intro of %s: %.1f s") % (os.path.basename(path), seconds)

    def mark_preview_intro(self):
        """The intro of the audio being previewed, at the point it has reached."""
        with self.aux._lock:
            t = self.aux.pre_tap
            if t is None or not t.started:
                return False, tr("Nothing is being previewed.")
            path, va = t.path, t.ofs + max(0.0, time.time() - t.t_start)
        return self.mark_intro(path, va)

    def import_log(self, path: str, target: str, kind: str = "music", date: str = "",
                   audios: str = "") -> str:
        f = None
        if date:
            f = datetime.strptime(date, "%Y-%m-%d").date()
        return logs.import_file(path, target, kind, f, audios)

    def certificate(self, begin: str, until: str, filter_text: str = "") -> str:
        d = datetime.strptime(begin, "%Y-%m-%d").date()
        h = datetime.strptime(until or begin, "%Y-%m-%d").date()
        if h < d:
            d, h = h, d
        return certificate.certificate_html(self.broadcast_log, d, h, filter_text, self.cfg.station)

    @staticmethod
    def inputs() -> list:
        return engine_module.inputs()

    # ------------------------------------------------------------ pre-recording

    def prerecord(self, d: dict):
        """Start rendering some hours to a file, in another process. Returns (ok, message)."""
        with self._lock:
            if self.render is not None and self.render.alive():
                return False, tr("Something is already being pre-recorded. Wait for it to finish or"
                                 " cancel it.")
            self.rotation.save()
            try:
                self.render = render_module.Job(self, render_module.Options.from_dict(d))
            except (render_module.ProgramError, OSError) as e:
                return False, str(e)
            return True, ""

    def prerecord_state(self) -> dict:
        return self.render.state() if self.render is not None else {"phase": ""}

    def cancel_prerecord(self) -> None:
        if self.render is not None:
            self.render.cancel()

    # ------------------------------------------------------------ configuration

    def config(self) -> config_module.Config:
        return self.cfg.clone()

    def save_config(self, cfg: config_module.Config) -> str:
        """Save and apply. Returns a notice to show (empty if there is nothing to say)."""
        notice = ""
        with self._lock:
            old = self.cfg
            output_changes = (old.output.api, old.output.device, old.output.latency_ms) != \
                            (cfg.output.api, cfg.output.device, cfg.output.latency_ms)
            web_changes = config_module.to_dict(old.web) != config_module.to_dict(cfg.web)
            self.cfg = cfg.clone()
            self.cfg.language = language.set(self.cfg.language)
            config_module.save(self.cfg, self.path_cfg)
            self._apply_output()
            self.cues.configure(self.cfg.cue)
            self.broadcasts.configure(self.cfg.icecast, self.cfg.station)
            self.network.configure(self.cfg.network, self.cfg.station)
            self.share.configure(self.cfg.programs)
            self.playout.apply_config(self.cfg)
            self._warm()
            if output_changes and self.engine.is_open():
                s = self.cfg.output
                try:
                    self.output_notice = self.engine.open(s.api, s.device, s.latency_ms / 1000.0)
                    notice = self.output_notice
                except Exception as e:
                    notice = tr("Cannot open the audio output: %s") % e
            if web_changes:
                notice = (notice + " " if notice else "") + \
                    tr("Changes to the web panel take effect when the program is restarted.")
        return notice

    def stations(self) -> list:
        """The local stations connected to the CUE Server right now."""
        return (self.network.state()["server"] or {}).get("stations", [])

    def set_language(self, code: str) -> None:
        """
        Change the language now and save it, without going through Save: it is not part
        of the programming, and must not drag half-made changes along.
        """
        with self._lock:
            self.cfg.language = language.set(code)
            config_module.save(self.cfg, self.path_cfg)

    def config_dict(self) -> dict:
        return config_module.to_dict(self.cfg)

    def save_config_dict(self, d: dict) -> str:
        return self.save_config(config_module.from_dict(config_module.Config, d))

    # ------------------------------------------------------------ help for the interfaces

    @staticmethod
    def outputs(refresh: bool = False) -> list:
        return engine_module.devices(refresh)

    def refresh_outputs(self) -> list:
        """Ask Windows again which cards there are (only possible while off air)."""
        with self._lock:
            return engine_module.devices(refresh=not self.engine.is_open())

    def summary(self, source: str) -> dict:
        r = self.bib.summary(source) if source else {"reading": False, "files": 0,
                                                    "analyzed": 0, "errors": 0, "seconds": 0.0}
        r["exists"] = bool(source) and os.path.exists(source)
        return r

    @staticmethod
    def explore(path: str = "", show_all: bool = False) -> dict:
        """Folders and audio of a path (with `everyone`, any file), to choose from the web panel."""
        if not path:
            if os.name == "nt":
                units = ["%s:\\" % u for u in string.ascii_uppercase if os.path.exists("%s:\\" % u)]
            else:
                units = ["/"]
            home = os.path.expanduser("~")
            return {"path": "", "parent": None, "folders": units + [home], "files": []}
        path = os.path.abspath(path)
        folders, files = [], []
        try:
            with os.scandir(path) as it:
                for e in it:
                    try:
                        if e.is_dir():
                            folders.append(e.path)
                        elif show_all or paths.is_audio(e.name) or paths.is_playlist(e.name):
                            files.append(e.path)
                    except OSError:
                        continue
        except OSError as e:
            return {"path": path, "parent": os.path.dirname(path), "folders": [], "files": [],
                    "error": str(e)}
        parent = os.path.dirname(path)
        return {"path": path, "parent": "" if parent == path else parent,
                "folders": sorted(folders, key=str.lower), "files": sorted(files, key=str.lower)}

    @staticmethod
    def autosignals(folder: str) -> dict:
        """Spread the audio of a folder among the hours by the number in their name."""
        res = {}
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            return res
        for name in names:
            if not paths.is_audio(name):
                continue
            m = re.search(r"(?<!\d)(\d{1,2})(?!\d)", os.path.splitext(name)[0])
            if m and 0 <= int(m.group(1)) <= 24:
                res.setdefault(str(int(m.group(1)) % 24), os.path.join(folder, name))
        return res

    def test_cue(self, target, event: str = "beginning") -> str:
        return self.cues.test(target, event)
