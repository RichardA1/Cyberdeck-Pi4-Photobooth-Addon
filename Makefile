# Cyberdeck Pi4 — Photobooth Addon
# Convenience targets. Everything here also works as the underlying command,
# in case you prefer typing those out.

.PHONY: help install check preview lint clean uninstall

help:
	@echo "targets:"
	@echo "  make install     sudo ./scripts/install-photobooth.sh"
	@echo "  make check       sudo ./scripts/install-photobooth.sh --check"
	@echo "  make preview     render screens to /tmp/photobooth-screens (no Pi needed)"
	@echo "  make lint        python + shell syntax check"
	@echo "  make clean       remove local caches and preview PNGs"
	@echo "  make uninstall   see README §9 (destructive; not automated)"

install:
	sudo ./scripts/install-photobooth.sh

check:
	sudo ./scripts/install-photobooth.sh --check

preview:
	cd src && SCREENS_OUT=/tmp/photobooth-screens python3 screens.py
	@echo "wrote /tmp/photobooth-screens/*.png"
	@ls /tmp/photobooth-screens/

lint:
	python3 -m py_compile src/photobooth_daemon.py src/screens.py src/gallery_server.py
	bash -n config/button-aux.sh
	bash -n scripts/install-photobooth.sh
	bash -n scripts/patch-panel-daemon.sh
	@echo "lint ok"

clean:
	rm -rf src/__pycache__ /tmp/photobooth-screens preview

uninstall:
	@echo "See README §9 — uninstall is destructive and better done step-by-step."
	@echo "Start here:"
	@echo "    sudo systemctl disable --now cyberdeck-photobooth cyberdeck-photobooth-gallery"
