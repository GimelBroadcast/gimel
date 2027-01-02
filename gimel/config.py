# -*- coding: utf-8 -*-
"""
GIMEL configuration. Everything lives in a single JSON (config.json):

    slots        from such an hour to such an hour: which songs and which jingles
    general      the programming that applies when no slot does
    signals      the audio of every hour on the hour
    ads          ad / break blocks, each with its hours
    events       audio at a fixed minute (bulletins, half-hour signals...)
    mix          crossings, trims and normalization
    output       sound card (or none)
    icecast      streaming servers the broadcast is sent to
    cue          notices of the start and the end of breaks
    metadata     now-playing title to a file or a URL
    web          control panel in the browser
    language     the language of the window, the web panel and the notices
    silence      silence detector and emergency list
    recordings   scheduled recordings (lines, correspondents, the air signal)
    logger       continuous recording of what goes on air
    backup       this machine as the mirror playout of another

Aux lists and the cart wall are not here: they are live operation and have their own
file (aux_lists.json, see gimel/aux_lists.py).

Slots go by whole hours because rotation does: each hour is planned in one piece with
the slot that applies to it.
"""

import copy
import dataclasses
import json
import os
import re
import typing
from dataclasses import dataclass, field
from datetime import datetime

from . import legacy
from .exchange import Sharing
from .language import N_, tr
from .paths import AUDIO_APIS

DAYS = ("L", "M", "X", "J", "V", "S", "D")
GENERAL = N_("General programming")          # the factory name of the general programming


def _every_day() -> list:
    return [True] * 7


def covers(days, begin: int, until: int, day: int, hour: int) -> bool:
    """
    Whether a range of hours [begin, until) covers (day, hour). day: 0 = Monday.
    If 'until' is not past 'begin', the range crosses midnight, and the marked
    days are those of the day it STARTS.
    """
    d, h = begin % 24, until
    if h > d:
        return d <= hour < h and bool(days[day])
    if h == d:
        return bool(days[day])
    if hour >= d:
        return bool(days[day])
    if hour < h:
        return bool(days[(day - 1) % 7])
    return False


def parse_hours(text: str) -> set:
    """
    "9, 13, 17-20" -> {9, 13, 17, 18, 19, 20}. Whatever is not understood is ignored; 22-2 crosses
    midnight.
    """
    res = set()
    for chunk in re.split(r"[,;\s]+", re.sub(r"\s*-\s*", "-", text or "")):
        m = re.fullmatch(r"(\d{1,2})(?::00)?h?(?:-(\d{1,2})(?::00)?h?)?", chunk)
        if not m:
            continue
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        if a > 24 or b > 24:
            continue
        a, b = a % 24, b % 24
        res.update((a + i) % 24 for i in range((b - a) % 24 + 1))
    return res


@dataclass
class Slot:
    name: str = N_("New time slot")
    active: bool = True
    days: typing.List[bool] = field(default_factory=_every_day)
    begin: int = 0          # starting hour, 0..23
    until: int = 24         # ending hour, 1..24
    songs: str = ""         # folder or playlist (with order "logs": the folder of the imported logs)
    order: str = "shuffle"  # shuffle | sequential | rundown (the list of each hour, see gimel/logs.py)
                                     # | clock (by categories, see gimel/music.py)
                                     # | program (a pre-recorded .gpa, see gimel/program.py)
    clock: str = ""       # with order = clock: which one
    mode: str = "auto"    # auto | assist (goes on by itself, but it can be held) | manual (each song waits for Next)
    min_dur: float = 0.0  # discard shorter songs (0 = no limit)
    max_dur: float = 0.0  # discard longer songs (0 = no limit)
    jingles: bool = False
    jingles_source: str = ""           # folder or playlist
    jingles_order: str = "shuffle"     # shuffle | sequential
    jingles_every: int = 1             # one jingle every N song changes
    jingles_mode: str = "over"         # over (on top of the crossing) | between (song, jingle, song)
    talk_source: str = ""              # talk beds: music with a voice track on top
    talk_order: str = "shuffle"        # shuffle | sequential
    talk_every: int = 3                # one every N song changes (takes the place of the normal jingle)
    talk_on_air: bool = False          # also in the normal broadcast; otherwise, only when pre-recording
    time_signal: bool = True           # give the time signal in this slot
    jingle_after_signal: bool = False  # station jingle right after the signal
    ads: bool = True                   # allow ad / break blocks
    events: bool = True                # allow events

    def covers(self, day: int, hour: int) -> bool:
        return self.active and covers(self.days, self.begin, self.until, day, hour)


