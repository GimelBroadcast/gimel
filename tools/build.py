# -*- coding: utf-8 -*-
"""
Build GIMEL for Windows or for Linux (on each system, its own).

    pip install -r requirements.txt pyinstaller
    python tools/build.py                  # Windows: dist/GIMEL/ and dist/gimel-setup.exe
                                           # Linux: dist/gimel/, dist/gimel_X.Y_amd64.deb and dist/gimel-X.Y-linux-x86_64.tar.gz
    python tools/build.py --no-installer   # just the folder with the programs

On Windows, dist/GIMEL/ can be copied and run as it is; it also has ffmpeg.exe and uninstall.exe, and
dist/gimel-setup.exe is the installer (installer/installer.py) with that folder inside. ffmpeg is the one in the PATH, or
an ffmpeg.exe next to main.py: it has to be one that can be redistributed (not --enable-nonfree). On Linux, ffmpeg and
PortAudio are not included: the .deb asks for those of the system.

Every program shares the same folder: what they all use (Python, Qt, numpy) goes in just once.
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
WORKDIR = os.path.join(ROOT, "build")
ICON = os.path.join(ROOT, "assets", "gimel.ico")
PNG = os.path.join(ROOT, "assets", "gimel-256.png")
INSTALLER = os.path.join(ROOT, "installer", "installer.py")
WINDOWS = os.name == "nt"

# script, modules imported on the fly, and the programs made with it: (name on Windows, name on Linux, what it is for)
GROUPS = (
    ("main.py", ["gimel.ui.main_window", "gimel.web.server"],
     [("GIMEL Playout", "gimel-playout", "Radio playout")]),
    ("producer.py", ["gimel.ui.producer", "gimel.ui.producer_more"],
     [("GIMEL Producer", "gimel-producer", "Voice tracks over a pre-recorded program")]),
    ("suite.py", ["gimel.ui.suite_nexus", "gimel.ui.suite_more", "gimel.ui.suite_traffic"],
     [("GIMEL Nexus", "gimel-nexus", "The local station of a network"),
      ("GIMEL CUE Server", "gimel-cue-server", "Sends the CUEs of a network to its local stations"),
      ("GIMEL Traffic", "gimel-traffic", "Advertisers and campaigns"),
      ("GIMEL Link", "gimel-link", "Live audio from one place to another"),
      ("GIMEL Control", "gimel-control", "Every GIMEL in one window"),
      ("GIMEL Monitor", "gimel-monitor", "Listens to the stations from outside, and warns")]),
)


def step(text: str) -> None:
    print("\n== %s" % text, flush=True)


def spec() -> str:
    """The PyInstaller recipe."""
    static = os.path.join(ROOT, "gimel", "web", "static")
    out = ["X = ['matplotlib', 'tkinter']"]
    parts = []
    for i, (script, hidden, names) in enumerate(GROUPS):
        out.append("a%d = Analysis([%r], pathex=[%r], datas=%r, hiddenimports=%r, excludes=X)" % (
            i, os.path.join(ROOT, script), ROOT, [(static, "gimel/web/static")] if i == 0 else [], hidden))
        out.append("z%d = PYZ(a%d.pure)" % (i, i))
        for j, (win, lin, _) in enumerate(names):
            out.append("e%d_%d = EXE(z%d, a%d.scripts, [], exclude_binaries=True, name=%r, console=False, icon=%r)" % (
                i, j, i, i, win if WINDOWS else lin, ICON))
            parts.append("e%d_%d" % (i, j))
        parts += ["a%d.binaries" % i, "a%d.datas" % i]
    out.append("COLLECT(%s, name=%r)" % (", ".join(parts), "GIMEL" if WINDOWS else "gimel"))
    return "\n".join(out) + "\n"


def pyinstaller(args: list) -> None:
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--distpath", DIST, "--workpath", WORKDIR] + args, check=True, cwd=ROOT)


def find_ffmpeg() -> str:
    beside = os.path.join(ROOT, "ffmpeg.exe")
    if os.path.isfile(beside):
        return beside
    r = shutil.which("ffmpeg")
    return os.path.realpath(r) if r else ""


def redistributable(ffmpeg: str) -> None:
    if os.path.getsize(ffmpeg) < 5_000_000:
        raise SystemExit("%s is only a launcher (Chocolatey and winget leave one in the PATH) or needs DLLs next to it: it would "
                         "not work on another computer. Put the real ffmpeg.exe next to main.py." % ffmpeg)
    r = subprocess.run([ffmpeg, "-hide_banner", "-buildconf"], capture_output=True, text=True, errors="replace")
    if "--enable-nonfree" in r.stdout:
        raise SystemExit("That ffmpeg was built with --enable-nonfree: it cannot be redistributed.")


def size(path: str) -> str:
    if os.path.isfile(path):
        n = os.path.getsize(path)
    else:
        n = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs
                if not os.path.islink(os.path.join(r, f)))
    return "%.1f MB" % (n / 1048576)


# ---------------------------------------------------------------- Windows

def windows(a, version: str, program: str) -> None:
    if not a.no_ffmpeg:
        shutil.copy2(a.ffmpeg, os.path.join(program, "ffmpeg.exe"))
    step("The uninstaller")
    pyinstaller(["--specpath", WORKDIR, "--name", "uninstall", "--onefile", "--windowed", "--uac-admin", "--icon", ICON,
                 INSTALLER])
    os.replace(os.path.join(DIST, "uninstall.exe"), os.path.join(program, "uninstall.exe"))
    print("dist/GIMEL: %s" % size(program))
    if a.no_installer:
        return
    step("The installer")
    os.makedirs(WORKDIR, exist_ok=True)
    payload, text = os.path.join(WORKDIR, "payload.zip"), os.path.join(WORKDIR, "version.txt")
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _, files in os.walk(program):
            for f in files:
                path = os.path.join(root, f)
                z.write(path, os.path.relpath(path, program))
    with open(text, "w", encoding="utf-8") as fh:
        fh.write(version)
    args = ["--specpath", WORKDIR, "--name", "gimel-setup", "--onefile", "--windowed", "--uac-admin", "--icon", ICON]
    for f in (payload, text, ICON, os.path.join(ROOT, "LICENSE")):
        args += ["--add-data", "%s%s." % (f, os.pathsep)]
    pyinstaller(args + [INSTALLER])
    print("dist/gimel-setup.exe: %s" % size(os.path.join(DIST, "gimel-setup.exe")))


# ---------------------------------------------------------------- Linux

DESKTOP = """[Desktop Entry]
Type=Application
Name=%s
Comment=%s
Exec=%s%s
Icon=gimel
Categories=AudioVideo;Audio;
Terminal=false
%s"""
MIME = """<?xml version="1.0" encoding="UTF-8"?>
<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="application/x-gimel-program-audio">
    <comment>GIMEL Program Audio</comment>
    <glob pattern="*.gpa"/>
  </mime-type>
