#!/usr/bin/env python3
"""
gallery_server.py — Flask server for the current photobooth session.

Bound to 127.0.0.1:8081; nginx proxies /photobooth/ to it. The daemon writes
the current session to /var/lib/cyberdeck-photobooth/session/current.txt on
every capture, so restarting either service does not lose the "photos ready"
state — the gallery just re-reads the manifest.

Routes:
    /                    → the download page (vertical stack of 3 photos)
    /shot/<name>         → serve one JPEG inline
    /strip.jpg           → serve the composited strip as an attachment
    /all.zip             → serve strip + individual shots as an attachment
    /health              → 200 OK, for the installer's self-check
"""

import io
import os
import zipfile
from pathlib import Path

from flask import Flask, abort, render_template, send_file


SESSION_FILE = Path(os.environ.get(
    "SESSION_FILE", "/var/lib/cyberdeck-photobooth/session/current.txt"))

app = Flask(__name__)


def _read_session():
    """Return {"id","strip","shots"} or None if no session has run yet."""
    if not SESSION_FILE.exists():
        return None
    try:
        lines = [ln.strip() for ln in SESSION_FILE.read_text().splitlines()
                 if ln.strip()]
    except OSError:
        return None
    if len(lines) < 2:
        return None
    sid, strip, *shots = lines
    strip_p = Path(strip)
    shot_ps = [Path(s) for s in shots]
    # Sanity: only return a session where every file still exists.
    if not strip_p.exists() or not all(p.exists() for p in shot_ps):
        return None
    return {"id": sid, "strip": strip_p, "shots": shot_ps}


@app.route("/")
def index():
    return render_template("gallery.html", session=_read_session())


@app.route("/shot/<path:name>")
def shot(name):
    s = _read_session()
    if not s:
        abort(404)
    for p in s["shots"]:
        if p.name == name:
            return send_file(p, mimetype="image/jpeg")
    abort(404)


@app.route("/strip.jpg")
def strip():
    s = _read_session()
    if not s:
        abort(404)
    return send_file(
        s["strip"], mimetype="image/jpeg", as_attachment=True,
        download_name="photobooth_%s_strip.jpg" % s["id"])


@app.route("/all.zip")
def zip_all():
    s = _read_session()
    if not s:
        abort(404)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(s["strip"], arcname=s["strip"].name)
        for p in s["shots"]:
            z.write(p, arcname=p.name)
    buf.seek(0)
    return send_file(
        buf, mimetype="application/zip", as_attachment=True,
        download_name="photobooth_%s.zip" % s["id"])


@app.route("/health")
def health():
    return "ok", 200


if __name__ == "__main__":
    # 127.0.0.1 only — never bind on the AP interface. nginx does the
    # proxying and adds the captive-portal redirect logic.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8081")))
