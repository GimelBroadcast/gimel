# -*- coding: utf-8 -*-
"""
What's new in each version: what the window shows the first time it opens after an
update.

To tell about a change, add a line to its version in CHANGES, in English and inside N_(),
and its translation in gimel/locales/es.py (tools/check_locales.py tells if it is
missing). A new version is a new entry, above the others.

The last version opened is noted in the data folder. If it is older than the current one,
we come from an update: the news of all the versions in between are told (whoever jumps
from 1.0 to 1.2 also sees those of 1.1) and the current one is noted, so they only come
up once.
"""

import os

from . import __version__
from .updater import numbers
from .language import N_

BRAND = "version"                     # in the data folder: the last version that was opened

CHANGES = (                           # newest to oldest
    ("1.4", (
        N_("GIMEL is now a family of eight programs in one installer: Playout, Producer, Traffic, CUE Server, "
           "Nexus, Link, Control and Monitor. Each computer gets the ones you tick."),
        N_("Network broadcasting: GIMEL CUE Server sends the programme and its CUEs to the local stations, and "
           "GIMEL Nexus breaks away and rejoins on the exact sample."),
        N_("Two kinds of CUE: ads, for which Nexus plays the local spots, and local programming, for which it "
           "takes the local Playout through the direct link. A local CUE can be for some stations, for a group "
           "or for ALL."),
        N_("The schedule can be edited live: put in a song a listener asks for, or any audio, move the ones to "
           "come or take them out. GIMEL fits the rest of the hour again."),
        N_("Each time slot can be automatic, live assist (it goes on by itself, but you can stop after a song) "
           "or manual (each song waits for Next)."),
        N_("Song categories and clocks, the same artist and the same song kept apart by time, and a Music page "
           "to classify the library."),
        N_("GIMEL Traffic: campaigns by advertiser, with dates, hours and plays per day, shared out among the "
           "breaks, and a report of what was aired."),
        N_("GIMEL Locuciones is now GIMEL Producer. A programme can be fetched from the GIMEL of another "
           "computer, voiced there and sent back."),
        N_(".gpa programmes carry their breaks: when they are broadcast, their CUEs go out at that exact "
           "point. They open with a double click."),
        N_("Alerts to your phone (Telegram) or by email, and a guard that opens GIMEL again if it closes by "
           "itself or freezes."),
        N_("The web panel has users with three levels (look, operate, everything) and blocks whoever tries too "
           "many passwords."),
        N_("Changes saved while a .gpa programme is on air apply at once, without waiting for it to end."),
        N_("GIMEL also works on Linux. The configuration of 1.3 is converted by itself, and a copy of it is "
           "kept."),
    )),
    ("1.3", (
        N_("Pre-record hours: render one or more hours of programming to MP3, WAV or FLAC, as one "
           "file, one per hour or a .gpa programme (File > Pre-record hours to a file)."),
        N_("GIMEL Producer, a separate program: record your voice over a pre-recorded programme, on"
           " the talk beds, with the music ducking by itself."),
        N_(".gpa programmes are broadcast in their time slot: ads and time signals pause them, and "
           "then they carry on where they were."),
        N_("Events with a margin: a jingle from the folder you choose, at the hours you choose, "
           "which plays at the nearest song change without cutting anything."),
        N_("Fixed: spots from an imported log are no longer repeated or cut; if one does not fit, "
           "you are told."),
        N_("Fixed: the log no longer loses lines while it is open in Excel, and the proof of play "
           "tells complete plays from cut ones."),
        N_("Fixed: a short music log is completed with the general programming, and a playlist with"
           " a repeated song no longer gets stuck."),
    )),
    ("1.2", (
        N_("Aux lists: four players with their own list, in manual, live assist (segues up to a "
           "stop point) or automatic mode. While they play, the main broadcast stays as it is, "
           "ducks or mutes, without ever losing its timing."),
        N_("A 16-button cart wall for jingles, effects and music beds, and preview through another "
           "sound card."),
        N_("Song intros: mark them with a button and get a countdown to talk over."),
        N_("Presenter screen (View > Presenter screen, or /locutor in the web panel)."),
        N_("Silence detector: if the broadcast goes silent, an emergency list goes on air by itself."),
        N_("Network join: an event can join a stream or a sound card input for an exact length of "
           "time."),
        N_("Scheduled recordings (lines, correspondents) that can go into an aux list by "
           "themselves, and an air logger."),
        N_("Logs imported from music and traffic schedulers, and proof of play for the spots."),
        N_("Backup: a second GIMEL can watch the main one and take over if it stops broadcasting."),
    )),
    ("1.1", (
        N_("Jingles are now spread evenly: every jingle in the folder or playlist plays before any "
           "of them repeats. Before, a few of them came up far more often than the rest."),
        N_("Each time slot chooses the order of its jingles: shuffle or sequential."),
        N_("Songs and jingles added to a folder or playlist, or removed from it, enter or leave the"
           " rotation within a couple of minutes, without restarting the program."),
        N_("“Check for updates” no longer fails with a certificate error on the computers where it did."),
        N_("After an update, GIMEL shows what is new in the version the first time it opens."),
    )),
)


def pending_count(data: str) -> list:
    """
    [(version, changes)] to show, newest to oldest; empty if we do not come from an
    update. Leaves the current version noted.
    """
    path = os.path.join(data, BRAND)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            before = fh.read().strip()
    except OSError:
        before = ""
    if before != __version__:
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(__version__)
        except OSError:
            pass
    if not before:
        # 1.0 noted nothing. With a configuration already saved we come from it; without one, the
        # program has just been installed and there is nothing to tell
        before = "1.0" if os.path.isfile(os.path.join(data, "config.json")) else __version__
    return [(v, c) for v, c in CHANGES if numbers(before) < numbers(v) <= numbers(__version__)]
