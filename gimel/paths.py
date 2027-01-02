# -*- coding: utf-8 -*-
"""Program folders, file types and where ffmpeg is."""

import os
import shutil
import subprocess
import sys
import tempfile

EXT_AUDIO = (".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac",
             ".wma", ".aif", ".aiff", ".mp2", ".ac3", ".mka", ".wv", ".ape",
             ".mp4", ".gpa")
EXT_PLAYLIST = (".m3u", ".m3u8", ".pls")
EXT_PROGRAM = ".gpa"                # a pre-recorded program, with its voice tracks (gimel/program.py)

# the audio systems that are offered, the best one first (the names PortAudio gives them)
if os.name == "nt":
    AUDIO_APIS = ("Windows WASAPI", "Windows DirectSound", "MME")
elif sys.platform == "darwin":
    AUDIO_APIS = ("Core Audio",)
else:
    AUDIO_APIS = ("ALSA", "JACK Audio Connection Kit", "PulseAudio")

# CreateProcess flags: no console for ffmpeg, and library analysis must not take CPU from the
# broadcast
WITHOUT_WINDOW = 0x08000000 if os.name == "nt" else 0
PRIORITY_LOWER = 0x00004000 if os.name == "nt" else 0


def root() -> str:
    """Program folder (also when packaged with PyInstaller)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _protected(folder: str) -> bool:
    """Whether it is under Program Files, where only an administrator can write."""
    folder = os.path.normcase(os.path.abspath(folder)) + os.sep
    for variable in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(variable)
        if base and folder.startswith(os.path.normcase(os.path.abspath(base)) + os.sep):
            return True
    return False


def data_folder() -> str:
    """
    Next to the program, unless it cannot be written there: installed in Program Files, the data goes to the
    user's folder (%LOCALAPPDATA%\\GIMEL\\datos), however the program is opened. On Linux, installed as a
    package, to ~/.local/share/gimel.
    """
    d = os.path.join(root(), "datos")
    if not _protected(d):
        try:
            os.makedirs(d, exist_ok=True)
            tempfile.TemporaryFile(dir=d).close()
            return d
        except OSError:
            pass
    d = os.path.join(user_folder(), "datos")
    os.makedirs(d, exist_ok=True)
    return d


def user_folder() -> str:
    """What belongs to the user of this machine and not to one installation of the program."""
    if os.name == "nt":
        d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "GIMEL")
    else:
        d = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "gimel")
    os.makedirs(d, exist_ok=True)
    return d


def is_audio(path: str) -> bool:
    return path.lower().endswith(EXT_AUDIO)


def is_program(path: str) -> bool:
    return path.lower().endswith(EXT_PROGRAM)


def is_playlist(path: str) -> bool:
    return path.lower().endswith(EXT_PLAYLIST)


def find_ffmpeg() -> str:
    """First the one that comes with the program; if not, the one in the PATH."""
    name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    for c in (os.path.join(root(), name), os.path.join(root(), "bin", name)):
        if os.path.isfile(c):
            return c
    return shutil.which("ffmpeg") or ""


def ffmpeg_has_soxr(ffmpeg: str) -> bool:
    """The soxr resampler sounds better than the stock one, if it is compiled in."""
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-buildconf"],
                           capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL, creationflags=WITHOUT_WINDOW)
        return b"--enable-libsoxr" in r.stdout
    except Exception:
        return False


def raise_priority() -> None:
    """"Above normal" priority, so that no other program cuts us off."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00008000)
    except Exception:
        pass
