# -*- coding: utf-8 -*-
"""
An hour of programming made with an installed GIMEL, with nothing but what came in its installer.

    python tools/hour_with.py "C:\\Program Files\\GIMEL"

It makes some songs with its ffmpeg, asks its Playout to pre-record one hour of them to an MP3, and measures it.
"""

import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gimel import config as C   # noqa: E402


def main(folder: str) -> int:
    windows = os.name == "nt"
    ffmpeg = os.path.join(folder, "ffmpeg.exe") if windows else "ffmpeg"
    playout = os.path.join(folder, "GIMEL Playout.exe" if windows else "gimel-playout")
    d = tempfile.mkdtemp(prefix="gimel-hour-")
    songs = os.path.join(d, "songs")
    os.makedirs(songs)
    for i in range(24):
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=%d:duration=%d" % (300 + 20 * i, 150 + 7 * i),
                        "-ac", "2", os.path.join(songs, "Artist %d - Song %d.mp3" % (i, i))], check=True)
    cfg = C.Config()
    cfg.general.songs = songs
    data = os.path.join(d, "data")
    os.makedirs(data)
    C.save(cfg, os.path.join(data, "config.json"))
    out = os.path.join(d, "hour.mp3")
    r = subprocess.run([playout, "--data", data, "--prerecord", out, "--from-hour", "10", "--hours", "1"], timeout=900)
    if r.returncode or not os.path.isfile(out):
        print("It was not made (code %d)" % r.returncode)
        return 1
    t = subprocess.run([ffmpeg, "-i", out, "-af", "silencedetect=-50dB:d=2", "-f", "null", "-"], capture_output=True, text=True,
                       errors="replace").stderr
    h, m, s = re.search(r"Duration: (\d+):(\d+):([\d.]+)", t).groups()
    length = int(h) * 3600 + int(m) * 60 + float(s)
    silences = t.count("silence_start")
    print("One hour with the installed programs: %.1f s, %d silences" % (length, silences))
    return 0 if abs(length - 3600) < 0.5 and not silences else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