</mime-info>
"""
DEPENDS = ("ffmpeg, libportaudio2, libegl1, libgl1, libxkbcommon-x11-0, libdbus-1-3, libxcb-cursor0, libxcb-icccm4, "
           "libxcb-keysyms1, libxcb-shape0, libfontconfig1")
CONTROL = """Package: gimel
Version: %s
Architecture: %s
Maintainer: GIMEL Broadcast <noreply@github.com>
Installed-Size: %d
Depends: %s
Section: sound
Priority: optional
Homepage: https://github.com/GimelBroadcast/gimel
Description: Radio playout and the programs around it
 GIMEL Playout (hourly rotations that fit to the second), Producer, Traffic,
 CUE Server, Nexus, Link, Control and Monitor.
"""
REFRESH = """#!/bin/sh
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
command -v update-mime-database >/dev/null 2>&1 && update-mime-database /usr/share/mime || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q /usr/share/icons/hicolor || true
"""
README = """GIMEL %s for Linux

It needs ffmpeg and PortAudio from your distribution:
    Debian, Ubuntu:  sudo apt install ffmpeg libportaudio2 libxcb-cursor0
    Fedora:          sudo dnf install ffmpeg portaudio xcb-util-cursor
    Arch:            sudo pacman -S ffmpeg portaudio xcb-util-cursor

Then open any of the programs in this folder (./gimel-playout, ./gimel-nexus...). On a machine without a screen:
    ./gimel-playout --web          ./gimel-nexus --headless

