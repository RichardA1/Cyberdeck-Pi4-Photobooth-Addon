#!/usr/bin/env python3
"""
photobooth_daemon.py — Cyberdeck photobooth service.

Runs as root under systemd. Owns the Pi Camera and (while active) the TFT
framebuffer. Triggered by MQTT messages published by the AUX button hook —
GPIO 22 itself is owned by cyberdeck-panel.service and MUST NOT be opened here
or gpiozero will raise 'GPIO busy'.

State machine (linear, no timers except within a session):

    IDLE                 waiting for a "trigger" message
      |  trigger
      v
    SESSION (blocking):
        for shot in 1..NUM_SHOTS:
            COUNTDOWN     3-2-1 overlay on TFT
            CAPTURE       flash frame + camera shutter
            REVIEW        just-taken photo shown briefly on TFT
        STRIP             composite the shots into a vertical JPEG
        publish current session; drop the web-redirect flag
        QR                WiFi + gallery URL QR shown on TFT
      |  trigger (next AUX press)
      v
    IDLE                 release the screen; panel resumes

Screen ownership is signalled to the panel daemon by a lock file at
/run/cyberdeck-pi4/photobooth.active — the daemon's refresh loop skips
its redraw while that file exists (see scripts/patch-panel-daemon.sh).
That lets the backlight, AP and shutdown buttons keep working through
the whole photobooth session without any of them stomping the screen.
"""

import io
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Queue, Empty

# picamera2 is imported lazily so the daemon still starts (and this file
# still imports) on machines without a camera — useful for dev.
try:
    from picamera2 import Picamera2  # type: ignore
    HAVE_CAMERA = True
except Exception:                                          # pragma: no cover
    Picamera2 = None                                       # type: ignore
    HAVE_CAMERA = False

import paho.mqtt.client as mqtt

# Reuse the base project's framebuffer packer. The panel daemon owns the
# refresh loop; we own the pixels when the lock file is present.
sys.path.insert(0, "/opt/cyberdeck-pi4/tft")
try:
    import cyberdeck_panel as panel                        # type: ignore
except Exception:                                          # pragma: no cover
    panel = None                                           # type: ignore

import screens


# --------------------------------------------------------------------------
# configuration — same KEY=value flavour as tft.conf
# --------------------------------------------------------------------------
CONF_PATH = os.environ.get(
    "PHOTOBOOTH_CONF", "/etc/cyberdeck-pi4/photobooth.conf")


def load_conf(path=CONF_PATH):
    """Parse a KEY=value config. '#' is a comment only when it starts the
    line — inline '#' is preserved so values like STRIP_BG=#ffffff or a
    password containing '#' aren't silently truncated."""
    conf = {}
    try:
        with open(path) as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return conf


_CONF = load_conf()


def cfg(key, default):
    return os.environ.get(key, _CONF.get(key, default))


PHOTO_DIR      = Path(cfg("PHOTO_DIR",   "/var/lib/cyberdeck-photobooth/photos"))
STRIP_DIR      = Path(cfg("STRIP_DIR",   "/var/lib/cyberdeck-photobooth/strips"))
SESSION_DIR    = Path(cfg("SESSION_DIR", "/var/lib/cyberdeck-photobooth/session"))

LOCK_FILE      = Path(cfg("LOCK_FILE",       "/run/cyberdeck-pi4/photobooth.active"))
WEB_FLAG       = Path(cfg("WEB_ACTIVE_FLAG", "/var/www/html/.photobooth_active"))

NUM_SHOTS      = int(cfg("NUM_SHOTS", "3"))
COUNTDOWN_FROM = int(cfg("COUNTDOWN_FROM", "3"))
REVIEW_SEC     = float(cfg("REVIEW_SEC", "1.5"))
INTER_SHOT_SEC = float(cfg("INTER_SHOT_SEC", "0.7"))
FLASH_MS       = int(cfg("FLASH_MS", "120"))
STILL_SIZE     = tuple(int(x) for x in cfg("STILL_SIZE", "2028x1520").split("x"))

