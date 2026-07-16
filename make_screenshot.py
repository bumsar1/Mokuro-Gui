#!/usr/bin/env python3
"""Render a faithful mockup of the Mokuro window for the README (retina 2x)."""
from PIL import Image, ImageDraw, ImageFont
from pathlib import Path

# Theme (mirrors mokuro_app.py)
BG, CARD, CARD_HI, BORDER = "#161618", "#242428", "#2f2f35", "#3a3a42"
FG, DIM, OK, ERR, WARN, ACCENT = "#ececf1", "#8e8e93", "#30d158", "#ff453a", "#ffd60a", "#8b5cf6"
TITLEBAR = "#202024"

S = 2                      # supersample for crisp text
W, H = 790, 690
CW = W - 28                # content width (14px margins)
img = Image.new("RGB", (W * S, H * S), BG)
d = ImageDraw.Draw(img)
DIR = Path(__file__).parent


def font(kind, size):
    paths = {
        "reg":  ["/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/System/Library/Fonts/Helvetica.ttc"],
        "bold": ["/System/Library/Fonts/Supplemental/Arial Bold.ttf",
                 "/System/Library/Fonts/Helvetica.ttc"],
        "mono": ["/System/Library/Fonts/Menlo.ttc",
                 "/System/Library/Fonts/Courier.ttc"],
    }[kind]
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size * S)
            except Exception:
                continue
    return ImageFont.load_default()


def rect(x, y, w, h, fill=None, outline=None, width=1, r=0):
    box = [x * S, y * S, (x + w) * S, (y + h) * S]
    if r:
        d.rounded_rectangle(box, radius=r * S, fill=fill, outline=outline, width=width * S)
    else:
        d.rectangle(box, fill=fill, outline=outline, width=width * S)


def text(x, y, s, f, fill=FG, anchor="la"):
    d.text((x * S, y * S), s, font=f, fill=fill, anchor=anchor)


def tw(s, f):
    return d.textlength(s, font=f) / S


def dashed_rect(x, y, w, h, color, dash=6, gap=5):
    x0, y0, x1, y1 = x * S, y * S, (x + w) * S, (y + h) * S
    step = (dash + gap) * S
    for px in range(x0, x1, step):
        d.line([px, y0, min(px + dash * S, x1), y0], fill=color, width=2)
        d.line([px, y1, min(px + dash * S, x1), y1], fill=color, width=2)
    for py in range(y0, y1, step):
        d.line([x0, py, x0, min(py + dash * S, y1)], fill=color, width=2)
        d.line([x1, py, x1, min(py + dash * S, y1)], fill=color, width=2)


def check(x, y, size, color, w=2):
    d.line([(x * S, (y + size * 0.55) * S),
            ((x + size * 0.4) * S, (y + size * 0.92) * S),
            ((x + size) * S, y * S)], fill=color, width=w * S, joint="curve")


def checkbox(x, y, label, on, f):
    if on:
        rect(x, y, 15, 15, fill=ACCENT, r=4)
        check(x + 3, y + 4, 9, "white", 2)
    else:
        rect(x, y, 15, 15, fill=CARD, outline=BORDER, width=1, r=4)
    text(x + 23, y + 7, label, f, fill=FG, anchor="lm")


def button(x, y, w, h, label, f, primary=False, disabled=False):
    fill = ACCENT if primary else ("#26262a" if disabled else CARD_HI)
    fg = "white" if primary else (DIM if disabled else FG)
    rect(x, y, w, h, fill=fill, r=7)
    text(x + w / 2, y + h / 2, label, f, fill=fg, anchor="mm")


# ── Title bar ──────────────────────────────────────────────────────────────
rect(0, 0, W, 30, fill=TITLEBAR)
for i, c in enumerate(["#ff5f56", "#ffbd2e", "#27c93f"]):
    d.ellipse([(20 + i * 20) * S - 6 * S, 15 * S - 6 * S,
               (20 + i * 20) * S + 6 * S, 15 * S + 6 * S], fill=c)