@dataclass
class TimeSignals:
    active: bool = True
    files: typing.Dict[str, str] = field(default_factory=dict)  # "0".."23" -> file
    generic: str = ""                                           # for hours without their own audio
    sync: str = "beginning"                                     # the hour falls on the: beginning | final | second
    second: float = 0.0                                         # with sync = second
    fade: float = 2.0                                           # music fade before signals, blocks and events

    def file_for(self, hour: int) -> str:
        return self.files.get(str(int(hour) % 24), "") or self.generic


@dataclass
class AdBlock:
    name: str = N_("Ads")
    active: bool = True
    days: typing.List[bool] = field(default_factory=_every_day)
    begin: int = 0                   # hours it is scheduled in
    until: int = 24
    minute: int = 30                 # when, within each hour
    second: int = 0
    reference: str = "jingle"    # what starts at that time: silence | jingle | content
    content: str = "spots"       # spots | filler (filler music for the whole block)
    duration: float = 60.0       # how long the content lasts: EXACT
    source: str = ""             # folder or playlist with the spots (with order "logs": that of the logs)
    order: str = "shuffle"       # shuffle | sequential | rundown (the list of each break, imported)
    leftover: str = "cut"        # if the spots do not fill it: cut | filler | silence | shorten
    filler_source: str = ""      # filler music (file, folder or playlist)
    silence_before: float = 5.0  # silence before the opening jingle
    jingle: bool = True          # opening jingle (ADS / break)
    jingle_source: str = ""      # file or folder; empty = the slot's jingles
    silence_after: float = 5.0   # silence when the content ends
    outro_jingle: bool = False   # closing jingle, after the silence
    outro_jingle_source: str = ""
    cue: bool = True               # send break and rejoin CUEs
    cue_after: float = 2.0         # the break one goes N s after the opening silence starts
    cue_rejoin_after: float = 2.0  # the rejoin one, N s after the closing silence starts

    def covers(self, day: int, hour: int) -> bool:
        return self.active and covers(self.days, self.begin, self.until, day, hour)

    def offset(self) -> float:
        return self.minute * 60.0 + self.second


@dataclass
class LocalWindow:
    """
    Local programming: from a given minute and for a given time, the stations of the network that want to
    break away. Here nothing changes: only the CUEs are sent, and the broadcast goes on for the rest.
    """
    name: str = N_("Local programming")
    active: bool = True
    days: typing.List[bool] = field(default_factory=_every_day)
    begin: int = 0
    until: int = 24
    hours: str = ""               # only at these hours ("9, 13, 17-20"); empty = all in the range
    minute: int = 0
    second: int = 0
    duration: float = 60.0        # minutes
    codes: str = ""               # who it is for: stations or groups ("Madrid, Toledo, SUR"); empty or ALL = everyone

    def covers(self, day: int, hour: int) -> bool:
        if not (self.active and covers(self.days, self.begin, self.until, day, hour)):
            return False
        only = parse_hours(self.hours)
        return not only or hour in only

    def offset(self) -> float:
        return self.minute * 60.0 + self.second


@dataclass
class Event:
    name: str = N_("Event")
    active: bool = True
    days: typing.List[bool] = field(default_factory=_every_day)
    begin: int = 0
    until: int = 24
    hours: str = ""                  # only at these hours ("9, 13, 17-20"); empty = all in the range
    minute: int = 30
    second: int = 0
    moment: str = "exact"       # exact | change (at the song change nearest to that time)
    margin: float = 5.0         # moment = change: minutes it may move
    side: str = "both"          # moment = change: both (before or after) | after
    placement: str = "between"  # moment = change: between (song, event, song) | over (the crossing)
    kind: str = "audio"         # audio | network (network join: joining the network feed)
    source: str = ""            # file, folder or playlist (if there are several, they rotate)
    order: str = "shuffle"
    network: str = ""        # network kind: URL of the network stream, or empty for the input
    input: str = ""          # network kind without URL: card input, "API|name"
    duration: float = 300.0  # network kind: how long it lasts, EXACT

    def covers(self, day: int, hour: int) -> bool:
        if not (self.active and covers(self.days, self.begin, self.until, day, hour)):
            return False
        only = parse_hours(self.hours)
        return not only or hour in only

    def offset(self) -> float:
        return self.minute * 60.0 + self.second

    def floating(self) -> bool:
        """Not nailed to its time: it comes in at the song change that suits it best."""
        return self.moment == "change" and self.kind != "network"

    def valid(self) -> bool:
        return bool(self.network or self.input) if self.kind == "network" else bool(self.source)


