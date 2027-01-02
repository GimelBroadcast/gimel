# -*- coding: utf-8 -*-
"""
Schema of the configuration forms.

Both interfaces (the desktop one and the web panel) draw their forms from these
lists, so they always have the same options, with the same names and the same help,
and adding an option means adding a line here. Texts are in English and are
translated when drawn (gimel/language.py).

Each field is a dict:
    key        attribute of the config dataclass
    label      what the user reads
    kind       title | text | paragraph | key | bool | whole | decimal | option |
               source | days | date | clock | stations | hour | end_hour | output | input (card: "API|name")
    help       long explanation (optional)
    min, max, step, suffix        for numbers
    options    [(value, text)]    for kind = option
    mode       folder | file | any | save   for kind = source
    show_if    (key, [values]): only shown if another field has one of those values
"""

from .config import CUE_BEGINNING, CUE_REJOIN
from .language import LANGUAGES, tr
from .engine import APIS, WITHOUT_CARD


def c(key, label, kind, help="", **more) -> dict:
    d = {"key": key, "label": label, "kind": kind, "help": help}
    d.update(more)
    return d


def t(text, **more) -> dict:
    d = {"key": "", "label": text, "kind": "title", "help": ""}
    d.update(more)
    return d


ORDER = [("shuffle", "Shuffle: nothing repeats until everything has played"),
         ("sequential", "Sequential: in playlist order")]
ORDER_RUNDOWN = ORDER + [("rundown", "Imported log: the list for each hour")]
MODE_SLOT = [("auto", "Automatic: it runs by itself and the hour fits"),
             ("assist", "Live assist: by itself, but you can stop after a song"),
             ("manual", "Manual: after each song, it waits for Next")]
ORDER_SLOT = ORDER_RUNDOWN + [("clock", "Clock: by categories"),
                              ("program", "Pre-recorded programme (.gpa)")]

_WHEN = [
    c("name", "Name", "text"),
    c("days", "Days", "days"),
    c("begin", "From", "hour"),
    c("until", "To", "end_hour",
      "If the end hour is not later than the start hour, it crosses midnight."),
]

SLOT = [
    t("When", slot_only=True),
    c("active", "Time slot enabled", "bool", slot_only=True),
    *[dict(x, slot_only=True) for x in _WHEN],
    t("Songs"),
    c("songs", "Folder or playlist", "source",
      "Folder (with its subfolders) or .m3u / .pls playlist the music comes from. With “Imported "
      "log”, the folder logs are imported into (File > Import a log). With \"Pre-recorded "
      "programme\", the .gpa or the folder they are in.",
      mode="any"),
    c("order", "Order", "option",
      "Imported log: each hour plays the list for that hour sent by the music scheduler "
      "(MusicMaster, Selector, Powergold…), in its order; GIMEL fits it to the hour. An hour "
      "without a log falls back to the general programming. Pre-recorded programme: if there are "
      "several .gpa files, the one with the date of the day in its name (2027-01-05) plays or, if "
      "there is none, the next one; ads and time signals pause it and then it carries on where it "
      "was.",
      options=ORDER_SLOT),
    c("clock", "Clock", "clock", "Categories and clocks are set up on the Music page.", show_if=("order", ["clock"])),
    c("mode", "Mode", "option",
      "Time signals, ads, events and CUEs go out at their time in all three. “Next” is F8 and “Stop after this one”, F9. With "
      "manual and live assist somebody has to be there: while it waits, there is silence and the silence detector does not act.",
      options=MODE_SLOT),
    c("min_dur", "Skip those shorter than", "decimal", "0 = no limit.",
      min=0, max=3600, step=5, suffix="s"),
    c("max_dur", "Skip those longer than", "decimal", "0 = no limit.",
      min=0, max=36000, step=10, suffix="s"),
    t("Jingles"),
    c("jingles", "Play jingles between songs", "bool"),
    c("jingles_source", "Jingles folder or playlist", "source", mode="folder"),
    c("jingles_order", "Jingle order", "option", options=ORDER),
    c("jingles_every", "One jingle every", "whole", min=1, max=99, suffix="song changes"),
    c("jingles_mode", "Placement", "option",
      "Over: the jingle plays over the transition, on top of the end of one song and the start of "
      "the next. Between: song, jingle, song.",
      options=[("over", "Over the transition between songs"),
               ("between", "Between one song and the next")]),
    t("Talk beds"),
    c("talk_source", "Talk beds folder or playlist", "source",
      "Music beds with a voice track on top. In a pre-recorded programme they mark where to talk; "
      "the voice is recorded later in GIMEL Producer.", mode="folder"),
    c("talk_order", "Talk bed order", "option", options=ORDER),
    c("talk_every", "One talk bed every", "whole", min=1, max=99, suffix="song changes"),
    c("talk_on_air", "Play them in the normal broadcast too", "bool",
      "When off, they only play in pre-recorded programmes. Turn it on if you talk over them live."),
    t("During the hours of this programming"),
    c("time_signal", "Play the time signal", "bool"),
    c("jingle_after_signal", "Station ID (a jingle) right after the signal", "bool"),
    c("ads", "Allow ad / break blocks", "bool"),
    c("events", "Allow fixed-minute events", "bool"),
]

