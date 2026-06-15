#!/usr/bin/env python3
"""Generate logo.png — a purple rounded tile with a manga page + magnifier."""
from PIL import Image, ImageDraw
from pathlib import Path

S = 1024
ACCENT, ACCENT_HI = (139, 92, 246), (116, 69, 245)
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# Vertical purple gradient background, rounded.
bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
bd = ImageDraw.Draw(bg)
for y in range(S):
    t = y / S
    c = tuple(int(ACCENT[i] + (ACCENT_HI[i] - ACCENT[i]) * t) for i in range(3))
    bd.line([(0, y), (S, y)], fill=c + (255,))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([0, 0, S, S], radius=int(S * 0.22), fill=255)
img.paste(bg, (0, 0), mask)

# White manga page, slightly rotated, with text lines (right-to-left feel).
page = Image.new("RGBA", (S, S), (0, 0, 0, 0))
pd = ImageDraw.Draw(page)
px0, py0, px1, py1 = int(S*0.24), int(S*0.20), int(S*0.70), int(S*0.80)
pd.rounded_rectangle([px0, py0, px1, py1], radius=int(S*0.04),
                     fill=(248, 248, 252, 255))
# panel border + a couple of "panels"
pd.rounded_rectangle([px0+34, py0+34, px1-34, int(S*0.46)], radius=18,
                     outline=(60, 60, 68, 255), width=8)
pd.rounded_rectangle([px0+34, int(S*0.49), px1-34, py1-34], radius=18,
                     outline=(60, 60, 68, 255), width=8)
# vertical text strokes
for i, x in enumerate(range(px1-90, px0+90, -60)):
    pd.line([(x, int(S*0.55)), (x, int(S*0.72))],
            fill=(90, 90, 100, 255), width=10)
page = page.rotate(-6, center=(S//2, S//2), resample=Image.BICUBIC)
img.alpha_composite(page)

# Magnifier (the "OCR / hover" idea).
mx, my, r = int(S*0.66), int(S*0.66), int(S*0.16)
d.ellipse([mx-r, my-r, mx+r, my+r], fill=(255, 255, 255, 40),
          outline=(255, 255, 255, 255), width=26)
hx, hy = mx + int(r*0.72), my + int(r*0.72)
d.line([(hx, hy), (hx+int(S*0.12), hy+int(S*0.12))],
       fill=(255, 255, 255, 255), width=42)
d.ellipse([hx+int(S*0.12)-21, hy+int(S*0.12)-21,
           hx+int(S*0.12)+21, hy+int(S*0.12)+21], fill=(255, 255, 255, 255))

out = Path(__file__).parent / "logo.png"
img.save(out)
print("wrote", out)