STRIP_WIDTH    = int(cfg("STRIP_WIDTH",  "900"))
STRIP_MARGIN   = int(cfg("STRIP_MARGIN", "24"))
STRIP_BG_HEX   = cfg("STRIP_BG", "#ffffff")

MQTT_HOST       = cfg("MQTT_HOST", "127.0.0.1")
MQTT_PORT       = int(cfg("MQTT_PORT", "1883"))
MQTT_CMD_TOPIC  = cfg("MQTT_CMD_TOPIC",   "cyberdeck/photobooth/cmd")
MQTT_STATE_TOPIC = cfg("MQTT_STATE_TOPIC", "cyberdeck/photobooth/state")

AP_HOSTAPD_CONF = cfg("AP_HOSTAPD_CONF", "/etc/hostapd/hostapd.conf")
AP_IP           = cfg("AP_IP", "192.168.4.1")
GALLERY_PATH    = cfg("GALLERY_PATH", "/photobooth/")

logging.basicConfig(
    level=logging.INFO, stream=sys.stdout,
    format="%(asctime)s [photobooth] %(levelname)s: %(message)s")
log = logging.getLogger("photobooth")


# --------------------------------------------------------------------------
# tiny helpers
# --------------------------------------------------------------------------
_state = "IDLE"
_state_lock = threading.Lock()
_cmds: "Queue[str]" = Queue()
_shutdown = threading.Event()


def set_state(new, client=None):
    global _state
    with _state_lock:
        _state = new
    log.info("state -> %s", new)
    if client is not None:
        try:
            client.publish(MQTT_STATE_TOPIC, new, retain=True)
        except Exception:
            log.debug("state publish failed", exc_info=True)


def acquire_screen():
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOCK_FILE.touch()


def release_screen():
    try:
        LOCK_FILE.unlink()
    except FileNotFoundError:
        pass


def acquire_web_redirect():
    WEB_FLAG.parent.mkdir(parents=True, exist_ok=True)
    WEB_FLAG.touch()


def release_web_redirect():
    try:
        WEB_FLAG.unlink()
    except FileNotFoundError:
        pass


def show(img):
    """Push a PIL image to the TFT via the panel's packer."""
    if panel is None:
        log.debug("no panel module — skipping show()")
        return
    try:
        panel.show(img)
    except Exception:
        log.exception("framebuffer write failed")


def wifi_credentials():
    """Read the AP's SSID and passphrase from hostapd.conf, so the QR always
    matches what the deck is actually broadcasting."""
    ssid, psk = "Cyberdeck Pi4", ""
    try:
        with open(AP_HOSTAPD_CONF) as f:
            for line in f:
                line = line.strip()
                if line.startswith("ssid="):
                    ssid = line.split("=", 1)[1].strip()
                elif line.startswith("wpa_passphrase="):
                    psk = line.split("=", 1)[1].strip()
    except OSError:
        log.warning("could not read %s — using defaults", AP_HOSTAPD_CONF)
    return ssid, psk


def wifi_qr_string(ssid, psk, hidden=False):
    """Standard WIFI: URI understood by iOS 11+ / Android / Windows 10+ camera."""
    def esc(s):
        return (s.replace("\\", "\\\\")
                 .replace(";", "\\;")
                 .replace(",", "\\,")
                 .replace(":", "\\:")
                 .replace('"', '\\"'))
    if psk:
        return "WIFI:T:WPA;S:%s;P:%s;H:%s;;" % (
            esc(ssid), esc(psk), "true" if hidden else "false")
    return "WIFI:T:nopass;S:%s;;" % esc(ssid)


