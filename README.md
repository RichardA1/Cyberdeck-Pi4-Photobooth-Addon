# Cyberdeck Pi4 — Photobooth Addon

Photobooth mode for the Cyberdeck Pi4: the AUX button (GPIO 22) fires a
three-shot session on the Pi Camera v2, the shots are composited into a
vertical strip, and the TFT shows a QR code that joins the deck's WiFi AP
and lands guests on the download page.

```
┌──────────────────────────────────────────────────────────┐
│  IDLE                                                    │
│      status panel; AUX button = "UNASSIGNED"             │
│  ↓  press AUX (GPIO 22)                                  │
│  COUNTDOWN → CAPTURE → REVIEW    (x3, 3s each)           │
│  STRIP                                                   │
│      compose 3 shots into a vertical JPEG                │
│  ↓                                                       │
│  QR                                                      │
│      TFT: WiFi-join QR + SSID / password / URL           │
│      nginx: 302 / → /photobooth/  (dashboard shelved)    │
│  ↓  press AUX again                                      │
│  IDLE                                                    │
│      panel resumes; dashboard is / again                 │
└──────────────────────────────────────────────────────────┘
```

This is an **addon** to two existing repos:

- **cyberdeck-pi4** (base): hostapd + dnsmasq + mosquitto + nginx AP.
- **Cyberdeck-Pi4-TFT-Status-Panel-Control-Buttons**: the 320×240 status
  panel and the four hardware buttons on GPIO 17 / 22 / 23 / 27.

Both must be installed and working before this addon goes on. This project
never opens GPIO 22 directly — the panel daemon owns it — and it never edits
the base nginx config beyond adding a single `include` line.

---

## 1. Hardware

| Function                | Pin / Bus              | Owner                                |
|-------------------------|------------------------|--------------------------------------|
| Trigger button          | GPIO 22 (BCM)          | `cyberdeck-panel.service` (via hook) |
| TFT display             | SPI + backlight GPIO 18 | `cyberdeck-panel` and this addon    |
| Camera                  | CSI ribbon             | this addon (`picamera2`)             |
| Backlight / AP / Shutdown | GPIO 27 / 23 / 17    | `cyberdeck-panel` (unchanged)        |

No new pins are claimed. The camera hooks up to the Pi 4's CSI connector
with the ribbon's silver contacts facing the HDMI port, same as any other
Pi Cam v2 build.

---

## 2. Software architecture

Three processes, all already running or added here:

```
   ┌────────────────────────────┐        ┌────────────────────────────┐
   │ cyberdeck-panel.service    │        │ cyberdeck-photobooth       │
   │                            │        │  .service                  │
   │ owns GPIO 17/22/23/27      │        │ owns Pi Camera             │
   │ owns /dev/fb0 (when idle)  │        │ owns /dev/fb0 (when active)│
   │                            │        │                            │
   │  AUX press ─┐              │        │           ┌──── MQTT ──────┤
   └──────────────│─────────────┘        └───────────│────────────────┘
                  │                                  │
                  ▼                                  ▲
   /etc/cyberdeck-pi4/button-aux.sh ──── mosquitto_pub trigger
                                                     │
   ┌─────────────────────────────────────────────────┴──┐
   │ cyberdeck-photobooth-gallery.service (Flask 8081)  │
   │ served by nginx at /photobooth/                    │
   └────────────────────────────────────────────────────┘
```

Three things worth understanding before reading the code.

### 2.1 GPIO 22 is never opened by this addon

The base panel daemon opens GPIO 22 at boot with `gpiozero.Button`. A second
opener anywhere in the system produces `lgpio.error: 'GPIO busy'` and a
crash loop, so the photobooth reuses the daemon's existing AUX-hook
mechanism. GPIO 22 press → daemon runs `/etc/cyberdeck-pi4/button-aux.sh` →
one-line MQTT publish → photobooth reacts. Both "start a session" and
"dismiss the QR" send the same message; the daemon is stateful and decides.

The hook has a **30-second timeout** built into the panel daemon. The
publish returns in well under a second, so the timeout never fires — but
this is why the hook cannot itself be the state machine.

