# -*- coding: utf-8 -*-
"""
GIMEL web panel (Flask).

It does the same as the desktop interface, on the same core: see what is playing and the rundown of the hour,
start, stop, skip, and change the whole configuration. It is meant for running the station from another machine, or
for installing it on one without a screen.

Who can get in:
  - Without a password, ONLY this very machine, open to the network or not. The panel can see the disk folders and
    change the whole configuration: that is not for anyone passing by on the network.
  - With a password, anyone who knows it (this machine gets in without it).
  - With users, each one with a role: view (only look), operate (also broadcast, aux lists and recordings) and full
    (also the configuration). The password without a user name is full.

After five wrong passwords, whoever is trying has to wait, longer each time.

Two more locks, against malicious pages open in this machine's browser: POSTs need a header of our own (a page from
another site cannot set it), and host names other than an IP or this machine are not served.
"""

import hmac
import ipaddress
import logging
import os
import secrets
import socket
import threading
import time

from flask import Flask, Response, jsonify, request, send_from_directory, session

from .. import config as config_module
from .. import language
from ..schema import TEMPLATES_CUE, translated
from ..language import tr

HIDDEN = "********"
SECRETS = ("key", "direct_key", "telegram_token", "mail_key")
ROLES = {"view": 1, "operate": 2, "full": 3}
# what each role may send; whatever is not here needs `full`
OPERATE = ("/api/broadcast", "/api/rundown", "/api/aux", "/api/intro")
FULL_TO_READ = ("/api/config", "/api/browse", "/api/source")


def hide(d: dict, path: tuple = ()) -> dict:
    """The passwords of the configuration do not leave this machine (those of Icecast, in its own form, do)."""
    for k, v in d.items():
        if isinstance(v, dict):
            hide(v, path + (k,))
        elif isinstance(v, list) and k == "users":
            for x in v:
                hide(x, path + (k,))
        elif k in SECRETS and v:
            d[k] = HIDDEN
    return d


def unhide(d: dict, old: dict) -> dict:
    """Whatever comes back hidden keeps the value it had."""
    for k, v in d.items():
        o = old.get(k)
        if isinstance(v, dict):
            unhide(v, o if isinstance(o, dict) else {})
        elif isinstance(v, list) and k == "users":
            for i, x in enumerate(v):
                before = next((y for y in o or [] if y.get("name") == x.get("name")), (o or [{}] * (i + 1))[i:i + 1])
                unhide(x, before if isinstance(before, dict) else (before[0] if before else {}))
        elif v == HIDDEN and k in SECRETS:
            d[k] = o or ""
    return d


