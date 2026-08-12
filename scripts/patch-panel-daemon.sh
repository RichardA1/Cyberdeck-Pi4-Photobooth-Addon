#!/bin/bash
# patch-panel-daemon.sh — teach the base cyberdeck-panel daemon to yield the
# framebuffer while /run/cyberdeck-pi4/photobooth.active exists.
#
# The patch is a two-line addition to scripts/tft/button_daemon.py:
#   * a module-level PHOTOBOOTH_LOCK constant
#   * one extra clause in refresh_loop() that skips draw_panel() when the
#     lock file is present
#
# Idempotent — safe to re-run. Verifies before writing.
#
# Rolls back to a .bak if the patched file fails to import.

set -euo pipefail

FILE="${1:-/opt/cyberdeck-pi4/tft/button_daemon.py}"
LOCK="/run/cyberdeck-pi4/photobooth.active"
BAK="${FILE}.bak.pre-photobooth"

need_root() { [ "$(id -u)" -eq 0 ] || { echo "run as root" >&2; exit 1; }; }
need_root

[ -f "$FILE" ] || { echo "target not found: $FILE" >&2; exit 1; }

if grep -q "photobooth.active" "$FILE"; then
    echo "already patched: $FILE"
    exit 0
fi

cp -a "$FILE" "$BAK"
echo "backup: $BAK"

python3 - "$FILE" "$LOCK" <<'PY'
import sys, pathlib, re

path, lock = sys.argv[1], sys.argv[2]
src = pathlib.Path(path).read_text()

# 1. Add the constant near the other paths (right after LOWPOWER_STATE).
if "PHOTOBOOTH_LOCK" not in src:
    marker = 'LOWPOWER_STATE = "/run/cyberdeck-pi4/lowpower.state"'
    if marker not in src:
        sys.exit("could not find LOWPOWER_STATE line — patch manually")
    src = src.replace(
        marker,
        marker + '\nPHOTOBOOTH_LOCK = "%s"' % lock,
        1,
    )

# 2. Extend the refresh guard. Match either the "if" or the "elif" variant
#    of the existing draw call — both variants have shipped.
patterns = [
    ("elif time.monotonic() >= _overlay_until and backlight.is_lit:",
     "elif (time.monotonic() >= _overlay_until and backlight.is_lit\n"
     "                  and not os.path.exists(PHOTOBOOTH_LOCK)):"),
    ("if time.monotonic() >= _overlay_until and backlight.is_lit:",
     "if (time.monotonic() >= _overlay_until and backlight.is_lit\n"
     "                and not os.path.exists(PHOTOBOOTH_LOCK)):"),
]
patched = False
for old, new in patterns:
    if old in src:
        src = src.replace(old, new, 1)
        patched = True
        break

if not patched:
    sys.exit("refresh guard not found — patch manually per README §Panel Coordination")

pathlib.Path(path).write_text(src)
print("wrote:", path)
PY

# Sanity: does the module still import cleanly? Import runs top-level code
# only, which for button_daemon.py includes claiming GPIO — so we compile
# instead of importing. py_compile is enough to catch syntax mistakes.
if ! python3 -m py_compile "$FILE"; then
    echo "compile failed — reverting from backup" >&2
    cp -a "$BAK" "$FILE"
    exit 1
fi
echo "compile ok"

echo "restart cyberdeck-panel to pick up the patch:"
echo "    sudo systemctl restart cyberdeck-panel"