Your data goes to the `datos` folder next to them or, if it cannot be written, to ~/.local/share/gimel.
"""


def _write(path: str, text: str, mode: int = 0o644) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.chmod(path, mode)


def linux(a, version: str, program: str) -> None:
    print("dist/gimel: %s" % size(program))
    if a.no_installer:
        return
    machine = platform.machine()
    _write(os.path.join(program, "README.txt"), README % version)
    shutil.copy2(os.path.join(ROOT, "LICENSE"), program)
    tar = os.path.join(DIST, "gimel-%s-linux-%s.tar.gz" % (version, machine))
    with tarfile.open(tar, "w:gz", compresslevel=6) as t:
        t.add(program, "gimel-" + version)
    print("%s: %s" % (os.path.relpath(tar, ROOT), size(tar)))
    if not shutil.which("dpkg-deb"):
        print("There is no dpkg-deb: no .deb.")
        return
    step("The .deb")
    arch = {"x86_64": "amd64", "aarch64": "arm64", "armv7l": "armhf"}.get(machine, machine)
    d = os.path.join(WORKDIR, "deb")
    shutil.copytree(program, os.path.join(d, "opt", "gimel"), symlinks=True)
    for _, _, names in GROUPS:
        for name, exe, what in names:
            opens = {"gimel-producer": (" %f", "MimeType=application/x-gimel-program-audio;\n")}.get(exe, ("", ""))
            _write(os.path.join(d, "usr", "share", "applications", exe + ".desktop"),
                   DESKTOP % (name, what, exe, opens[0], "StartupWMClass=%s\n%s" % (exe, opens[1])))
            os.makedirs(os.path.join(d, "usr", "bin"), exist_ok=True)
            os.symlink("/opt/gimel/" + exe, os.path.join(d, "usr", "bin", exe))
    _write(os.path.join(d, "usr", "share", "mime", "packages", "gimel.xml"), MIME)
    icon = os.path.join(d, "usr", "share", "icons", "hicolor", "256x256", "apps", "gimel.png")
    os.makedirs(os.path.dirname(icon))
    shutil.copy2(PNG, icon)
    _write(os.path.join(d, "usr", "share", "doc", "gimel", "copyright"),
           "GIMEL is free software under the GNU GPL version 3: see /opt/gimel/LICENSE.\n")
    kb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(d) for f in fs
             if not os.path.islink(os.path.join(r, f))) // 1024
    _write(os.path.join(d, "DEBIAN", "control"), CONTROL % (version, arch, kb, DEPENDS))
    _write(os.path.join(d, "DEBIAN", "postinst"), REFRESH, 0o755)
    _write(os.path.join(d, "DEBIAN", "postrm"), REFRESH, 0o755)
    deb = os.path.join(DIST, "gimel_%s_%s.deb" % (version, arch))
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", d, deb], check=True)
    print("%s: %s" % (os.path.relpath(deb, ROOT), size(deb)))


def main() -> int:
    ap = argparse.ArgumentParser(description="Build GIMEL (PyInstaller)")
    ap.add_argument("--no-installer", action="store_true", help="just the folder with the programs")
    ap.add_argument("--no-ffmpeg", action="store_true", help="do not include ffmpeg.exe (Windows)")
    a = ap.parse_args()
    sys.path.insert(0, ROOT)
    from gimel import __version__
    t0 = time.monotonic()
    if WINDOWS and not a.no_ffmpeg:
        a.ffmpeg = find_ffmpeg()
        if not a.ffmpeg:
            raise SystemExit("ffmpeg not found (or use --no-ffmpeg).")
        redistributable(a.ffmpeg)
    program = os.path.join(DIST, "GIMEL" if WINDOWS else "gimel")
    for d in (program, WORKDIR):
        shutil.rmtree(d, ignore_errors=True)
    for f in ("gimel-setup.exe", "uninstall.exe"):
        if os.path.exists(os.path.join(DIST, f)):
            os.remove(os.path.join(DIST, f))
    step("GIMEL %s: the programs" % __version__)
    os.makedirs(WORKDIR, exist_ok=True)
    path = os.path.join(WORKDIR, "gimel.spec")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(spec())
    pyinstaller([path])
    (windows if WINDOWS else linux)(a, __version__, program)
    shutil.rmtree(WORKDIR, ignore_errors=True)
    print("\nDone in %.0f s." % (time.monotonic() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