SIGNALS = [
    c("active", "Play time signals", "bool"),
    c("sync", "The top of the hour falls", "option",
      "With pips, the last one normally starts exactly on the hour: choose “at a given second” and "
      "say which.",
      options=[("beginning", "when the audio STARTS"),
               ("final", "when the audio ENDS"),
               ("second", "at a given second of the audio")]),
    c("second", "Second of the audio that falls on the hour", "decimal",
      min=0, max=600, step=0.1, decimals=3, suffix="s", show_if=("sync", ["second"])),
    c("fade", "Music fade-out before it", "decimal",
      "If what is playing has to be cut for the signal (or a block, or an event), its volume is "
      "faded down over this time.",
      min=0, max=20, step=0.5, suffix="s"),
    c("generic", "Signal for hours without their own audio", "source", mode="file"),
]

BLOCK = [
    t("When"),
    c("active", "Block enabled", "bool"),
    c("name", "Name", "text"),
    c("days", "Days", "days"),
    c("begin", "Only in the hours from", "hour"),
    c("until", "to", "end_hour"),
    c("minute", "Minute of each hour", "whole", min=0, max=59),
    c("second", "Second", "whole", min=0, max=59),
    c("reference", "At that time", "option",
      options=[("jingle", "the intro jingle starts"),
               ("silence", "the opening silence starts (the music stops)"),
               ("content", "the spots / the filler start")]),
    t("Content"),
    c("content", "What plays", "option",
      "Filler music: for when the CUE makes the others break away and all that is needed here is to"
      " fill the gap.",
      options=[("spots", "Spots (ad sublist)"),
               ("filler", "Filler music")]),
    c("duration", "Exact length", "decimal",
      "How long the content lasts, to the second. The music adjusts around it.",
      min=1, max=3000, step=5, suffix="s"),
    c("source", "Spots folder or playlist", "source",
      "With “Imported log”, the folder the traffic log is imported into.",
      mode="folder", show_if=("order", ["shuffle", "sequential", "rundown"])),
    c("order", "Spot order", "option",
      "Imported log: in each break, the spots the traffic system sends for that hour and minute, in"
      " their order.",
      options=[(v, x.replace("for each hour", "for each break")) for v, x in ORDER_RUNDOWN]
      + [("traffic", "GIMEL Traffic: the spots of its campaigns")],
      show_if=("content", ["spots"])),
    c("leftover", "If the spots do not fill the time", "option",
      "Gaps shorter than 3 s are spread as pauses between spots.",
      options=[("cut", "One more spot, cut when the time is up (with an imported log, filler)"),
               ("filler", "Filler music until the time is up"),
               ("silence", "Silence until the time is up"),
               ("shorten", "The block is shortened: it lasts as long as its spots")],
      show_if=("content", ["spots"])),
    c("filler_source", "Filler music", "source",
      "File, folder or playlist. It fades out when the time is up.", mode="any"),
    t("Intro and return"),
    c("silence_before", "Silence before the block", "decimal", min=0, max=60, step=0.5, suffix="s"),
    c("jingle", "Intro jingle (ADS / break)", "bool"),
    c("jingle_source", "Intro jingle", "source",
      "File or folder. Empty: one of the time slot's jingles.", mode="any",
      show_if=("jingle", [True])),
    c("silence_after", "Silence at the end", "decimal", min=0, max=60, step=0.5, suffix="s"),
    c("outro_jingle", "Return jingle, after the silence", "bool"),
    c("outro_jingle_source", "Return jingle", "source",
      "File or folder. Empty: one of the time slot's jingles.", mode="any",
      show_if=("outro_jingle", [True])),
    t("CUE"),
    c("cue", "Send break and endbreak CUE", "bool",
      "The servers they are sent to are set up on the CUE page."),
    c("cue_after", "Break CUE", "decimal",
      min=0, max=60, step=0.5, suffix="s after the opening silence starts", show_if=("cue", [True])),
    c("cue_rejoin_after", "Endbreak CUE", "decimal",
      min=0, max=60, step=0.5, suffix="s after the closing silence starts", show_if=("cue", [True])),
]