### 2.2 The framebuffer is shared, not stolen

Both services write to `/dev/fb0`. The panel daemon refreshes every
5 seconds; if the photobooth just wrote the QR, the panel will overwrite
it seconds later. The coordination is a lock file:

- Photobooth creates `/run/cyberdeck-pi4/photobooth.active` before touching
  the screen, removes it when handing back.
- Panel daemon skips `draw_panel()` while the lock exists. Backlight / AP /
  shutdown buttons still work — only the drawing pauses.

The lock-file check is a **two-line patch** to the panel daemon
(`scripts/patch-panel-daemon.sh`). It's applied by the installer,
idempotent, and comes with an auto-rollback if the patched file fails to
compile.

Alternatives considered:

- **Stop the panel service while photobooth runs.** Rejected: shutdown /
  backlight / low-power buttons stop working mid-session, which is exactly
  when you don't want the deck to go dark.
- **Have the photobooth continuously overwrite the screen at 1 Hz.**
  Rejected: flickers every panel refresh, wastes CPU.
- **Move the framebuffer render behind an lock inside `panel.show()`.**
  More invasive and the coordination still needs a signal from outside.

### 2.3 The AP homepage redirect is one nginx `if`

Nginx's `if` directive is famously fragile, but the case here is on the
[safe list](https://www.nginx.com/resources/wiki/start/topics/depth/ifisevil/):
`if (-f …) { return …; }` inside a `location =` block. The base config
has a catch-all `location /`; adding `location = /` is a more-specific
exact match, so nginx prefers it for exactly the root URL and only for
that one URL.

```nginx
location = / {
    if (-f /var/www/html/.photobooth_active) {
        return 302 /photobooth/;
    }
    try_files /index.html =404;
}
```

The photobooth touches that flag file when the QR appears and unlinks it
when the session ends. Every captive-portal probe location in the base
config (`/generate_204`, `/hotspot-detect.html`, etc.) already 302s to
`http://192.168.4.1/` — which now bounces to `/photobooth/`. So a phone
joining the WiFi via the QR gets the download page in the captive-portal
popup, no typing required.

---

## 3. State machine (in `photobooth_daemon.py`)

```
IDLE                                           .active flag: absent
  ↓  MQTT: trigger
                       ← acquire /run/cyberdeck-pi4/photobooth.active
  COUNTDOWN (3s per shot)                       panel yields the framebuffer
  CAPTURE  (flash frame + shutter)
  REVIEW   (1.5 s)
  ↳ repeat 3x
  STRIP   (composite the JPEGs)
                       ← touch /var/www/html/.photobooth_active
  QR      (WiFi + URL shown on TFT)
  ↓  MQTT: trigger
                       ← unlink both flags
IDLE
```

Only one MQTT command is defined today (`trigger`). Anything else is
ignored — leaving room for a future `cancel` or `reprint` from the web UI
without a protocol version bump.

Trigger events are put on a `queue.Queue` in the on-message callback and
consumed by the main loop. Triggers received *during* countdown / capture
are held in the queue and processed when we reach the QR state — a
double-press won't corrupt a session in progress, and won't get lost
either.

---

## 4. Installation

The deck already has the base stack and the TFT panel addon installed:

```bash
systemctl is-active hostapd dnsmasq mosquitto nginx cyberdeck-panel
# all: active
```

Add this repo and run the installer:

```bash
git clone <this-repo-url> ~/cyberdeck-photobooth
cd ~/cyberdeck-photobooth
sudo ./scripts/install-photobooth.sh
```

The installer, in order:

1. `apt install` the Python and font packages (idempotent).
2. Copies `photobooth_daemon.py`, `screens.py`, `gallery_server.py` and
   the Jinja template to `/opt/cyberdeck-photobooth/`.
3. Drops `/etc/cyberdeck-pi4/photobooth.conf` — **never overwritten on
   re-run**, so your tunings survive upgrades.
4. Installs the AUX hook at `/etc/cyberdeck-pi4/button-aux.sh`. If a
   pre-existing hook is present it's backed up to `…bak.pre-photobooth`.
5. Creates `/var/lib/cyberdeck-photobooth/{photos,strips,session}`
   with group `www-data` and mode `2775` so the gallery service (running
   as `www-data`) can read the JPEGs.
6. Installs the two systemd units.
7. Installs the nginx snippet and adds a single `include` line to
   `/etc/nginx/sites-enabled/cyberdeck` (backed up first, `nginx -t`ed
   before reload).
8. **Patches** the panel daemon to honour the screen lock file.
   Auto-rolls back if the patched file fails to compile.
9. Enables + starts both services.

Verify:

```bash
sudo ./scripts/install-photobooth.sh --check
```

Expected output — every line `[ok]`:

```
==> self-check
    [ok] config: /etc/cyberdeck-pi4/photobooth.conf
    [ok] aux hook installed and executable
    [ok] nginx snippet: /etc/nginx/snippets/cyberdeck-photobooth.conf
    [ok] nginx site includes snippet
    [ok] panel daemon patched for screen coordination
    [ok] cyberdeck-photobooth.service active
    [ok] cyberdeck-photobooth-gallery.service active
    [ok] gallery health endpoint reachable
==> self-check passed
```

---

## 5. Configuration

`/etc/cyberdeck-pi4/photobooth.conf` — same KEY=value flavour as `tft.conf`.
Env vars of the same name override entries in the file, so you can iterate
without editing:

```bash
sudo systemctl stop cyberdeck-photobooth
sudo NUM_SHOTS=1 REVIEW_SEC=0.5 python3 /opt/cyberdeck-photobooth/photobooth_daemon.py
```

The keys most people change:

| Key              | Default        | Notes                                                    |
|------------------|----------------|----------------------------------------------------------|
| `NUM_SHOTS`      | 3              | You can go to 2 or 4 — the strip layout scales.          |
| `COUNTDOWN_FROM` | 3              | Whole seconds only.                                      |
| `REVIEW_SEC`     | 1.5            | Time the just-shot photo stays on the TFT.               |
| `STILL_SIZE`     | 2028x1520      | Pi Cam v2 binned mode. Full 8 MP is 3280x2464.           |
| `STRIP_WIDTH`    | 900            | Width of each photo in the strip JPEG.                   |
| `STRIP_BG`       | `#ffffff`      | Hex; try `#0a0e27` for a matching dark strip.            |

Same conventions from the base project apply: quote multi-word values,
no shell expansion.

---

## 6. Test procedure

### 6.1 Off-device screen preview

The `screens` module has a `__main__` that dumps every state to
`/tmp/photobooth-screens/*.png`. Works anywhere Pillow is installed:

```bash
cd src
python3 screens.py
xdg-open /tmp/photobooth-screens/qr.png
```

**Pass:** five PNGs — `countdown_3.png`, `countdown_smile.png`, `flash.png`,
`qr.png`, `error.png` — each 320×240. QR should be scannable by a phone
camera app. If your camera does not offer to join a WiFi network, the QR
lib is fine but your OS is older than iOS 11 / Android 10.

### 6.2 Trigger the daemon from the command line

Skips the button entirely. The AUX hook is the same one-liner, so if this
works, the button will work.

```bash
mosquitto_pub -h 127.0.0.1 -t cyberdeck/photobooth/cmd -m trigger
```

Watch it:

```bash
journalctl -u cyberdeck-photobooth -f
```

**Pass:** log shows `state -> COUNTDOWN`, TFT shows a big cyan 3-2-1,
`state -> CAPTURE`, JPEG appears under `/var/lib/cyberdeck-photobooth/photos/`,
`state -> REVIEW`, repeats 3x, then `state -> STRIP` with a strip JPEG in
`…/strips/`, then `state -> QR` with the WiFi/URL panel on the TFT.

**Fail — no capture, `picamera2` import error:** the camera package isn't
installed. `apt install python3-picamera2` and check `libcamera-hello -t 100`
works before blaming the code.

**Fail — capture works but TFT stays on the status panel:** the panel
daemon patch didn't apply, so it's overwriting the screen every 5 s.
`grep photobooth.active /opt/cyberdeck-pi4/tft/button_daemon.py` — if
empty, re-run `scripts/patch-panel-daemon.sh` and restart `cyberdeck-panel`.

### 6.3 Trigger from the button

```bash
# press GPIO 22 once  →  session starts
# press GPIO 22 again while QR is showing  →  returns to IDLE
```

**Pass:** the panel daemon logs `AUX / RUNNING → DONE` (that's the hook
running), and the photobooth daemon logs its own state transitions. A
second press during countdown is ignored (safe), but is remembered — it
gets consumed the moment the state machine reaches QR, and the session
ends normally.

### 6.4 QR chain

- Join the WiFi by pointing your phone camera at the QR. iOS 11+, Android
  10+, Windows 10+ all understand the `WIFI:` URI.
- **Pass:** the OS offers to join `Cyberdeck Pi4`; after connecting, the
  captive-portal popup lands on `/photobooth/` and shows the three photos
  stacked vertically with `Download strip` / `Download all` buttons.
- If your phone joins but doesn't pop the captive portal, browse to
  `http://192.168.4.1/` — same redirect. You should land on `/photobooth/`
  as long as the QR is still visible on the TFT.

### 6.5 Session end

Press AUX again. **Pass:**
- TFT switches back to the status panel within one refresh (~5 s).
- `http://192.168.4.1/` serves the dashboard again, not the gallery.
- `curl -sSI http://192.168.4.1/` shows `200`, not `302`.
- `/photobooth/` still shows the last session's photos — that's on purpose,
  so a slow phone can still fetch after the QR is gone.

### 6.6 Base functionality unchanged

The regressions worth double-checking after installation:

```bash
systemctl is-active hostapd dnsmasq mosquitto nginx cyberdeck-panel
# all: active

curl -sSI http://192.168.4.1/                 # dashboard (200)
curl -sSI http://192.168.4.1/mqtt             # 400 or 426 (WebSocket)
curl -sSI http://192.168.4.1/generate_204     # 302
```

Press the top button (backlight) mid-session while photobooth is showing
QR — **it should still toggle**. Same for AP off/on (GPIO 23) and the
shutdown hold (GPIO 17). Only the *drawing* is paused; the buttons all
still work.

---

## 7. Gotchas

**Do not add a second `Button(22)` anywhere in this addon.** The panel
daemon holds that pin; a second opener is `GPIO busy` and a crash loop.
The AUX hook is the only way in.

**Do not `systemctl stop cyberdeck-panel` "just for the session".** Buttons
go dead. Use the lock file.

**Do not remove the flag files by hand while a session is running.** The
daemon owns their lifecycle; a stale flag from a crash is cleared at the
next start, so a `systemctl restart cyberdeck-photobooth` is always the
right recovery.

**The QR encodes the AP's SSID and passphrase in plain text.** That's the
whole point (it's how phones auto-join), but it also means anyone who can
photograph the TFT can join the AP. If that matters, pick a stronger
passphrase — the QR handles arbitrary length fine.

**Full 8 MP stills (3280×2464) are ~1.8 s each on the Pi 4.** That
stretches a 3-shot session past 10 s of "not showing what the camera
sees". The default `STILL_SIZE=2028x1520` uses the sensor's binned mode
and captures in 250–400 ms, which is why the countdown feels responsive.

**picamera2 does not preview to the TFT here.** The old photobooth used
pygame + SDL to render `libcamera` frames on the framebuffer. That's a lot
of moving parts for a 320×240 panel that spends most of its life on the
status page. If you want a live preview during countdown, the hook is
easy: capture a low-res frame every 200 ms in the COUNTDOWN state and
`show()` it — but that's not shipped today.

**Nginx include order matters if you customise further.** The installer
inserts the `include` above the existing `location /`. Additional
`location =` blocks you add later should go *below* the include, or you
lose the exact-match precedence for `/`.

---

## 8. Files

```
cyberdeck-photobooth/
├── README.md                                    (this file)
├── src/
│   ├── photobooth_daemon.py                     capture state machine
│   ├── screens.py                               PIL rendering + strip composer
│   ├── gallery_server.py                        Flask app for /photobooth/
│   └── templates/
│       └── gallery.html                         download page
├── config/
│   ├── photobooth.conf                          tunables
│   ├── button-aux.sh                            AUX hook (one line)
│   ├── nginx-photobooth.conf                    snippet for nginx
│   ├── cyberdeck-photobooth.service             daemon unit
│   └── cyberdeck-photobooth-gallery.service     gallery unit
└── scripts/
    ├── install-photobooth.sh                    installer (idempotent)
    └── patch-panel-daemon.sh                    screen-lock patch (idempotent)
```

Runtime paths:

```
/opt/cyberdeck-photobooth/          code + template
/etc/cyberdeck-pi4/photobooth.conf  config
/etc/cyberdeck-pi4/button-aux.sh    AUX hook
/etc/nginx/snippets/cyberdeck-photobooth.conf
/etc/systemd/system/cyberdeck-photobooth{,-gallery}.service
/var/lib/cyberdeck-photobooth/photos/   individual JPEGs
/var/lib/cyberdeck-photobooth/strips/   composite JPEGs
/var/lib/cyberdeck-photobooth/session/current.txt   pointer to the current set
/var/www/html/.photobooth_active    nginx-redirect flag
/run/cyberdeck-pi4/photobooth.active   screen-lock flag
```

## 9.  Frames (optional PNG overlays)

Drop transparent PNGs into the frames directory to offer decorative overlays
on the download page. Two folders, one for individual shots and one for the
composited strip:

    /var/lib/cyberdeck-photobooth/frames/
    ├── shot/         one PNG per individual-shot overlay
    │   ├── hub-hud.png
    │   └── neon-border.png
    └── strip/        one PNG per strip overlay
        └── hub-hud.png

The picker on the download page shows a dropdown per kind. When someone
picks a frame, the shot thumbnails update live and the download buttons
serve the composited version. Selections persist per browser (localStorage),
so a returning phone sees its last choice. If no frames exist in either
folder, the picker is hidden entirely.

**Naming.** Filename minus `.png` becomes the frame's ID and display name.
`wedding-vintage.png` → "Wedding Vintage". Names must be alphanumeric plus
`-` or `_` (no spaces, no unicode) — anything else is silently skipped, so
you can drop a `README.txt` in the folder without breaking the picker.

**Sizing.** Frames are stretched to the exact photo dimensions with no
aspect preservation (that's what makes the picker "just work" regardless of
resolution). For crisp edges, design your PNG at the native output size:

- Shot frames: the camera's native aspect. With default `STILL_SIZE=2028x1520`,
  design at 2028×1520.
- Strip frames: the composited strip's dimensions. With default `STRIP_WIDTH=900`
  and `STRIP_MARGIN=24`, the strip is 948×2121.

**Ownership.** The gallery service runs as `www-data`. The frames
directories are created with `chgrp www-data` by the installer, but PNGs
you drop in later need to be at least group-readable:

    sudo install -m 0664 -g www-data my-frame.png \
        /var/lib/cyberdeck-photobooth/frames/shot/my-frame.png

No service restart needed — the picker reads the folder on every page load.

**How it works.** The originals under `/var/lib/cyberdeck-photobooth/photos/`
and `/strips/` are never modified. When a URL includes `?frame=hub-hud`,
the gallery loads the source JPEG, alpha-composites the frame PNG over it,
and returns the JPEG bytes. Results are LRU-cached in memory (64 entries,
keyed on source path + mtime + frame name), so repeat requests for the same
combination are near-free. A new capture session invalidates cache entries
for old sessions automatically because the filenames include the session
timestamp.

**Example frames.** `tools/generate-example-frames.py` produces a cyberpunk
"hub-hud" frame in both sizes. Run it anywhere Pillow is installed:

    python3 tools/generate-example-frames.py

PNGs land in `/tmp/frames3/`. Copy the ones you want to the deck as above.

## 10. Samba share (optional — drag frames from your PC)

If you'd rather drop frame PNGs by dragging them from File Explorer than by
`scp`+`chmod`, there's an optional Samba addon. It exposes the entire
photobooth data directory as a network share on the AP:

    \\192.168.4.1\photobooth   →   /var/lib/cyberdeck-photobooth/

You'll also get read/write access to `photos/` and `strips/` as a bonus,
so you can browse past captures or bulk-delete without SSHing in.

### Install

```bash
cd ~/cyberdeck-photobooth
sudo ./scripts/install-samba-share.sh
```

The script installs Samba, adds a system user `photobooth` (no shell, no
home), prompts you for a **Samba password** (this is a separate secret from
the WiFi password), writes a share config, and starts smbd. Whole thing
takes ~30 seconds.

### Connect

Any device on the Cyberdeck WiFi:

- **Windows File Explorer** — type `\\192.168.4.1\photobooth` in the
  address bar. Prompted for username (`photobooth`) and the password you
  just set. Tick "Remember my credentials" and it just works from then on.
- **macOS Finder** — ⌘K → `smb://192.168.4.1/photobooth` → same credentials.
- **Linux GNOME Files** — Ctrl+L → `smb://192.168.4.1/photobooth`.
- **Android** — needs a third-party SMB client (Solid Explorer, X-plore).
  Server: `192.168.4.1`, share: `photobooth`.

Navigate to `frames/shot/` or `frames/strip/` and drag PNGs in. No service
restart needed — the picker on the download page reads the folder on every
page load.

### Why it's safe

- **Password-protected** — even though the WiFi is already password-gated,
  a party guest who joined for photos shouldn't be able to delete strips
  or upload garbage. Two-secret model is cheap.
- **AP interface only** — auto-detected from `hostapd.conf`. Samba binds
  only there, so it's not exposed on your home LAN if you SSH into the deck
  over ethernet.
- **`force user = www-data`** — every file uploaded via SMB is automatically
  owned by `www-data`, so the gallery service can read new frames the
  instant they land. No manual `chgrp` needed.

### Verify / manage

```bash
sudo ./scripts/install-samba-share.sh --check     # health check
sudo smbpasswd photobooth                          # change the password
sudo ./scripts/install-samba-share.sh --uninstall  # remove share + user
```

The uninstall keeps the Samba package itself; `sudo apt-get purge samba`
if you also want that gone.

### Gotchas

- **Windows caches credentials aggressively.** If you change the samba
  password, Windows may keep trying the old one and lock the account out.
  Fix: Control Panel → Credential Manager → Windows Credentials → find
  the `192.168.4.1` entry → Remove. Reconnect and enter the new password.

- **SMB1 is disabled on modern Windows.** Not an issue here — the config
  forces `SMB2` minimum — but if you see "protocol not supported" errors,
  you probably have a very old client (Windows XP, some embedded devices).

- **Storage grows over time.** The gallery only cares about the *current*
  session (per `session/current.txt`), but old captures pile up in
  `photos/` and `strips/`. Via Samba, deleting old sessions is a
  drag-select-Delete operation. Just don't touch the currently-shown
  session or the gallery page will 404.

## 11. Uninstall

```bash
sudo systemctl disable --now cyberdeck-photobooth cyberdeck-photobooth-gallery
sudo rm /etc/systemd/system/cyberdeck-photobooth.service
sudo rm /etc/systemd/system/cyberdeck-photobooth-gallery.service
sudo rm -rf /opt/cyberdeck-photobooth /var/lib/cyberdeck-photobooth
sudo rm /etc/nginx/snippets/cyberdeck-photobooth.conf
# restore the base nginx site and the base panel daemon from their backups:
sudo mv /etc/cyberdeck-pi4/nginx-cyberdeck.bak.pre-photobooth \
                  /etc/nginx/sites-enabled/cyberdeck
sudo mv /opt/cyberdeck-pi4/tft/button_daemon.py.bak.pre-photobooth \
        /opt/cyberdeck-pi4/tft/button_daemon.py
sudo systemctl reload nginx
sudo systemctl restart cyberdeck-panel
# leave /etc/cyberdeck-pi4/photobooth.conf and /etc/cyberdeck-pi4/button-aux.sh
# in place if you want to reinstall later, or remove them:
sudo rm /etc/cyberdeck-pi4/photobooth.conf /etc/cyberdeck-pi4/button-aux.sh
```

MIT — see `LICENSE`.