def create_app(core) -> Flask:
    here = os.path.dirname(os.path.abspath(__file__))
    static = os.path.join(here, "static")
    app = Flask(__name__, static_folder=static, static_url_path="/static")
    app.secret_key = secrets.token_hex(32)
    app.json.ensure_ascii = False
    machine = socket.gethostname().lower()
    wrong = {}                          # address -> (failures, until when it has to wait)

    def is_local() -> bool:
        try:
            return ipaddress.ip_address(request.remote_addr or "").is_loopback
        except ValueError:
            return False

    def valid_host() -> bool:
        h = request.host.lower()
        if h.startswith("["):
            h = h[1:].split("]")[0]
        else:
            h = h.rsplit(":", 1)[0] if ":" in h else h
        if h in ("localhost", machine):
            return True
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            return False

    @app.before_request
    def guard():
        if not valid_host():
            return Response(tr("Host not allowed."), 403)
        key = core.cfg.web.key
        if not is_local():
            if not key:
                return Response(
                    tr("The GIMEL panel has no password, so it only answers to this computer. Set "
                       "one in Settings > Web panel to get in from the network."), 403,
                    mimetype="text/plain; charset=utf-8")
            free = request.path in ("/", "/presenter", "/locutor", "/api/login", "/api/texts", "/favicon.ico") or \
                request.path.startswith("/static/")
            role = ROLES.get(session.get("role"), 0)
            if not free and not role:
                return jsonify(error="key"), 401
            if not free and role < 3 and (request.path in FULL_TO_READ or request.method == "POST" and
                                          not (role == 2 and request.path in OPERATE)):
                return jsonify(ok=False, error="role", message=tr("Your user is not allowed to do that.")), 403
        if request.method == "POST" and request.headers.get("X-Gimel") != "1":
            return Response(tr("The X-Gimel header is missing."), 403)
        return None

    @app.after_request
    def headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        if request.path == "/api/certificate":
            # the certificate is HTML made from the log: it must not be able to run anything
            resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/")
    def beginning():
        return send_from_directory(static, "index.html")

    @app.get("/favicon.ico")
    def icon():
        return Response(status=204)

    @app.post("/api/login")
    def login():
        d = request.get_json(silent=True) or {}
        who, n_until = request.remote_addr or "", wrong.get(request.remote_addr or "", (0, 0.0))
        if time.monotonic() < n_until[1]:
            return jsonify(ok=False, message=tr("Too many wrong passwords: wait %d s.")
                           % (n_until[1] - time.monotonic() + 1)), 429
        user, given = str(d.get("user") or "").strip(), str(d.get("key", ""))
        if user:
            u = next((x for x in core.cfg.web.users if x.active and x.name.strip().lower() == user.lower()), None)
            key, role = (u.key, u.role) if u is not None else ("", "")
        else:
            key, role = core.cfg.web.key, "full"
        if hmac.compare_digest(given.encode("utf-8"), key.encode("utf-8")) and key and role in ROLES:
            wrong.pop(who, None)
            session.clear()
            session["role"] = role
            return jsonify(ok=True, role=role)
        n = n_until[0] + 1
        if len(wrong) > 2000:
            wrong.clear()
        wrong[who] = (n, time.monotonic() + (0.0 if n < 5 else min(900.0, 15.0 * 2 ** (n - 5))))
        return jsonify(ok=False, message=tr("Wrong password")), 401

    @app.get("/api/texts")
    def texts():
        return jsonify(language=language.current(), texts=language.table())

    @app.get("/api/state")
    def state():
        return jsonify(core.state())

    @app.post("/api/broadcast")
    def broadcast():
        action = str((request.get_json(silent=True) or {}).get("action", ""))
        if action == "start_up":
            good, message = core.start_up()
            return jsonify(ok=good, message=message)
        if action == "stop":
            core.stop()
        elif action == "skip":
            core.skip()
        elif action == "hold":
            core.hold()
        elif action == "replan":
            core.replan()
        else:
            return jsonify(ok=False, message=tr("unknown action")), 400
        return jsonify(ok=True, message="")

    @app.get("/api/search")
    def search():
        return jsonify(core.search(request.args.get("text", "")))

    @app.post("/api/rundown")
    def edit_rundown():
        d = request.get_json(silent=True) or {}
        action, path = str(d.get("action", "")), str(d.get("path", ""))
        if action == "request":
            good, message = core.request(path, str(d.get("where", "next")), str(d.get("before", "")))
            return jsonify(ok=good, message=message)
        if action == "move":
            core.playout.move(path, 1 if d.get("step") == 1 else -1)
        elif action == "remove":
            core.playout.remove(path)
        else:
            return jsonify(ok=False, message=tr("unknown action")), 400
        return jsonify(ok=True, message="")

    @app.get("/api/config")
    def read_config():
        d = hide(core.config_dict())
        new = lambda category: config_module.to_dict(config_module.new(category))
        return jsonify(config=d, schema=translated(), templates_cue=TEMPLATES_CUE,
                       outputs=core.outputs(), inputs=core.inputs(), days=list(language.short_days()),
                       new={"slot": new(config_module.Slot),
                            "block": new(config_module.AdBlock),
                            "event": new(config_module.Event),
                            "cue_target": new(config_module.CueTarget),
                            "icecast": new(config_module.Icecast),
                            "recording": new(config_module.Recording),
                            "user": new(config_module.User),
                            "window": new(config_module.LocalWindow)},
                       clocks=sorted(core.music.clocks))

    @app.post("/api/config")
    def save_config():
        d = request.get_json(silent=True)
        if not isinstance(d, dict):
            return jsonify(ok=False, message=tr("unreadable configuration")), 400
        unhide(d, core.config_dict())
        try:
            notice = core.save_config_dict(d)
        except Exception as e:
            return jsonify(ok=False, message=str(e)), 400
        return jsonify(ok=True, message=notice)

    @app.get("/api/outputs")
    def outputs():
        refresh = request.args.get("refresh") == "1"
        return jsonify(outputs=core.refresh_outputs() if refresh else core.outputs())

    @app.get("/api/browse")
    def explore():
        return jsonify(core.explore(request.args.get("path", ""), request.args.get("show_all") == "1"))

    @app.get("/api/source")
    def source():
        return jsonify(core.summary(request.args.get("path", "")))

    @app.post("/api/signals/auto")
    def signals_auto():
        folder = str((request.get_json(silent=True) or {}).get("folder", ""))
        return jsonify(files=core.autosignals(folder))

    @app.get("/api/log")
    def broadcast_log():
        days = core.broadcast_log.days()
        date = request.args.get("date") or (days[0] if days else "")
        return jsonify(days=days, date=date, rows=core.broadcast_log.read(date) if date else [])

    @app.get("/locutor")                  # its address up to 1.3
    @app.get("/presenter")
    def presenter():
        return send_from_directory(static, "presenter.html")

    # ---- aux lists, cart wall and preview (live operation: applied at once)
    @app.get("/api/aux")
    def aux_state():
        try:
            version = int(request.args.get("v", "-1"))
        except ValueError:
            version = -1
        return jsonify(core.aux.state(version))

    @app.post("/api/aux")
    def aux_action():
        good, message = core.aux.action(request.get_json(silent=True) or {})
        return jsonify(ok=good, message=message)

    @app.post("/api/intro")
    def intro():
        d = request.get_json(silent=True) or {}
        if d.get("preview"):
            good, message = core.mark_preview_intro()
        else:
            good, message = core.mark_intro(str(d.get("path") or ""), d.get("seconds"))
        return jsonify(ok=good, message=message)

    @app.get("/api/recordings")
    def recordings():
        return jsonify(core.recordings.state())

    @app.get("/api/prerecord")
    def prerecord_state_api():
        return jsonify(core.prerecord_state())

    @app.post("/api/prerecord")
    def prerecord():
        d = request.get_json(silent=True) or {}
        if d.get("cancel"):
            core.cancel_prerecord()
            return jsonify(ok=True, message="")
        good, message = core.prerecord(d)
        return jsonify(ok=good, message=message)

    @app.post("/api/log-import")
    def rundown():
        d = request.get_json(silent=True) or {}
        try:
            text = core.import_log(str(d.get("file", "")), str(d.get("target", "")),
                                   "ads" if d.get("kind") == "ads" else "music",
                                   str(d.get("date") or ""), str(d.get("audios") or ""))
        except Exception as e:
            return jsonify(ok=False, message=str(e))
        return jsonify(ok=True, message=text)

    @app.get("/api/certificate")
    def certificate():
        a = request.args
        try:
            page = core.certificate(a.get("begin", ""), a.get("until", ""), a.get("filter_text", ""))
        except ValueError:
            return Response(tr("Unreadable dates."), 400, mimetype="text/plain; charset=utf-8")
        return Response(page, mimetype="text/html; charset=utf-8")

    @app.post("/api/cue/test")
    def cue_test():
        d = request.get_json(silent=True) or {}
        try:
            target = config_module.from_dict(config_module.CueTarget, d.get("target") or {})
        except Exception as e:
            return jsonify(result="ERROR: %s" % e)
        return jsonify(result=core.test_cue(target, str(d.get("event", "beginning"))))

    return app


class WebServer:
    """The panel, served from a separate thread."""

    def __init__(self, core):
        self.core = core
        self._srv = None
        self.url = ""
        self.error = ""

    def start(self) -> bool:
        from werkzeug.serving import make_server
        w = self.core.cfg.web
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        try:
            self._srv = make_server(w.host, int(w.port), create_app(self.core), threaded=True)
        except Exception as e:
            self.error = tr("Could not open the web panel on %s:%s: %s") % (w.host, w.port, e)
            return False
        threading.Thread(target=self._srv.serve_forever, daemon=True, name="web").start()
        visible = "127.0.0.1" if w.host in ("0.0.0.0", "") else w.host
        self.url = "http://%s:%d/" % (visible, int(w.port))
        return True

    def stop(self) -> None:
        if self._srv is not None:
            try:
                self._srv.shutdown()
            except Exception:
                pass
            self._srv = None
