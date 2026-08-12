#!/bin/bash
# button-aux.sh — Cyberdeck AUX button hook (GPIO 22).
# Installed at /etc/cyberdeck-pi4/button-aux.sh (chmod +x).
#
# The panel daemon runs this from its worker thread whenever GPIO 22 is
# pressed. It has a 30-second timeout, so all we do here is publish a
# single MQTT message and return — the photobooth daemon (a separate
# service) handles the actual state machine.
#
# Both "start a session" and "dismiss the QR" send the same message; the
# daemon decides what to do based on its current state.

set -eu
exec mosquitto_pub \
    -h 127.0.0.1 \
    -t "cyberdeck/photobooth/cmd" \
    -m "trigger" \
    -q 1