EVENT = [
    c("active", "Event enabled", "bool"),
    c("name", "Name", "text"),
    c("days", "Days", "days"),
    c("begin", "Only in the hours from", "hour"),
    c("until", "to", "end_hour"),
    c("hours", "Only at these hours", "text",
      "For example: 9, 13, 17-20. Empty: every hour in the range."),
    c("minute", "Minute of each hour", "whole", min=0, max=59),
    c("second", "Second", "whole", min=0, max=59),
    c("moment", "When it plays", "option",
      "With a margin no song is cut: it waits for the song change that suits it best, and the hour "
      "is fitted with it included.",
      options=[("exact", "Exactly at that time"),
               ("change", "With a margin: at the nearest song change")], show_if=("kind", ["audio"])),
    c("margin", "Margin", "decimal",
      "If there is no song change within the margin, it plays at the nearest one.",
      min=0, max=30, step=1, suffix="min", show_if=("moment", ["change"])),
    c("side", "It can move", "option",
      options=[("both", "Before or after its time"), ("after", "Only after its time")],
      show_if=("moment", ["change"])),
    c("placement", "How it plays", "option",
      options=[("between", "Between one song and the next"), ("over", "Over the transition between songs")],
      show_if=("moment", ["change"])),
    c("kind", "What plays", "option",
      "Network join: at that exact time the broadcast joins the network feed, from a stream or a "
      "sound card input, and carries it for the time you set. If the feed drops, silence goes out "
      "and it reconnects; the hour stays exact.",
      options=[("audio", "An audio file"), ("network", "Network join (live feed)")]),
    c("source", "Audio", "source",
      "A file, or a folder or playlist if you want them to rotate. A .gpa programme too.", mode="any",
      show_if=("kind", ["audio"])),
    c("order", "If there are several", "option", options=ORDER, show_if=("kind", ["audio"])),
    c("network", "Network stream", "text",
      "URL of the live feed (http://…/network.mp3). Empty: the sound card input below.",
      show_if=("kind", ["network"])),
    c("input", "Or sound card input", "input",
      "The line the network arrives on (a satellite receiver, a codec).", show_if=("kind", ["network"])),
    c("duration", "Exact length", "decimal", min=1, max=36000, step=30, suffix="s",
      show_if=("kind", ["network"])),
]