@dataclass
class Mix:
    crossfade: float = 4.0          # fade of the outgoing song when it is cut early
    max_trim: float = 20.0          # the most that is taken from a song to make the hour fit
    min_play: float = 30.0          # a song that would play for less than this does not come in
    threshold: float = -15.0        # dB below the song level at which the next one comes in
    max_overlap: float = 8.0        # cap of the natural overlap at the end of a song
    jingle_overlap: float = 15.0    # cap of jingle playing over the incoming song
    jingle_ducking_db: float = 6.0  # dB the incoming song is ducked while the jingle plays
    skip_fade: float = 1.0          # crossfade when skipping a song by hand
    artist_separation: int = 3      # songs between two by the same artist
    artist_minutes: float = 0.0     # minutes between two songs by the same artist (0 = no rule)
    title_hours: float = 0.0        # hours before a song comes back (0 = no rule)
    normalize: bool = True
    target_lufs: float = -14.0
    songs_gain: float = 0.0       # adjustment per kind, in dB
    jingles_gain: float = 0.0
    spots_gain: float = 0.0
    signals_gain: float = 0.0


@dataclass
class Output:
    api: str = AUDIO_APIS[0]
    device: str = ""       # empty = the system default
    latency_ms: int = 200  # cushion: the hour does not care (it is compensated) and it avoids dropouts
    volume_db: float = 0.0
    delay_ms: float = 0.0          # delay of whatever hangs behind (processor...), to compensate
    limiter: bool = True


# What travels in a CUE does not depend on the program language: the receiver always expects the
# same words, break and endbreak.
CUE_BREAK, CUE_ENDBREAK = "break", "endbreak"
CUE_BEGINNING = ('{"event":"break","station":"{station}","block":"{block}",'
                 '"duration":{duration},"content":{content},"time":"{time}","epoch":{epoch}}')
CUE_REJOIN = ('{"event":"endbreak","station":"{station}","block":"{block}",'
              '"time":"{time}","epoch":{epoch}}')

# the factory messages from before break / endbreak: when loading a configuration that still has
# them, they are brought up to date (anything typed by hand is left alone). They are in Spanish
# because that is how those versions wrote them
_OLD_BEGINNING = ('{"evento":"%s","emisora":"{emisora}","bloque":"{bloque}",'
                  '"duracion":{duracion},"contenido":{contenido},"hora":"{hora}","epoch":{epoch}}')
_OLD_REJOIN = '{"evento":"%s","emisora":"{emisora}","bloque":"{bloque}","hora":"{hora}","epoch":{epoch}}'
_CUE_BEFORE = {
    _OLD_BEGINNING % "desconexion": _OLD_BEGINNING % "break",
    _OLD_REJOIN % "reconexion": _OLD_REJOIN % "endbreak",
    "CUE-OUT {duracion}": "break {duration}",
    "CUE-IN": "endbreak",
    "DESCONEXION {duracion} {hora}": "break {duration} {time}",
    "RECONEXION {hora}": "endbreak {time}",
}


@dataclass
class CueTarget:
    name: str = N_("Server")
    active: bool = True
    kind: str = "http"                         # http | tcp | udp | file | dtmf
    target: str = "http://127.0.0.1:8951/cue"  # URL, host:port or file (dtmf does not use it)
    beginning: str = CUE_BEGINNING             # message of the break CUE
    rejoin: str = CUE_REJOIN                   # message of the rejoin CUE


@dataclass
class Cue:
    active: bool = False
    lead_ms: float = 0.0  # send the CUEs a little earlier (+) or later (-)
    retries: int = 2      # if the server does not answer
    targets: typing.List[CueTarget] = field(default_factory=list)


@dataclass
class Network:
    """This Playout as the head of a network, or next to a Nexus (see gimel/network.py)."""
    active: bool = False             # publish the audio and the CUEs on a CUE Server
    server: str = "127.0.0.1"        # host or host:port
    key: str = ""
    codec: str = "pcm"               # pcm | opus
    bitrate: int = 256
    windows: typing.List[LocalWindow] = field(default_factory=list)
    direct: bool = False             # hand this Playout's audio over to a Nexus (local programming)
    direct_host: str = ""            # empty = on this machine
    direct_key: str = ""


