"""
Cyberpunk 'hub-hud' frame generator v3 — refined.

Shot frame (landscape 2028x1520):
    CPU module top-right with radiating traces
    Arc-fan bottom-left with radiating traces
    3-hex flower cluster near the arc-fan (opposite corner from CPU)
    Small 2-hex satellite near the CPU
    HUD perimeter frame with corner brackets, tick ruler, readouts

Strip frame (portrait 948x2121):
    Purpose-built layout — anchors sit ON the boundary between shots
    (i.e. the strip's inter-photo margin) so each of the three photos
    gets its own decorative divider without overlapping the subjects.

    Layout down the strip:
        top edge:      HUD frame + FRAME 001 label
        divider 1:     small chip module + horizontal trace + hex accents
        divider 2:     small arc-fan + horizontal trace + hex accents
        bottom edge:   HUD frame + CYBERDECK// watermark

Palette + style matches cyberdeck_panel.py. All geometry procedural.
"""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageFilter


MAGENTA = (255, 0, 255)
CYAN    = (0, 255, 255)
PINK    = (255, 20, 147)

OUT = Path("/tmp/frames3")
OUT.mkdir(exist_ok=True)


# --- helpers ---------------------------------------------------------------
def rgba(c, a):
    return c + (a,)


def font(size, bold=True):
    for name in (
        "DejaVuSansMono-Bold" if bold else "DejaVuSansMono",
        "LiberationMono-Bold" if bold else "LiberationMono-Regular",
    ):
        for p in (f"/usr/share/fonts/truetype/dejavu/{name}.ttf",
                  f"/usr/share/fonts/truetype/liberation/{name}.ttf"):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def glow_composite(sharp_layer, blur_radius, alpha_mult=1.4):
    halo = sharp_layer.filter(ImageFilter.GaussianBlur(blur_radius))
    r, g, b, a = halo.split()
    a = a.point(lambda v: min(255, int(v * alpha_mult)))
    return Image.alpha_composite(Image.merge("RGBA", (r, g, b, a)), sharp_layer)


