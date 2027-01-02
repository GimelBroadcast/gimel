# -*- coding: utf-8 -*-
"""
Proof of play: the spots aired between two dates, with their real time, taken from
the broadcast log (one YYYY-MM-DD.csv per day). It comes out as an HTML page ready
to print or to save as PDF from the browser.

A play only counts as complete if the whole spot was heard. Cut ones (the block was
over) and interrupted ones (the broadcast stopped) are marked and counted apart, and
those the log asked for but did not fit go in a list of their own.

It can be filtered by a text (the advertiser, the campaign): any part of the title,
the artist or the file name will do.
"""

import html
import os
from datetime import date, datetime, timedelta

from .language import N_, tr
from .broadcast_log import NAMES

CUT_MARKS = ("cortada", "cut")           # the remark used to be written in the language of the program


def rows(broadcast_log, begin: date, until: date, filter_text: str = "", kinds=("spot",)) -> list:
    """The log lines of those kinds between the two dates (both included)."""
    names = {NAMES[t] for t in kinds}
    with_spots = "spot" in kinds
    latest = {}                                           # file -> its last play
    filter_text = filter_text.strip().lower()
    res = []
    day = begin
    while day <= until and len(res) < 100000:
        for f in broadcast_log.read(day.isoformat(), limit=100000):
            if with_spots and f.get("kind") == NAMES["spot_interrupted"]:
                p = latest.get(f.get("file"))          # it was not heard whole: correct its play
                if p is not None and not p["state"]:
                    p["state"], p["seconds"] = "interrupted", f.get("seconds", "")
                continue
            if f.get("kind") not in names:
                continue
            f["state"] = "cut" if (f.get("remark") or "") in CUT_MARKS else ""
            latest[f.get("file")] = f
            text = " ".join((f.get("title", ""), f.get("artist", ""), f.get("file", ""))).lower()
            if filter_text and filter_text not in text:
                continue
            res.append(f)
        day += timedelta(days=1)
    return res


STATES = {"": N_("complete"), "cut": N_("cut"), "interrupted": N_("interrupted")}


def certificate_html(broadcast_log, begin: date, until: date, filter_text: str = "", station: str = "") -> str:
    lines = rows(broadcast_log, begin, until, filter_text)
    totals = {}
    for f in lines:
        key = f.get("title") or os.path.basename(f.get("file", ""))
        n, s, bad = totals.get(key, (0, 0.0, 0))
        try:
            seg = float(f.get("seconds") or 0)
        except ValueError:
            seg = 0.0
        totals[key] = (n + (not f["state"]), s + seg, bad + bool(f["state"]))
    e = html.escape
    period = begin.strftime("%d/%m/%Y") + (" – " + until.strftime("%d/%m/%Y") if until != begin else "")
    hdr = "".join("<th>%s</th>" % e(tr(x)) for x in ("Date", "Time", "Spot", "Seconds", "State"))
    body = "".join(
        "<tr><td>%s</td><td>%s</td><td>%s</td><td class='n'>%s</td><td>%s</td></tr>" % (
            e(datetime.strptime(f["date"], "%Y-%m-%d").strftime("%d/%m/%Y")), e(f.get("hour", "")[:8]),
            e(f.get("title") or os.path.basename(f.get("file", ""))), e(f.get("seconds", "")),
            e(tr(STATES[f["state"]])))
        for f in lines)
    summary = "".join("<tr><td>%s</td><td class='n'>%d</td><td class='n'>%s</td><td class='n'>%.0f</td></tr>" % (e(k), n, m or "–", s)
                      for k, (n, s, m) in sorted(totals.items()))
    bad_ones = sum(m for _, _, m in totals.values())
    no = rows(broadcast_log, begin, until, filter_text, ("spot_not_aired",))
    not_aired = ""
    if no:
        not_aired = "<h2>%s</h2><table><tr>%s</tr>%s</table>" % (
            e(tr("Not aired: the log had them and they did not fit in their block")),
            "".join("<th>%s</th>" % e(tr(x)) for x in ("Date", "Time", "Spot")),
            "".join("<tr><td>%s</td><td>%s</td><td>%s</td></tr>" % (
                e(f.get("date", "")), e(f.get("hour", "")[:8]),
                e(f.get("title") or os.path.basename(f.get("file", "")))) for f in no))
    return """<!doctype html>
<html><head><meta charset="utf-8"><title>%(title)s</title>
<style>
body { font: 13px/1.45 "Segoe UI", Arial, sans-serif; color: #111; background: #fff; margin: 32px; }
h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 14px; margin: 26px 0 8px; }
.info { color: #444; margin: 2px 0; }
table { border-collapse: collapse; width: 100%%; margin-top: 6px; }
th, td { text-align: left; padding: 5px 8px; border-bottom: 1px solid #ddd; }
th { font-size: 11px; text-transform: uppercase; letter-spacing: .04em; color: #555; border-bottom: 2px solid #999; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
.made_on { margin-top: 48px; color: #444; }
@media print { body { margin: 12mm; } }
</style></head><body>
<h1>%(title)s</h1>
<p class="info">%(station)s</p>
<p class="info">%(l_period)s: %(period)s%(filter_text)s</p>
<p class="info">%(l_total)s: %(total)d%(bad_ones)s</p>
<h2>%(l_summary)s</h2>
<table><tr><th>%(l_spot)s</th><th class="n">%(l_plays)s</th><th class="n">%(l_bad)s</th><th class="n">%(l_seg)s</th></tr>%(summary)s</table>
<h2>%(l_detail)s</h2>
<table><tr>%(hdr)s</tr>%(body)s</table>
%(not_aired)s
<p class="made_on">%(l_made_on)s %(now)s · GIMEL</p>
</body></html>""" % {
        "title": e(tr("Proof of play")), "station": e(station),
        "l_period": e(tr("Period")), "period": e(period),
        "filter_text": (" · " + e(tr("Filter")) + ": “" + e(filter_text) + "”") if filter_text.strip() else "",
        "l_total": e(tr("Complete plays")), "total": len(lines) - bad_ones,
        "bad_ones": (" · " + e(tr("incomplete: %d") % bad_ones)) if bad_ones else "", "not_aired": not_aired,
        "l_bad": e(tr("Incomplete")),
        "l_summary": e(tr("Summary by spot")), "l_spot": e(tr("Spot")), "l_plays": e(tr("Airings")),
        "l_seg": e(tr("Seconds")), "summary": summary or "<tr><td colspan='4'>%s</td></tr>" % e(tr("None")),
        "l_detail": e(tr("Airing detail")), "hdr": hdr, "body": body,
        "l_made_on": e(tr("Generated on")), "now": datetime.now().strftime("%d/%m/%Y %H:%M"),
    }