# --------------------------------------------------------------------------
# camera
# --------------------------------------------------------------------------
class Camera:
    """Thin wrapper. On a machine without picamera2 (dev laptop, CI), capture
    writes a solid-colour placeholder so the rest of the pipeline still runs."""

    def __init__(self):
        self.cam = None
        if not HAVE_CAMERA:
            log.warning("picamera2 not available — placeholder mode")
            return
        try:
            self.cam = Picamera2()
            still = self.cam.create_still_configuration(main={"size": STILL_SIZE})
            self.cam.configure(still)
            self.cam.start()
            time.sleep(1.0)                     # AWB / AGC warmup
            log.info("camera ready (%dx%d)", *STILL_SIZE)
        except Exception:
            log.exception("camera init failed — placeholder mode")
            self.cam = None

    def capture(self, out_path: Path):
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if self.cam is None:
            from PIL import Image
            Image.new("RGB", STILL_SIZE, (30, 30, 100)).save(
                out_path, "JPEG", quality=90)
            return
        self.cam.capture_file(str(out_path))

    def close(self):
        if self.cam is not None:
            try:
                self.cam.stop()
            except Exception:
                pass


# --------------------------------------------------------------------------
# capture session
# --------------------------------------------------------------------------
def _hex_to_rgb(h, default=(255, 255, 255)):
    """Accept '#ffffff', 'ffffff', 'FFFFFF', or empty/None → default.

    Historically this crashed on empty strings because an older version of
    load_conf() treated '#' as an inline comment marker, so 'STRIP_BG=#ffffff'
    arrived here as ''. The parser is fixed, but keep the tolerance here too:
    env-var overrides, typos, and future config drift can all still produce
    junk, and a photobooth strip with a fallback white background is much
    better UX than a full session failing on the composite step."""
    if not h:
        return default
    h = h.strip().lstrip("#")
    if len(h) != 6:
        return default
    try:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
    except ValueError:
        return default


def capture_session(cam: Camera, client):
    session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    log.info("session %s starting (%d shots)", session_id, NUM_SHOTS)
    shots = []

    for i in range(1, NUM_SHOTS + 1):
        # -- countdown ------------------------------------------------
        set_state("COUNTDOWN", client)
        for n in range(COUNTDOWN_FROM, 0, -1):
            show(screens.countdown(str(n), i, NUM_SHOTS))
            time.sleep(1.0)
        show(screens.countdown("SMILE!", i, NUM_SHOTS, big=False))
        time.sleep(0.35)

        # -- flash + capture ------------------------------------------
        set_state("CAPTURE", client)
        show(screens.flash())
        photo = PHOTO_DIR / ("%s_shot%d.jpg" % (session_id, i))
        # Fire the capture. picamera2 saves synchronously; on the Pi 4 with
        # STILL_SIZE (2028x1520) it takes ~250-400 ms. The flash frame is
        # already on screen; we hold it until capture returns.
        cam.capture(photo)
        shots.append(photo)
        # briefly linger on the flash so the shutter feels like a shutter
        time.sleep(FLASH_MS / 1000.0)

        # -- review ---------------------------------------------------
        set_state("REVIEW", client)
        show(screens.review(photo))
        time.sleep(REVIEW_SEC)
        if i < NUM_SHOTS:
            time.sleep(INTER_SHOT_SEC)

    # -- composite the strip ---------------------------------------------
    set_state("STRIP", client)
    strip_path = STRIP_DIR / ("%s_strip.jpg" % session_id)
    screens.make_strip(
        shots, strip_path,
        target_w=STRIP_WIDTH, margin=STRIP_MARGIN,
        bg=_hex_to_rgb(STRIP_BG_HEX),
    )
    log.info("strip saved: %s", strip_path)

    # -- publish the session so the gallery can pick it up ---------------
    manifest = SESSION_DIR / "current.txt"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text("\n".join(
        [session_id, str(strip_path)] + [str(p) for p in shots]) + "\n")

    # -- QR --------------------------------------------------------------
    ssid, psk = wifi_credentials()
    payload = wifi_qr_string(ssid, psk)
    url = "http://%s%s" % (AP_IP, GALLERY_PATH)
    show(screens.qr_screen(payload, ssid, psk, url))
    acquire_web_redirect()                       # nginx now bounces / to /photobooth/
    set_state("QR", client)