MIX = [
    t("Fitting the hour"),
    c("max_trim", "Maximum trim per song", "decimal",
      "To make the songs fit in the hour, each transition is brought forward, sharing the trim "
      "among all of them. This is the limit per song.",
      min=0, max=300, step=1, suffix="s"),
    c("crossfade", "Fade-out of a trimmed song", "decimal",
      "How long the outgoing song takes to fade when it is crossed before its end.",
      min=0.2, max=30, step=0.5, suffix="s"),
    c("min_play", "A song plays for at least", "decimal",
      "If a song at the end of a segment would play for less than this, it is left out.",
      min=0, max=300, step=5, suffix="s"),
    t("Transitions"),
    c("threshold", "Level at which the next one comes in", "decimal",
      "The next song starts when the one playing drops this many dB below its level. More negative "
      "= later transitions.",
      min=-36, max=-3, step=1, suffix="dB"),
    c("max_overlap", "Maximum overlap at the end of a song", "decimal",
      min=0, max=30, step=0.5, suffix="s"),
    c("skip_fade", "Transition when a song is skipped by hand", "decimal",
      min=0.1, max=10, step=0.1, suffix="s"),
    c("artist_separation", "Separation between two by the same artist", "whole",
      min=0, max=50, suffix="songs"),
    t("Rules of the music"),
    c("artist_minutes", "Between two songs by the same artist, at least", "decimal",
      "0 = no rule. If there is no song that meets it, the one that breaks it the least plays.",
      min=0, max=1440, step=5, suffix="min"),
    c("title_hours", "Before the same song comes back, at least", "decimal", "0 = no rule.",
      min=0, max=168, step=1, suffix="h"),
    t("Jingles over the transition"),
    c("jingle_overlap", "Jingle playing over the incoming song, at most", "decimal",
      "With a jingle longer than this, the song waits before coming in.",
      min=0, max=120, step=1, suffix="s"),
    c("jingle_ducking_db", "Duck the incoming song while the jingle plays", "decimal",
      min=0, max=30, step=1, suffix="dB"),
    t("Volume"),
    c("normalize", "Level the volume of all audios", "bool"),
    c("target_lufs", "Target level", "decimal", min=-30, max=-8, step=0.5, suffix="LUFS",
      show_if=("normalize", [True])),
    c("songs_gain", "Song trim", "decimal", min=-24, max=12, step=0.5, suffix="dB"),
    c("jingles_gain", "Jingle trim", "decimal", min=-24, max=12, step=0.5, suffix="dB"),
    c("spots_gain", "Spot trim", "decimal", min=-24, max=12, step=0.5, suffix="dB"),
    c("signals_gain", "Signal and event trim", "decimal", min=-24, max=12, step=0.5, suffix="dB"),
]

OUTPUT = [
    c("api", "Audio system", "option",
      "“No sound card”: the broadcast does not go to any speaker, only to the Icecast servers "
      "(Icecast page). Useful on a computer without sound, or to leave the sound card free.",
      options=[(a, a.replace("Windows ", "")) for a in APIS]
      + [(WITHOUT_CARD, "No sound card: Icecast only")]),
    c("device", "Audio output", "output",
      "Which sound card (or virtual cable) the broadcast goes out through.", show_if=("api", list(APIS))),
    c("latency_ms", "Buffer", "whole",
      "If you hear dropouts, raise it. It does not affect how exact the hours are.",
      min=20, max=1000, step=10, suffix="ms", show_if=("api", list(APIS))),
    c("volume_db", "Output volume", "decimal", min=-60, max=12, step=0.5, suffix="dB"),
    c("limiter", "Safety limiter", "bool",
      "Prevents clipping when two loud audios coincide."),
    c("delay_ms", "Chain delay to compensate", "decimal",
      "If something after the sound card delays the audio (a processor, the encoder), enter it here"
      " and everything is brought forward so the hour still falls on time.",
      min=-5000, max=30000, step=10, suffix="ms"),
]

ICECAST = [
    t("Server"),
    c("active", "Send to this server", "bool"),
    c("name", "Name", "text", "Only to recognise it in this list."),
    c("server", "Server", "text", "Name or IP address, without http://."),
    c("port", "Port", "whole", min=1, max=65535),
    c("point", "Mount point", "text", "For example /radio or /live.mp3."),
    c("user", "User", "text", "Almost always “source”."),
    c("key", "Password", "key"),
    c("tls", "Encrypted connection (TLS)", "bool"),
    t("Sound"),
    c("format", "Format", "option",
      options=[("mp3", "MP3 (any player can play it)"),
               ("aac", "AAC (better quality at low bitrates)"),
               ("ogg", "Ogg Vorbis"),
               ("opus", "Ogg Opus")]),
    c("bitrate", "Quality", "whole", min=16, max=320, step=16, suffix="kbps"),
    c("frequency", "Sample rate", "option",
      options=[(48000, "48 000 Hz"), (44100, "44 100 Hz"), (32000, "32 000 Hz"),
               (22050, "22 050 Hz")],
      show_if=("format", ["mp3", "aac", "ogg"])),
    c("stereo", "Stereo", "bool"),
    t("What the listener sees"),
    c("metadata", "Send the title of each song", "bool",
      "With MP3 and AAC. The text is the one from the “CUE and title” page (Artist - Title)."),
    c("title", "Stream name", "text", "Empty: the station name."),
    c("description", "Description", "text"),
    c("genre", "Genre", "text"),
    c("web", "Website", "text"),
    c("public", "List it in public directories", "bool"),
]