@dataclass
class Icecast:
    name: str = "Icecast"
    active: bool = True
    server: str = "localhost"
    port: int = 8000
    point: str = "/gimel"            # mount point
    user: str = "source"
    key: str = "hackme"
    tls: bool = False       # encrypted connection (servers with https)
    format: str = "mp3"     # mp3 | aac | ogg | opus
    bitrate: int = 128      # kbps
    frequency: int = 44100  # Hz (Opus is always 48000)
    stereo: bool = True
    metadata: bool = True  # send the title of each song (MP3 and AAC)
    title: str = ""        # stream name; empty = the station's
    description: str = ""
    genre: str = ""
    web: str = ""
    public: bool = False            # list it in the directories


@dataclass
class Metadata:
    active: bool = False
    file: str = ""  # text file with what is playing
    url: str = ""   # or a URL to notify ({text} goes encoded)
    template: str = "{artist} - {title}"
    songs_only: bool = True  # jingles, spots and signals do not change the text
    rest_text: str = ""      # with songs_only off: text for whatever is not a song


@dataclass
class User:
    """Somebody else who gets into the web panel."""
    name: str = N_("User")
    active: bool = True
    key: str = ""
    role: str = "operate"            # view | operate (broadcast, aux lists) | full (also the configuration)


@dataclass
class Alerts:
    active: bool = False
    telegram_token: str = ""
    telegram_chat: str = ""
    mail_server: str = ""
    mail_port: int = 587
    mail_user: str = ""
    mail_key: str = ""
    mail_from: str = ""
    mail_to: str = ""
    silence: bool = True
    silence_seconds: float = 30.0
    icecast: bool = True
    output: bool = True
    off_air: bool = True


@dataclass
class Web:
    active: bool = True
    host: str = "127.0.0.1"          # 0.0.0.0 to reach it from other machines
    port: int = 8950
    key: str = ""                  # without a password only this very machine is served
    users: typing.List[User] = field(default_factory=list)


@dataclass
class Silence:
    active: bool = False
    threshold_db: float = -45.0  # below this, the main broadcast is considered mute
    seconds: float = 15.0        # mute for this long (longer than a block's silence) and the backup comes in
    source: str = ""             # emergency folder or playlist
    order: str = "shuffle"
    cycle: float = 5.0              # with the main broadcast back for this many s, the backup withdraws


@dataclass
class Recording:
    name: str = N_("Recording")
    active: bool = True
    days: typing.List[bool] = field(default_factory=_every_day)
    hour: int = 12
    minute: int = 0
    second: int = 0
    duration: float = 30.0  # minutes
    decoder: str = "url"    # url (a correspondent's stream) | input (card) | antenna
    url: str = ""
    input: str = ""                # "API|name" of the card input
    folder: str = ""
    format: str = "mp3"             # mp3 | wav
    bitrate: int = 128
    entries: int = 0                   # ingest: when finished, to this aux list (0 = none)


@dataclass
class Logger:
    active: bool = False
    folder: str = ""                # inside, one folder per day and one file per hour
    bitrate: int = 64
    days: int = 90                   # the oldest is deleted


@dataclass
class Backup:
    active: bool = False    # this machine is the mirror playout of another
    main_air: str = ""      # URL of the main one's web panel (http://192.168.1.10:8950)
    key: str = ""           # the password of the main one's panel
    wait: float = 10.0      # s without news of the main one (or with it off air) before taking over
    give_back: bool = True  # when the main one is back on air, the backup steps aside
    copy: bool = True       # copy the main one's programming while off air


@dataclass
class Config:
    station: str = "GIMEL"
    slots: typing.List[Slot] = field(default_factory=list)
    general: Slot = field(default_factory=lambda: Slot(name=GENERAL))
    signals: TimeSignals = field(default_factory=TimeSignals)
    ads: typing.List[AdBlock] = field(default_factory=list)
    events: typing.List[Event] = field(default_factory=list)
    mix: Mix = field(default_factory=Mix)
    output: Output = field(default_factory=Output)
    icecast: typing.List[Icecast] = field(default_factory=list)
    cue: Cue = field(default_factory=Cue)
    metadata: Metadata = field(default_factory=Metadata)
    web: Web = field(default_factory=Web)
    silence: Silence = field(default_factory=Silence)
    recordings: typing.List[Recording] = field(default_factory=list)
    logger: Logger = field(default_factory=Logger)
    backup: Backup = field(default_factory=Backup)
    network: Network = field(default_factory=Network)
    alerts: Alerts = field(default_factory=Alerts)
    programs: Sharing = field(default_factory=Sharing)      # the .gpa folder open to GIMEL Producer
    guard: bool = False                # a second process that reopens GIMEL if it dies or freezes
    auto_start: bool = False
    language: str = "es"               # of the interfaces and the notices (gimel/language.py)

    def slot_at(self, moment: datetime) -> Slot:
        """The first slot in the list that covers that moment; if none, the general one."""
        for f in self.slots:
            if f.covers(moment.weekday(), moment.hour):
                return f
        return self.general

    def clone(self) -> "Config":
        return copy.deepcopy(self)