# --------------------------------------------------------------------------
# main loop — one command in, one action out
# --------------------------------------------------------------------------
def wait_for_trigger():
    """Block until we get a 'trigger', or a shutdown signal."""
    while not _shutdown.is_set():
        try:
            cmd = _cmds.get(timeout=0.25)
        except Empty:
            continue
        if cmd == "trigger":
            return True
        # any other command (reserved for future: 'cancel', etc.) is ignored
    return False


def main_loop(cam, client):
    set_state("IDLE", client)
    while not _shutdown.is_set():
        if not wait_for_trigger():
            return

        acquire_screen()
        try:
            capture_session(cam, client)         # ends in QR state
            # Stay in QR until the next trigger. AUX presses during
            # countdown/capture are swallowed here — a partial re-trigger
            # would corrupt the session.
            wait_for_trigger()
        except Exception:
            log.exception("session failed")
            try:
                show(screens.error("SESSION FAILED"))
            except Exception:
                pass
            time.sleep(3.0)
        finally:
            release_web_redirect()
            release_screen()
            set_state("IDLE", client)


# --------------------------------------------------------------------------
# MQTT plumbing
# --------------------------------------------------------------------------
def build_mqtt():
    # VERSION1 keeps the old callback signatures (on_connect(c, u, f, rc),
    # on_message(c, u, msg)) — passing it explicitly silences the
    # deprecation warning without rewriting the callbacks.
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION1,
        client_id="cyberdeck-photobooth",
        clean_session=True,
    )

    def on_connect(c, _u, _f, rc):
        log.info("mqtt connected rc=%s", rc)
        c.subscribe(MQTT_CMD_TOPIC, qos=1)

    def on_message(_c, _u, msg):
        cmd = msg.payload.decode("utf-8", "ignore").strip().lower()
        log.info("mqtt <- %s: %s", msg.topic, cmd)
        _cmds.put(cmd)

    client.on_connect = on_connect
    client.on_message = on_message
    client.will_set(MQTT_STATE_TOPIC, "OFFLINE", retain=True)
    client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    client.loop_start()
    return client


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------
def _set_web_readable(*dirs):
    """Give www-data read access to photos so nginx can serve them without a
    proxy hop if you prefer that route. Best-effort — logs on failure."""
    for d in dirs:
        try:
            subprocess.check_call(["chgrp", "-R", "www-data", str(d)])
            os.chmod(d, 0o2775)
        except Exception:
            log.debug("chgrp/chmod on %s failed", d, exc_info=True)


def main():
    for p in (PHOTO_DIR, STRIP_DIR, SESSION_DIR):
        p.mkdir(parents=True, exist_ok=True)
    _set_web_readable(PHOTO_DIR, STRIP_DIR)

    # Clear any stale lock/flag from a previous crash so a fresh start
    # doesn't leave the panel frozen or the web redirect stuck on.
    release_screen()
    release_web_redirect()

    def _term(signum, _frame):
        log.info("signal %s — shutting down", signum)
        _shutdown.set()
        _cmds.put("__stop__")                    # unblock wait_for_trigger

    signal.signal(signal.SIGTERM, _term)
    signal.signal(signal.SIGINT,  _term)

    client = build_mqtt()
    cam = Camera()
    try:
        main_loop(cam, client)
    finally:
        cam.close()
        try:
            client.publish(MQTT_STATE_TOPIC, "OFFLINE", retain=True)
        except Exception:
            pass
        client.loop_stop()
        release_web_redirect()
        release_screen()
        log.info("stopped")


if __name__ == "__main__":
    main()
