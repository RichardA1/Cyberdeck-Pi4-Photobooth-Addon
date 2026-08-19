#!/usr/bin/env python3
"""
gallery_server.py — Flask server for the current photobooth session.

Bound to 127.0.0.1:8088; nginx proxies /photobooth/ to it. The daemon writes
the current session to /var/lib/cyberdeck-photobooth/session/current.txt on
every capture, so restarting either service does not lose the "photos ready"
state — the gallery just re-reads the manifest.

Port choice: 8081 is already used by a Python service in the base cyberdeck-pi4
stack (looked like the dashboard's stats API), so we sit on 8088 instead.
Verify with `sudo ss -tlnp | grep :8088` — should be only python3 for this
service.

Routes:
    /                        → the download page (vertical stack of 3 photos)
    /shot/<name>[?frame=X]   → serve one JPEG inline (optionally framed)
    /strip.jpg[?frame=X]     → serve the composited strip (optionally framed)
    /all.zip[?shot_frame=X&strip_frame=Y]  → strip + shots as a ZIP
    /frames                  → JSON list of available frames per kind
    /health                  → 200 OK, for the installer's self-check

Frames (see framer.py) are looked up in /var/lib/cyberdeck-photobooth/frames/
and applied on demand. Original JPEGs on disk are never modified.
"""

import io
import os
import zipfile
from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_file
from werkzeug.middleware.proxy_fix import ProxyFix

import framer


SESSION_FILE = Path(os.environ.get(
    "SESSION_FILE", "/var/lib/cyberdeck-photobooth/session/current.txt"))

app = Flask(__name__)

# Honour X-Forwarded-* from nginx (running on the same host, so we can trust
# the header at face value — no external hop). Without x_prefix, Flask's
# url_for() emits /shot/foo.jpg instead of /photobooth/shot/foo.jpg, and the
# browser 404s because nginx routes un-prefixed paths to the base dashboard.
# The nginx snippet sets X-Forwarded-Prefix: /photobooth to make this work.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)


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


def _send_or_frame(source_path, kind, frame_name, *, as_attachment=False,
                   download_name=None):
    """Serve source_path either raw (if frame_name is empty/'none') or with
    the named frame composited over it. Handles the common send_file arg
    shape for both branches so the routes stay readable."""
    framed = framer.render(source_path, kind, frame_name)
    if framed is None:
        return send_file(
            source_path, mimetype="image/jpeg",
            as_attachment=as_attachment,
            download_name=download_name or source_path.name)
    return send_file(
        io.BytesIO(framed), mimetype="image/jpeg",
        as_attachment=as_attachment,
        download_name=download_name or source_path.name)


@app.route("/")
def index():
    return render_template("gallery.html", session=_read_session())


@app.route("/shot/<path:name>")
def shot(name):
    s = _read_session()
    if not s:
        abort(404)
    frame_name = request.args.get("frame", "")
    for p in s["shots"]:
        if p.name == name:
            return _send_or_frame(p, "shot", frame_name)
    abort(404)


@app.route("/strip.jpg")
def strip():
    s = _read_session()
    if not s:
        abort(404)
    frame_name = request.args.get("frame", "")
    return _send_or_frame(
        s["strip"], "strip", frame_name,
        as_attachment=True,
        download_name="photobooth_%s_strip.jpg" % s["id"])


@app.route("/all.zip")
def zip_all():
    s = _read_session()
    if not s:
        abort(404)
    shot_frame  = request.args.get("shot_frame",  "")
    strip_frame = request.args.get("strip_frame", "")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        framed = framer.render(s["strip"], "strip", strip_frame)
        if framed is None:
            z.write(s["strip"], arcname=s["strip"].name)
        else:
            z.writestr(s["strip"].name, framed)
        for p in s["shots"]:
            framed = framer.render(p, "shot", shot_frame)
            if framed is None:
                z.write(p, arcname=p.name)
            else:
                z.writestr(p.name, framed)
    buf.seek(0)
    return send_file(
        buf, mimetype="application/zip", as_attachment=True,
        download_name="photobooth_%s.zip" % s["id"])


@app.route("/frames")
def frames():
    """Enumerate available frames per kind. Empty lists are valid — the
    picker in gallery.html hides itself when both kinds are empty."""
    return jsonify({
        "shot":  framer.list_frames("shot"),
        "strip": framer.list_frames("strip"),
    })


@app.route("/health")
def health():
    return "ok", 200


if __name__ == "__main__":
    # 127.0.0.1 only — never bind on the AP interface. nginx does the
    # proxying and adds the captive-portal redirect logic.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8088")))
