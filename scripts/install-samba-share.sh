#!/bin/bash
# install-samba-share.sh — expose the photobooth data directory as a Samba
# share so PNG frames can be dropped in from any file manager on the AP.
#
#   sudo ./scripts/install-samba-share.sh          # full install
#   sudo ./scripts/install-samba-share.sh --check  # self-check, no changes
#   sudo ./scripts/install-samba-share.sh --uninstall  # remove
#
# Creates one password-protected share:
#     \\<AP-IP>\photobooth   →  /var/lib/cyberdeck-photobooth/
#
# All uploads land as www-data:www-data (so the gallery can read them without
# any post-upload chmod), and Samba binds only to the AP interface so this
# never leaks onto your home LAN.
#
# Idempotent — safe to re-run.

set -euo pipefail

SAMBA_USER=photobooth                       # samba login name
SHARE_NAME=photobooth                       # windows share name
SHARE_PATH=/var/lib/cyberdeck-photobooth
SMBCONF=/etc/samba/smb.conf
DROPIN=/etc/samba/cyberdeck-photobooth.conf
INCLUDE_LINE="include = $DROPIN"
MARKER="# BEGIN cyberdeck-photobooth samba"

need_root() { [ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }; }
log() { echo "[samba] $*"; }

# Detect the AP interface from hostapd.conf so we only listen there.
detect_ap_if() {
    local iface
    iface=$(grep -m1 '^interface=' /etc/hostapd/hostapd.conf 2>/dev/null \
            | cut -d= -f2 | tr -d '[:space:]')
    echo "${iface:-wlan0}"
}

# Read AP_IP from photobooth.conf if present; fall back to 192.168.4.1.
detect_ap_ip() {
    local ip
    ip=$(grep -m1 '^AP_IP=' /etc/cyberdeck-pi4/photobooth.conf 2>/dev/null \
         | cut -d= -f2 | tr -d '"' | tr -d "'")
    echo "${ip:-192.168.4.1}"
}

# ---------------------------------------------------------------------------
# self-check
# ---------------------------------------------------------------------------
self_check() {
    echo "==> samba self-check"
    local ok=0
    _c() { printf '    [%s] %s\n' "$1" "$2"; [ "$1" = "ok" ] || ok=1; }

    dpkg -s samba >/dev/null 2>&1 \
        && _c ok "samba installed" \
        || _c WARN "samba not installed"
    [ -f "$DROPIN" ] \
        && _c ok "share config: $DROPIN" \
        || _c WARN "share config missing"
    grep -q "cyberdeck-photobooth.conf" "$SMBCONF" 2>/dev/null \
        && _c ok "smb.conf includes drop-in" \
        || _c WARN "smb.conf does not include drop-in"
    id -u "$SAMBA_USER" >/dev/null 2>&1 \
        && _c ok "unix user '$SAMBA_USER' exists" \
        || _c WARN "unix user '$SAMBA_USER' missing"
    pdbedit -L 2>/dev/null | grep -q "^${SAMBA_USER}:" \
        && _c ok "samba user '$SAMBA_USER' registered" \
        || _c WARN "samba user '$SAMBA_USER' missing (run: sudo smbpasswd -a $SAMBA_USER)"
    systemctl is-active --quiet smbd 2>/dev/null \
        && _c ok "smbd active" \
        || _c WARN "smbd not active"
    [ -d "$SHARE_PATH/frames/shot" ] && [ -d "$SHARE_PATH/frames/strip" ] \
        && _c ok "frames dirs present" \
        || _c WARN "frames dirs missing — run install-photobooth.sh first"

    if command -v testparm >/dev/null && [ -f "$DROPIN" ]; then
        testparm -s "$SMBCONF" >/dev/null 2>&1 \
            && _c ok "smb.conf syntax valid" \
            || _c WARN "smb.conf syntax check failed — run: sudo testparm"
    fi

    if [ "$ok" -eq 0 ]; then echo "==> samba self-check passed"; else echo "==> samba self-check found issues"; fi
    return "$ok"
}

# ---------------------------------------------------------------------------
# uninstall
# ---------------------------------------------------------------------------
uninstall() {
    need_root
    log "removing samba share"
    if [ -f "${SMBCONF}.bak.pre-photobooth" ]; then
        mv "${SMBCONF}.bak.pre-photobooth" "$SMBCONF"
        log "  restored $SMBCONF from backup"
    else
        # Strip our include line if the backup got lost somehow
        sed -i "\|$INCLUDE_LINE|d" "$SMBCONF" || true
    fi
    rm -f "$DROPIN"
    pdbedit -x -u "$SAMBA_USER" 2>/dev/null || true
    # Don't delete the unix user by default — the operator may have set
    # a real password on it. If it's harmless (no shell), remove:
    if [ "$(getent passwd $SAMBA_USER | cut -d: -f7)" = "/usr/sbin/nologin" ]; then
        userdel "$SAMBA_USER" 2>/dev/null || true
        log "  removed unix user $SAMBA_USER"
    fi
    systemctl restart smbd 2>/dev/null || true
    log "done. samba package itself was NOT removed (apt-get purge samba to remove)."
}

