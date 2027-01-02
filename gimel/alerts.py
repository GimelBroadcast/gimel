# -*- coding: utf-8 -*-
"""
Alerts to the phone or the mailbox: Telegram and email.

Each problem has a name ("silence", "icecast:Main"...). problem() is called for as long as it lasts and only
warns once it has lasted for a while; ok() says it is over, and that is told too. A problem that comes and
goes does not turn into a flood: at most one message about the same thing every ten minutes.

Telegram: a bot of one's own (it is created by writing to @BotFather, which gives the token) and the chat to
write to. find_chat() gets it from the last message someone sent to the bot.
"""

import json
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from email.message import EmailMessage

from .language import tr

REPEAT = 600.0


def _telegram(token: str, method: str, **fields) -> dict:
    url = "https://api.telegram.org/bot%s/%s" % (urllib.parse.quote(token.strip(), safe=":"), method)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, urllib.parse.urlencode(fields).encode()), timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            why = json.loads(e.read().decode("utf-8")).get("description", "")
        except ValueError:
            why = ""
        raise RuntimeError("Telegram: %s" % (why or e))          # never with the URL: it carries the token


def find_chat(token: str) -> str:
    """The chat of the last message sent to the bot ("" if nobody has written to it yet)."""
    for u in reversed(_telegram(token, "getUpdates").get("result", [])):
        m = u.get("message") or u.get("channel_post") or u.get("my_chat_member") or {}
        if m.get("chat", {}).get("id") is not None:
            return str(m["chat"]["id"])
    return ""


def send(cfg, title: str, text: str) -> list:
    """Send it everywhere it is configured to go. Returns the errors."""
    errors = []
    if cfg.telegram_token.strip() and cfg.telegram_chat.strip():
        try:
            _telegram(cfg.telegram_token, "sendMessage", chat_id=cfg.telegram_chat.strip(), text="%s\n%s" % (title, text))
        except Exception as e:
            errors.append(str(e))
    if cfg.mail_server.strip() and cfg.mail_to.strip():
        m = EmailMessage()
        m["Subject"] = title
        m["From"] = cfg.mail_from.strip() or cfg.mail_user.strip()
        m["To"] = cfg.mail_to.strip()
        m.set_content(text)
        try:
            safe = ssl.create_default_context()
            if int(cfg.mail_port) == 465:
                s = smtplib.SMTP_SSL(cfg.mail_server.strip(), 465, timeout=20, context=safe)
            else:
                s = smtplib.SMTP(cfg.mail_server.strip(), int(cfg.mail_port), timeout=20)
            with s:
                if int(cfg.mail_port) != 465:
                    s.ehlo()
                    if s.has_extn("starttls"):
                        s.starttls(context=safe)
                    elif cfg.mail_user.strip():
                        raise RuntimeError(tr("the mail server does not encrypt: the password is not sent"))
                if cfg.mail_user.strip():
                    s.login(cfg.mail_user.strip(), cfg.mail_key)
                s.send_message(m)
        except Exception as e:
            errors.append("%s: %s" % (tr("Email"), e))
    return errors


class Alerts:
    def __init__(self, cfg, name):
        self.cfg = cfg                 # function -> config.Alerts
        self.name = name               # function -> name of the station
        self.sent = deque(maxlen=50)   # (when, text, errors)
        self._on = {}                  # problem -> [since, told, text]
        self._last = {}                # problem -> when it was last told
        self._lock = threading.Lock()

    def problem(self, key: str, text: str, after: float = 0.0) -> None:
        now = time.time()
        with self._lock:
            p = self._on.setdefault(key, [now, False, text])
            p[2] = text
            if p[1] or now - p[0] < after or now - self._last.get(key, 0.0) < REPEAT:
                return
            p[1] = True
            self._last[key] = now
            since = p[0]
        self._tell("⚠ " + text, tr("Since %s") % time.strftime("%H:%M:%S", time.localtime(since)))

    def ok(self, key: str) -> None:
        with self._lock:
            p = self._on.pop(key, None)
        if p is not None and p[1]:
            s = int(time.time() - p[0])
            self._tell("✔ " + tr("Solved: %s") % p[2], tr("It lasted %d min %02d s") % (s // 60, s % 60))

    def now(self, text: str, detail: str = "") -> None:
        """Something that happened and does not last."""
        self._tell(text, detail)

    def active(self) -> list:
        with self._lock:
            return [{"key": k, "since": p[0], "text": p[2]} for k, p in self._on.items()]

    def _tell(self, text: str, detail: str) -> None:
        c = self.cfg()
        if not c.active:
            self.sent.append((time.time(), text, []))
            return

        def go():
            errors = []
            for wait in (0, 20, 60, 180):                # the internet may be exactly what has failed
                time.sleep(wait)
                errors = send(c, "%s: %s" % (self.name(), text), detail)
                if not errors:
                    break
            self.sent.append((time.time(), text, errors))
        threading.Thread(target=go, daemon=True, name="alert").start()


class Watch:
    """What the Playout itself keeps an eye on."""

    def __init__(self, core):
        self.core = core
        self.alerts = Alerts(lambda: core.cfg.alerts, lambda: core.cfg.station)
        self._was_on = False
        self._end = threading.Event()
        threading.Thread(target=self._loop, daemon=True, name="watch").start()

    def close(self) -> None:
        self._end.set()

    def _loop(self) -> None:
        while not self._end.wait(1.0):
            try:
                self.step()
            except Exception:
                pass

    def step(self) -> None:
        k, c, a = self.core, self.core.cfg.alerts, self.alerts
        on = k.playout.on_air
        if on and not k.stopped_by_hand:
            self._was_on = True
        if self._was_on and not on:
            if k.stopped_by_hand:
                self._was_on = False
                a.ok("off_air")
            elif c.off_air:
                a.problem("off_air", tr("The broadcast has stopped"), 5.0)
        elif on:
            a.ok("off_air")
        e = k.engine
        if on and c.silence and e.is_open():
            quiet = (e.m - e.f_sound) / float(e.fs)
            if quiet >= c.silence_seconds and k.playout.time_on_air() >= c.silence_seconds:
                a.problem("silence", tr("Silence on air"))
            elif quiet < 2.0:
                a.ok("silence")
        elif not on:
            a.ok("silence")
        if on and c.output and not e.alive():
            a.problem("output", tr("The audio output is not responding"), 10.0)
        elif e.alive():
            a.ok("output")
        names = set()
        for f in k.broadcasts.state() if on and c.icecast else ():
            key = "icecast:" + f["name"]
            names.add(key)
            if f["state"] == "on_air":
                a.ok(key)
            else:
                a.problem(key, tr("Icecast “%s” has dropped: %s") % (f["name"], f["detail"]), 20.0)
        for p in a.active():                              # servers that were removed or switched off
            if p["key"].startswith("icecast:") and p["key"] not in names:
                a.ok(p["key"])
