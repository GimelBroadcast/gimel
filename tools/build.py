#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build GIMEL with PyInstaller, for the system it runs on.

    python tools/build.py                  # Windows: dist/GIMEL/ and dist/gimel-setup.exe
                                           # Linux: dist/GIMEL/, a .deb and a .tar.gz
    python tools/build.py --no-installer   # just the program folder
    python tools/build.py --no-ffmpeg      # without ffmpeg inside

dist/GIMEL/ is the program in a folder, with all its programs, which share everything in _internal/. On Windows it
also has ffmpeg.exe and uninstall.exe, and dist/gimel-setup.exe is the installer (installer/installer.py) with that
folder inside, in payload.zip.

The ffmpeg used is the one next to main.py or, if there is none, the one in the PATH (following the link if it is
WinGet's), as long as it can be redistributed: one built with --enable-nonfree is rejected. On Linux the system one
is used, as a dependency of the package.

The installer and the uninstaller are the same program: with payload.zip inside it installs, without it it
uninstalls. Both ask for administrator rights in their manifest.
"""

import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
WORKDIR = os.path.join(ROOT, "build")
ICON = os.path.join(ROOT, "assets", "gimel.ico")
INSTALLER = os.path.join(ROOT, "installer", "installer.py")


# several programs in the same folder: what they all use (Python, Qt, numpy) goes in just once
SPEC = """
QUITAR = ["tkinter", "matplotlib"]
def analiza(guion, ocultos, datos):
    return Analysis([guion], pathex=[%(root)r], datas=datos, hiddenimports=ocultos, excludes=QUITAR)
a = analiza(%(root)r + "/main.py", ["gimel.ui.ventana", "gimel.web.servidor"], [(%(static)r, "gimel/web/estatico")])
b = analiza(%(root)r + "/locuciones.py", ["gimel.ui.locuciones"], [])
ea = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name="GIMEL", console=False, icon=%(icon)r)
eb = EXE(PYZ(b.pure), b.scripts, [], exclude_binaries=True, name="GIMEL Locuciones", console=False, icon=%(icon)r)
COLLECT(ea, a.binaries, a.datas, eb, b.binaries, b.datas, name="GIMEL")
"""


def step(text: str) -> None:
    print("\n== %s" % text, flush=True)


def pyinstaller(args: list) -> None:
    order = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
             "--distpath", DIST, "--workpath", WORKDIR, "--specpath", WORKDIR] + args
    subprocess.run(order, check=True, cwd=ROOT)


def find_ffmpeg() -> str:
    beside = os.path.join(ROOT, "ffmpeg.exe")
    if os.path.isfile(beside):
        return beside
    r = shutil.which("ffmpeg")
    return os.path.realpath(r) if r else ""


def redistributable(ffmpeg: str) -> None:
    r = subprocess.run([ffmpeg, "-hide_banner", "-buildconf"], capture_output=True, text=True, errors="replace")
    if "--enable-nonfree" in r.stdout:
        raise SystemExit("That ffmpeg was built with --enable-nonfree: it cannot be redistributed.")


def compress(folder: str, target: str) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _, files in os.walk(folder):
            for f in files:
                path = os.path.join(root, f)
                z.write(path, os.path.relpath(path, folder))


def size(path: str) -> str:
    if os.path.isfile(path):
        n = os.path.getsize(path)
    else:
        n = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(path) for f in fs)
    return "%.1f MB" % (n / 1048576)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build GIMEL (PyInstaller)")
    ap.add_argument("--no-installer", action="store_true", help="just dist/GIMEL/")
    ap.add_argument("--no-ffmpeg", action="store_true", help="do not include ffmpeg.exe")
    a = ap.parse_args()

    sys.path.insert(0, ROOT)
    from gimel import __version__
    t0 = time.monotonic()
    ffmpeg = ""
    if not a.sin_ffmpeg:
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise SystemExit("ffmpeg not found (or use --no-ffmpeg).")
        redistributable(ffmpeg)

    program = os.path.join(DIST, "GIMEL")
    for d in (program, WORKDIR):
        shutil.rmtree(d, ignore_errors=True)
    for f in ("gimel-setup.exe", "uninstall.exe"):
        if os.path.exists(os.path.join(DIST, f)):
            os.remove(os.path.join(DIST, f))

    step("GIMEL %s: the program" % __version__)
    os.makedirs(WORKDIR, exist_ok=True)
    spec = os.path.join(WORKDIR, "GIMEL.spec")
    with open(spec, "w", encoding="utf-8") as fh:
        fh.write(SPEC % {"root": ROOT, "icon": ICON, "static": os.path.join(ROOT, "gimel", "web", "static")})
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--distpath", DIST, "--workpath", WORKDIR, spec], check=True, cwd=ROOT)
    if ffmpeg:
        shutil.copy2(ffmpeg, os.path.join(program, "ffmpeg.exe"))

    step("The uninstaller")
    pyinstaller(["--name", "uninstall", "--onefile", "--windowed", "--uac-admin", "--icon", ICON, INSTALLER])
    os.replace(os.path.join(DIST, "uninstall.exe"), os.path.join(program, "uninstall.exe"))
    print("dist/GIMEL: %s" % size(program))

    if not a.sin_instalador:
        step("The installer")
        os.makedirs(WORKDIR, exist_ok=True)
        payload = os.path.join(WORKDIR, "payload.zip")
        version = os.path.join(WORKDIR, "version.txt")
        compress(program, payload)
        with open(version, "w", encoding="utf-8") as fh:
            fh.write(__version__)
        print("payload.zip: %s" % size(payload))
        pyinstaller(["--name", "gimel-setup", "--onefile", "--windowed", "--uac-admin", "--icon", ICON,
                     "--add-data", "%s%s." % (payload, os.pathsep),
                     "--add-data", "%s%s." % (version, os.pathsep),
                     "--add-data", "%s%s." % (os.path.join(ROOT, "LICENSE"), os.pathsep),
                     INSTALLER])
        print("dist/gimel-setup.exe: %s" % size(os.path.join(DIST, "gimel-setup.exe")))
    shutil.rmtree(WORKDIR, ignore_errors=True)
    print("\nDone in %.0f s." % (time.monotonic() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