text(W / 2, 15, "Mokuro", font("bold", 12), fill=DIM, anchor="mm")

# ── Header ───────────────────────────────────────────────────────────────────
logo_p = DIR / "logo.png"
if logo_p.exists():
    lg = Image.open(logo_p).convert("RGBA").resize((46 * S, 46 * S), Image.LANCZOS)
    img.paste(lg, (18 * S, 44 * S), lg)
text(76, 48, "Mokuro", font("bold", 18), fill=FG)
text(76, 74, "OCR manga → .mokuro files for Yomitan", font("reg", 11), fill=DIM)

# ── Drop zone ──────────────────────────────────────────────────────────────
rect(14, 102, CW, 78, fill=CARD, r=6)
dashed_rect(14, 102, CW, 78, BORDER)
cx = W / 2
text(cx, 132, "Drop manga volume folders here — or click to browse",
     font("reg", 13), fill=DIM, anchor="mm")
text(cx, 156, "folder per volume  ·  .zip  ·  .cbz", font("reg", 10), fill=DIM, anchor="mm")

# ── Options ────────────────────────────────────────────────────────────────
checkbox(18, 192, "Parent mode (each subfolder = a volume)", False, font("reg", 11))
checkbox(330, 192, "Skip already-processed volumes", True, font("reg", 11))
checkbox(18, 220, "Also generate legacy HTML", True, font("reg", 11))
checkbox(250, 220, "Force CPU", False, font("reg", 11))
checkbox(360, 220, "Re-run OCR (ignore cache)", False, font("reg", 11))

# ── Tree ───────────────────────────────────────────────────────────────────
rect(14, 250, CW, 268, fill=CARD, r=4)
rect(14, 250, CW, 28, fill=CARD_HI, r=4)
rect(14, 268, CW, 10, fill=CARD)
text(26, 264, "Volume", font("reg", 11), fill=DIM, anchor="lm")
f12 = font("reg", 12)
rows = [
    ("One Piece v01",     "One Piece v01.mokuro", OK, True),
    ("One Piece v02",     "One Piece v02.mokuro", OK, True),
    ("One Piece v03",     "already processed",    DIM, False),
    ("Berserk (parent)",  "3/3 volumes",          OK, True),
    ("Gintama v40.cbz",   "Gintama v40.mokuro",   OK, True),
]
right = W - 22
ry = 292
for name, status, color, ok in rows:
    rect(26, ry + 6, 13, 13, fill=ACCENT, r=3)
    text(48, ry + 13, name, f12, fill=FG, anchor="lm")
    text(right, ry + 13, status, f12, fill=color, anchor="rm")
    if ok:
        check(right - tw(status, f12) - 18, ry + 8, 9, OK, 2)
    ry += 28

# ── Log ────────────────────────────────────────────────────────────────────
rect(14, 528, CW, 70, fill=CARD, r=4)
text(24, 544, "$ arch -arm64 python3 -m mokuro 'One Piece v01' 'One Piece v02' …",
     font("mono", 10), fill=DIM, anchor="lm")
text(24, 566, "Processed successfully: 5/5", font("mono", 10), fill=DIM, anchor="lm")

# ── Bottom bar ───────────────────────────────────────────────────────────────
check(18, 620, 9, OK, 2)
text(36, 625, "5 done", font("reg", 12), fill=OK, anchor="lm")
bf, sf = font("bold", 12), font("reg", 12)
button(682, 612, 94, 32, "Run OCR", bf, primary=True)
button(622, 612, 54, 32, "Stop", sf, disabled=True)
button(562, 612, 54, 32, "Clear", sf)
button(464, 612, 92, 32, "Export cbz", sf)
button(394, 612, 64, 32, "Reveal", sf)
button(324, 612, 64, 32, "Reader", sf)

out = DIR / "screenshot.png"
img.save(out)
print("wrote", out, img.size)
