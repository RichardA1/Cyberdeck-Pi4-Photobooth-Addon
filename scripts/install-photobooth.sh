#!/bin/bash
# install-photobooth.sh — install the Cyberdeck Photobooth addon.
#
#   sudo ./scripts/install-photobooth.sh          # full install
#   sudo ./scripts/install-photobooth.sh --check  # self-check, no changes
#
# Idempotent — safe to re-run. Never overwrites /etc/cyberdeck-pi4/photobooth.conf
# once it exists. Assumes the base cyberdeck-pi4 stack is already installed and
# running (hostapd, dnsmasq, mosquitto, nginx, cyberdeck-panel).

set -euo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
INSTALL_ROOT=/opt/cyberdeck-photobooth
ETC=/etc/cyberdeck-pi4
LIB=/var/lib/cyberdeck-photobooth
CONF="$ETC/photobooth.conf"
AUX_HOOK="$ETC/button-aux.sh"
NGINX_SITE=/etc/nginx/sites-enabled/cyberdeck
NGINX_SNIPPET=/etc/nginx/snippets/cyberdeck-photobooth.conf
# Backup path for the pre-photobooth nginx site. IMPORTANT: this must NOT
# live under /etc/nginx/sites-enabled/ — nginx loads every file there and
# a second "listen 80 default_server" makes it refuse to start.
NGINX_SITE_BAK="$ETC/nginx-cyberdeck.bak.pre-photobooth"

need_root() { [ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }; }
log() { echo "[install] $*"; }

# ---------------------------------------------------------------------------
# self-check
# ---------------------------------------------------------------------------
self_check() {
    echo "==> self-check"
    local ok=0
    _c() { printf '    [%s] %s\n' "$1" "$2"; [ "$1" = "ok" ] || ok=1; }

    if [ -f "$CONF" ];               then _c ok   "config: $CONF"; else _c WARN "config missing"; fi
    if [ -x "$AUX_HOOK" ];           then _c ok   "aux hook installed and executable"; else _c WARN "aux hook missing or not executable"; fi
    if [ -f "$NGINX_SNIPPET" ];      then _c ok   "nginx snippet: $NGINX_SNIPPET"; else _c WARN "nginx snippet missing"; fi
    if [ -f "$NGINX_SITE" ] && grep -q "cyberdeck-photobooth.conf" "$NGINX_SITE"; then
        _c ok "nginx site includes snippet"
    else
        _c WARN "nginx site does not include the photobooth snippet"
    fi
    if grep -q "photobooth.active" /opt/cyberdeck-pi4/tft/button_daemon.py 2>/dev/null; then
        _c ok "panel daemon patched for screen coordination"
    else
        _c WARN "panel daemon NOT patched — run scripts/patch-panel-daemon.sh"
    fi
    for u in cyberdeck-photobooth cyberdeck-photobooth-gallery; do
        if systemctl is-active --quiet "$u" 2>/dev/null; then
            _c ok "$u.service active"
        else
            _c WARN "$u.service not active — see: journalctl -u $u -n30"
        fi
    done
    if curl -fsS -o /dev/null http://127.0.0.1:8088/health 2>/dev/null; then
        _c ok "gallery health endpoint reachable"
    else
        _c WARN "gallery health endpoint not responding on :8088"
    fi
    # Frames directories — present if the installer has been run since the
    # frames feature was added, absent on old installs (which is fine —
    # the picker just stays hidden).
    for k in shot strip; do
        if [ -d "$LIB/frames/$k" ]; then
            _c ok "frames dir: $LIB/frames/$k"
        else
            _c WARN "frames dir missing: $LIB/frames/$k"
        fi
    done

    if [ "$ok" -eq 0 ]; then echo "==> self-check passed"; else echo "==> self-check found issues"; fi
    return "$ok"
}

if [ "${1:-}" = "--check" ]; then
    self_check
    exit $?
fi

need_root

# ---------------------------------------------------------------------------
# 1. packages
# ---------------------------------------------------------------------------
log "1/9  installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
    python3 python3-pil python3-paho-mqtt python3-flask \
    python3-qrcode python3-picamera2 \
    fonts-dejavu-core mosquitto-clients curl

# ---------------------------------------------------------------------------
# 2. python code
# ---------------------------------------------------------------------------
log "2/9  installing code -> $INSTALL_ROOT"
mkdir -p "$INSTALL_ROOT/templates"
install -m 0755 "$REPO_DIR"/src/photobooth_daemon.py "$INSTALL_ROOT"/photobooth_daemon.py
install -m 0755 "$REPO_DIR"/src/gallery_server.py    "$INSTALL_ROOT"/gallery_server.py
install -m 0644 "$REPO_DIR"/src/screens.py           "$INSTALL_ROOT"/screens.py
install -m 0644 "$REPO_DIR"/src/framer.py            "$INSTALL_ROOT"/framer.py
install -m 0644 "$REPO_DIR"/src/templates/gallery.html "$INSTALL_ROOT"/templates/gallery.html
install -m 0644 "$REPO_DIR"/README.md                "$INSTALL_ROOT"/README.md 2>/dev/null || true

