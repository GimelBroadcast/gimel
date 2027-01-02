# -*- coding: utf-8 -*-
"""
Updating from GitHub.

GIMEL versions are published as releases of its repository (gimel.REPOSITORY),
each one with its installer, gimel-setup.exe. Updating means:

  1. latest()     ask GitHub which release is the last one published
  2. download()   fetch its installer, checking that it arrives whole (its
                  size and, when GitHub gives it, its SHA-256)
  3. install()    launch it with /S: Windows asks for administrator rights and
                  the installer waits for GIMEL to close, replaces the program
                  and opens it again

There are no windows and no audio here: the caller (the window's Help menu, or
`main.py --update`) decides when, and asks whatever has to be asked.

To publish a version: raise the number in gimel/__init__.py, build it
(tools/build.py) and create a GitHub release with the tag v<number> and
dist/gimel-setup.exe attached, under that name.
"""

import ctypes
import hashlib
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import REPOSITORY, __version__, legacy, paths
from .language import tr

API = "https://api.github.com/repos/%s/releases/latest" % REPOSITORY
DOWNLOADS = "https://github.com/%s/releases/download/" % REPOSITORY     # nothing is ever downloaded from anywhere else
INSTALLER = "gimel-setup.exe"
PLAYLIST = "instalado.json"  # left by the installer next to the program
BRAND = "resume_broadcast"   # in the data folder: it was on air when it was updated
AGENT = {"User-Agent": "GIMEL/%s" % __version__, "Accept": "application/vnd.github+json"}


class Error(Exception):
    """Something to tell the user as it is."""


class Cancelled(Exception):
    pass


@dataclass
class Version:
    version: str         # "1.2"
    page: str            # the release page, to open it in the browser
    installer: str = ""  # where to get the installer from ("" if the release does not carry it)
    size: int = 0
    sha256: str = ""                  # "" if GitHub does not give it
    remarks: str = ""


def numbers(version: str) -> tuple:
    """'v1.2.0' -> (1, 2): to compare versions (trailing zeros do not count)."""
    parts = []
    for chunk in version.strip().lstrip("vV").split("."):
        digits = "".join(c for c in chunk if c.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(v: Version) -> bool:
    return numbers(v.version) > numbers(__version__)


def _context() -> ssl.SSLContext:
    """
    Which authorities are used to check that the other end is GitHub: those in
    the Windows store (including the ones of an antivirus or a proxy that
    inspects traffic) and also those of certifi, which travel with the program.
    The Windows ones are not enough: Windows fetches each authority the first
    time it needs it itself, and Python only sees the ones already there. On a
    machine that had never visited GitHub, or its download server (signed by a
    different one), the connection failed with a certificate error.
    """
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError):
        pass                                              # without certifi, whatever Windows has
    return ctx


def last(wait: float = 15.0):
    """
    The last published version, or None if there is none yet. Raises Error if it cannot be found
    out.
    """
    try:
        with urllib.request.urlopen(urllib.request.Request(API, headers=AGENT), timeout=wait,
                                    context=_context()) as r:
            d = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        if e.code in (403, 429):
            raise Error(tr("GitHub is not accepting more requests for now. Try again in a while."))
        raise Error(tr("Could not reach GitHub: %s") % e)
    except (OSError, ValueError) as e:
        raise Error(tr("Could not reach GitHub: %s") % e)
    v = Version(version=str(d.get("tag_name") or "").strip().lstrip("vV"), page=str(d.get("html_url") or ""),
                remarks=str(d.get("body") or ""))
    for a in d.get("assets") or []:
        url = str(a.get("browser_download_url") or "")
        if str(a.get("name") or "").lower() == INSTALLER and url.startswith(DOWNLOADS):
            v.installer = url
            v.size = int(a.get("size") or 0)
            fingerprint = str(a.get("digest") or "")
            v.sha256 = fingerprint[7:].lower() if fingerprint.lower().startswith("sha256:") else ""
    return v


