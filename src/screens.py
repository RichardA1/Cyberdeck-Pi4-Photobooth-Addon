"""
screens.py — 320x240 framebuffer screens for the photobooth.

Every screen function returns a PIL RGB Image sized (WIDTH, HEIGHT). Push it
to the TFT with cyberdeck_panel.show(). Colours match the Cyberdeck UI style
guide so the photobooth reads as the same product as the status panel.

Also home to make_strip() — the vertical 3-photo composite that becomes the
downloadable JPEG on the gallery page.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

try:
    import qrcode
    HAVE_QR = True
except Exception:                                          # pragma: no cover
    qrcode = None                                          # type: ignore
    HAVE_QR = False


# --------------------------------------------------------------------------
# geometry + palette (matches cyberdeck_panel.py)
# --------------------------------------------------------------------------
WIDTH, HEIGHT = 320, 240

C_BG          = (10, 14, 39)
C_CARD        = (13, 59, 102)
C_CYAN        = (0, 255, 255)
C_MAGENTA     = (255, 0, 255)
C_GREEN       = (0, 255, 65)
C_AMBER       = (255, 170, 0)
C_RED         = (255, 51, 102)
C_TEXT        = (226, 232, 240)
C_TEXT_DIM    = (160, 174, 192)


# --------------------------------------------------------------------------
# fonts (cached)
# --------------------------------------------------------------------------
_FONTS = {}
_FONT_PATHS_BOLD = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
]
_FONT_PATHS_REG = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
]


def _font(size, bold=True):
    key = (size, bold)
    if key in _FONTS:
        return _FONTS[key]
    for path in (_FONT_PATHS_BOLD if bold else _FONT_PATHS_REG):
        try:
            f = ImageFont.truetype(path, size)
            _FONTS[key] = f
            return f
        except OSError:
            continue
    f = ImageFont.load_default()
    _FONTS[key] = f
    return f


def _tw(draw, text, font):
    return draw.textbbox((0, 0), text, font=font)[2]


def _th(draw, text, font):
    b = draw.textbbox((0, 0), text, font=font)
    return b[3] - b[1], b[1]


# --------------------------------------------------------------------------
# screens
# --------------------------------------------------------------------------
def countdown(text, shot_index, shot_total, big=True):
    """Big cyan number (or 'SMILE!') centred, with a shot counter in the corner."""
    img = Image.new("RGB", (WIDTH, HEIGHT), C_BG)
    d = ImageDraw.Draw(img)

    lbl = "SHOT %d / %d" % (shot_index, shot_total)
    f_lbl = _font(14)
    d.text((8, 6), lbl, fill=C_MAGENTA, font=f_lbl)
    d.line([(6, 24), (WIDTH - 6, 24)], fill=C_MAGENTA)

    size = 170 if big else 56
    f_big = _font(size)
    tw = _tw(d, text, f_big)
    th, offset = _th(d, text, f_big)
    x = (WIDTH - tw) // 2
    y = ((HEIGHT + 20) - th) // 2 - offset
    d.text((x, y), text, fill=C_CYAN, font=f_big)
    return img


def flash():
    """A full-white frame — the digital shutter."""
    return Image.new("RGB", (WIDTH, HEIGHT), (255, 255, 255))


def review(photo_path):
    """Show the just-captured photo scaled to fit the panel."""
    img = Image.new("RGB", (WIDTH, HEIGHT), C_BG)
    d = ImageDraw.Draw(img)
    try:
        p = Image.open(photo_path).convert("RGB")
        p.thumbnail((WIDTH - 24, HEIGHT - 40), Image.LANCZOS)
        img.paste(p, ((WIDTH - p.width) // 2, 20))
        d.rectangle(
            [((WIDTH - p.width) // 2) - 2, 18,
             ((WIDTH - p.width) // 2) + p.width + 1, 20 + p.height + 1],
            outline=C_CYAN)
    except Exception:
        d.text((10, 100), "REVIEW", fill=C_CYAN, font=_font(28))

    d.text((8, HEIGHT - 18), "SAVED", fill=C_MAGENTA, font=_font(12))
    return img


def _wrap(text, max_len):
    out, cur = [], ""
    for word in text.split():
        if len(cur) + len(word) + (1 if cur else 0) <= max_len:
            cur = (cur + " " + word).strip()
        else:
            if cur:
                out.append(cur)
            cur = word
    if cur:
        out.append(cur)
    return out


def qr_screen(qr_payload, ssid, psk, url):
    """Left half: WiFi-join QR. Right half: SSID / password / URL.

    The QR uses the standard WIFI: URI so iOS 11+ / Android / Windows 10+
    can join the AP by pointing their camera at the screen. After joining,
    the OS's captive-portal probe hits nginx, which (with the web flag set)
    bounces / to /photobooth/ — the gallery.
    """
    img = Image.new("RGB", (WIDTH, HEIGHT), C_BG)
    d = ImageDraw.Draw(img)

    d.text((8, 4), "PHOTOS READY", fill=C_MAGENTA, font=_font(12))
    d.line([(6, 20), (WIDTH - 6, 20)], fill=C_MAGENTA)

    # QR block — left side, white-on-bg for max scanner contrast.
    if HAVE_QR:
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=4, border=1)
        qr.add_data(qr_payload)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="white", back_color=C_BG).convert("RGB")
        # target 144x144, using NEAREST so modules stay crisp.
        qr_img = qr_img.resize((144, 144), Image.NEAREST)
        img.paste(qr_img, (10, 40))
        d.rectangle([9, 39, 10 + 144, 40 + 144], outline=C_CYAN)
    else:
        d.rectangle([10, 40, 154, 184], outline=C_RED)
        d.text((18, 100), "NO QRCODE LIB", fill=C_RED, font=_font(12))

    # Right column: readable fallback so users can join by hand.
    x = 168
    f_lbl = _font(9)
    f_val = _font(12)
    d.text((x, 40), "JOIN WIFI", fill=C_CYAN, font=f_lbl)
    for i, line in enumerate(_wrap(ssid, 16)[:2]):
        d.text((x, 54 + i * 14), line, fill=C_TEXT, font=f_val)
    d.text((x, 88), "PASSWORD", fill=C_CYAN, font=f_lbl)
    d.text((x, 102), psk if psk else "(open network)",
           fill=C_TEXT, font=f_val)

    d.text((x, 128), "OR OPEN", fill=C_CYAN, font=f_lbl)
    # Split the URL after the host to keep everything on-panel.
    u = url.replace("http://", "")
    if "/" in u:
        host, rest = u.split("/", 1)
        d.text((x, 142), host, fill=C_TEXT, font=f_val)
        d.text((x, 156), "/" + rest, fill=C_TEXT, font=f_val)
    else:
        d.text((x, 142), u, fill=C_TEXT, font=f_val)

    d.line([(6, 200), (WIDTH - 6, 200)], fill=C_MAGENTA)
    d.text((8, 206), "PRESS AUX TO RESET", fill=C_CYAN, font=_font(11))
    return img


def error(msg):
    img = Image.new("RGB", (WIDTH, HEIGHT), C_BG)
    d = ImageDraw.Draw(img)
    d.text((8, 6), "ERROR", fill=C_RED, font=_font(12))
    d.line([(6, 20), (WIDTH - 6, 20)], fill=C_RED)
    f = _font(16)
    for i, line in enumerate(_wrap(msg, 22)[:5]):
        d.text((12, 40 + i * 22), line, fill=C_TEXT, font=f)
    return img


# --------------------------------------------------------------------------
# strip composition
# --------------------------------------------------------------------------
def make_strip(shots, out_path, target_w=900, margin=24, bg=(255, 255, 255)):
    """Composite N JPEGs into a vertical strip with uniform margins.

    All input photos are resized to target_w keeping aspect; the strip is
    target_w + 2*margin wide, and its height is the sum of resized heights
    plus (N+1) margins. Written as JPEG at quality 92 — a good compromise
    between file size (roughly 400-800 kB for three 900px shots) and
    keeping fine detail intact for people who print these.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    imgs = []
    for p in shots:
        im = Image.open(p).convert("RGB")
        h = int(round(im.height * target_w / im.width))
        im = im.resize((target_w, h), Image.LANCZOS)
        imgs.append(im)

    total_h = sum(im.height for im in imgs) + margin * (len(imgs) + 1)
    strip = Image.new("RGB", (target_w + margin * 2, total_h), bg)

    y = margin
    for im in imgs:
        strip.paste(im, (margin, y))
        y += im.height + margin

    strip.save(out_path, "JPEG", quality=92, optimize=True, progressive=True)
    return out_path


# --------------------------------------------------------------------------
# self-test — render every screen to /tmp for design work off-device
# --------------------------------------------------------------------------
if __name__ == "__main__":
    import os
    out = os.environ.get("SCREENS_OUT", "/tmp/photobooth-screens")
    os.makedirs(out, exist_ok=True)
    countdown("3", 1, 3).save(os.path.join(out, "countdown_3.png"))
    countdown("SMILE!", 2, 3, big=False).save(
        os.path.join(out, "countdown_smile.png"))
    flash().save(os.path.join(out, "flash.png"))
    qr_screen(
        "WIFI:T:WPA;S:Cyberdeck Pi4;P:ChangeMe123!;;",
        "Cyberdeck Pi4", "ChangeMe123!",
        "http://192.168.4.1/photobooth/",
    ).save(os.path.join(out, "qr.png"))
    error("Camera not responding").save(os.path.join(out, "error.png"))
    print("wrote screens to", out)