CUE = [
    c("active", "Send the CUE", "bool"),
    c("lead_ms", "Send the CUE early by", "decimal",
      "Positive: they go out a little before their time. Negative: after.",
      min=-10000, max=10000, step=50, suffix="ms"),
    c("retries", "Retries if a server does not answer", "whole", min=0, max=5),
]

KINDS_CUE = [("http", "HTTP (POST of the message to a URL)"),
             ("tcp", "TCP (one line to host:port)"),
             ("udp", "UDP (one datagram to host:port)"),
             ("file", "Text file"),
             ("dtmf", "DTMF tones inside the audio")]

# what is suggested when choosing each kind: (target, break CUE, rejoin CUE)
TEMPLATES_CUE = {
    "http": ("http://127.0.0.1:8951/cue", CUE_BEGINNING, CUE_REJOIN),
    "tcp": ("127.0.0.1:8952", "break {duration}", "endbreak"),
    "udp": ("127.0.0.1:8952", "break {duration}", "endbreak"),
    "file": ("cue.txt", "break {duration} {time}", "endbreak {time}"),
    "dtmf": ("", "*1#", "*0#"),
}

TARGET_CUE = [
    c("active", "Enabled", "bool"),
    c("name", "Name", "text"),
    c("kind", "Type", "option", options=KINDS_CUE),
    c("target", "Server", "text",
      "HTTP: the URL. TCP and UDP: host:port. File: its path. DTMF: nothing."),
    c("beginning", "Break CUE", "paragraph",
      "Variables: {event} (break or endbreak), {duration} (seconds until the endbreak), "
      "{content} (how long the spots last), {block}, {station}, {time}, {date}, {epoch}, "
      "{silence}."),
    c("rejoin", "Endbreak CUE", "paragraph"),
]

METADATA = [
    c("active", "Publish what is playing", "bool",
      "For RDS, streaming or a website: the now playing title, to a file or to a URL."),
    c("file", "Text file", "source", mode="save"),
    c("url", "URL to notify", "text",
      "Called with GET; {text} is replaced by the title, already encoded."),
    c("template", "Text", "text", "Variables: {artist} {title} {station}."),
    c("songs_only", "Only songs change the text", "bool"),
    c("rest_text", "Text for everything else (spots, signals…)", "text",
      show_if=("songs_only", [False])),
]

WEB = [
    c("active", "Browser control panel", "bool"),
    c("host", "Who can get in", "option",
      options=[("127.0.0.1", "This computer only"), ("0.0.0.0", "Any computer on the network")]),
    c("port", "Port", "whole", min=1, max=65535),
    c("key", "Password", "key",
      "Without a password, the panel only answers to this computer even if it is open to the network."),
]

USER = [
    c("active", "Enabled", "bool"),
    c("name", "User", "text"),
    c("key", "Password", "key"),
    c("role", "What they can do", "option",
      options=[("view", "Only look"), ("operate", "Look, broadcast and use the aux lists"),
               ("full", "Everything, the configuration included")]),
]

ALERTS = [
    c("active", "Send alerts", "bool"),
    t("Telegram"),
    c("telegram_token", "Token of the bot", "key",
      "In Telegram, write to @BotFather, send /newbot, and it gives you the token. Then write anything to your new bot and "
      "press “Find my chat”."),
    c("telegram_chat", "Chat", "text"),
    t("Email"),
    c("mail_server", "Mail server (SMTP)", "text", "For example smtp.gmail.com."),
    c("mail_port", "Port", "whole", "587 or 465. The connection is always encrypted.", min=1, max=65535),
    c("mail_user", "User", "text"),
    c("mail_key", "Password", "key", "With Gmail, an app password."),
    c("mail_from", "Sender", "text", "Empty: the user."),
    c("mail_to", "Recipient", "text"),
    t("What it warns about", only_playout=True),
    c("silence", "Silence on air", "bool"),
    c("silence_seconds", "Longer than", "decimal", min=3, max=600, step=5, suffix="s", show_if=("silence", [True])),
    c("icecast", "An Icecast server that drops", "bool"),
    c("output", "The sound card stops responding", "bool"),
    c("off_air", "The broadcast stops without anyone having stopped it", "bool"),
]