def new(category):
    """An object just added from an interface: its factory name, in the current language."""
    obj = category()
    obj.name = tr(obj.name)
    return obj


def slot_name(name: str) -> str:
    """The name of a slot for display: the general one's factory name is translated."""
    return tr(name) if name == GENERAL else name


# ---------------------------------------------------------------- JSON

def _convert(kind, value):
    source = typing.get_origin(kind)
    if dataclasses.is_dataclass(kind):
        return from_dict(kind, value) if isinstance(value, dict) else kind()
    if source is list:
        (t,) = typing.get_args(kind)
        return [_convert(t, v) for v in value]
    if source is dict:
        _, t = typing.get_args(kind)
        return {str(k): _convert(t, v) for k, v in value.items()}
    if kind is bool:
        return bool(value)
    if kind is int:
        return int(value)
    if kind is float:
        return float(value)
    if kind is str:
        return str(value)
    return value


def from_dict(category, d: dict):
    """Whatever is missing keeps its default; whatever is left over is ignored."""
    kinds = typing.get_type_hints(category)
    args = {}
    for f in dataclasses.fields(category):
        if f.name in d:
            try:
                args[f.name] = _convert(kinds[f.name], d[f.name])
            except Exception:
                pass
    obj = category(**args)
    if hasattr(obj, "days"):
        obj.days = ([bool(x) for x in obj.days] + [True] * 7)[:7]
    return obj


def to_dict(cfg) -> dict:
    return dataclasses.asdict(cfg)


def sources(cfg: Config) -> list:
    """All the folders, playlists and audio files a configuration names."""
    res = []
    for f in cfg.slots + [cfg.general]:
        res += [f.songs, f.jingles_source, f.talk_source]
    for b in cfg.ads:
        res += [b.source, b.filler_source, b.jingle_source, b.outro_jingle_source]
    for e in cfg.events:
        if e.kind != "network":
            res.append(e.source)
    res += list(cfg.signals.files.values()) + [cfg.signals.generic, cfg.silence.source]
    return [o for o in dict.fromkeys(res) if o]


def bring_up_to_date(cfg: Config) -> Config:
    """What a configuration saved by an earlier version brings in a different way."""
    for d in cfg.cue.targets:
        d.beginning = _CUE_BEFORE.get(d.beginning, d.beginning)
        d.rejoin = _CUE_BEFORE.get(d.rejoin, d.rejoin)
    return cfg


def import_file(path: str) -> Config:
    """The configuration in any given file; raises if it is not one."""
    with open(path, "r", encoding="utf-8") as fh:
        d = legacy.config(json.load(fh))
    if not isinstance(d, dict) or not set(d) & {f.name for f in dataclasses.fields(Config)}:
        raise ValueError(tr("this is not a GIMEL configuration"))
    return bring_up_to_date(from_dict(Config, d))


def load(path: str) -> Config:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return bring_up_to_date(from_dict(Config, legacy.config(json.load(fh))))
    except FileNotFoundError:
        return Config()
    except Exception:
        # a broken JSON cannot keep the station from starting: it is set aside and we go on
        try:
            os.replace(path, path + ".broken")
        except OSError:
            pass
        return Config()


def load_as(category, path: str):
    """The settings of one of the other programs (Nexus, CUE Server...), from its own file."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return from_dict(category, json.load(fh))
    except FileNotFoundError:
        return category()
    except Exception:
        try:
            os.replace(path, path + ".broken")
        except OSError:
            pass
        return category()


def codes(text: str) -> set:
    """
    "Madrid, norte  sur" -> {"MADRID", "NORTE SUR"}: who a local programming CUE is for, or the groups of a station.
    They are separated by commas, because the name of a station may have spaces.
    """
    return {" ".join(x.split()).upper() for x in re.split(r"[,;\n]", text or "") if x.strip()}


def save(cfg: Config, path: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(to_dict(cfg), fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