def download(v: Version, folder: str, progress=None, cancel=None) -> str:
    """
    Download the installer of `v` into `folder` and return its path. `progress`
    receives 0 to 1; if `cancel()` says so, it stops and raises Cancelled.
    Raises Error if it does not arrive, or not whole.
    """
    if not v.installer.startswith(DOWNLOADS):
        raise Error(tr("That version has no installer."))
    target = os.path.join(folder, "gimel-setup-%s.exe" % ".".join(str(n) for n in numbers(v.version)))
    portion = target + ".parte"
    fingerprint = hashlib.sha256()
    done = 0
    try:
        with urllib.request.urlopen(urllib.request.Request(v.installer, headers={"User-Agent": AGENT["User-Agent"]}),
                                    timeout=30, context=_context()) as r, open(portion, "wb") as fh:
            total = v.size or int(r.headers.get("Content-Length") or 0)
            while True:
                if cancel is not None and cancel():
                    raise Cancelled()
                chunk = r.read(262144)
                if not chunk:
                    break
                fh.write(chunk)
                fingerprint.update(chunk)
                done += len(chunk)
                if progress is not None and total:
                    progress(min(1.0, done / total))
        if (v.size and done != v.size) or (v.sha256 and fingerprint.hexdigest() != v.sha256):
            raise Error(tr("The download is incomplete. Try again."))
        os.replace(portion, target)
    except (OSError, ValueError) as e:
        raise Error(tr("Could not download: %s") % e)
    finally:
        try:
            os.remove(portion)
        except OSError:
            pass
    return target


def installed() -> str:
    """
    The program folder, if this copy was put there by the installer (which is
    the one that knows how to replace it); otherwise (run from source, or a
    folder copied by hand), "".
    """
    if not getattr(sys, "frozen", False):
        return ""
    folder = paths.root()
    return folder if os.path.isfile(os.path.join(folder, PLAYLIST)) else ""


def others_open() -> list:
    """The other programs of GIMEL that are open: the installer cannot replace them while they are."""
    import socket
    res = []
    for name, port in (("GIMEL Producer", 48953), ("GIMEL Nexus", 48954), ("GIMEL CUE Server", 48955),
                       ("GIMEL Traffic", 48956), ("GIMEL Link", 48957), ("GIMEL Control", 48958), ("GIMEL Monitor", 48959)):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            res.append(name)
        finally:
            s.close()
    return res


def _elevated(program: str, arguments: str) -> int:
    """Launch a program asking for administrator rights. Above 32 means it started."""
    return ctypes.windll.shell32.ShellExecuteW(None, "runas", program, arguments, None, 1)


def install(installer: str, folder: str) -> None:
    """
    Launch the downloaded installer so that it updates `folder` without asking
    and opens GIMEL again. Returns as soon as the installer has started (it
    waits for GIMEL to close: close it right away). Raises Error if the
    administrator rights are refused.
    """
    others = others_open()
    if others:
        raise Error(tr("Close these programs first, and try again: %s") % ", ".join(others))
    r = _elevated(installer, '/S /START "/D=%s"' % folder.rstrip("\\"))
    if r <= 32:
        if r == 5:
            raise Error(tr("Updating requires administrator permission. Nothing has been changed."))
        raise Error(tr("Could not start the installer (code %d).") % r)


# ---------------------------------------------------------------- resuming the broadcast

def mark_resume(data: str) -> None:
    """It was on air when updated: when it opens again, carry on."""
    try:
        with open(os.path.join(data, BRAND), "w", encoding="utf-8") as fh:
            fh.write("%.3f" % time.time())
    except OSError:
        pass


def resume(data: str, vale: float = 600.0) -> bool:
    """
    Whether to start on air because it was closed, on air, in order to update.
    The mark is used up when read and expires after ten minutes: an update that
    never finished does not put the station on air days later.
    """
    recent = False
    for brand in (BRAND, legacy.RESUME):                # the second one, when it is 1.3 that has updated itself
        path = os.path.join(data, brand)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                when = float(fh.read().strip() or 0)
            os.remove(path)
        except (OSError, ValueError):
            continue
        recent |= -60.0 <= time.time() - when <= vale   # with some slack in case the clock was adjusted meanwhile
    return recent