NETWORK = [
    c("active", "This station is the head of a network", "bool",
      "It publishes its audio and its CUEs on a GIMEL CUE Server, and the local stations receive them with GIMEL Nexus."),
    c("server", "CUE Server", "text", "Name or IP address of the computer it is on.", show_if=("active", [True])),
    c("key", "Password", "key", "That of the CUE Server.", show_if=("active", [True])),
    c("codec", "Audio quality", "option",
      options=[("pcm", "Uncompressed (1.5 Mbps: local network)"), ("opus", "Opus (good quality, little bandwidth)")],
      show_if=("active", [True])),
    c("bitrate", "Opus bitrate", "whole", min=64, max=320, step=16, suffix="kbps", show_if=("codec", ["opus"])),
    t("Direct link to Nexus"),
    c("direct", "Hand over this Playout's audio to a GIMEL Nexus", "bool",
      "For a local station: when the network sends a local programming CUE, Nexus puts this Playout on air. It needs no "
      "sound card: in Settings > Audio output you can choose “No sound card”."),
    c("direct_host", "Computer with the Nexus", "text", "Empty: this one.", show_if=("direct", [True])),
    c("direct_key", "Direct link password", "key", "Only if the Nexus is on another computer.", show_if=("direct", [True])),
]

WINDOW = [
    c("active", "Enabled", "bool"),
    c("name", "Name", "text"),
    c("days", "Days", "days"),
    c("begin", "Only in the hours from", "hour"),
    c("until", "to", "end_hour"),
    c("hours", "Only at these hours", "text", "For example: 9, 13, 17-20. Empty: every hour in the range."),
    c("minute", "Minute of each hour", "whole", min=0, max=59),
    c("second", "Second", "whole", min=0, max=59),
    c("duration", "Length", "decimal", "When it is over, the stations come back to the network by themselves.",
      min=0.1, max=1440, step=5, suffix="min"),
    c("codes", "For which stations", "stations",
      "Pick them from the ones that are connected, or type their names or groups separated by commas: Madrid, Toledo, SUR. "
      "Empty, or ALL: every station that obeys local CUEs."),
]

PROGRAMS = [
    c("active", "Let GIMEL Producer in from other computers", "bool",
      "From another computer, GIMEL Producer sees the programs in this folder, brings them over, records the voice tracks "
      "and sends them back."),
    c("folder", "Folder of the programs", "source", mode="folder", show_if=("active", [True])),
    c("key", "Password", "key", show_if=("active", [True])),
]

SILENCE = [
    c("active", "Watch for silence", "bool",
      "If the main broadcast goes silent (a folder that disappears, a dropped feed), an emergency "
      "list goes on air by itself, looping, over the main playout. When the main playout sounds "
      "again, the emergency list fades out."),
    c("seconds", "Silence that triggers the emergency list", "decimal",
      "Longer than the dead air of an ad block, so it does not trigger on every break.",
      min=2, max=600, step=1, suffix="s"),
    c("threshold_db", "Below this level counts as silence", "decimal", min=-80, max=-10, step=1, suffix="dBFS"),
    c("source", "Emergency list", "source", "Folder or playlist with the backup music.", mode="folder"),
    c("order", "Order", "option", options=ORDER),
    c("cycle", "Take it off when the main playout has sounded for", "decimal", min=1, max=120, step=1, suffix="s"),
]