# ---------------------------------------------------------------------------
# dispatch
# ---------------------------------------------------------------------------
case "${1:-}" in
    --check)     self_check; exit $?;;
    --uninstall) uninstall;  exit 0;;
esac

need_root

# ---------------------------------------------------------------------------
# 1. samba packages
# ---------------------------------------------------------------------------
log "1/6  installing samba"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends samba samba-common-bin

# ---------------------------------------------------------------------------
# 2. prerequisite check
# ---------------------------------------------------------------------------
log "2/6  checking prerequisites"
[ -d "$SHARE_PATH" ] || {
    echo "$SHARE_PATH not found — run install-photobooth.sh first" >&2
    exit 1
}

AP_IF=$(detect_ap_if)
AP_IP=$(detect_ap_ip)
log "  AP interface: $AP_IF   AP IP: $AP_IP"

# ---------------------------------------------------------------------------
# 3. unix user for samba to authenticate against
# ---------------------------------------------------------------------------
log "3/6  ensuring unix user '$SAMBA_USER' exists"
if ! id -u "$SAMBA_USER" >/dev/null 2>&1; then
    # No shell, no home directory. Only exists so samba's authentication
    # subsystem has something to reference. All file operations happen as
    # www-data thanks to 'force user' in the share config.
    useradd -M -N -s /usr/sbin/nologin -c "Cyberdeck photobooth samba" "$SAMBA_USER"
    log "  created system user $SAMBA_USER (no shell, no home)"
else
    log "  user already exists"
fi

# ---------------------------------------------------------------------------
# 4. samba share configuration
# ---------------------------------------------------------------------------
log "4/6  writing $DROPIN"
cat > "$DROPIN" <<EOF
$MARKER
# Managed by scripts/install-samba-share.sh — do not hand-edit.
#
# Share: \\\\$AP_IP\\$SHARE_NAME  →  $SHARE_PATH
# All writes end up owned by www-data:www-data so the gallery service
# can read uploaded frames immediately.

[global]
   interfaces = $AP_IF lo
   bind interfaces only = yes
   server string = Cyberdeck Photobooth
   server min protocol = SMB2
   # Standalone server, local passdb only
   security = user
   passdb backend = tdbsam
   # Quiet down the logs on a busy AP
   log level = 0

[$SHARE_NAME]
   comment = Cyberdeck Photobooth (photos, strips, frames)
   path = $SHARE_PATH
   browseable = yes
   read only = no
   valid users = $SAMBA_USER
   # Every operation happens as www-data regardless of who authenticated,
   # so uploaded files are immediately readable by the gallery service.
   force user = www-data
   force group = www-data
   create mask = 0664
   directory mask = 2775
   # Hide dotfiles from Explorer (photobooth.active etc)
   hide dot files = yes
EOF

log "5/6  wiring drop-in into $SMBCONF"
if ! grep -q "cyberdeck-photobooth.conf" "$SMBCONF"; then
    cp -a "$SMBCONF" "${SMBCONF}.bak.pre-photobooth"
    log "  backed up existing $SMBCONF"
    echo "" >> "$SMBCONF"
    echo "$INCLUDE_LINE" >> "$SMBCONF"
else
    log "  include already present"
fi
testparm -s "$SMBCONF" >/dev/null

# ---------------------------------------------------------------------------
# 5. set samba password (interactive)
# ---------------------------------------------------------------------------
log "6/6  set samba password for '$SAMBA_USER'"
if pdbedit -L 2>/dev/null | grep -q "^${SAMBA_USER}:"; then
    log "  samba user already has a password"
    log "  to change it: sudo smbpasswd $SAMBA_USER"
else
    echo
    echo "  Enter a password for the Samba user '$SAMBA_USER'."
    echo "  This is what you'll type when connecting from your PC/Mac."
    echo "  It's a SEPARATE secret from the WiFi password."
    echo
    smbpasswd -a "$SAMBA_USER"
fi

# ---------------------------------------------------------------------------
# 6. start / restart samba
# ---------------------------------------------------------------------------
systemctl enable smbd 2>/dev/null || true
systemctl restart smbd

echo
log "done."
echo
echo "Connect from your PC / phone / Mac (must be on the Cyberdeck WiFi):"
echo
echo "  Windows File Explorer:   \\\\$AP_IP\\$SHARE_NAME"
echo "  macOS Finder (⌘K):       smb://$AP_IP/$SHARE_NAME"
echo "  Linux GNOME Files:       smb://$AP_IP/$SHARE_NAME"
echo "  Android (with SMB app):  $AP_IP  →  share: $SHARE_NAME"
echo
echo "  Username: $SAMBA_USER"
echo "  Password: (whatever you just set)"
echo
echo "Drop frame PNGs into:"
echo "  $SHARE_NAME/frames/shot/    (individual photos)"
echo "  $SHARE_NAME/frames/strip/   (composited strip)"
echo
echo "Verify: sudo $0 --check"
