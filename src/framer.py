"""
framer.py — optional PNG overlay ("frame") support for the gallery.

Frames live under /var/lib/cyberdeck-photobooth/frames/{shot,strip}/. The
filename minus '.png' is the frame's identifier, both in the picker URL
and in the JSON emitted by /frames. Two folders because a shot frame is
sized to the camera aspect (default 4:3) while a strip frame is sized to
the composited strip (~948x2121 with default settings).

Compositing is done on demand — the raw JPEGs on disk are never modified.
Results are LRU-cached, keyed on (path, mtime, kind, frame_name), so a
re-shoot naturally invalidates the cache because mtime bumps. The cache
holds already-encoded JPEG bytes rather than PIL images to keep memory
bounded on a Pi 4 — a full-res composited image is ~600 kB encoded but
~12 MB as an RGBA PIL.Image, and 64 cached entries is the difference
between 40 MB and 800 MB of resident memory.

Security: frame names are validated against a strict allowlist regex
before touching the filesystem, and the resolved path is checked to be
inside FRAMES_DIR — belt and braces against a URL like ?frame=../../etc/passwd.
"""

import io
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image


FRAMES_DIR = Path("/var/lib/cyberdeck-photobooth/frames")

# Kind names double as subdirectory names. Keep this closed set — no
# user-supplied string ever reaches the filesystem.
KINDS = ("shot", "strip")

# Frame names: letters, digits, dash, underscore. No dots (so ".png" is
# always the extension), no slashes, no whitespace, no unicode.
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,63}$")

# JPEG quality for composited output. Matches the strip's quality so
# framed and unframed downloads look consistent.
_JPEG_QUALITY = 92


def list_frames(kind):
    """Return a sorted list of available frame names (no '.png') for the
    given kind. Frames whose filename doesn't pass validation are silently
    skipped so a stray README.txt or hidden file doesn't blow up the picker."""
    if kind not in KINDS:
        return []
    d = FRAMES_DIR / kind
    if not d.is_dir():
        return []
    names = []
    for p in sorted(d.iterdir()):
        if p.suffix.lower() != ".png":
            continue
        stem = p.stem
        if _SAFE_NAME.match(stem):
            names.append(stem)
    return names


def _frame_path(kind, name):
    """Return the Path to a frame PNG if kind+name are valid and the file
    exists inside FRAMES_DIR. Returns None otherwise — callers must treat
    None as 'no frame, serve original'."""
    if kind not in KINDS:
        return None
    if not name or not _SAFE_NAME.match(name):
        return None
    p = FRAMES_DIR / kind / f"{name}.png"
    try:
        resolved = p.resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    # Defence in depth: even though _SAFE_NAME rejects '..' and '/', double
    # check we didn't traverse out via a symlink someone dropped in.
    try:
        resolved.relative_to(FRAMES_DIR.resolve())
    except ValueError:
        return None
    return resolved


@lru_cache(maxsize=64)
def _cached_composite(source_path, _mtime_ns, kind, frame_name):
    """Cached inner render. mtime is in the key so we invalidate cleanly on
    a re-shoot without needing to track sessions here."""
    fp = _frame_path(kind, frame_name)
    if fp is None:
        # Shouldn't happen — render() checks first — but defensive anyway.
        return None
    with Image.open(source_path) as base_ctx:
        base = base_ctx.convert("RGBA")
    with Image.open(fp) as frame_ctx:
        frame = frame_ctx.convert("RGBA")
    if frame.size != base.size:
        # Stretch to exact base dimensions. LANCZOS keeps sharp edges on the
        # frame's alpha mask — NEAREST would look blocky on scaled frames.
        frame = frame.resize(base.size, Image.LANCZOS)
    out = Image.alpha_composite(base, frame).convert("RGB")
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=_JPEG_QUALITY, optimize=True, progressive=True)
    return buf.getvalue()


def render(source_path, kind, frame_name):
    """Composite `source_path` (a JPEG on disk) with the named frame.

    Returns:
        bytes  — JPEG bytes of the composited image, when a frame was applied
        None   — no frame requested, or frame is missing/invalid; caller should
                 serve the original file unchanged
    """
    if not frame_name or frame_name.lower() == "none":
        return None
    if _frame_path(kind, frame_name) is None:
        return None
    try:
        mtime_ns = source_path.stat().st_mtime_ns
    except OSError:
        return None
    return _cached_composite(str(source_path), mtime_ns, kind, frame_name)


def cache_clear():
    """Test hook — drop the LRU cache."""
    _cached_composite.cache_clear()