RECORDING = [
    t("When"),
    c("active", "Recording enabled", "bool"),
    c("name", "Name", "text", "It goes in the file name, with the date and time."),
    c("days", "Days", "days"),
    c("hour", "Starts at", "hour"),
    c("minute", "Minute", "whole", min=0, max=59),
    c("second", "Second", "whole", min=0, max=59),
    c("duration", "Length", "decimal", min=0.1, max=1440, step=1, suffix="min"),
    t("What is recorded"),
    c("decoder", "Source", "option",
      options=[("url", "A stream (a correspondent, another station)"),
               ("input", "A sound card input (a line, a phone hybrid)"),
               ("antenna", "What goes on air")]),
    c("url", "Stream URL", "text", show_if=("decoder", ["url"])),
    c("input", "Sound card input", "input", show_if=("decoder", ["input"])),
    t("Where"),
    c("folder", "Folder", "source", mode="folder"),
    c("format", "Format", "option", options=[("mp3", "MP3"), ("wav", "WAV (lossless)")]),
    c("bitrate", "Quality", "whole", min=32, max=320, step=32, suffix="kbps", show_if=("format", ["mp3"])),
    c("entries", "When finished, add it to", "option",
      "Ingest: the recording goes into an aux list by itself, ready to fire.",
      options=[(0, "No list"), (1, "Aux list 1"), (2, "Aux list 2"),
               (3, "Aux list 3"), (4, "Aux list 4")]),
]

LOGGER = [
    c("active", "Record everything that goes on air", "bool",
      "Proof of what was broadcast: one MP3 per hour in one folder per day. It records while on air."),
    c("folder", "Folder", "source", mode="folder"),
    c("bitrate", "Quality", "whole", min=16, max=192, step=16, suffix="kbps"),
    c("days", "Keep", "whole", "Older files are deleted automatically. 0 = never delete.",
      min=0, max=3650, suffix="days"),
]

BACKUP = [
    c("active", "This computer is the backup of another GIMEL", "bool",
      "Mirror playout: this computer watches the main one and, if it stops broadcasting, goes on "
      "air itself. The outputs of both must be combined outside (a switcher with silence detection,"
      " or a fallback mount point in Icecast)."),
    c("main_air", "Web panel of the main playout", "text",
      "For example http://192.168.1.10:8950. The main playout must have its panel open to the "
      "network and with a password."),
    c("key", "Password of the main playout's panel", "key"),
    c("wait", "Take over after", "decimal",
      "Seconds without hearing from the main playout, or without it broadcasting.", min=2, max=600, step=1, suffix="s"),
    c("give_back", "Step aside when the main playout broadcasts again", "bool"),
    c("copy", "Copy the main playout's programming", "bool",
      "While not on air, every minute. The sound card, the web panel, Icecast and these settings "
      "are not copied. Music folders must look the same from both computers."),
]

SYSTEM = [
    c("station", "Station name", "text"),
    c("auto_start", "Go on air when the program opens", "bool",
      "Off: on opening, the rotation is generated and the program waits for you to press Go on air."),
    c("guard", "Reopen GIMEL if it closes by itself or freezes", "bool",
      "A tiny second process watches it. If it was on air, it goes back on air. It takes effect the next time GIMEL is opened."),
    c("language", "Language", "option",
      "Of the window, the web panel and the broadcast notices.", options=list(LANGUAGES)),
]

SCHEMA = {"slot": SLOT, "signals": SIGNALS, "block": BLOCK, "event": EVENT,
          "mix": MIX, "output": OUTPUT, "icecast": ICECAST, "cue": CUE,
          "cue_target": TARGET_CUE, "metadata": METADATA, "web": WEB, "system": SYSTEM,
          "silence": SILENCE, "recording": RECORDING, "logger": LOGGER, "backup": BACKUP,
          "user": USER, "alerts": ALERTS, "network": NETWORK, "window": WINDOW, "programs": PROGRAMS}

TRANSLATABLE = ("label", "help", "suffix")      # what the user reads from a field (and its options)


def translated() -> dict:
    """The schema in the current language, for those who cannot call tr(): the web panel."""
    def field(c: dict) -> dict:
        d = dict(c)
        for k in TRANSLATABLE:
            if d.get(k):
                d[k] = tr(d[k])
        if d.get("options"):
            d["options"] = [(v, tr(text)) for v, text in d["options"]]
        return d
    return {name: [field(c) for c in fields] for name, fields in SCHEMA.items()}
