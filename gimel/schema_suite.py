# -*- coding: utf-8 -*-
"""Forms of the other programs (Nexus, CUE Server, Link, Monitor, Control, Traffic). See gimel/schema.py."""

from .control import KINDS
from .engine import APIS, WITHOUT_CARD
from .language import LANGUAGES
from .schema import OUTPUT, c, t

_KEY_HELP = "The same one at both ends. Without a password, nobody can connect."
_CODEC = [("opus", "Opus (good quality, little bandwidth)"), ("pcm", "Uncompressed (1.5 Mbps: local network)")]
_CONTROL = c("control_key", "Password for GIMEL Control", "key",
             "With a password, GIMEL Control can see and handle this program. Empty: it cannot get in.")
_AUTO = c("auto_start", "Start as soon as the program opens", "bool")
_LANGUAGE = c("language", "Language", "option", options=list(LANGUAGES))
_ORDER = [("shuffle", "Shuffle: nothing repeats until everything has played"), ("sequential", "Sequential: in playlist order")]
# the output of these programs, without what only makes sense in the Playout
_OUTPUT = [dict(x, options=[(a, a.replace("Windows ", "")) for a in APIS] + [(WITHOUT_CARD, WITHOUT_CARD)], help="")
           if x["key"] == "api" else x for x in OUTPUT if x["key"] != "delay_ms"]

NEXUS_FEED = [
    c("station", "Station name", "text"),
    t("The network"),
    c("feed", "How the network arrives", "option",
      "With the CUE Server each sample is numbered and the cut falls on the exact one. With a line or a stream, "
      "the CUE is executed at its time plus the delay you set.",
      options=[("network", "From the GIMEL CUE Server (network or internet)"),
               ("input", "Through a sound card input (line, satellite, Dante…)"), ("url", "From a stream")]),
    c("server", "CUE Server", "text",
      "Name or IP address of the computer with the GIMEL CUE Server. The CUEs always come from it."),
    c("key", "Password", "key", _KEY_HELP),
    c("codec", "Audio quality", "option", options=_CODEC, show_if=("feed", ["network"])),
    c("bitrate", "Opus bitrate", "whole", min=64, max=320, step=16, suffix="kbps", show_if=("feed", ["network"])),
    c("cushion", "Audio kept in hand", "decimal",
      "More seconds put up with a worse connection. The CUE falls on its sample all the same.",
      min=0.3, max=8, step=0.5, suffix="s", show_if=("feed", ["network"])),
    c("input", "Input", "input", "A Dante Virtual Soundcard appears here like any other input.", show_if=("feed", ["input"])),
    c("url", "Stream URL", "text", show_if=("feed", ["url"])),
    c("feed_delay_ms", "Delay of the feed", "decimal",
      "How long the network takes to get here after being broadcast. If the cut comes early, raise it.",
      min=0, max=60000, step=10, suffix="ms", show_if=("feed", ["input", "url"])),
    t("If the network is lost"),
    c("fallback", "Fallback music", "source", "Folder or playlist that plays until the network comes back.", mode="folder"),
    c("fallback_after", "After", "decimal", min=1, max=300, step=1, suffix="s"),
]
NEXUS_BREAKS = [
    t("Ad CUE"),
    c("ads", "Obey the ad CUEs", "bool",
      "When the CUE arrives, the network is cut and the local spots play. When it is over, back to the network."),
    c("ads_source", "Local spots", "source", "Folder or playlist.", mode="folder", show_if=("ads", [True])),
    c("ads_order", "Spot order", "option", options=_ORDER, show_if=("ads", [True])),
    c("ads_filler", "Filler, if the spots do not fill the break", "source", mode="any", show_if=("ads", [True])),
    t("Local programming CUE"),
    c("local", "Obey the local programming CUEs", "bool",
      "When the CUE arrives, this station goes over to its own programming for as long as the CUE says."),
    c("codes", "Codes of this station", "text",
      "For example: MADRID, CENTRO. A CUE with a code only affects the stations that have it. A CUE without a code "
      "affects every station that obeys the local ones.", show_if=("local", [True])),
    c("local_source", "The local programming comes from", "option",
      "Direct link: in the GIMEL Playout of this station, turn on Network > Direct link to Nexus.",
      options=[("playout", "This station's GIMEL Playout (direct link)"), ("input", "A sound card input")],
      show_if=("local", [True])),
    c("local_input", "Input", "input", show_if=("local_source", ["input"])),
    c("direct_network", "The Playout is on another computer", "bool", show_if=("local_source", ["playout"])),
    c("direct_key", "Direct link password", "key", _KEY_HELP, show_if=("direct_network", [True])),
]
NEXUS_OUTPUT = _OUTPUT
NEXUS_GENERAL = [_AUTO, c("target_lufs", "Level of the local spots", "decimal", min=-30, max=-8, step=0.5, suffix="LUFS"),
                 _CONTROL, _LANGUAGE]