def dot(d, cx, cy, r, color, alpha=255, ring=False):
    if ring:
        d.ellipse((cx - r, cy - r, cx + r, cy + r),
                  outline=rgba(color, alpha), width=max(1, r // 3))
    else:
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=rgba(color, alpha))


def hex_shape(cx, cy, radius, rot_deg=0):
    return [(cx + radius * math.cos(math.radians(60 * i + rot_deg)),
             cy + radius * math.sin(math.radians(60 * i + rot_deg)))
            for i in range(6)]


def draw_hex(d, cx, cy, r, color, alpha=220, filled=False, line_w=None):
    pts = hex_shape(cx, cy, r)
    if filled:
        d.polygon(pts, fill=rgba(color, alpha))
    lw = line_w if line_w is not None else max(2, r // 6)
    for i in range(6):
        d.line([pts[i], pts[(i + 1) % 6]], fill=rgba(color, alpha), width=lw)


def draw_bracket_l(d, cx, cy, length, width, dx, dy, color, alpha=255):
    d.line([(cx, cy), (cx + dx * length, cy)],
           fill=rgba(color, alpha), width=width)
    d.line([(cx, cy), (cx, cy + dy * length)],
           fill=rgba(color, alpha), width=width)


def draw_cpu(d, cx, cy, size, color, alpha=240, label=None):
    """CPU chip with pin tabs on all four sides."""
    half = size // 2
    pin_len = max(6, size // 8)
    pin_w   = max(3, size // 20)
    pin_gap = max(4, size // 10)

    d.rectangle((cx - half, cy - half, cx + half, cy + half),
                outline=rgba(color, alpha), width=max(2, size // 30))
    die = half - size // 6
    d.rectangle((cx - die, cy - die, cx + die, cy + die),
                outline=rgba(color, alpha), width=max(1, size // 60))
    n = max(2, size // 30)
    dot(d, cx - die + n * 3, cy - die + n * 3, n, color, alpha)

    for i in range(-2, 3):
        o = i * pin_gap
        for (x1, y1, x2, y2, px, py) in [
            (cx + o, cy - half, cx + o, cy - half - pin_len,
             cx + o, cy - half - pin_len - pin_w),
            (cx + o, cy + half, cx + o, cy + half + pin_len,
             cx + o, cy + half + pin_len + pin_w),
            (cx - half, cy + o, cx - half - pin_len, cy + o,
             cx - half - pin_len - pin_w, cy + o),
            (cx + half, cy + o, cx + half + pin_len, cy + o,
             cx + half + pin_len + pin_w, cy + o),
        ]:
            d.line([(x1, y1), (x2, y2)], fill=rgba(color, alpha), width=pin_w)
            dot(d, px, py, max(2, pin_w), color, alpha)

    if label:
        f = font(max(8, size // 6))
        bb = d.textbbox((0, 0), label, font=f)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        d.text((cx - tw // 2, cy - th // 2 - bb[1]), label,
               fill=rgba(color, alpha), font=f)


def draw_arc_fan(d, cx, cy, r_inner, r_outer, angle_start, angle_end,
                 color, alpha=200, line_w=2, ring_count=4, alt_dashed=True):
    for i in range(ring_count):
        t = i / max(1, ring_count - 1)
        r = int(r_inner + t * (r_outer - r_inner))
        if alt_dashed and i % 2 == 1:
            span = angle_end - angle_start
            n_dashes = max(6, int(span / 12))
            for k in range(n_dashes):
                if k % 2 == 0:
                    continue
                a1 = angle_start + span * k / n_dashes
                a2 = angle_start + span * (k + 0.7) / n_dashes
                d.arc((cx - r, cy - r, cx + r, cy + r), a1, a2,
                      fill=rgba(color, alpha), width=line_w)
        else:
            d.arc((cx - r, cy - r, cx + r, cy + r),
                  angle_start, angle_end,
                  fill=rgba(color, alpha), width=line_w)
    for angle in (angle_start, angle_end):
        rad = math.radians(angle)
        for r in (r_inner, r_outer):
            dot(d, cx + int(r * math.cos(rad)),
                cy + int(r * math.sin(rad)),
                max(3, line_w * 2), color, alpha)


def draw_radiating(d, cx, cy, r_inner, r_outer, angle_start, angle_end,
                   color, alpha=200, line_w=2, count=8):
    for i in range(count):
        t = i / max(1, count - 1)
        angle = math.radians(angle_start + t * (angle_end - angle_start))
        x1 = cx + int(r_inner * math.cos(angle))
        y1 = cy + int(r_inner * math.sin(angle))
        r_end = r_outer * (0.72 + 0.28 * ((i * 37) % 100) / 100)
        x2 = cx + int(r_end * math.cos(angle))
        y2 = cy + int(r_end * math.sin(angle))
        d.line([(x1, y1), (x2, y2)], fill=rgba(color, alpha), width=line_w)
        dot(d, x2, y2, max(3, line_w * 2), color, alpha,
            ring=(i % 3 == 0))


def draw_hex_flower(d, cx, cy, r, color, alpha=220, layout="triangle"):
    """Cluster of hexes for visual weight. Two layouts:
        triangle — one large filled + two smaller outlined
        line     — three hexes in a horizontal row"""
    if layout == "triangle":
        draw_hex(d, cx, cy, r, color, alpha, filled=False,
                 line_w=max(3, r // 5))
        draw_hex(d, cx + int(r * 1.9), cy + int(r * 0.4),
                 int(r * 0.7), color, alpha - 30, filled=True)
        draw_hex(d, cx + int(r * 0.6), cy + int(r * 1.7),
                 int(r * 0.6), color, alpha - 30, filled=False,
                 line_w=max(2, r // 6))
    else:  # line
        for i, dx in enumerate([-1.85, 0, 1.85]):
            filled = (i == 1)
            rr = int(r * (0.7 if i != 1 else 1.0))
            draw_hex(d, cx + int(dx * r), cy, rr, color, alpha,
                     filled=filled, line_w=max(2, rr // 5))


# ------------------------------------------------------------------------
# SHOT frame (landscape 2028x1520) — refined hub-hud
# ------------------------------------------------------------------------
def make_hub_hud_shot(W, H):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sharp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(sharp)
    s = min(W, H) / 1520.0
    inset = int(28 * s)

    # HUD perimeter
    d.rectangle((inset, inset, W - 1 - inset, H - 1 - inset),
                outline=rgba(CYAN, 200), width=max(2, int(3 * s)))

    # Corner brackets
    br = int(min(W, H) * 0.10)
    bw = max(3, int(6 * s))
    for cx, cy, dx, dy in [
        (inset, inset, 1, 1), (W - 1 - inset, inset, -1, 1),
        (inset, H - 1 - inset, 1, -1), (W - 1 - inset, H - 1 - inset, -1, -1),
    ]:
        draw_bracket_l(d, cx, cy, br, bw, dx, dy, CYAN, 255)
        d.line([(cx + dx * int(br * 0.4), cy + dy * bw * 3),
                (cx + dx * int(br * 0.9), cy + dy * bw * 3)],
               fill=rgba(MAGENTA, 220), width=max(2, int(3 * s)))

    # CPU module top-right
    cpu_size = int(min(W, H) * 0.17)
    cpu_cx = W - inset - int(cpu_size * 1.6)
    cpu_cy = inset + int(cpu_size * 1.6)
    draw_cpu(d, cpu_cx, cpu_cy, cpu_size, CYAN, 240, label="C4")

    # Radiating traces from CPU into the frame
    draw_radiating(d, cpu_cx, cpu_cy,
                   int(cpu_size * 0.9), int(cpu_size * 2.1),
                   -70, 70, MAGENTA, 210,
                   line_w=max(2, int(3 * s)), count=7)

    # Small hex satellite near the CPU (2-hex cluster in upper area)
    sat_cx = cpu_cx - int(cpu_size * 1.8)
    sat_cy = inset + int(70 * s)
    draw_hex(d, sat_cx, sat_cy, int(24 * s), MAGENTA, 220,
             filled=False, line_w=max(2, int(3 * s)))
    draw_hex(d, sat_cx - int(48 * s), sat_cy + int(20 * s),
             int(14 * s), MAGENTA, 200, filled=True)

    # Arc-fan bottom-left — bigger and more prominent than v1
    fan_cx = inset + int(min(W, H) * 0.08)
    fan_cy = H - inset - int(min(W, H) * 0.08)
    r_in  = int(min(W, H) * 0.16)
    r_out = int(min(W, H) * 0.34)
    draw_arc_fan(d, fan_cx, fan_cy, r_in, r_out, 275, 355,
                 CYAN, 220, line_w=max(2, int(3 * s)), ring_count=6)
    draw_radiating(d, fan_cx, fan_cy, r_in - int(20 * s), r_out + int(30 * s),
                   285, 350, MAGENTA, 210,
                   line_w=max(2, int(3 * s)), count=6)

    # Hex flower cluster near the arc-fan (bottom area, right of the fan)
    hex_cx = fan_cx + int(min(W, H) * 0.30)
    hex_cy = H - inset - int(min(W, H) * 0.12)
    draw_hex_flower(d, hex_cx, hex_cy, int(32 * s), MAGENTA, 230,
                    layout="triangle")

    # HUD text — bottom-left readout + top-right FRAME label
    small = font(max(10, int(18 * s)), bold=False)
    d.text((inset + int(20 * s), H - inset - int(56 * s)),
           "REC ● STATUS OK", fill=rgba(MAGENTA, 240), font=small)
    d.text((W - inset - int(240 * s), inset + int(40 * s)),
           "FRAME 001", fill=rgba(CYAN, 220), font=small)

    # Ruler ticks along the top (short, stopping before the CPU)
    ticks_y = inset + int(8 * s)
    for x in range(inset, cpu_cx - cpu_size, int(40 * s)):
        h = int(12 * s) if x % int(200 * s) == 0 else int(6 * s)
        d.line([(x, ticks_y), (x, ticks_y + h)],
               fill=rgba(CYAN, 180), width=1)

    img = glow_composite(sharp, blur_radius=int(6 * s), alpha_mult=1.4)

    # Faint CRT scanlines
    sd = ImageDraw.Draw(img)
    for y in range(0, H, max(3, int(4 * s))):
        sd.line([(0, y), (W, y)], fill=(0, 255, 255, 10), width=1)

    return img


# ------------------------------------------------------------------------
# STRIP frame (portrait 948x2121) — divider-based layout
# ------------------------------------------------------------------------
def make_hub_hud_strip(W, H):
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sharp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(sharp)
    s = W / 948.0                       # scale relative to reference strip width
    inset = max(int(14 * s), 12)

    # ---------- perimeter frame ----------
    d.rectangle((inset, inset, W - 1 - inset, H - 1 - inset),
                outline=rgba(CYAN, 200), width=max(2, int(3 * s)))

    # Corner brackets — smaller than shot version since strip is narrower
    br = int(W * 0.14)
    bw = max(3, int(5 * s))
    for cx, cy, dx, dy in [
        (inset, inset, 1, 1), (W - 1 - inset, inset, -1, 1),
        (inset, H - 1 - inset, 1, -1), (W - 1 - inset, H - 1 - inset, -1, -1),
    ]:
        draw_bracket_l(d, cx, cy, br, bw, dx, dy, CYAN, 255)
        d.line([(cx + dx * int(br * 0.4), cy + dy * bw * 3),
                (cx + dx * int(br * 0.9), cy + dy * bw * 3)],
               fill=rgba(MAGENTA, 220), width=max(2, int(3 * s)))

    # ---------- top: FRAME 001 label + tick ruler ----------
    small = font(max(11, int(16 * s)), bold=False)
    d.text((W - inset - int(120 * s), inset + int(28 * s)),
           "FRAME 001", fill=rgba(CYAN, 220), font=small)
    ticks_y = inset + int(6 * s)
    for x in range(inset, W - inset - int(140 * s), int(28 * s)):
        h = int(10 * s) if x % int(140 * s) == 0 else int(5 * s)
        d.line([(x, ticks_y), (x, ticks_y + h)],
               fill=rgba(CYAN, 180), width=1)

    # ---------- divider positions ----------
    # Match the photobooth's strip layout (3 shots + 4 equal margins).
    # Even if STRIP_WIDTH changes, thirds of H still land close enough
    # to the actual inter-photo margin that a small anchor centred there
    # reads as a proper divider.
    y_div1 = int(H * 0.333)
    y_div2 = int(H * 0.667)

    # ---------- divider 1: chip module on the right ----------
    # Horizontal trace spanning the strip, with a chip anchor + hex cluster.
    div_line_w = max(2, int(3 * s))
    # Trace: solid section left + dashed midsection + solid right
    trace_y = y_div1
    d.line([(inset + int(20 * s), trace_y), (int(W * 0.35), trace_y)],
           fill=rgba(CYAN, 200), width=div_line_w)
    dot(d, inset + int(20 * s), trace_y, max(3, int(5 * s)), CYAN, 220)
    # small dashed segment
    for k in range(6):
        x1 = int(W * 0.35) + int(k * 20 * s)
        d.line([(x1, trace_y), (x1 + int(10 * s), trace_y)],
               fill=rgba(CYAN, 200), width=div_line_w)
    # right solid to chip
    d.line([(int(W * 0.35) + int(140 * s), trace_y),
            (W - inset - int(180 * s), trace_y)],
           fill=rgba(CYAN, 200), width=div_line_w)

    # Small chip on the right side of the divider
    chip_size = int(70 * s)
    chip_cx = W - inset - int(chip_size * 0.9)
    chip_cy = trace_y
    draw_cpu(d, chip_cx, chip_cy, chip_size, CYAN, 240, label="C4")

    # Hex accent to the left of the chip (breaks up the trace visually)
    hx_cx = int(W * 0.28)
    draw_hex(d, hx_cx, trace_y, int(20 * s), MAGENTA, 230, filled=False,
             line_w=max(2, int(3 * s)))
    draw_hex(d, hx_cx - int(40 * s), trace_y - int(18 * s),
             int(11 * s), MAGENTA, 210, filled=True)

    # ---------- divider 2: arc-fan on the left ----------
    trace_y = y_div2
    # Trace goes right this time, chip mirrored
    # Solid left short section, then arc-fan, then dashed, then solid right
    dot(d, inset + int(20 * s), trace_y, max(3, int(5 * s)), CYAN, 220)

    # Arc-fan on the left side, opening rightward
    fan_cx = inset + int(60 * s)
    fan_cy = trace_y
    r_in = int(45 * s)
    r_out = int(90 * s)
    draw_arc_fan(d, fan_cx, fan_cy, r_in, r_out, 300, 60,
                 CYAN, 220, line_w=div_line_w, ring_count=4)
    # Extend the trace out past the fan
    d.line([(fan_cx + r_out + int(6 * s), trace_y),
            (int(W * 0.55), trace_y)],
           fill=rgba(CYAN, 200), width=div_line_w)
    # dashed midsection
    for k in range(6):
        x1 = int(W * 0.55) + int(k * 20 * s)
        d.line([(x1, trace_y), (x1 + int(10 * s), trace_y)],
               fill=rgba(CYAN, 200), width=div_line_w)
    # right solid + terminating hex
    d.line([(int(W * 0.55) + int(140 * s), trace_y),
            (W - inset - int(60 * s), trace_y)],
           fill=rgba(CYAN, 200), width=div_line_w)
    hx_cx = W - inset - int(40 * s)
    draw_hex(d, hx_cx, trace_y, int(20 * s), MAGENTA, 230, filled=False,
             line_w=max(2, int(3 * s)))
    draw_hex(d, hx_cx - int(38 * s), trace_y + int(20 * s),
             int(11 * s), MAGENTA, 210, filled=True)

    # ---------- bottom: CYBERDECK// watermark + STATUS text ----------
    d.text((inset + int(20 * s), H - inset - int(50 * s)),
           "REC ● STATUS OK", fill=rgba(MAGENTA, 240), font=small)
    wm_font = font(max(14, int(22 * s)))
    wm_text = "CYBERDECK//"
    bb = d.textbbox((0, 0), wm_text, font=wm_font)
    tw = bb[2] - bb[0]
    wm_x = W - inset - tw - int(20 * s)
    wm_y = H - inset - int(50 * s)
    # underline bar
    d.line([(wm_x - int(6 * s), wm_y + (bb[3] - bb[1]) + int(6 * s)),
            (wm_x + tw + int(6 * s), wm_y + (bb[3] - bb[1]) + int(6 * s))],
           fill=rgba(MAGENTA, 220), width=max(2, int(3 * s)))
    d.text((wm_x, wm_y), wm_text, fill=rgba(CYAN, 240), font=wm_font)

    # tick ruler along bottom edge (short, stops before text)
    ticks_y = H - inset - int(14 * s)
    for x in range(inset, int(W * 0.35), int(28 * s)):
        h = int(10 * s) if x % int(140 * s) == 0 else int(5 * s)
        d.line([(x, ticks_y - h), (x, ticks_y)],
               fill=rgba(CYAN, 180), width=1)

    img = glow_composite(sharp, blur_radius=int(5 * s), alpha_mult=1.4)

    # CRT scanlines
    sd = ImageDraw.Draw(img)
    for y in range(0, H, max(3, int(4 * s))):
        sd.line([(0, y), (W, y)], fill=(0, 255, 255, 10), width=1)

    return img


# ------------------------------------------------------------------------
def make_hub_hud(W, H):
    """Dispatcher: strip-shaped canvases get the divider layout, everything
    else gets the landscape shot layout."""
    if H > W * 1.4:
        return make_hub_hud_strip(W, H)
    return make_hub_hud_shot(W, H)


# ------------------------------------------------------------------------
SIZES = {"shot": (2028, 1520), "strip": (948, 2121)}
for kind, (W, H) in SIZES.items():
    out = OUT / f"hub-hud__{kind}.png"
    make_hub_hud(W, H).save(out, "PNG", optimize=True)
    print(f"{out.name:28s}  {W}x{H}  {out.stat().st_size // 1024} KB")
