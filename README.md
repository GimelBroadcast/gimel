<p align="center"><img src="assets/gimel-256.png" width="128" alt="GIMEL"></p>

# GIMEL

Radio playout for Windows and Linux built around **exact hourly rotations**.

Most playout programs play one song after another and hope the hour works out.
GIMEL plans each hour as a whole. The time signal goes on the hour, to the
sample. Ad and break blocks go at their minute with their exact length. The
music in between is chosen and crossfaded so that every segment lasts exactly
what it has to. Nothing is cut off abruptly to make room, and there are no
gaps to fill by hand.

It is meant for stations that run unattended: music radio, network affiliates
that have to break away and rejoin on a cue, and internet radio that wants the
discipline of a broadcast clock.

Around the playout there is a family of programs, all in the same installer, for
what a station or a network needs besides: recording voice tracks, selling
airtime, sending a network to its local stations, and watching over all of it.

*Documentación en español: [README.es.md](README.es.md).*

## Contents

- [The programs](#the-programs)
- [Features](#features)
- [Requirements](#requirements)
- [Install](#install)
- [First steps](#first-steps)
- [The window](#the-window)
- [Programming the station](#programming-the-station)
  - [Time slots](#time-slots)
  - [Songs](#songs)
  - [Jingles](#jingles)
  - [Time signals](#time-signals)
  - [Ad and break blocks](#ad-and-break-blocks)
  - [Fixed-minute events](#fixed-minute-events)
  - [Categories and clocks](#categories-and-clocks)
- [How the hour is fitted](#how-the-hour-is-fitted)
- [Mix settings](#mix-settings)
- [The library](#the-library)
- [Outputs](#outputs)
  - [Sound card](#sound-card)
  - [Icecast](#icecast)
- [CUE messages](#cue-messages)
- [Now playing title](#now-playing-title)
- [Broadcast log](#broadcast-log)
- [Live assist](#live-assist)
  - [Manual and live assist slots](#manual-and-live-assist-slots)
  - [Editing the schedule live](#editing-the-schedule-live)
  - [Aux lists](#aux-lists)
  - [Cart wall](#cart-wall)
  - [Preview](#preview)
  - [Intros and the presenter screen](#intros-and-the-presenter-screen)
- [Network join](#network-join)
- [Silence detector](#silence-detector)
- [Recordings and air logger](#recordings-and-air-logger)
- [Pre-recording hours](#pre-recording-hours)
- [GIMEL Producer and .gpa programmes](#gimel-producer-and-gpa-programmes)
- [Imported logs and proof of play](#imported-logs-and-proof-of-play)
- [GIMEL Traffic](#gimel-traffic)
- [Broadcasting as a network](#broadcasting-as-a-network)
- [GIMEL Link](#gimel-link)
- [GIMEL Control and GIMEL Monitor](#gimel-control-and-gimel-monitor)
- [Backup playout](#backup-playout)
- [Alerts and the guard](#alerts-and-the-guard)
- [Web panel](#web-panel)
- [When something goes wrong](#when-something-goes-wrong)
- [Updates](#updates)
- [Command line](#command-line)
- [Where the data is kept](#where-the-data-is-kept)
- [Network ports](#network-ports)
- [Running from source](#running-from-source)
- [Building](#building)
- [Project layout](#project-layout)
- [Languages](#languages)
- [Troubleshooting](#troubleshooting)
- [Licence](#licence)

## The programs

| Program | What it does | Where it goes |
|---|---|---|
| **GIMEL Playout** | The broadcast: music, time signals, ads, events, live assist | The computer that is on air |
| **GIMEL Producer** | Voice tracks over a pre-recorded programme, here or on another computer | The presenter's computer |
| **GIMEL Traffic** | Advertisers and campaigns, shared out among the ad breaks | The same computer as the Playout |
| **GIMEL CUE Server** | Sends the network's audio and its CUEs to the local stations | The head of the network |
| **GIMEL Nexus** | Carries the network and breaks away for local ads or programming | Each local station |
| **GIMEL Link** | Live audio between two places, both ways | The studio and the remote |
| **GIMEL Control** | Every GIMEL in one window | Wherever you are |
| **GIMEL Monitor** | Listens to the stations from outside and warns when something is wrong | Any computer that is *not* the one on air |

A single station only needs the first one.

## Features

- **Exact hourly rotation.** Songs are picked and crossfaded so each segment
  ends on its mark. The leftover is usually under a second and is spread over
  the transitions, where nobody hears it.
- **Sample-accurate timing.** Time signals, blocks and events start on the
  audio sample that corresponds to their clock time. The sound card latency is
  measured and compensated.
- **Shuffle that does not repeat.** Nothing plays again until the whole folder
  has played, two songs by the same artist are kept apart, and the rotation
  survives a restart.
- **Time slots** by day and hour, each with its own music, jingles and rules.
- **Jingles** over the transition or between songs, shuffled or in sequence,
  plus a station ID after the time signal.
- **Time signals**: one audio per hour, with the top of the hour falling where
  you say (start, end, or a given second of the audio).
- **Ad and break blocks** with an exact length, filled with spots or filler
  music, with opening and closing silences and intro and return jingles.
- **CUE messages** (`break` / `endbreak`) over HTTP, TCP, UDP, a file or DTMF
  tones, so other stations or systems can break away and rejoin.
- **Fixed-minute events**: bulletins, promos, half-hour signals, and
  **network joins** to a live stream or a sound card input for an exact time.
- **Events with a margin**: a jingle from a given folder, at the hours you say,
  at the nearest song change, without cutting anything.
- **Pre-recording**: render one or more hours to MP3, WAV, FLAC or a `.gpa`
  programme, in a few minutes and without touching the broadcast.
- **Song categories, clocks and separation rules** (*80s, 90s, Hits…*).
- **Voice tracks** with GIMEL Producer, also from another computer.
- **Networks**: local stations that break away and rejoin on the exact sample,
  for ads or for local programming.
- **Campaigns** by advertiser, with dates, hours and plays per day.
- **Alerts** to Telegram or by email, and a **guard** that reopens GIMEL if it
  closes by itself or freezes.
- **Live assist**: four **aux lists** in manual, live assist or automatic mode,
  a 16-button **cart wall** and **preview** through another sound card. The
  main playout carries on underneath (over, ducked or muted) and never loses
  its timing.
- **Intro countdown** to talk over, and a **presenter screen**.
- **Silence detector** with an emergency list.
- **Scheduled recordings** of lines and correspondents, with ingest into an
  aux list, and an **air logger**.
- **Imported logs** from music and traffic schedulers, and **proof of play**.
- **Backup playout**: a second GIMEL that takes over if the main one stops.
- **Loudness levelling** to a target in LUFS (BS.1770), with a safety limiter.
- **Live library.** Folders and playlists are rescanned every minute: songs and
  jingles added or removed while GIMEL is running join or leave the rotation
  without a restart.
- **Outputs**: sound card (WASAPI, DirectSound, MME) and any number of Icecast
  servers (MP3, AAC, Ogg Vorbis, Opus), with the now playing title.
- **Now playing title** to a text file or a URL, for RDS encoders and websites.
- **Two interfaces** on the same engine: a desktop window and a web panel to
  run the station from another computer, with users and levels.
- **Spanish and English**, switchable without restarting.
- **Broadcast log** in CSV, one file per day, with the real time each audio
  went on air.
- **Self-update** from the releases of this repository, resuming the broadcast
  afterwards.
- **All the usual audio formats**, decoded by ffmpeg, each file by its own
  process: a corrupt file never takes the broadcast down.

## Requirements

- Windows 10 or later, or a Linux with a desktop from 2022 on (Ubuntu 22.04,
  Debian 12…), 64-bit.
- A sound card, an Icecast server, or both.
- The PC clock synchronised by NTP. GIMEL trusts it for everything.

On Windows nothing else has to be installed: the installer includes ffmpeg. On
Linux the package asks for the system's ffmpeg and PortAudio.

## Install

### Windows

Download `gimel-setup.exe` from the
[latest release](https://github.com/GimelBroadcast/gimel/releases/latest) and
run it.

The installer is a single file with everything inside; it downloads nothing
else. It asks for administrator permission, shows the licence and the list of programs to choose
from, installs to `C:\Program Files\GIMEL`, adds the shortcuts and the uninstaller and, if you
tick the box, makes GIMEL start with Windows. To have it also go on air by
itself, enable *Settings > Station > Go on air when the program opens*.

It is not code-signed, so Windows SmartScreen may warn about it
(*More info > Run anyway*).

    gimel-setup.exe                     wizard
    gimel-setup.exe /S                  no questions: installs, or updates what is already there
    gimel-setup.exe /S /START           ...and opens GIMEL when done
    gimel-setup.exe /D=C:\Radio\GIMEL   into that folder (with or without /S)

With `/S` nothing is shown. What happened is left in `%TEMP%\gimel-setup.log`
and in the exit code:

| Exit code | Meaning |
|---|---|
| 0 | Installed or updated |
| 1 | Error |
| 2 | A GIMEL program was still open after 60 s; nothing was touched |

An update never leaves things half done. The new version is unpacked aside and
only replaces the previous one if it came out whole; if anything fails midway,
the previous version is put back.

To uninstall, use *Apps* in Windows settings, or run `uninstall.exe` from the
program folder (`uninstall.exe /S` for no questions). The configuration, the
rotation and the broadcast log are not deleted.

You can also use GIMEL without installing it: the program folder
(`GIMEL Playout.exe`, `_internal\` and `ffmpeg.exe`) can be copied to another computer
as it is. A copied folder keeps its data next to the program and does not
update itself.

An update keeps the programs that were chosen. To add or remove one, run the
installer again and tick or untick it.

### Linux

    sudo apt install ./gimel_1.4_amd64.deb        # Debian, Ubuntu, Mint

It adds the programs to the menu and to the command line (`gimel-playout`,
`gimel-producer`, `gimel-nexus`…). On other distributions, unpack
`gimel-1.4-linux-x86_64.tar.gz` anywhere and install ffmpeg and PortAudio from
your package manager. On Linux GIMEL tells you when there is a new version, but
you install it yourself.

### Coming from 1.3

Install on top. The first time it opens, 1.4 converts the configuration, the
rotation and the marks by itself, and keeps the old configuration as
`config-1.3.json`. `.gpa` files, CUE messages with the old variables, and
shortcuts with the old command-line options keep working. If you use a backup
playout, update both computers.

## First steps

1. Open GIMEL. The *On air* page says there is no schedule yet.
2. Go to **Time slots**, select *General programming* and, under *Songs*,
   press *Browse…* to choose the music folder (its subfolders are included) or
   an `.m3u` / `.pls` playlist.
3. Press **Save changes** (Ctrl+S).
4. GIMEL analyses the library. The status bar shows how many audios are left.
   It takes about half a second per song and is done only once.
5. The *On air* page now shows the *planned rotation*: what would air if you
   started right now.
6. Press **▶ GO ON AIR**.

From there, add what the station needs: jingles in the same time slot, the
hourly audio in **Time signals**, ad or break blocks in **Ads / break**, a
streaming server in **Icecast**.

## The window

The window has these pages, listed down the left side (Ctrl+1 to Ctrl+9 for the
first nine):

| Page | What it is for |
|---|---|
| On air | What is playing, the countdown to the next anchor, and this hour's schedule |
| Aux lists and cart wall | Live operation |
| Time slots | Which music and jingles play on which days and hours |
| Music | Categories, years and clocks |
| Time signals | The audio for each hour and how it is synchronised |
| Ads / break | Blocks of spots or filler music, with their silences and CUE |
| Events | Audios at a fixed minute of the hour |
| Recordings | Scheduled recordings and the air logger |
| CUE and title | Where the CUE messages and the now playing title are sent |
| Network | The CUE Server, the direct link and the local programming windows |
| Icecast | Streaming servers |
| Settings | Station, audio output, mix, alerts, backup and web panel |
| Log | What has been broadcast |

The menu bar:

- **File**: *Save changes* (Ctrl+S), *Discard changes*, *Import
  configuration…*, *Export configuration…*, *Import a log…*, *Pre-record hours
  to a file…* (Ctrl+R), *Open GIMEL Producer*, *Open the data folder*, *Exit*
  (Ctrl+Q).
- **Broadcast**: *Go on air* / *Stop broadcasting*, *Skip song*, *Rebuild the
  schedule*.
- **View**: the pages, the *Presenter screen* (F2), *Open the web panel in the browser*, *Full screen*
  (F11).
- **Language**: Español, English.
- **Help**: *Check for updates…*, *GIMEL page on GitHub*, *About GIMEL*.

The status bar at the bottom shows the audio output in use, the state of each
Icecast stream, the address of the web panel, how many audios are left to
analyse and, if there have been any, the number of audio dropouts.

**Saving.** The configuration pages work on a copy. Nothing reaches the
broadcast until you press *Save changes*; *Discard* goes back to what is in
use. Saving while on air is safe: what is already playing carries on and the
rest of the hour is planned again with the new settings.

**Importing and exporting.** An imported configuration comes in as unsaved
changes, so you can review it before saving or discard it. An exported one
contains the Icecast and web panel passwords, just like `config.json`.

**Skip song** fades out the song that is playing and brings in the next one;
the rest of the segment is chosen again so the hour still fits. **Rebuild the
schedule** plans the rest of the hour again, starting right now.

## Programming the station

### Time slots

A time slot says what plays on certain days between certain hours. The
*general programming* is the slot that applies when no other does; it always
exists and cannot be deleted.

Each hour is built with the **first time slot in the list that covers it**; if
none does, with the general programming. The order matters, so the list has ▲
and ▼ buttons. Slots go by whole hours because the rotation is hourly: each
hour is planned in one piece with the slot it belongs to.

If the end hour is not later than the start hour, the slot crosses midnight,
and the days ticked are those on which it *starts*: a slot from 22 to 6 ticked
for Friday covers Friday night and Saturday until 6.

If a slot's folder is empty or missing, the general programming's music is
used for that hour instead of going silent.

| Setting | What it does | Default |
|---|---|---|
| Time slot enabled | Turns the slot on or off without deleting it | On |
| Name, Days, From, To | When it applies | Every day, 0 to 24 |
| Folder or playlist | Where the songs come from | — |
| Mode | *Automatic*, *Live assist* or *Manual*: see [Live assist](#live-assist) | Automatic |
| Order | *Shuffle*, *Sequential*, *Clock*, *Imported log* or *Pre-recorded programme* | Shuffle |
| Skip those shorter than / longer than | Leaves out songs outside that length (0 = no limit) | 0 |
| Play jingles between songs | Turns jingles on for this slot | Off |
| Jingles folder or playlist | Where the jingles come from | — |
| Jingle order | *Shuffle* or *Sequential* | Shuffle |
| One jingle every … song changes | How often a jingle plays | 1 |
| Placement | *Over the transition between songs* or *Between one song and the next* | Over |
| Play the time signal | Whether this slot's hours start with the time signal | On |
| Station ID (a jingle) right after the signal | One of the slot's jingles after the time signal | Off |
| Allow ad / break blocks | Whether blocks are scheduled in this slot's hours | On |
| Allow fixed-minute events | Whether events are scheduled in this slot's hours | On |

### Songs

The source is a folder, with all its subfolders, or an `.m3u`, `.m3u8` or
`.pls` playlist. Internet streams inside a playlist are ignored.

- **Shuffle** is a deck of cards, not a dice roll. Every song plays once per
  round, and no song repeats until all of them have played. A new round never
  starts with the songs that closed the previous one, so between two plays of
  the same song there is always at least half the folder. Songs by the same
  artist are kept apart (three songs by default, see
  [Mix settings](#mix-settings)).
- **Sequential** follows the order of the playlist, or the natural order of
  the file names in a folder, and starts over at the end.

The rotation is saved to disk. Closing the program does not reset it, and what
is announced as coming up next does not change from one moment to the next.

To make an hour fit, the planner may take a song from further down the queue.
That only brings it forward; it does not repeat it.

### Jingles

Jingles come out of their own folder or playlist with their own rotation, in
the order the time slot says. In shuffle, every jingle in the folder plays
before any of them repeats.

- **Over the transition**: the jingle plays on top of the crossfade, over the
  end of one song and the start of the next. The incoming song is ducked while
  the jingle plays. If the jingle is longer than the allowed overlap, the song
  waits before coming in.
- **Between one song and the next**: song, jingle, song.

Blocks can use the slot's jingles as their intro and return jingles, and the
*station ID* after the time signal is taken from them too.

### Time signals

The **Time signals** page holds one audio for each of the 24 hours, plus a
generic one for the hours that have none. *Fill from a folder…* assigns them
all at once: each file goes to the hour of the number in its name (`07.mp3`,
`hora_14.wav`…).

| Setting | What it does | Default |
|---|---|---|
| Play time signals | Master switch | On |
| The top of the hour falls | *When the audio starts*, *when the audio ends*, or *at a given second of the audio* | When it starts |
| Second of the audio that falls on the hour | For the third option | 0 |
| Music fade-out before it | How long the music takes to fade when it has to be cut for a signal, a block or an event | 2 s |
| Signal for hours without their own audio | The generic one | — |

With pips, the last one normally starts exactly on the hour: choose *at a
given second of the audio* and say which.

The music before the signal is fitted so that it ends there by itself; the
fade-out is only what is left when the fit is not perfect. If no signal plays
in an hour, the last song of the hour simply crossfades into the first song of
the next one, on the hour.

### Ad and break blocks

    music (fades 2 s) → silence 5 s → intro jingle → spots or filler → silence 5 s → return jingle → music
                          ↑ break CUE at 2 s            (N s EXACTLY)     ↑ endbreak CUE at 2 s

A block is scheduled in every hour of its range. The music before and after it
adjusts itself so the hour still adds up.

| Setting | What it does | Default |
|---|---|---|
| Block enabled, Name, Days | — | On, every day |
| Only in the hours from … to | The range of hours in which it is scheduled | 0 to 24 |
| Minute of each hour, Second | When | 30:00 |
| At that time | What happens at that time: *the intro jingle starts*, *the opening silence starts*, or *the spots / the filler start* | The intro jingle starts |
| What plays | *Spots* or *Filler music* | Spots |
| Exact length | How long the content lasts, to the second | 60 s |
| Spots folder or playlist, Spot order | Where the spots come from | —, Shuffle |
| If the spots do not fill the time | *One more spot, cut when the time is up*, *Filler music until the time is up*, or *Silence until the time is up* | One more spot |
| Filler music | File, folder or playlist; it fades out when the time is up | — |
| Silence before the block | — | 5 s |
| Intro jingle | On or off, and a file or folder. Empty: one of the time slot's jingles | On |
| Silence at the end | — | 5 s |
| Return jingle, after the silence | On or off, and a file or folder | Off |
| Send break and endbreak CUE | — | On |
| Break CUE … s after the opening silence starts | — | 2 s |
| Endbreak CUE … s after the closing silence starts | — | 2 s |

**Spots.** In shuffle, GIMEL looks at the next spots in the rotation and plays
the combination that comes closest to the exact length without going over it.
In sequential, it plays them in order for as long as they fit. Whatever is
missing is handled like this: a gap shorter than 3 s is spread as pauses
between spots; a longer one is filled as the block says, with one more spot
cut when the time is up, with filler music, or with silence.

**Filler music** is for when the CUE makes the other stations break away and
all that is needed at this end is to cover the gap. Each break in the hour
gets different music.

**When a block does not fit.** A block that would run past the next hour is
shortened so it ends before the time signal, and a notice says so. If two
anchors overlap, the later one moves back to start when the earlier one ends.

### Fixed-minute events

An event is an audio that starts at an exact minute of the hour: a bulletin,
the half-hour signal, a promo. The music fades out first, as it does for the
time signal, and comes back when the audio ends.

The audio can be a single file, or a folder or playlist if you want several to
rotate, shuffled or in sequence. Like blocks, events have their days and their
range of hours, and *Only at these hours* narrows them to a list such as
`9, 13, 17-20`.

**With a margin.** *When it plays > With a margin* makes an event float: it
does not start on its minute but at the song change nearest to it, so nothing
is cut.

| Setting | What it does | Default |
|---|---|---|
| Margin | How far from its time it may move | 5 min |
| It can move | *Before or after its time*, or *Only after its time* | Both |
| How it plays | *Between one song and the next*, or *Over the transition* | Between |

Its length is counted when the hour is fitted, so the hour still adds up. It
takes the place of the jingle of that song change, if there was one. If there
is no song change within the margin, it plays at the nearest one; if there is
none at all, a notice says so and it is written to the log. A network join is
always exact.

### Categories and clocks

On the **Music** page each song can be given a category (*80s*, *90s*, *Hits*,
*Slow*: whatever the station needs) and a year, one by one or many at once.
Nothing is written in the files.

A **clock** is the pattern of an hour: *80s, 90s, Hits, 80s…* Set a time slot's
order to **Clock** and choose one, and the slot looks for a song of each
category in that order, starting over on the hour.

*Settings > Mix > Rules of the music* keeps two songs by the same artist some
minutes apart, and a song some hours from its next play.

Clocks and rules are an order of preference, not a wall: with a category of
three songs they cannot always be met, and then what breaks them the least goes
on air. The hour always fits and there is never silence because of them.

## How the hour is fitted

- **Anchors** are what happens at an exact clock time: the time signal, the
  blocks, the fixed-minute events. They start on the sample they belong to.
- **Segments** are the music between two anchors.

For each segment, songs come out of the rotation in order, except the last two
or three, which are chosen so that the total lands just above the gap. What is
left over, usually under a second, is spread by bringing each song's
transition slightly forward, with a limit per song. If there is still excess,
the last song is faded out before the anchor.

Two clocks are at work, and each thing uses its own:

- Inside a segment, songs are **chained in audio frames**. The next one comes
  in when the one playing reaches its mix point, to the sample.
- Anchors follow the **wall clock**. The time signal starts on the frame that
  corresponds to the top of the hour, whatever the music is doing.

The sound card and the PC clock never run at exactly the same speed, so before
every transition the leftover is shared out again among the songs that remain.
The segment always ends on its anchor.

To know which clock time a frame corresponds to, the engine measures on every
audio callback when the audio it is delivering will actually leave the
speaker. That is how the sound card latency is compensated without having to
enter it. If something *after* the card delays the audio (a processor, an STL
link, an encoder), enter it in *Settings > Audio output > Chain delay to
compensate* and everything is brought forward by that much.

The next hour is planned five minutes before it starts. Each transition is
handed to the engine two seconds ahead, and the decoders of what is coming up
are started well before that.

## Mix settings

*Settings > Mix.*

| Setting | What it does | Default |
|---|---|---|
| **Fitting the hour** | | |
| Maximum trim per song | The most a song's transition can be brought forward to make the hour fit | 20 s |
| Fade-out of a trimmed song | How long the outgoing song takes to fade when it is crossed before its end | 4 s |
| A song plays for at least | A song that would play for less than this at the end of a segment is left out | 30 s |
| **Transitions** | | |
| Level at which the next one comes in | The next song starts when the one playing drops this many dB below its level. More negative means later transitions | −15 dB |
| Maximum overlap at the end of a song | The earliest the next song may come in before the end of the one playing | 8 s |
| Transition when a song is skipped by hand | Fade length when you press *Skip song* | 1 s |
| Separation between two by the same artist | Songs between two by the same artist | 3 |
| **Jingles over the transition** | | |
| Jingle playing over the incoming song, at most | With a longer jingle, the song waits before coming in | 15 s |
| Duck the incoming song while the jingle plays | How much the incoming song is lowered under the jingle | 6 dB |
| **Volume** | | |
| Level the volume of all audios | Loudness levelling | On |
| Target level | — | −14 LUFS |
| Song, jingle, spot, signal and event trim | Extra gain per type of audio | 0 dB |

**The mix point is taken from the audio itself.** A song that ends abruptly is
mixed at its very end. One that fades out is mixed earlier, when its level has
dropped by the amount set in *Level at which the next one comes in*. If your
songs have long fade-outs and the next one comes in too late for your taste,
raise the level (−9 dB, for example) and the *Maximum overlap*.

**Levelling** measures the loudness of each audio (BS.1770) and brings it to
the target. The gain never pushes an audio into clipping.

## The library

**Formats.** Files with these extensions are picked up and decoded by ffmpeg:
`.mp3` `.wav` `.flac` `.ogg` `.oga` `.opus` `.m4a` `.aac` `.wma` `.aif`
`.aiff` `.mp2` `.ac3` `.mka` `.wv` `.ape` `.mp4`. Playlists can be `.m3u`,
`.m3u8` or `.pls`.

**Analysis.** The first time a file is used, it is decoded once from start to
end to find out:

- its **real length**, counted in samples (the header of an MP3 can lie, and
  here a second of error is a second of silence before the time signal),
- where it **starts and stops sounding**, so leading and trailing silence are
  skipped,
- its **mix point**: how its level drops towards the end,
- its **loudness** in LUFS and its **peak**.

The result is stored and a file is only analysed again if its size or date
changes. Analysis runs in the background at low priority and takes about half
a second per song. Meanwhile, the broadcast carries on with what is already
analysed, so a folder on a slow network drive or a library of thousands of
songs does not hold anything up.

The title and artist come from the file's tags or, if it has none, from a file
name of the form `Artist - Title`.

**Live library.** Folders and playlists are looked at again every minute,
whether GIMEL is on air or not. A new audio joins the rotation as soon as it
has been analysed; one that has been removed leaves the schedule before it
gets to fail on air. In practice a change takes effect within a couple of
minutes, with no restart and no button to press.

Two details:

- An audio that is about to play (less than half a minute away) is not
  swapped. If you delete a file at that moment, it may play one last time.
- A folder that suddenly looks empty, as a network drive that stops answering
  does, is not believed until it is still empty a minute later.

## Outputs

The mix is made at 48 kHz in stereo. The sound card and every Icecast server
get exactly the same audio, after the limiter.

### Sound card

*Settings > Audio output.*

| Setting | What it does | Default |
|---|---|---|
| Audio system | WASAPI, DirectSound, MME, or *No sound card: Icecast only* | WASAPI |
| Audio output | Which sound card or virtual cable. It is remembered by name | System default |
| Buffer | If you hear dropouts, raise it. It does not affect how exact the hours are | 200 ms |
| Output volume | — | 0 dB |
| Safety limiter | Prevents clipping when two loud audios coincide | On |
| Chain delay to compensate | Delay of whatever comes after the sound card | 0 ms |

If the chosen output is not there when you go on air, GIMEL uses the system
default and says so. If the output stops asking for audio while on air (the
device was unplugged, for example), GIMEL tries to reopen it by itself.

### Icecast

*Icecast* page. The broadcast is sent to every active server, as well as to
the sound card. You can have several at once: the same programme in MP3 and in
AAC, or to two different servers. To broadcast through Icecast only, choose
*No sound card* as the audio system.

| Setting | What it does | Default |
|---|---|---|
| Send to this server | Turns the stream on or off | On |
| Name | Only to recognise it in the list | Icecast |
| Server, Port | Name or IP address, without `http://` | localhost, 8000 |
| Mount point | For example `/radio` or `/live.mp3` | /gimel |
| User, Password | The user is almost always `source` | source |
| Encrypted connection (TLS) | For servers behind HTTPS | Off |
| Format | MP3, AAC, Ogg Vorbis or Ogg Opus | MP3 |
| Quality | Bitrate, 16 to 320 kbps | 128 kbps |
| Sample rate | 48 000, 44 100, 32 000 or 22 050 Hz (Opus is always 48 000) | 44 100 Hz |
| Stereo | — | On |
| Send the title of each song | With MP3 and AAC | On |
| Stream name, Description, Genre, Website | What the listener sees. An empty stream name uses the station name | — |
| List it in public directories | — | Off |

The streams connect when you go on air. The audio thread never waits for the
network: if the connection stalls, the oldest audio waiting to be sent is
dropped, the listener hears a skip, and the sound card output is not affected.
If the connection is lost, it is retried every few seconds. The page shows the
state of each stream and why it failed: wrong password, mount point in use,
server not answering.

## CUE messages

A CUE is a message to another system: "I am going to a break and it lasts this
long" and "I am back". Affiliates use it to break away for their own ads and
rejoin on time.

CUE are off until you turn on *Send the CUE* on the *CUE and title* page. Then
each block sends two: the **break** CUE during the silence before the block
and the **endbreak** CUE during the silence at the end. How many seconds into
each silence is set in the block. They go to every active server on that
page:

| Type | What is sent | Destination |
|---|---|---|
| HTTP | A POST with the message to a URL (a GET if the message is empty) | `http://host:port/path` |
| TCP | The message, as one line | `host:port` |
| UDP | The message, in one datagram | `host:port` |
| Text file | The message, written to a file | A path |
| DTMF | The digits of the message as tones inside the audio itself | — |

The messages are templates. These variables are replaced:

| Variable | Value |
|---|---|
| `{event}` | `break` or `endbreak`, whatever language the program is in |
| `{duration}` | Seconds from the break CUE to the endbreak CUE |
| `{content}` | How long the spots or the filler last |
| `{silence}` | The silence at the end of the block |
| `{block}` | The name of the block |
| `{station}` | The station name |
| `{time}`, `{date}`, `{epoch}` | The time of the CUE: `HH:MM:SS.mmm`, `YYYY-MM-DD`, Unix time |

Messages written with the Spanish names these variables had up to 1.3 still work.
The default HTTP message is JSON:

    {"event":"break","station":"My Radio","block":"Ads","duration":68.5,"content":60,"time":"10:29:57.000","epoch":1791102597.000}

DTMF messages are made of the keys `0`–`9`, `*`, `#` and `A`–`D`; the default
ones are `*1#` for the break and `*0#` for the endbreak.

Other settings: *Send the CUE early by* (positive: a little before their time;
negative: after) and *Retries if a server does not answer*, which applies to
HTTP and TCP. Each message is sent on its own thread at its exact clock time,
so a server that is down delays neither the others nor the broadcast.

The page has two test buttons, *Test: break* and *Test: endbreak*, and lists
the last CUE sent with their results. To try reception,
`python tools/cue_receiver.py` is a sample receiver on the ports the
program suggests.

## Now playing title

*CUE and title > Now playing title.* For an RDS encoder, the streaming
metadata or a website, GIMEL can publish what is playing. Turn on *Publish
what is playing* and it goes:

- to a **text file**, rewritten on every change, and
- to a **URL**, called with GET; `{text}` is replaced by the title, already
  URL-encoded.

The text is a template, `{artist} - {title}` by default, and also accepts
`{station}`. With *Only songs change the text*, jingles, spots and signals
leave the last song's title in place; without it, you choose the text shown
for everything that is not a song.

The same text is what the Icecast servers receive as the title of each song.

## Broadcast log

Every audio that goes on air is written down with the **real** time it
started, one CSV file per day in `datos/registro/YYYY-MM-DD.csv`. It serves as
proof of the spots that were broadcast.

    fecha;hora;tipo;titulo;artista;segundos;nota;fichero
    2026-10-04;10:29:55.000;Jingle de bloque;Entrada a publicidad;;3.5;;D:\Radio\entrada.wav
    2026-10-04;10:29:58.500;Cuña;Spot 03;;15.0;;D:\Radio\ads\spot 03.mp3

The files are separated by semicolons and encoded in UTF-8 with a BOM, so they
open directly in Excel. They are always written in Spanish, whatever language
the program is in, so that a log is never half in one language and half in
another; the *Log* page translates it when showing it.

If the file cannot be written because it is open in Excel, the lines wait in a
`.pendiente` file next to it and go in as soon as it can be written: none is
lost.

## Live assist

The hourly rotation runs the station on its own. For a live show, GIMEL also
has what a radio automation system keeps next to the playlist: the *Aux lists
and cart wall* page, in the window and in the web panel.

Everything on that page is live operation, not configuration: it applies at
once, without *Save changes*, and is kept in `datos/aux_lists.json`.

### Manual and live assist slots

Each time slot has a **Mode**:

| Mode | What it does |
|---|---|
| Automatic | It runs by itself and the hour fits |
| Live assist | It runs by itself, but *Stop after this one* (F9) holds it when the song ends, to talk. *Next* (F8) goes on |
| Manual | After each song it waits for *Next* |

In all three, time signals, ads, events and CUEs go out at their time, and the
next automatic slot starts by itself. While GIMEL waits there is silence, and the
silence detector does not act: use these modes when somebody is there. A backup
playout that takes over runs every slot in automatic.

### Editing the schedule live

On the *On air* page (and in the web panel), **Put a song in…** finds a song of
the library by title or artist, or takes any audio from the disk, and puts it
next, in the queue, or before another one. Audio files can also be dropped on the
schedule. The songs to come can be dragged, moved with ▲ ▼ or taken out.

After each change the rest of the hour is worked out again, so it still fits. A
request that does not fit before the next signal or block is not cut: it plays
right after it. A song taken out does not come back in the next hour.

### Aux lists

Four players, each with its own list. Add files, a folder or an .m3u / .pls
playlist (drag them in from Explorer in the window), reorder them by
dragging, and fire them.

Each list has one of three modes:

| Mode | What it does |
|---|---|
| Manual | Each file has to be fired. When it ends, the list stops with the next one cued |
| Live assist | Segues from one file to the next until it reaches a **stop point** (marked on the file after which to stop), and waits there |
| Automatic | Segues everything, ignoring stop points |

Files segue at their mix point, as in the rotation. *Loop* starts the list
over at the end. The **next** file (green) is the one that plays when you
press ▶ or when the list segues; *Cue as next* changes it. ⏸ pauses and
resumes where it was, ⏭ skips to the next file, and the bottom line shows when
the list will stop on its own (backtiming).

While a list plays, the **main playout** can stay as it is (*over*), be
**ducked** a number of dB (to talk or play something over it) or be
**muted**. The main playout never stops: its hour keeps running underneath,
and when the aux list ends it comes back exactly where it is. Time signals,
blocks and CUE messages stay in place whatever happens here; DTMF tones are
never muted.

Other options per list: its volume, announcing its titles to RDS and Icecast
while it plays (the main playout's titles wait until it ends), and its
**output**. A list can play with the broadcast (same sound card, same mix,
Icecast included) or through **its own sound card**: one player per mixing
desk channel. A list with its own output works even when GIMEL is not on air;
the others need the broadcast to be running.

Every file played from an aux list goes into the broadcast log as *Auxiliar*.

### Cart wall

Sixteen buttons with one audio each, for jingles, effects and music beds.
Click to fire, click again to stop; several can play at once. A button can
loop (a music bed). Buttons up to 30 s long are decoded into memory when they
are assigned, so they start instantly. Like the lists, the cart wall can play
over the main playout, duck it or mute it.

### Preview

Any file of a list or a button can be previewed through another sound card
(the headphones one), whole or just its last 12 seconds. GIMEL warns if the
preview card is the same as the broadcast one, because it would be heard on
air.

### Intros and the presenter screen

There is no reliable way to tell, by listening, where the vocals of a song
start, so intros are marked by hand: press **Mark intro** right when the
vocals come in, with the song on air (*On air* page) or in preview, or type
the seconds. From then on the song shows an **INTRO** countdown on the *On
air* page, in the aux lists and on the presenter screen. Marks are kept in
`datos/marks.json`.

The **presenter screen** (*View > Presenter screen*, F2, or `/presenter` in the
web panel) is a separate window for the studio monitor: the clock, what is
playing and how long is left, the intro countdown, the time to the next fixed
item, what comes next, the aux lists playing, and alarms (emergency list on
air, backup on air). F11 makes it full screen.

## Network join

A fixed-minute event can be a **network join** instead of an audio file: at
its exact time the broadcast joins the network's live feed, from a stream URL
or a sound card input (a satellite receiver, a codec), and carries it for an
exact length of time. Music fades before it, as with a time signal.

The feed is opened well in advance but only the latest second is kept, so
what goes on air is live, not delayed. If the feed drops or stalls, silence
goes out and it reconnects, and the event still ends on its exact frame: the
hour stays fitted.

## Silence detector

*Settings > Silence detector*. If the main broadcast stays below a level
(−45 dBFS by default) for longer than a set time (15 s by default, longer than
the dead air of an ad block), an **emergency list** goes on air by itself,
looping, over the main playout: a missing music folder, a dropped network
feed. When the main playout has been sounding again for a few seconds, the
emergency list fades out. Both moments are written to the broadcast log. It
does not trigger while an aux list or the cart wall is playing.

## Recordings and air logger

The *Recordings* page has two things.

**Scheduled recordings**, each with its days, start time and length, from a
stream (a correspondent, another station), a sound card input (a line, a
phone hybrid) or what goes on air, to MP3 or WAV. When a recording ends it can
go into an aux list by itself (**ingest**), ready to fire. If GIMEL is opened
halfway through a recording, it records what is left.

The **air logger** records everything that goes on air, one MP3 per hour in
one folder per day (`folder\YYYY-MM-DD\HH.mp3`), and deletes what is older
than the days you choose. It records while GIMEL is on air.

## Pre-recording hours

*File > Pre-record hours to a file* (in the web panel, on the *Recordings*
page) produces what would go on air in the hours you choose, with the saved
programming: one hour takes about a minute. It runs in a separate low-priority
process, so it can be done while on air, and it uses a copy of the rotation,
so it does not use up the station's songs.

It can make one file, one file per hour (each with a `.txt` of what plays and
when) or a `.gpa` programme. Every hour lasts exactly 3600 seconds and the last
one ends on the dot. Time signals and ads are left out unless you include
them: if GIMEL is going to broadcast the result, it adds them live.

From the command line:

    "GIMEL Playout.exe" --prerecord D:\Radio\night.mp3 --date 2027-01-05 --from-hour 20 --hours 2
    "GIMEL Playout.exe" --prerecord D:\Radio\night.gpa --from-hour 20

## GIMEL Producer and .gpa programmes

1. In the time slot, choose a **talk beds** folder: the music beds you talk
   over, and how often one plays. Normally they only play in pre-recorded
   programmes.
2. Pre-record the hours as a **.gpa programme**.
3. Open it in **GIMEL Producer** (its own program, in the Start menu). Each
   talk bed is a *talk spot*. Press the space bar: the end of the song plays in
   your headphones, a countdown says when to talk, and your voice is placed
   where you said it. Re-record, drag or adjust each one. Any MP3 or WAV can be
   opened too, adding the talk spots by hand.
4. **Save**. The programme holds the finished mix, with the music ducked under
   your voice. It can also be exported to MP3, WAV or FLAC.
5. In GIMEL, set the slot's order to **Pre-recorded programme (.gpa)** and
   choose the file or its folder.

With several programmes in the folder, the one with the date of the day in its
name (`2027-01-05`) plays; if there is none, the next one in order. Time
signals, blocks and events pause the programme and it carries on where it was,
so nothing is lost; when it ends, the general programming's music follows. If
GIMEL is restarted halfway through, it picks up at the right minute. The songs
inside still go to the log and to the now playing title.

A `.gpa` (GIMEL Program Audio) is an uncompressed ZIP with the audio, the voices and a
`program.json`. It can also be used in an event, an aux list or the preview. A
double click opens it in GIMEL Producer; *Add to GIMEL Playout*, with the right
button, puts it in the first aux list.

**Breaks inside the programme.** A `.gpa` can carry its own breaks: GIMEL
Producer places them, and a pre-recording made with the ad blocks brings them
along. When the programme is broadcast, their CUEs are sent at that exact point.

**From another computer.** In the Playout, turn on *Settings > Programs from
other computers*. On the presenter's computer, in GIMEL Producer, *Programs on
another computer…* lists what there is, brings one over and, once voiced, sends
it back. What arrives only replaces the programme when it is complete and has
been checked, and the previous one is kept next to it. Over the internet, use a
VPN: the password is never sent, but the audio is not encrypted.

## Imported logs and proof of play

Music schedulers (MusicMaster, Selector, Powergold) and traffic systems export
the day's log as a text file, each in its own way and usually with
configurable columns. *File > Import a log* (in the web panel, on the *Time
slots* page) reads almost any of them: from each line it takes the time
(HH:MM or HH:MM:SS; if a line has none, the last one seen counts), the date
if there is one, and the audio, as a full path, a file name or a **cart
number** (the file in the audio folder whose name starts with it).

The result is one .m3u8 list per hour (music) or per break (traffic, by the
hour and minute of the block) in the folder you choose:

    2026-11-24 14.m3u8         the music from 14:00 to 15:00
    2026-11-24 14-30.m3u8      the spots of the 14:30 block

Set **Imported log** as the order of a time slot (or of an ad block) with
that folder as its source, and each hour (or break) plays its list in order.
GIMEL still fits the hour: if the log has more music than fits, the last
songs are left out; if it has less, the general programming completes it; an
hour without a log falls back to the general programming.

Spots from an imported log are aired whole, in order and once each. One that
does not fit in its block is not cut: it is left out, with a notice and a line
in the log. Time left over is filled with filler music, or stays silent.

The **proof of play** (*Log > Proof of play*) lists the spots aired between
two dates, with their real time and a summary per spot, telling complete plays
from cut or interrupted ones and listing those that did not fit, optionally
filtered
by any text (the advertiser, the campaign). It opens as a web page ready to
print or save as PDF.

## GIMEL Traffic

For selling airtime without an outside scheduler. In the Playout, set the spot
order of an ad block to **GIMEL Traffic**. In GIMEL Traffic, each **campaign**
has its advertiser, its spot (or a folder of them), its dates, days and hours,
and how many times a day it plays.

The plays of each campaign are spread evenly over its hours. In the same break
there is never the same advertiser twice nor two of the same sector, and no
break goes over its length. What does not fit is listed, with the reason. The
**report** compares what was due with what the broadcast log says went on air.

## Broadcasting as a network

    GIMEL Playout ──audio and CUEs──► GIMEL CUE Server ──► GIMEL Nexus (Madrid)
      (head)                                           ├──► GIMEL Nexus (Toledo)
                                                       └──► GIMEL Nexus (Seville)

**At the head.** Open GIMEL CUE Server and set a password. In the Playout, on
the **Network** page, tick *This station is the head of a network* and give the
server's address and password. Ad blocks with *Send break and endbreak CUE*
become ad CUEs by themselves.

**At each station.** Open GIMEL Nexus, write the station's name and choose how
the network arrives:

| Feed | How exact the cut is |
|---|---|
| From the CUE Server, over the network or the internet | On the exact sample: every sample is numbered and so is every CUE |
| An input: line, satellite receiver, Dante Virtual Soundcard… | As exact as the *Delay of the feed* you enter |
| A stream | The same, and a stream's delay can drift: the least exact |

The cut is hard: one sample belongs to the network and the next one to the
station. Nothing overlaps. If the network drops in the middle of a break, Nexus
goes back to it when the announced time is up; if there is no network, it plays
the fallback music.

**Two kinds of CUE:**

- **Ads.** Nexus plays the local spots for as long as the CUE says.
- **Local programming.** Nexus puts the station's own GIMEL Playout on air,
  through the **direct link** (the Playout's *Network* page, *Hand over this
  Playout's audio to a GIMEL Nexus*), or whatever comes in through another
  input. The head says when with the *local programming windows* of its
  *Network* page: *at minute 0, for 60 minutes, from 20 to 22*, for example.

Each Nexus decides whether it obeys each kind. A local programming CUE also says
which **stations** it is for: pick them from the ones that are connected, or
type their names or groups, separated by commas (`Madrid, Toledo, SUR`). Empty,
or `ALL`, is every station that obeys local CUEs. Groups are written in each
Nexus and are optional.

**From other automation systems.** The CUE Server can also take plain text CUEs
over TCP, UDP or HTTP: `break 60`, `local 3600 Madrid, Toledo`, `endbreak`. Only
from the addresses you list.

## GIMEL Link

Live audio between two places over the internet, both ways: the programme one
way and the return the other. One end *waits* (the studio, with port 8965 open
on its router) and the other *calls* (the remote, which needs nothing open). What
arrives can go to a sound card or straight into the Playout of that computer, as
`http://127.0.0.1:8968/live.wav`, in a network join or a recording.

## GIMEL Control and GIMEL Monitor

**GIMEL Control** shows every Playout, Nexus, CUE Server, Link and Monitor in one
window: what is on air, what is wrong, and the buttons to handle it. A Playout is
reached through its web panel; the others need their *Password for GIMEL
Control*.

**GIMEL Monitor** listens to the stations as one more listener and warns (by
Telegram or email) if a stream is down, silent, distorted or stuck on the same
title. Put it on a computer in another place: the one that broadcasts cannot warn
that its power has gone. It also keeps a recording of what was really heard.

## Backup playout

*Settings > Backup*. A second GIMEL can be the **mirror** of the main one: it
asks the main one's web panel every two seconds and, if it stops answering or
stops broadcasting for longer than you say, it goes on air itself. When the
main one broadcasts again, the backup steps aside (if you want it to).

While it is not on air, the backup copies the main one's programming every
minute, except what belongs to each computer: its sound card, its web panel,
its Icecast servers and these settings. Music folders must look the same from
both computers (a NAS, mapped drives with the same letter), and the main one
needs its web panel open to the network with a password.

GIMEL does not switch the output: the two playouts must reach the transmitter
through something that can combine them, such as an audio switcher with
silence detection or an Icecast fallback mount point.

## Alerts and the guard

*Settings > Alerts* sends a message to **Telegram** or by **email** when there is
silence on air, an Icecast server drops, the sound card stops or the broadcast
stops without anyone having stopped it, and another when it is over. For
Telegram, create a bot by writing to @BotFather, paste its token, write
something to your bot and press the button that finds the chat.

*Settings > Station > Reopen GIMEL if it closes by itself or freezes* starts a
small second process that does just that, and goes back on air if it was. After
three times in ten minutes it gives up.

## Web panel

The web panel does the same as the desktop window, against the same engine:
see what is playing and this hour's schedule, go on air, stop, skip, and
change the whole configuration. It is for running the station from another
computer, or on a machine with no screen. By default it is at
<http://127.0.0.1:8950>.

Who can get in:

- **Without a password, only the computer GIMEL runs on**, even if the panel
  is open to the network.
- **With a password**, anyone who knows it. The computer itself gets in
  without it.

- **With a user.** *Settings > Web panel* can hold several, each with its own
  password and one of three levels: look, operate (go on air, skip, aux lists) or
  everything.

Whoever gets the password wrong too many times is blocked for a while.

To use it from another computer: *Settings > Web panel*, choose *Any computer
on the network* and set a password. Changes to the web panel settings take
effect when the program is restarted.

The panel can browse the disk and change the whole configuration, and it is
served over plain HTTP. **Do not expose it to the internet.** Use it on a
network you trust, or through a VPN or an HTTPS reverse proxy.

## When something goes wrong

GIMEL is built to stay on air:

- **A file that cannot be decoded** is left out when it is analysed. If it
  breaks later, a notice is shown, another audio is chosen in its place and
  the file is set aside for ten minutes.
- **A song shorter than its analysis said** (the file was changed): the next
  one comes in straight away.
- **An empty or missing folder in a time slot**: the general programming's
  music plays instead.
- **The PC clock jumps** (a time correction): the schedule is rebuilt from the
  new time.
- **The sound card stops responding**: GIMEL tries to reopen it.
- **The Icecast connection drops**: it reconnects by itself, and the sound
  card output is not affected.
- **A time signal that would start late**, because you went on air when it
  should already be playing, is skipped: a time signal off the hour is worse
  than none.
- **A damaged configuration file** is set aside as `config.json.broken` and the
  program starts with the default configuration.
- **An internal error** in the broadcast loop is shown as a notice and the
  loop carries on.

Notices appear on the *On air* page and in the web panel.

## Updates

*Help > Check for updates…* asks GitHub for the latest release. If it is newer
than the installed one, GIMEL downloads its installer, checks that it arrived
whole (its size and its SHA-256) and runs it: Windows asks for administrator
permission, GIMEL closes, the program is replaced and GIMEL opens again.

If you are on air, it warns first that the broadcast will stop for about a
minute, and it resumes by itself afterwards. The configuration and the data
are not touched.

The first time GIMEL opens after an update, it shows what is new in that
version.

Only a copy placed by the installer updates itself. Running from source, or
from a folder copied by hand, GIMEL tells you there is a new version and opens
its page.

> **Updating from 1.0.** On some computers, version 1.0 fails to check for
> updates with a certificate error. The fix is in 1.1, so 1.0 cannot download
> it by itself: download `gimel-setup.exe` from the releases page and run it
> once. It updates the installed copy and keeps your configuration.

## Command line

    "GIMEL Playout.exe"                      desktop window (and web panel, if enabled)
    "GIMEL Playout.exe" --on-air             go on air as soon as it opens
    "GIMEL Playout.exe" --web                web panel only, no window
    "GIMEL Playout.exe" --no-web             do not open the web panel
    "GIMEL Playout.exe" --host 0.0.0.0       address the web panel listens on
    "GIMEL Playout.exe" --port 8950          port of the web panel
    "GIMEL Playout.exe" --data D:\Radio      folder for the configuration, the analysis and the log
    "GIMEL Playout.exe" --add-program F.gpa  add a programme to the GIMEL that is open
    "GIMEL Playout.exe" --update             say whether a newer version is published, and exit

    "GIMEL Nexus.exe" --headless             no window (also the CUE Server, Link and Monitor)

On Linux the programs are `gimel-playout`, `gimel-nexus` and so on. From source,
`python main.py`, `python producer.py` and `python suite.py nexus` (or
`cue-server`, `traffic`, `link`, `control`, `monitor`). The Spanish options of
1.3 (`--emitir`, `--datos`…) still work.

`--update` exits with 0 if the installed version is the latest, 10 if there is a
newer one and 1 if it could not find out. The installed program has no console,
so redirect its output to read it: `"GIMEL Playout.exe" --update > result.txt`.

Only one GIMEL Playout can run on a computer at a time: two would fight over the
same rotation and the same sound card.

## Where the data is kept

Installed under *Program Files*, GIMEL keeps its data in
`%LOCALAPPDATA%\GIMEL\datos` (on Linux, `~/.local/share/gimel/datos`). A copy in a folder it can write to (a copied
program folder, or the source code) keeps it in `datos\` next to the program.
*File > Open the data folder* opens it.

| File | What it holds |
|---|---|
| `config.json` | The whole configuration. It contains the Icecast and web panel passwords |
| `rotation.json` | The state of every rotation: what has played and what comes next |
| `analysis.db` | The analysis of each audio. It can be deleted; it is rebuilt |
| `registro\YYYY-MM-DD.csv` | The broadcast log |
| `aux_lists.json` | The aux lists, the cart wall and the preview card |
| `marks.json` | The intro marks |
| `music.json` | Categories, years and clocks |
| `nexus.json`, `cue_server.json`, `link.json`, `monitor.json`, `control.json`… | The configuration of each of the other programs |

Neither updating nor uninstalling touches this folder. To move a station to
another computer, export the configuration from the *File* menu, or copy the
whole folder with GIMEL closed.

## Network ports

Only open in a firewall the ones of the programs you use.

| Port | Program |
|---|---|
| 8950 | Web panel of the Playout |
| 8960 | CUE Server: the Playout and the stations connect here |
| 8961 | Direct link between a Playout and its Nexus |
| 8962, 8963 | CUE Server: plain text CUEs (TCP and UDP) and HTTP |
| 8964, 8966, 8967 | GIMEL Control, to Nexus, Monitor and Link |
| 8965 | GIMEL Link |
| 8968 | GIMEL Link, what arrives, for this computer only |
| 8969 | Exchange of programmes with GIMEL Producer |

These links check the password without ever sending it, but do not encrypt the
audio. Across the internet, a VPN is the best option.

## Running from source

    pip install -r requirements.txt        # plus ffmpeg on the PATH (winget install Gyan.FFmpeg)
    python main.py                         # desktop window + web panel
    python main.py --web                   # web panel only (http://127.0.0.1:8950)
    python main.py --on-air                # go on air as soon as it opens
    python producer.py                     # GIMEL Producer
    python suite.py nexus                  # cue-server, traffic, link, control, monitor

Developed and tested with Python 3.11 on Windows and Linux. The dependencies degrade
gracefully:

| Package | Used for | Without it |
|---|---|---|
| numpy | The mixing engine and the analysis | Required |
| sounddevice | Output to the sound card | Icecast only |
| PyQt6 | The desktop window | Web panel only |
| flask | The web panel | Window only |
| certifi | Certificate authorities for the updater | Only those Windows already has |

ffmpeg is looked for next to `main.py` first and on the PATH after that.

On opening, GIMEL does **not** go on air, but it already generates the
rotation for the rest of the hour so you can see it.

The source code is in English. Before sending a change, run the checks; they need
neither a sound card nor a screen:

    python tools/check_locales.py
    python tools/test_aux_lists.py
    python tools/test_features.py
    python tools/test_v13.py
    python tools/test_v14.py

## Building

    pip install pyinstaller
    python tools/build.py                    # all of it, for the system it runs on
    python tools/build.py --no-installer     # only the program folder

On **Windows** it leaves `dist/GIMEL/`, the programs in a folder that can be
copied as it is, and `dist/gimel-setup.exe`, the installer
(`installer/installer.py`) with that folder inside. On **Linux**, `dist/gimel/`,
a `.deb` and a `.tar.gz`; build on the oldest distribution you want to support.

ffmpeg is bundled on Windows: the `ffmpeg.exe` next to `main.py` or, if there is
none, the one installed on the build machine, as long as it may be redistributed.
A build configured with `--enable-nonfree` is refused.

On GitHub, the *Packages* workflow builds both, installs the Windows one, opens
each program and uninstalls it.

**To publish a version:**

1. Raise `__version__` in `gimel/__init__.py`.
2. List its changes in `gimel/whats_new.py`, and their translation in
   `gimel/locales/es.py`. That is what the window shows after the update.
3. Build.
4. Create a release tagged `v` + that number (`v1.4`) with `gimel-setup.exe`
   attached under that exact name, and the Linux packages.

The updater compares the release tag with the program's version, so a tag that
is not higher will not be offered to anyone.

## Project layout

    main.py, producer.py, suite.py    how each program starts
    gimel/                            the programs
    gimel/ui/                         their windows (PyQt6)
    gimel/web/                        the web panel (Flask)
    gimel/locales/                    the translations
    installer/                        the Windows installer and uninstaller
    tools/                            build, checks and a sample CUE receiver
    assets/                           the icon

Inside `gimel/`, the playout:

| Module | What it does |
|---|---|
| `core.py` | Puts everything together. It is the only thing the interfaces see, so the window and the web panel do exactly the same |
| `config.py` | The configuration: its data classes and its JSON |
| `schema.py` | The description of every configuration form. Both interfaces draw their forms from it |
| `planner.py` | Decides *what* plays and at what time: anchors, segments, which songs fit |
| `playout.py` | Takes the schedule on air: hands each transition to the engine on the right frame |
| `engine.py` | The mixing engine and the sound card output. All time is counted in audio frames |
| `sources.py` | Audio sources: one ffmpeg process per file |
| `analysis.py` | The analysis of each audio and its cache |
| `library.py` | Which files are in each folder or playlist, and their analysis, without ever blocking |
| `rotation.py` | The order in which the audios of each folder come out |
| `music.py` | Categories, clocks and separation rules |
| `icecast.py` | Streaming to Icecast servers |
| `cue.py` | CUE messages and the now playing title |
| `broadcast_log.py`, `certificate.py` | The broadcast log and the proof of play |
| `aux_lists.py` | Aux lists, cart wall, preview, own outputs and the emergency list |
| `marks.py` | Intro marks |
| `render.py` | Pre-recording hours to a file |
| `program.py` | The `.gpa` programmes: reading, mixing and saving them |
| `recordings.py` | Scheduled recordings and the air logger |
| `logs.py` | Importing music and traffic logs |
| `backup.py` | The backup (mirror) playout |
| `alerts.py`, `guard.py` | Alerts, and reopening GIMEL if it falls |
| `updater.py`, `whats_new.py` | Updating from GitHub, and what is new in each version |
| `legacy.py` | Everything that reads the data of 1.3 and earlier |
| `language.py` | The language |

and the rest of the family:

| Module | What it does |
|---|---|
| `studio.py`, `exchange.py` | GIMEL Producer: recording the microphone, and programmes on other computers |
| `net.py`, `feed.py` | The link the programs use among themselves, and live audio without drift |
| `network.py` | What the Playout hands over to the network |
| `cue_server.py`, `nexus.py` | GIMEL CUE Server and GIMEL Nexus |
| `traffic.py`, `link.py`, `monitor.py`, `control.py` | The programs of the same name |
| `remote.py` | How GIMEL Control handles the others |
| `schema_suite.py` | The forms of all of them |

Everything that changes the state of the broadcast happens on a single thread.
The interfaces leave orders in a queue and read a snapshot of the state; they
never touch anything directly. Only the audio thread touches the voices being
mixed.

## Languages

The language is one for everything: the window, the web panel and the
broadcast notices. It is changed in the *Language* menu or in *Settings >
Station*, without restarting.

The program's texts are written in English and each text is, at the same time,
the key of its translation. Each language is a table in `gimel/locales/`. To
add one:

1. Copy `gimel/locales/es.py` under the code of the new language and
   translate it.
2. Add it to the tables in `gimel/language.py`.
3. Run `python tools/check_locales.py`, which reports the texts that are
   missing, the ones no longer in use, and the ones whose `%s` or `%d` do not
   match the original.

## Troubleshooting

**"No schedule yet."** No songs folder has been chosen in *Time slots*, or the
library is still being analysed. The status bar shows how many audios are
left.

**The music does not start straight away the first time.** A new library has
to be analysed before it can be scheduled. The music starts as soon as there
are enough songs analysed.

**Audio dropouts.** Raise *Settings > Audio output > Buffer*. It does not
affect how exact the hours are. The status bar counts the dropouts.

**The time signal does not fall on the hour for the listener.** Check that the
PC clock is synchronised by NTP. If the audio is delayed after the sound card
(a processor, a link, an encoder), enter that delay in *Chain delay to
compensate*.

**The next song comes in too late, or too early.** Adjust *Level at which the
next one comes in* and *Maximum overlap at the end of a song* in
[Mix settings](#mix-settings).

**A new song does not show up.** Give it a couple of minutes: the folder is
looked at once a minute and the audio has to be analysed. In shuffle it then
takes its turn somewhere in the rotation, not necessarily next.

**"Check for updates" fails with a certificate error.** That is version 1.0 on
a computer whose Windows did not have the certificate authorities GitHub uses.
Install 1.1 or later by hand once; see [Updates](#updates).

**An Icecast stream does not connect.** The *Icecast* page says why: the
server rejects the user or the password, the mount point is already in use,
the server does not answer on that port, or the name cannot be found.

**The web panel cannot be reached from another computer.** It needs *Any
computer on the network* and a password, and a restart after changing either.
Check the Windows firewall too.

**Windows warns when running the installer.** It is not code-signed. Choose
*More info > Run anyway*.

**"ffmpeg not found"** (running from source). Install it with
`winget install Gyan.FFmpeg`, or put `ffmpeg.exe` next to `main.py`.

## Licence

GIMEL is free software under the **GNU GPL, version 3** (see `LICENSE`): you
can use, study, share and improve it under the terms of that licence.

The `ffmpeg.exe` that ships with the built program is FFmpeg, a separate
program with its own licence (also GPL v3 in the build used). It is included
unmodified; its source code is at <https://ffmpeg.org>.