CUE_SERVER = [
    c("name", "Name of the network", "text"),
    c("port", "Port", "whole", "If the stations are on the internet, open it on the router.", min=1, max=65535),
    c("key", "Password", "key", "The Playout of the network and every Nexus need it."),
    t("CUEs from other systems"),
    c("text", "Accept plain text CUEs", "bool",
      "For automation systems other than GIMEL. Messages: break 60, endbreak, local 3600 MADRID."),
    c("text_port", "TCP and UDP port", "whole", min=1, max=65535, show_if=("text", [True])),
    c("http_port", "HTTP port (POST to /cue)", "whole", min=1, max=65535, show_if=("text", [True])),
    c("text_allowed", "IP addresses they are accepted from", "text", "Separated by commas. Empty: this computer only.",
      show_if=("text", [True])),
    t("Program"), _LANGUAGE,
]

LINK = [
    c("name", "Name of this end", "text", "What the other one sees."),
    c("role", "This end", "option",
      "The one that waits needs its port open on the router; the one that calls needs nothing. Normally the studio waits "
      "and whoever is outside calls.",
      options=[("call", "Calls the other one"), ("wait", "Waits to be called")]),
    c("address", "Address of the other end", "text", "Name or IP address.", show_if=("role", ["call"])),
    c("port", "Port", "whole", min=1, max=65535),
    c("key", "Password", "key", _KEY_HELP),
    t("What is sent"),
    c("input", "Input", "input"),
    c("url", "Or a stream", "text", "If it is filled in, it goes before the input."),
    c("gain_db", "Gain", "decimal", min=-30, max=30, step=1, suffix="dB"),
    c("codec", "Audio quality", "option", options=_CODEC),
    c("bitrate", "Opus bitrate", "whole", min=32, max=320, step=16, suffix="kbps", show_if=("codec", ["opus"])),
    t("What arrives"),
    c("cushion_ms", "Audio kept in hand", "whole", "Less means less delay; more, fewer dropouts.",
      min=60, max=5000, step=20, suffix="ms"),
    c("live", "Offer it to the GIMEL Playout of this computer", "bool",
      "In the Playout: an event of the network join kind, with the address http://127.0.0.1:8968/live.wav"),
    t("Program"), _AUTO, _CONTROL, _LANGUAGE,
]
LINK_OUTPUT = _OUTPUT

MONITOR_TARGET = [
    c("active", "Watch it", "bool"),
    c("name", "Name", "text"),
    c("url", "Address of the stream", "text", "The same one the listeners use."),
    c("down_after", "Warn if it is down for", "decimal", min=3, max=3600, step=5, suffix="s"),
    c("silence_after", "Warn if it is silent for", "decimal", min=3, max=3600, step=5, suffix="s"),
    c("threshold_db", "Below this level counts as silence", "decimal", min=-80, max=-20, step=1, suffix="dBFS"),
    c("quality", "Also if it is distorted or very low", "bool"),
    c("title_hours", "Warn if the title does not change for", "decimal", "0 = do not watch the title.",
      min=0, max=72, step=1, suffix="h"),
    t("Recording"),
    c("record", "Record what is heard", "bool", "One MP3 per hour."),
    c("folder", "Folder", "source", mode="folder", show_if=("record", [True])),
    c("days", "Keep", "whole", "0 = never delete.", min=0, max=3650, suffix="days", show_if=("record", [True])),
]
MONITOR_GENERAL = [_CONTROL, _LANGUAGE]

MACHINE = [
    c("active", "Enabled", "bool"),
    c("name", "Name", "text"),
    c("kind", "Program", "option", options=list(KINDS)),
    c("address", "Address", "text", "Name or IP address of that computer."),
    c("user", "User", "text", "Only if its web panel has users.", show_if=("kind", ["playout"])),
    c("key", "Password", "key",
      "For a Playout, that of its web panel, which has to be open to the network. For a CUE Server, its own. For the rest, "
      "the one set for GIMEL Control."),
    c("warn", "Warn if it goes off air or does not answer", "bool"),
]
CONTROL_GENERAL = [_LANGUAGE]

CAMPAIGN = [
    c("active", "Campaign enabled", "bool"),
    c("name", "Name", "text"),
    c("advertiser", "Advertiser", "text", "Two spots by the same advertiser never go in the same break."),
    c("sector", "Sector", "text", "For example: banks. Two of the same sector never go in the same break."),
    c("source", "Spot", "source", "One audio file, or a folder or playlist with several that take turns.", mode="any"),
    t("When"),
    c("first", "From the day", "date", "Empty: since always."),
    c("last", "To the day", "date", "Empty: no end."),
    c("days", "Days", "days"),
    c("begin", "From", "hour"),
    c("until", "To", "end_hour"),
    t("How much"),
    c("plays", "Plays per day", "whole", min=1, max=500),
    c("position", "Place in the break", "option",
      options=[("any", "Any"), ("first", "The first one"), ("last", "The last one")]),
    c("priority", "Priority", "option", "If not everything fits, the low ones are left out.",
      options=[(3, "High"), (2, "Normal"), (1, "Low")]),
]