# ---------------------------------------------------------------------------
# 3. config
# ---------------------------------------------------------------------------
log "3/9  config"
mkdir -p "$ETC"
if [ ! -f "$CONF" ]; then
    install -m 0644 "$REPO_DIR"/config/photobooth.conf "$CONF"
    log "   created $CONF"
else
    log "   keeping existing $CONF (never clobbered on re-run)"
fi

# ---------------------------------------------------------------------------
# 4. AUX hook — replaces the panel daemon's UNASSIGNED behaviour on GPIO 22
# ---------------------------------------------------------------------------
log "4/9  AUX button hook -> $AUX_HOOK"
if [ -f "$AUX_HOOK" ] && ! grep -q "cyberdeck/photobooth/cmd" "$AUX_HOOK"; then
    cp -a "$AUX_HOOK" "${AUX_HOOK}.bak.pre-photobooth"
    log "   pre-existing hook backed up to ${AUX_HOOK}.bak.pre-photobooth"
fi
install -m 0755 "$REPO_DIR"/config/button-aux.sh "$AUX_HOOK"

# ---------------------------------------------------------------------------
# 5. data directories — chgrp www-data so the gallery service can read
# ---------------------------------------------------------------------------
log "5/9  data directories under $LIB"
install -d -m 2775 -g www-data "$LIB/photos"
install -d -m 2775 -g www-data "$LIB/strips"
install -d -m 2775 -g www-data "$LIB/session"
# Frames directories — see docs/README §10. Drop PNGs into these to
# enable the frame picker on the download page.
install -d -m 2775 -g www-data "$LIB/frames/shot"
install -d -m 2775 -g www-data "$LIB/frames/strip"

# The panel daemon already owns /run/cyberdeck-pi4/; we just need it to exist.
install -d -m 0755 /run/cyberdeck-pi4 || true

# ---------------------------------------------------------------------------
# 6. systemd units
# ---------------------------------------------------------------------------
log "6/9  systemd units"
install -m 0644 "$REPO_DIR"/config/cyberdeck-photobooth.service         /etc/systemd/system/
install -m 0644 "$REPO_DIR"/config/cyberdeck-photobooth-gallery.service /etc/systemd/system/
systemctl daemon-reload

# ---------------------------------------------------------------------------
# 7. nginx snippet + include
# ---------------------------------------------------------------------------
log "7/9  nginx snippet"
install -d -m 0755 /etc/nginx/snippets
install -m 0644 "$REPO_DIR"/config/nginx-photobooth.conf "$NGINX_SNIPPET"

if [ -f "$NGINX_SITE" ]; then
    if ! grep -q "cyberdeck-photobooth.conf" "$NGINX_SITE"; then
        # Backup goes to /etc/cyberdeck-pi4/ — NOT sites-enabled/ where
        # nginx would try to load it as an additional server and error on
        # "duplicate default server for 0.0.0.0:80".
        cp -a "$NGINX_SITE" "$NGINX_SITE_BAK"
        log "   backed up existing site to $NGINX_SITE_BAK"
        # Insert the include just before the existing "location / {" line.
        sed -i '0,/location \/ {/{s|location \/ {|include /etc/nginx/snippets/cyberdeck-photobooth.conf;\n    location / {|}' \
            "$NGINX_SITE"
        log "   added include to $NGINX_SITE"
    else
        log "   include already present"
    fi
    nginx -t
    systemctl reload nginx
else
    log "   WARNING: $NGINX_SITE not found — add 'include $NGINX_SNIPPET;' to your server block manually"
fi

# ---------------------------------------------------------------------------
# 8. patch the panel daemon (screen coordination)
# ---------------------------------------------------------------------------
log "8/9  patching cyberdeck-panel daemon for screen coordination"
bash "$REPO_DIR"/scripts/patch-panel-daemon.sh
systemctl restart cyberdeck-panel

# ---------------------------------------------------------------------------
# 9. enable + start the services
# ---------------------------------------------------------------------------
log "9/9  enable + start services"
systemctl enable --now cyberdeck-photobooth-gallery.service
systemctl enable --now cyberdeck-photobooth.service

echo
log "done."
echo
echo "Test the whole chain without leaving the deck:"
echo "    mosquitto_pub -h 127.0.0.1 -t cyberdeck/photobooth/cmd -m trigger"
echo "…or press the AUX button (GPIO 22)."
echo
echo "Follow the daemon:  journalctl -u cyberdeck-photobooth -f"
echo "Re-run health checks: sudo $0 --check"
echo
echo "Optional: drop PNG overlays into /var/lib/cyberdeck-photobooth/frames/"
echo "  { shot, strip }/ to enable the frame picker. See README §10."
